import re
import sqlite3
import time
from datetime import UTC, datetime

from flask import Blueprint, current_app, jsonify, request
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

from app.generated.models import (
    BookingConfirmation,
    BookingConflictError,
    BookingTemporarilyUnavailableError,
    CreateBookingRequest,
    FieldError,
    MeetingTypeNotFoundError,
    MeetingTypeValidationError,
    OwnerBooking,
    OwnerBookings,
    OwnerMeetingType,
)
from app.models import Booking, MeetingType
from app.models.booking import OVERLAP_ABORT_MESSAGE
from app.scheduling import (
    build_booking_window,
    get_calendar_zone,
    local_today,
    work_slots,
)

bookings_bp = Blueprint("bookings", __name__)

VALIDATION_MESSAGE = "Проверьте корректность заполнения полей."
INVALID_BODY_MESSAGE = "Некорректное тело запроса."
NOT_FOUND_MESSAGE = "Тип встречи не найден или удалён."
CONFLICT_MESSAGE = "Это время уже занято. Выберите другое."
TEMPORARILY_UNAVAILABLE_MESSAGE = (
    "Сервер сейчас перегружен. Повторите бронирование через некоторое время."
)
SLOT_NOT_IN_WINDOW_MESSAGE = "Выберите слот внутри окна записи."
SLOT_NOT_ON_GRID_MESSAGE = "Выберите точное время начала слота из предложенных."
MEETING_TYPE_ID_MESSAGE = "Идентификатор типа встречи должен быть целым числом не меньше 1."

MEETING_TYPE_ID_PATTERN = re.compile(r"\d+")

# The overlap invariant itself is enforced by the database trigger, so the
# INSERT is the single atomic write that both checks and records the
# interval — SQLite serializes writers, which closes the race without an
# application-level read-check-write. What can still happen is SQLITE_BUSY
# when another writer holds the lock; the connection's busy timeout absorbs
# short contention and these retries absorb the rest before reporting 503.
BUSY_RETRIES = 3
BUSY_RETRY_DELAY_SECONDS = 0.2

FIELD_MESSAGES = {
    "meetingTypeId": {
        "missing": "Выберите тип встречи.",
        "int_parsing": "Выберите тип встречи.",
        "int_type": "Выберите тип встречи.",
        "greater_than_equal": "Выберите тип встречи.",
    },
    "start": {
        "missing": "Выберите время встречи.",
        "datetime_parsing": "Некорректное время: используйте точное значение из списка слотов.",
        "datetime_type": "Некорректное время: используйте точное значение из списка слотов.",
        "datetime_aware": "Время должно содержать смещение часового пояса.",
    },
    "guestName": {
        "missing": "Укажите имя.",
        "string_too_short": "Имя обязательно: от 1 до 120 символов.",
        "string_too_long": "Имя не должно превышать 120 символов.",
        "string_type": "Имя должно быть строкой.",
    },
    "guestEmail": {
        "missing": "Укажите email.",
        "string_too_short": "Email обязателен: от 1 до 254 символов.",
        "string_too_long": "Email не должен превышать 254 символа.",
        "string_type": "Email должен быть строкой.",
        "value_error": "Укажите корректный email.",
        "email_parsing": "Укажите корректный email.",
    },
}

DEFAULT_FIELD_MESSAGES = {
    "meetingTypeId": "Выберите тип встречи.",
    "start": "Некорректное время: используйте точное значение из списка слотов.",
    "guestName": "Имя должно быть строкой от 1 до 120 символов.",
    "guestEmail": "Укажите корректный email.",
}


@bookings_bp.post("/bookings")
def create_booking():
    """Create a booking from an exact availability slot.

    The server revalidates the slot against the current window and the
    type's slot grid, derives ``end`` from the meeting duration and lets
    the database trigger reject overlapping intervals.
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _validation_body(INVALID_BODY_MESSAGE)

    trimmed = dict(payload)
    for field in ("guestName", "guestEmail"):
        value = trimmed.get(field)
        if isinstance(value, str):
            trimmed[field] = value.strip()

    try:
        booking_request = CreateBookingRequest(**trimmed)
    except ValidationError as exc:
        return _validation_body(VALIDATION_MESSAGE, _field_errors(exc))

    session_factory = current_app.extensions["db_session_factory"]
    with session_factory() as session:
        meeting_type = session.get(MeetingType, booking_request.meetingTypeId)
        if meeting_type is None or meeting_type.status != "active":
            return _not_found_response()

    zone = get_calendar_zone()
    window = build_booking_window(local_today(zone))
    start_local = booking_request.start.astimezone(zone)
    if start_local.date() not in window.selectable_dates:
        return _validation_body(
            VALIDATION_MESSAGE,
            [FieldError(field="start", message=SLOT_NOT_IN_WINDOW_MESSAGE)],
        )

    slots = work_slots(start_local.date(), meeting_type.duration_minutes, zone)
    matched = next(
        (pair for pair in slots if pair[0] == booking_request.start),
        None,
    )
    if matched is None:
        return _validation_body(
            VALIDATION_MESSAGE,
            [FieldError(field="start", message=SLOT_NOT_ON_GRID_MESSAGE)],
        )
    slot_start, slot_end = matched

    result = _insert_booking(
        {
            "meeting_type_id": meeting_type.id,
            "guest_name": booking_request.guestName,
            # EmailStr normalizes the domain to lower case, but the contract
            # keeps the guest's original email casing — only trimming applies.
            "guest_email": trimmed["guestEmail"],
            "start": slot_start.astimezone(UTC).replace(tzinfo=None),
            "end": slot_end.astimezone(UTC).replace(tzinfo=None),
        }
    )

    if result == "conflict":
        body = BookingConflictError(
            code="SLOT_UNAVAILABLE",
            message=CONFLICT_MESSAGE,
        )
        return jsonify(body.model_dump(mode="json")), 409

    if result == "busy":
        body = BookingTemporarilyUnavailableError(
            code="BOOKING_TEMPORARILY_UNAVAILABLE",
            message=TEMPORARILY_UNAVAILABLE_MESSAGE,
        )
        return jsonify(body.model_dump(mode="json")), 503

    booking = result
    body = BookingConfirmation(
        id=booking.id,
        meetingTypeName=meeting_type.name,
        start=slot_start,
        end=slot_end,
        timeZone=zone.key,
    )
    return jsonify(body.model_dump(mode="json")), 201


def _insert_booking(values: dict):
    """Insert a booking, retrying SQLITE_BUSY a few times.

    Returns the stored ``Booking``, or the markers ``"conflict"`` and
    ``"busy"`` for the corresponding error responses.
    """
    session_factory = current_app.extensions["db_session_factory"]
    for attempt in range(BUSY_RETRIES + 1):
        if attempt > 0:
            time.sleep(BUSY_RETRY_DELAY_SECONDS)
        try:
            with session_factory() as session:
                booking = Booking(**values)
                session.add(booking)
                session.commit()
                return booking
        except IntegrityError as exc:
            if OVERLAP_ABORT_MESSAGE in str(exc.orig):
                return "conflict"
            raise
        except OperationalError as exc:
            if _is_busy(exc) and attempt < BUSY_RETRIES:
                continue
            return "busy"
    return "busy"


def _is_busy(exc: OperationalError) -> bool:
    return isinstance(exc.orig, sqlite3.OperationalError) and "locked" in str(exc.orig).lower()


def _field_errors(exc: ValidationError) -> list[FieldError]:
    errors: list[FieldError] = []
    seen: set[str] = set()
    for error in exc.errors():
        field = error["loc"][0] if error["loc"] else None
        if not field or field in seen:
            continue
        seen.add(field)
        messages = FIELD_MESSAGES.get(field, {})
        message = messages.get(error["type"], DEFAULT_FIELD_MESSAGES.get(field))
        if message is None:
            continue
        errors.append(FieldError(field=field, message=message))
    return errors


def _validation_body(message: str, field_errors: list[FieldError] | None = None):
    body = MeetingTypeValidationError(
        code="VALIDATION_ERROR",
        message=message,
        fieldErrors=field_errors,
    )
    return jsonify(body.model_dump(mode="json", exclude_none=True)), 400


def _not_found_response():
    body = MeetingTypeNotFoundError(
        code="MEETING_TYPE_NOT_FOUND",
        message=NOT_FOUND_MESSAGE,
    )
    return jsonify(body.model_dump(mode="json")), 404


@bookings_bp.get("/owner/bookings")
def list_owner_bookings():
    """Upcoming bookings of all meeting types with filter options, earliest start first.

    A booking is upcoming while its start is not before the current
    moment; meetings already in progress or completed are excluded.
    Bookings of removed meeting types keep appearing until they start.

    ``guestName`` optionally keeps only bookings whose guest display
    name contains it: the parameter is trimmed, matched partially and
    case-insensitively against the name only (never the email), and a
    value that is empty after trimming keeps every upcoming booking.

    The response also lists the meeting types represented among the
    upcoming bookings — built before any filtering, so the options
    never depend on the active filters and removed types with upcoming
    meetings stay selectable.
    """
    session_factory = current_app.extensions["db_session_factory"]
    zone = get_calendar_zone()
    now_utc = datetime.now(UTC).replace(tzinfo=None)

    with session_factory() as session:
        rows = session.execute(
            select(Booking, MeetingType)
            .join(MeetingType, Booking.meeting_type_id == MeetingType.id)
            .where(Booking.start >= now_utc)
            .order_by(Booking.start)
        ).all()

    # The options cover every meeting type with at least one upcoming
    # booking — removed types included, since their meetings stay in
    # the agenda (ADR-0002). They are collected before the filters run
    # so that filtering never shrinks the choice.
    upcoming_types: dict[int, MeetingType] = {}
    for _, meeting_type in rows:
        upcoming_types.setdefault(meeting_type.id, meeting_type)
    options = [
        _serialize_meeting_type(upcoming_types[type_id])
        for type_id in sorted(
            upcoming_types,
            key=lambda type_id: (upcoming_types[type_id].name.lower(), type_id),
        )
    ]

    guest_name_query = (request.args.get("guestName") or "").strip()
    if guest_name_query:
        # SQLite lower() is ASCII-only, so the case-insensitive match is
        # folded in Python (the same reason MeetingType keeps name_key);
        # this keeps Cyrillic guest names searchable.
        needle = guest_name_query.lower()
        rows = [
            (booking, meeting_type)
            for booking, meeting_type in rows
            if needle in booking.guest_name.lower()
        ]

    raw_meeting_type_id = (request.args.get("meetingTypeId") or "").strip()
    if raw_meeting_type_id:
        # An unknown but well-formed ID simply matches no bookings; only
        # a value that is not a positive integer is a client error, as
        # the contract pins the identifier to @minValue(1).
        if (
            MEETING_TYPE_ID_PATTERN.fullmatch(raw_meeting_type_id) is None
            or int(raw_meeting_type_id) < 1
        ):
            return _validation_body(
                VALIDATION_MESSAGE,
                [FieldError(field="meetingTypeId", message=MEETING_TYPE_ID_MESSAGE)],
            )
        meeting_type_id_query = int(raw_meeting_type_id)
        rows = [
            (booking, meeting_type)
            for booking, meeting_type in rows
            if meeting_type.id == meeting_type_id_query
        ]

    body = OwnerBookings(
        bookings=[
            _serialize_booking(booking, meeting_type, zone)
            for booking, meeting_type in rows
        ],
        meetingTypes=options,
    )
    return jsonify(body.model_dump(mode="json")), 200


def _serialize_booking(booking: Booking, meeting_type: MeetingType, zone) -> OwnerBooking:
    return OwnerBooking(
        id=booking.id,
        guestName=booking.guest_name,
        guestEmail=booking.guest_email,
        meetingTypeId=meeting_type.id,
        meetingTypeName=meeting_type.name,
        meetingTypeStatus=meeting_type.status,
        start=booking.start.replace(tzinfo=UTC).astimezone(zone),
        end=booking.end.replace(tzinfo=UTC).astimezone(zone),
        timeZone=zone.key,
    )


def _serialize_meeting_type(meeting_type: MeetingType) -> OwnerMeetingType:
    return OwnerMeetingType(
        id=meeting_type.id,
        name=meeting_type.name,
        description=meeting_type.description,
        durationMinutes=meeting_type.duration_minutes,
        status=meeting_type.status,
    )
