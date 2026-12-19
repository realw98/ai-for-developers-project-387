from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.models import Booking, MeetingType


def seed_type(session, **overrides):
    values = {
        "name": "Звонок",
        "name_key": "звонок",
        "description": "Короткий звонок",
        "duration_minutes": 30,
        "status": "active",
    }
    values.update(overrides)
    meeting_type = MeetingType(**values)
    session.add(meeting_type)
    session.commit()
    return meeting_type


def seed_booking(session, meeting_type_id, start_utc, end_utc, **overrides):
    values = {
        "meeting_type_id": meeting_type_id,
        "guest_name": "Иван Петров",
        "guest_email": "ivan@example.com",
        "start": start_utc,
        "end": end_utc,
    }
    values.update(overrides)
    booking = Booking(**values)
    session.add(booking)
    session.commit()
    return booking


def selectable_date(client, index=0):
    response = client.get("/api/booking-window")
    assert response.status_code == 200
    return date.fromisoformat(response.json["selectableDates"][index])


def window_zone(client) -> ZoneInfo:
    response = client.get("/api/booking-window")
    assert response.status_code == 200
    return ZoneInfo(response.json["timeZone"])


def to_naive_utc(local_wall_time: datetime, zone: ZoneInfo) -> datetime:
    return local_wall_time.replace(tzinfo=zone).astimezone(UTC).replace(tzinfo=None)


def booking_interval(day: date, start: time, end: time, zone: ZoneInfo):
    return (
        to_naive_utc(datetime.combine(day, start), zone),
        to_naive_utc(datetime.combine(day, end), zone),
    )


def list_bookings(client, guest_name=None, meeting_type_id=None):
    query = {}
    if guest_name is not None:
        query["guestName"] = guest_name
    if meeting_type_id is not None:
        query["meetingTypeId"] = str(meeting_type_id)
    response = client.get("/api/owner/bookings", query_string=query or None)
    assert response.status_code == 200
    return response.json


class TestListOwnerBookings:
    def test_empty_list_returns_200(self, client):
        assert list_bookings(client) == {"bookings": [], "meetingTypes": []}

    def test_returns_upcoming_booking_with_full_payload(self, client, db_session):
        meeting_type = seed_type(db_session)
        zone = window_zone(client)
        day = selectable_date(client)
        start_utc, end_utc = booking_interval(day, time(9, 0), time(9, 30), zone)

        seed_booking(db_session, meeting_type.id, start_utc, end_utc)

        body = list_bookings(client)

        assert set(body) == {"bookings", "meetingTypes"}
        assert len(body["bookings"]) == 1
        entry = body["bookings"][0]
        assert set(entry) == {
            "id",
            "guestName",
            "guestEmail",
            "meetingTypeId",
            "meetingTypeName",
            "meetingTypeStatus",
            "start",
            "end",
            "timeZone",
        }
        assert entry["id"] >= 1
        assert entry["guestName"] == "Иван Петров"
        assert entry["guestEmail"] == "ivan@example.com"
        assert entry["meetingTypeId"] == meeting_type.id
        assert entry["meetingTypeName"] == "Звонок"
        assert entry["meetingTypeStatus"] == "active"
        assert entry["start"].startswith(f"{day.isoformat()}T09:00:00")
        assert entry["end"].startswith(f"{day.isoformat()}T09:30:00")
        assert entry["timeZone"] == zone.key
        assert body["meetingTypes"] == [
            {
                "id": meeting_type.id,
                "name": "Звонок",
                "description": "Короткий звонок",
                "durationMinutes": 30,
                "status": "active",
            }
        ]

    def test_sorted_from_nearest_start(self, client, db_session):
        first = seed_type(db_session, name="Первый", name_key="первый")
        second = seed_type(db_session, name="Второй", name_key="второй")
        zone = window_zone(client)
        day = selectable_date(client)
        late_start, late_end = booking_interval(day, time(12, 0), time(12, 30), zone)
        early_start, early_end = booking_interval(day, time(9, 0), time(9, 30), zone)

        seed_booking(db_session, second.id, late_start, late_end)
        seed_booking(db_session, first.id, early_start, early_end)

        body = list_bookings(client)["bookings"]

        assert [entry["start"][11:16] for entry in body] == ["09:00", "12:00"]
        assert [entry["meetingTypeName"] for entry in body] == ["Первый", "Второй"]

    def test_excludes_started_and_completed_meetings(self, client, db_session):
        meeting_type = seed_type(db_session)
        now = datetime.now(UTC)

        started_recently = now - timedelta(minutes=5)
        completed = now - timedelta(hours=2)
        day_after = now + timedelta(days=1)

        seed_booking(
            db_session,
            meeting_type.id,
            started_recently.replace(tzinfo=None),
            (started_recently + timedelta(minutes=30)).replace(tzinfo=None),
        )
        seed_booking(
            db_session,
            meeting_type.id,
            completed.replace(tzinfo=None),
            (completed + timedelta(minutes=30)).replace(tzinfo=None),
        )
        upcoming = seed_booking(
            db_session,
            meeting_type.id,
            day_after.replace(tzinfo=None),
            (day_after + timedelta(minutes=30)).replace(tzinfo=None),
        )

        body = list_bookings(client)["bookings"]

        assert [entry["id"] for entry in body] == [upcoming.id]

    def test_removed_type_booking_stays_in_the_list(self, client, db_session):
        meeting_type = seed_type(db_session, status="removed")
        zone = window_zone(client)
        day = selectable_date(client)
        start_utc, end_utc = booking_interval(day, time(9, 0), time(9, 30), zone)

        seed_booking(db_session, meeting_type.id, start_utc, end_utc)

        body = list_bookings(client)

        assert len(body["bookings"]) == 1
        assert body["bookings"][0]["meetingTypeStatus"] == "removed"
        assert body["bookings"][0]["meetingTypeName"] == "Звонок"
        assert body["meetingTypes"] == [
            {
                "id": meeting_type.id,
                "name": "Звонок",
                "description": "Короткий звонок",
                "durationMinutes": 30,
                "status": "removed",
            }
        ]

    def test_meeting_type_options_list_only_types_with_upcoming_bookings(
        self, client, db_session
    ):
        # «Бета» owns the earliest booking and «Альфа» a later one, so the
        # options' name order differs from the bookings' chronological
        # order; «Прошлый» only has a completed meeting and must not be
        # offered as a filter.
        alpha = seed_type(db_session, name="Альфа", name_key="альфа")
        beta = seed_type(db_session, name="Бета", name_key="бета")
        gone = seed_type(db_session, name="Прошлый", name_key="прошлый")
        zone = window_zone(client)
        day = selectable_date(client)
        beta_start, beta_end = booking_interval(day, time(9, 0), time(9, 30), zone)
        alpha_start, alpha_end = booking_interval(day, time(12, 0), time(12, 30), zone)

        seed_booking(db_session, beta.id, beta_start, beta_end)
        seed_booking(db_session, alpha.id, alpha_start, alpha_end)
        past = datetime.now(UTC) - timedelta(hours=2)
        seed_booking(
            db_session,
            gone.id,
            past.replace(tzinfo=None),
            (past + timedelta(minutes=30)).replace(tzinfo=None),
        )

        options = list_bookings(client)["meetingTypes"]

        assert [option["id"] for option in options] == [alpha.id, beta.id]
        assert [option["name"] for option in options] == ["Альфа", "Бета"]

    def test_meeting_type_options_ignore_active_filters(self, client, db_session):
        first = seed_type(db_session, name="Первый", name_key="первый")
        second = seed_type(db_session, name="Второй", name_key="второй")
        zone = window_zone(client)
        day = selectable_date(client)
        early_start, early_end = booking_interval(day, time(9, 0), time(9, 30), zone)
        late_start, late_end = booking_interval(day, time(12, 0), time(12, 30), zone)

        seed_booking(db_session, first.id, early_start, early_end)
        seed_booking(
            db_session,
            second.id,
            late_start,
            late_end,
            guest_name="Анна Смирнова",
            guest_email="anna@example.com",
        )

        full = list_bookings(client)["meetingTypes"]
        by_name = list_bookings(client, guest_name="смирнова")["meetingTypes"]
        by_type = list_bookings(client, meeting_type_id=first.id)["meetingTypes"]
        by_both = list_bookings(
            client, guest_name="иван", meeting_type_id=first.id
        )["meetingTypes"]
        by_unknown = list_bookings(client, meeting_type_id=999)["meetingTypes"]
        by_nothing = list_bookings(
            client, guest_name="нет такого", meeting_type_id=999
        )["meetingTypes"]

        assert [option["name"] for option in full] == ["Второй", "Первый"]
        assert by_name == full
        assert by_type == full
        assert by_both == full
        assert by_unknown == full
        assert by_nothing == full

    def test_meeting_type_filter_keeps_only_that_types_bookings(self, client, db_session):
        first = seed_type(db_session, name="Первый", name_key="первый")
        second = seed_type(db_session, name="Второй", name_key="второй")
        zone = window_zone(client)
        day = selectable_date(client)
        late_start, late_end = booking_interval(day, time(12, 0), time(12, 30), zone)
        early_start, early_end = booking_interval(day, time(9, 0), time(9, 30), zone)

        seed_booking(db_session, second.id, late_start, late_end)
        seed_booking(db_session, first.id, early_start, early_end)

        body = list_bookings(client, meeting_type_id=second.id)

        assert [entry["meetingTypeId"] for entry in body["bookings"]] == [second.id]
        assert [entry["guestName"] for entry in body["bookings"]] == ["Иван Петров"]

    def test_meeting_type_filter_keeps_chronological_order(self, client, db_session):
        meeting_type = seed_type(db_session)
        zone = window_zone(client)
        day = selectable_date(client)
        late_start, late_end = booking_interval(day, time(12, 0), time(12, 30), zone)
        early_start, early_end = booking_interval(day, time(9, 0), time(9, 30), zone)

        seed_booking(db_session, meeting_type.id, late_start, late_end)
        seed_booking(db_session, meeting_type.id, early_start, early_end)

        body = list_bookings(client, meeting_type_id=meeting_type.id)["bookings"]

        assert [entry["start"][11:16] for entry in body] == ["09:00", "12:00"]

    def test_meeting_type_filter_combines_with_guest_name(self, client, db_session):
        first = seed_type(db_session, name="Первый", name_key="первый")
        second = seed_type(db_session, name="Второй", name_key="второй")
        zone = window_zone(client)
        day = selectable_date(client)
        early_start, early_end = booking_interval(day, time(9, 0), time(9, 30), zone)
        late_start, late_end = booking_interval(day, time(12, 0), time(12, 30), zone)

        early = seed_booking(db_session, first.id, early_start, early_end)
        late = seed_booking(
            db_session,
            second.id,
            late_start,
            late_end,
            guest_name="Иван Смирнов",
            guest_email="ivan.smirnov@example.com",
        )

        by_name = list_bookings(client, guest_name="иван")["bookings"]
        by_type = list_bookings(client, meeting_type_id=second.id)["bookings"]
        by_both = list_bookings(client, guest_name="иван", meeting_type_id=second.id)[
            "bookings"
        ]

        assert [entry["id"] for entry in by_name] == [early.id, late.id]
        assert [entry["id"] for entry in by_type] == [late.id]
        assert [entry["id"] for entry in by_both] == [late.id]

    def test_unknown_meeting_type_id_returns_empty_bookings_with_full_options(
        self, client, db_session
    ):
        meeting_type = seed_type(db_session)
        zone = window_zone(client)
        day = selectable_date(client)
        start_utc, end_utc = booking_interval(day, time(9, 0), time(9, 30), zone)

        seed_booking(db_session, meeting_type.id, start_utc, end_utc)

        body = list_bookings(client, meeting_type_id=meeting_type.id + 100)

        assert body["bookings"] == []
        assert [option["id"] for option in body["meetingTypes"]] == [meeting_type.id]

    def test_blank_or_absent_meeting_type_id_keeps_all_bookings(self, client, db_session):
        meeting_type = seed_type(db_session)
        zone = window_zone(client)
        day = selectable_date(client)
        early_start, early_end = booking_interval(day, time(9, 0), time(9, 30), zone)
        late_start, late_end = booking_interval(day, time(12, 0), time(12, 30), zone)

        seed_booking(db_session, meeting_type.id, early_start, early_end)
        seed_booking(
            db_session,
            meeting_type.id,
            late_start,
            late_end,
            guest_name="Анна Смирнова",
            guest_email="anna@example.com",
        )

        absent = list_bookings(client)
        blank_response = client.get(
            "/api/owner/bookings", query_string={"meetingTypeId": "  "}
        )
        assert blank_response.status_code == 200

        assert blank_response.json == absent

    def test_non_integer_meeting_type_id_returns_validation_error(self, client):
        response = client.get(
            "/api/owner/bookings", query_string={"meetingTypeId": "abc"}
        )

        assert response.status_code == 400
        assert response.json["code"] == "VALIDATION_ERROR"
        assert [error["field"] for error in response.json["fieldErrors"]] == [
            "meetingTypeId"
        ]

    def test_meeting_type_id_below_one_returns_validation_error(self, client):
        response = client.get(
            "/api/owner/bookings", query_string={"meetingTypeId": "0"}
        )

        assert response.status_code == 400
        assert response.json["code"] == "VALIDATION_ERROR"
        assert [error["field"] for error in response.json["fieldErrors"]] == [
            "meetingTypeId"
        ]

    def test_guest_name_filter_matches_partially_ignoring_case(self, client, db_session):
        meeting_type = seed_type(db_session)
        zone = window_zone(client)
        day = selectable_date(client)
        early_start, early_end = booking_interval(day, time(9, 0), time(9, 30), zone)
        late_start, late_end = booking_interval(day, time(12, 0), time(12, 30), zone)

        seed_booking(db_session, meeting_type.id, early_start, early_end)
        seed_booking(
            db_session,
            meeting_type.id,
            late_start,
            late_end,
            guest_name="Анна Смирнова",
            guest_email="anna@example.com",
        )

        body = list_bookings(client, guest_name="СМИРНОВА")["bookings"]

        assert [entry["guestName"] for entry in body] == ["Анна Смирнова"]

    def test_guest_name_filter_trims_surrounding_whitespace(self, client, db_session):
        meeting_type = seed_type(db_session)
        zone = window_zone(client)
        day = selectable_date(client)
        early_start, early_end = booking_interval(day, time(9, 0), time(9, 30), zone)
        late_start, late_end = booking_interval(day, time(12, 0), time(12, 30), zone)

        seed_booking(db_session, meeting_type.id, early_start, early_end)
        seed_booking(
            db_session,
            meeting_type.id,
            late_start,
            late_end,
            guest_name="Анна Смирнова",
            guest_email="anna@example.com",
        )

        body = list_bookings(client, guest_name="  иван  ")["bookings"]

        assert [entry["guestName"] for entry in body] == ["Иван Петров"]

    def test_guest_name_filter_ignores_guest_email(self, client, db_session):
        meeting_type = seed_type(db_session)
        zone = window_zone(client)
        day = selectable_date(client)
        start_utc, end_utc = booking_interval(day, time(9, 0), time(9, 30), zone)

        seed_booking(db_session, meeting_type.id, start_utc, end_utc)

        body = list_bookings(client, guest_name="ivan@example.com")["bookings"]

        assert body == []

    def test_blank_or_absent_guest_name_keeps_all_bookings(self, client, db_session):
        meeting_type = seed_type(db_session)
        zone = window_zone(client)
        day = selectable_date(client)
        early_start, early_end = booking_interval(day, time(9, 0), time(9, 30), zone)
        late_start, late_end = booking_interval(day, time(12, 0), time(12, 30), zone)

        seed_booking(db_session, meeting_type.id, early_start, early_end)
        seed_booking(
            db_session,
            meeting_type.id,
            late_start,
            late_end,
            guest_name="Анна Смирнова",
            guest_email="anna@example.com",
        )

        assert [
            entry["guestName"] for entry in list_bookings(client)["bookings"]
        ] == ["Иван Петров", "Анна Смирнова"]
        assert [
            entry["guestName"]
            for entry in list_bookings(client, guest_name="   ")["bookings"]
        ] == ["Иван Петров", "Анна Смирнова"]

    def test_guest_name_filter_keeps_chronological_order(self, client, db_session):
        meeting_type = seed_type(db_session)
        zone = window_zone(client)
        day = selectable_date(client)
        early_start, early_end = booking_interval(day, time(9, 0), time(9, 30), zone)
        middle_start, middle_end = booking_interval(day, time(10, 0), time(10, 30), zone)
        late_start, late_end = booking_interval(day, time(12, 0), time(12, 30), zone)

        seed_booking(
            db_session,
            meeting_type.id,
            late_start,
            late_end,
            guest_name="Анна Поздняя",
            guest_email="late@example.com",
        )
        seed_booking(db_session, meeting_type.id, middle_start, middle_end)
        seed_booking(
            db_session,
            meeting_type.id,
            early_start,
            early_end,
            guest_name="Анна Ранняя",
            guest_email="early@example.com",
        )

        body = list_bookings(client, guest_name="анна")["bookings"]

        assert [entry["guestName"] for entry in body] == ["Анна Ранняя", "Анна Поздняя"]
        assert [entry["start"][11:16] for entry in body] == ["09:00", "12:00"]

    def test_guest_name_filter_applies_only_to_upcoming_bookings(self, client, db_session):
        meeting_type = seed_type(db_session)
        zone = window_zone(client)
        day = selectable_date(client)
        upcoming_start, upcoming_end = booking_interval(day, time(9, 0), time(9, 30), zone)
        now = datetime.now(UTC)
        started_recently = now - timedelta(minutes=5)

        seed_booking(
            db_session,
            meeting_type.id,
            started_recently.replace(tzinfo=None),
            (started_recently + timedelta(minutes=30)).replace(tzinfo=None),
            guest_name="Анна Прошлая",
            guest_email="past@example.com",
        )
        seed_booking(db_session, meeting_type.id, upcoming_start, upcoming_end)

        body = list_bookings(client, guest_name="анна")["bookings"]

        assert body == []
