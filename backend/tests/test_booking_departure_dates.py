# backend/tests/test_booking_departure_dates.py
"""
Only a departure that is still ahead and still running can be booked.

The detail windows listed every departure ever scheduled, past ones included, each with a working
"Select" button, and POST /bookings/ accepted them.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.activity import Activity
from app.models.activity_schedule import ActivitySchedule
from app.models.programs import Program
from app.models.program_schedule import ProgramSchedule
from tests.conftest import auth, make_company

PARTICIPANT = {
    "first_name": "Ana", "last_name": "Rojas", "id_type": "passport",
    "id_number": "X1234567", "birth_date": "1990-01-01",
}


@pytest.fixture
def book(client, db, guide_user, client_user, activity_type, location):
    """Create a departure of the given kind and try to book it as a client."""
    _company, team = make_company(db, owner=guide_user, name="Dates Co", tier="pro")

    def _book(kind: str, *, days: int, status: str = "confirmed"):
        start = datetime.now(timezone.utc) + timedelta(days=days)
        times = dict(start_time=start, end_time=start + timedelta(hours=4), status=status, price=50000)
        if kind == "activity":
            item = Activity(title="Dated", activity_type=activity_type.id, created_by=guide_user.id,
                            team_id=team.id, location_id=location.id, gallery=[])
            db.add(item)
            db.flush()
            schedule = ActivitySchedule(activity_id=item.id, **times)
        else:
            item = Program(title="Dated", program_type=activity_type.id, created_by=guide_user.id,
                           team_id=team.id, gallery=[], min_activities=2)
            db.add(item)
            db.flush()
            schedule = ProgramSchedule(program_id=item.id, **times)
        db.add(schedule)
        db.commit()
        return client.post(
            "/api/bookings/",
            json={f"{kind}_schedule_id": str(schedule.id), "participants": [PARTICIPANT]},
            headers=auth(client_user),
        )

    return _book


@pytest.mark.parametrize("kind", ["activity", "program"])
def test_a_future_departure_can_be_booked(book, kind):
    response = book(kind, days=7)
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("kind", ["activity", "program"])
def test_a_past_departure_cannot_be_booked(book, kind):
    response = book(kind, days=-1)
    assert response.status_code == 400, response.text
    assert "already started" in response.json()["detail"]


@pytest.mark.parametrize("kind", ["activity", "program"])
def test_a_cancelled_departure_cannot_be_booked(book, kind):
    response = book(kind, days=7, status="canceled")
    assert response.status_code == 400, response.text
    assert "cancelled" in response.json()["detail"]
