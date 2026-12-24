# backend/tests/test_created_status_codes.py
"""
Resource-creating POSTs answer 201, actions answer 200.

FastAPI defaults a POST to 200 unless the route declares status_code, so an endpoint that creates
something returns 201 only if someone remembered to say so. POST /companies/{id}/invitations had
not: it creates an InvitationCode and answered 200, and the pre-existing test for it asserted 201
and was marked stale rather than being believed.

The distinction these tests pin down is between creating a resource (201, a new row the caller can
go and fetch) and performing an action on one (200, the mutated resource or a confirmation).
Accepting an invitation, verifying a payment account, cancelling a booking and logging in are all
actions, and are left at 200 deliberately.

The frontend reads `res.ok`, so it is indifferent to 200 vs 201; these codes are part of the API
contract rather than something the UI branches on.
"""
from __future__ import annotations

import uuid

import pytest

from tests.conftest import auth, make_company, make_user


# --- creating a resource -----------------------------------------------------------------------
def test_creating_an_invitation_answers_201(client, db, guide_user):
    company, _team = make_company(db, owner=guide_user, name="Status Co", tier="pro")
    db.commit()

    response = client.post(
        f"/api/companies/{company.id}/invitations",
        json={"invited_email": "invitee@example.cl", "expires_in_days": 7},
        headers=auth(guide_user),
    )
    assert response.status_code == 201, response.text
    assert response.json()["invited_email"] == "invitee@example.cl"


def test_creating_a_company_answers_201(client, guide_user):
    response = client.post(
        "/api/companies/",
        json={
            "name": "Brand New Co",
            "legal_name": "Brand New Co SpA",
            "trade_name": "Brand New",
            "entity_type": "spa",
            "incorporation_date": "2021-05-05",
            "country": "CL",
            "currency": "CLP",
            "address": "Av. Siempre Viva 742",
            "legal_representive": "Rep Name",
            "legal_representive_text": "11.111.111-1",
            "legal_representive_phone": "+56 9 1111 1111",
            "is_multinational": False,
        },
        headers=auth(guide_user),
    )
    assert response.status_code == 201, response.text


def test_creating_a_type_answers_201(client, admin_user):
    response = client.post(
        "/api/types/",
        json={
            "id": str(uuid.uuid4()),
            "type_name": f"Canyoning {uuid.uuid4().hex[:6]}",
            "experience_type": "activity",
        },
        headers=auth(admin_user),
    )
    assert response.status_code == 201, response.text


def test_creating_an_activity_answers_201(client, db, guide_user, activity_type, location):
    company, team = make_company(db, owner=guide_user, name="Act Co", tier="pro")
    db.commit()

    response = client.post(
        "/api/activities/",
        json={
            "title": "Status Code Trek",
            "description": "d",
            "activity_type": str(activity_type.id),
            "location_id": str(location.id),
            "gallery": [],
        },
        headers=auth(guide_user),
    )
    assert response.status_code == 201, response.text


# --- acting on one -----------------------------------------------------------------------------
def test_accepting_an_invitation_answers_200(client, db, invitation_code, outsider_guide):
    """An action, not a creation: it returns a confirmation envelope, not a fetchable resource."""
    response = client.post(
        "/api/companies/invitations/accept",
        json={"code": invitation_code},
        headers=auth(outsider_guide),
    )
    assert response.status_code == 200, response.text


def test_logging_in_answers_200(client, guide_user):
    from tests.conftest import TEST_PASSWORD

    response = client.post(
        "/api/auth/login", json={"email": guide_user.email, "password": TEST_PASSWORD}
    )
    assert response.status_code == 200, response.text
