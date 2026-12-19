from datetime import datetime

from app.models import MeetingType


def create_type(client, **overrides):
    payload = {
        "name": "Знакомство",
        "description": "Первая встреча для знакомства",
        "durationMinutes": 30,
    }
    payload.update(overrides)
    return client.post("/api/owner/meeting-types", json=payload)


def seed_type(session, **overrides):
    values = {
        "name": "Звонок",
        "name_key": "звонок",
        "description": "Короткий звонок",
        "duration_minutes": 15,
        "status": "active",
    }
    values.update(overrides)
    meeting_type = MeetingType(**values)
    session.add(meeting_type)
    session.commit()
    return meeting_type


class TestCreateMeetingType:
    def test_returns_created_type(self, client):
        response = create_type(client)

        assert response.status_code == 201
        assert response.json == {
            "id": 1,
            "name": "Знакомство",
            "description": "Первая встреча для знакомства",
            "durationMinutes": 30,
            "status": "active",
        }

    def test_trims_name_and_description(self, client):
        response = create_type(
            client,
            name="  Знакомство  ",
            description="  Первая встреча  ",
        )

        assert response.status_code == 201
        assert response.json["name"] == "Знакомство"
        assert response.json["description"] == "Первая встреча"

    def test_missing_name_returns_field_error(self, client):
        response = create_type(client, name=None)

        assert response.status_code == 400
        body = response.json
        assert body["code"] == "VALIDATION_ERROR"
        assert {
            "field": "name",
            "message": "Название должно быть строкой.",
        } in body["fieldErrors"]

    def test_blank_name_returns_field_error(self, client):
        response = create_type(client, name="   ")

        assert response.status_code == 400
        assert body_field_names(response.json) == ["name"]

    def test_long_name_returns_field_error(self, client):
        response = create_type(client, name="а" * 121)

        assert response.status_code == 400
        assert body_field_names(response.json) == ["name"]

    def test_long_description_returns_field_error(self, client):
        response = create_type(client, description="а" * 2001)

        assert response.status_code == 400
        assert body_field_names(response.json) == ["description"]

    def test_invalid_duration_returns_field_error(self, client):
        response = create_type(client, durationMinutes=20)

        assert response.status_code == 400
        assert body_field_names(response.json) == ["durationMinutes"]

    def test_multiple_fields_reported(self, client):
        response = create_type(client, name="", description="", durationMinutes=7)

        assert response.status_code == 400
        assert body_field_names(response.json) == [
            "name",
            "description",
            "durationMinutes",
        ]

    def test_duplicate_active_name_is_case_insensitive(self, client):
        assert create_type(client, name="Звонок").status_code == 201

        response = create_type(client, name="  ЗВОНОК  ")

        assert response.status_code == 409
        assert response.json == {
            "code": "DUPLICATE_MEETING_TYPE_NAME",
            "message": "Активный тип встречи с таким названием уже существует.",
        }

    def test_removed_name_can_be_reused(self, client, db_session):
        removed = seed_type(db_session, status="removed")

        response = create_type(client, name=removed.name)

        assert response.status_code == 201
        assert response.json["status"] == "active"

    def test_non_object_body_returns_validation_error(self, client):
        response = client.post(
            "/api/owner/meeting-types",
            data="не json",
            content_type="application/json",
        )

        assert response.status_code == 400
        assert response.json["code"] == "VALIDATION_ERROR"


class TestListPublicMeetingTypes:
    def test_empty_list(self, client):
        response = client.get("/api/meeting-types")

        assert response.status_code == 200
        assert response.json == []

    def test_returns_only_active_types_alphabetically(self, client, db_session):
        create_type(client, name="РАЗБОР")
        create_type(client, name="Звонок")
        create_type(client, name="Анализ")
        seed_type(
            db_session,
            name="Удалённый",
            name_key="удалённый",
            status="removed",
        )

        response = client.get("/api/meeting-types")

        assert response.status_code == 200
        assert response.json == [
            {
                "id": 3,
                "name": "Анализ",
                "description": "Первая встреча для знакомства",
                "durationMinutes": 30,
            },
            {
                "id": 2,
                "name": "Звонок",
                "description": "Первая встреча для знакомства",
                "durationMinutes": 30,
            },
            {
                "id": 1,
                "name": "РАЗБОР",
                "description": "Первая встреча для знакомства",
                "durationMinutes": 30,
            },
        ]


class TestListOwnerMeetingTypes:
    def test_empty_list(self, client):
        response = client.get("/api/owner/meeting-types")

        assert response.status_code == 200
        assert response.json == []

    def test_returns_newest_first(self, client):
        create_type(client, name="Первый")
        create_type(client, name="Второй")
        create_type(client, name="Третий")

        response = client.get("/api/owner/meeting-types")

        assert response.status_code == 200
        assert [mt["name"] for mt in response.json] == ["Третий", "Второй", "Первый"]

    def test_includes_removed_types(self, client, db_session):
        create_type(client, name="Активный")
        seed_type(
            db_session,
            name="Удалённый",
            name_key="удалённый",
            status="removed",
        )

        response = client.get("/api/owner/meeting-types")

        assert response.status_code == 200
        assert response.json == [
            {
                "id": 2,
                "name": "Удалённый",
                "description": "Короткий звонок",
                "durationMinutes": 15,
                "status": "removed",
            },
            {
                "id": 1,
                "name": "Активный",
                "description": "Первая встреча для знакомства",
                "durationMinutes": 30,
                "status": "active",
            },
        ]


def body_field_names(body):
    return [error["field"] for error in body["fieldErrors"]]


class TestRemoveMeetingType:
    def test_returns_no_content(self, client, db_session):
        meeting_type = seed_type(db_session)

        response = client.delete(f"/api/owner/meeting-types/{meeting_type.id}")

        assert response.status_code == 204

    def test_disappears_from_public_catalog_and_owner_active(self, client, db_session):
        meeting_type = seed_type(db_session)

        response = client.delete(f"/api/owner/meeting-types/{meeting_type.id}")
        assert response.status_code == 204

        public = client.get("/api/meeting-types")
        assert public.json == []

        owner = client.get("/api/owner/meeting-types")
        assert owner.json == [
            {
                "id": meeting_type.id,
                "name": "Звонок",
                "description": "Короткий звонок",
                "durationMinutes": 15,
                "status": "removed",
            },
        ]

    def test_repeated_removal_succeeds(self, client, db_session):
        meeting_type = seed_type(db_session)

        assert client.delete(f"/api/owner/meeting-types/{meeting_type.id}").status_code == 204
        assert client.delete(f"/api/owner/meeting-types/{meeting_type.id}").status_code == 204

    def test_unknown_id_returns_not_found(self, client):
        response = client.delete("/api/owner/meeting-types/999")

        assert response.status_code == 404
        assert response.json == {
            "code": "MEETING_TYPE_NOT_FOUND",
            "message": "Тип встречи не найден или удалён.",
        }

    def test_removed_name_can_be_reused_after_delete(self, client, db_session):
        meeting_type = seed_type(db_session, name="Звонок", name_key="звонок")

        response = client.delete(f"/api/owner/meeting-types/{meeting_type.id}")
        assert response.status_code == 204

        recreated = create_type(client, name="звонок")

        assert recreated.status_code == 201
        assert recreated.json["status"] == "active"

    def test_removed_type_booking_stays_in_owner_list(self, client, db_session):
        meeting_type = seed_type(db_session)
        from app.models import Booking

        db_session.add(
            Booking(
                meeting_type_id=meeting_type.id,
                guest_name="Иван Петров",
                guest_email="ivan@example.com",
                # Any future interval: the owner list only needs the row
                # to still be there with the type's new status.
                start=datetime(2999, 1, 1, 9, 0),
                end=datetime(2999, 1, 1, 9, 30),
            )
        )
        db_session.commit()

        response = client.delete(f"/api/owner/meeting-types/{meeting_type.id}")
        assert response.status_code == 204

        bookings = client.get("/api/owner/bookings")
        assert bookings.status_code == 200
        assert len(bookings.json["bookings"]) == 1
        assert bookings.json["bookings"][0]["meetingTypeName"] == "Звонок"
        assert bookings.json["bookings"][0]["meetingTypeStatus"] == "removed"
        assert bookings.json["meetingTypes"] == [
            {"id": meeting_type.id, "name": "Звонок", "status": "removed"}
        ]
