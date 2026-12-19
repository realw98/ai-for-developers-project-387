from flask import Blueprint, current_app, jsonify, request
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.generated.models import (
    CreateMeetingTypeRequest,
    DuplicateMeetingTypeNameError,
    FieldError,
    MeetingTypeNotFoundError,
    MeetingTypeValidationError,
    PublicMeetingType,
)
from app.models import MeetingType
from app.serializers import serialize_meeting_type

meeting_types_bp = Blueprint("meeting_types", __name__)

DUPLICATE_NAME_MESSAGE = "Активный тип встречи с таким названием уже существует."
VALIDATION_MESSAGE = "Проверьте корректность заполнения полей."
INVALID_BODY_MESSAGE = "Некорректное тело запроса."
NOT_FOUND_MESSAGE = "Тип встречи не найден или удалён."

FIELD_MESSAGES = {
    "name": {
        "missing": "Укажите название типа встречи.",
        "string_too_short": "Название обязательно: от 1 до 120 символов.",
        "string_too_long": "Название не должно превышать 120 символов.",
        "string_type": "Название должно быть строкой.",
    },
    "description": {
        "missing": "Укажите описание типа встречи.",
        "string_too_short": "Описание обязательно: от 1 до 2000 символов.",
        "string_too_long": "Описание не должно превышать 2000 символов.",
        "string_type": "Описание должно быть строкой.",
    },
    "durationMinutes": {
        "missing": "Укажите длительность встречи.",
        "enum": "Длительность должна быть от 15 до 240 минут с шагом 15.",
        "int_parsing": "Длительность должна быть от 15 до 240 минут с шагом 15.",
        "int_type": "Длительность должна быть от 15 до 240 минут с шагом 15.",
    },
}

DEFAULT_FIELD_MESSAGES = {
    "name": "Название должно быть строкой от 1 до 120 символов.",
    "description": "Описание должно быть строкой от 1 до 2000 символов.",
    "durationMinutes": "Длительность должна быть от 15 до 240 минут с шагом 15.",
}


def _serialize_meeting_type(meeting_type: MeetingType) -> dict:
    return serialize_meeting_type(meeting_type).model_dump(mode="json")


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


def _validation_response(exc: ValidationError):
    body = MeetingTypeValidationError(
        code="VALIDATION_ERROR",
        message=VALIDATION_MESSAGE,
        fieldErrors=_field_errors(exc),
    )
    return jsonify(body.model_dump(mode="json", exclude_none=True)), 400


def _duplicate_response():
    body = DuplicateMeetingTypeNameError(
        code="DUPLICATE_MEETING_TYPE_NAME",
        message=DUPLICATE_NAME_MESSAGE,
    )
    return jsonify(body.model_dump(mode="json")), 409


@meeting_types_bp.get("/meeting-types")
def list_public_meeting_types():
    """Active meeting types for the guest catalog, alphabetically."""
    session_factory = current_app.extensions["db_session_factory"]
    with session_factory() as session:
        meeting_types = session.scalars(
            select(MeetingType)
            .where(MeetingType.status == "active")
            .order_by(MeetingType.name_key)
        ).all()

    return jsonify(
        [
            PublicMeetingType(
                id=meeting_type.id,
                name=meeting_type.name,
                description=meeting_type.description,
                durationMinutes=meeting_type.duration_minutes,
            ).model_dump(mode="json")
            for meeting_type in meeting_types
        ]
    ), 200


@meeting_types_bp.get("/owner/meeting-types")
def list_owner_meeting_types():
    """Return active and removed meeting types, newest first."""
    session_factory = current_app.extensions["db_session_factory"]
    with session_factory() as session:
        meeting_types = session.scalars(
            select(MeetingType).order_by(MeetingType.id.desc())
        ).all()

    return jsonify([_serialize_meeting_type(mt) for mt in meeting_types]), 200


@meeting_types_bp.post("/owner/meeting-types")
def create_meeting_type():
    """Create a meeting type with trimmed and validated fields."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        body = MeetingTypeValidationError(
            code="VALIDATION_ERROR",
            message=INVALID_BODY_MESSAGE,
        )
        return jsonify(body.model_dump(mode="json", exclude_none=True)), 400

    trimmed = dict(payload)
    for field in ("name", "description"):
        value = trimmed.get(field)
        if isinstance(value, str):
            trimmed[field] = value.strip()

    try:
        create_request = CreateMeetingTypeRequest(**trimmed)
    except ValidationError as exc:
        return _validation_response(exc)

    session_factory = current_app.extensions["db_session_factory"]
    with session_factory() as session:
        duplicate_id = session.scalar(
            select(MeetingType.id).where(
                MeetingType.status == "active",
                MeetingType.name_key == create_request.name.lower(),
            )
        )
        if duplicate_id is not None:
            return _duplicate_response()

        meeting_type = MeetingType(
            name=create_request.name,
            name_key=create_request.name.lower(),
            description=create_request.description,
            duration_minutes=create_request.durationMinutes.value,
            status="active",
        )
        session.add(meeting_type)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return _duplicate_response()

        return jsonify(_serialize_meeting_type(meeting_type)), 201


@meeting_types_bp.delete("/owner/meeting-types/<int:id>")
def remove_meeting_type(id: int):
    """Irreversibly retire a meeting type from the guest catalog.

    The type and its existing meetings stay in the database; the name
    becomes reusable. Removing an already removed type succeeds again,
    so a repeated request after a lost response is not an error.
    """
    session_factory = current_app.extensions["db_session_factory"]
    with session_factory() as session:
        meeting_type = session.get(MeetingType, id)
        if meeting_type is None:
            return _not_found_response()

        if meeting_type.status == "active":
            meeting_type.status = "removed"
            session.commit()

    return "", 204


def _not_found_response():
    body = MeetingTypeNotFoundError(
        code="MEETING_TYPE_NOT_FOUND",
        message=NOT_FOUND_MESSAGE,
    )
    return jsonify(body.model_dump(mode="json")), 404
