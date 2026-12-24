# backend/tests/test_reports.py
"""
The operator analytics dashboard.

These exist because a demo dashboard is only worth showing if its numbers survive someone
checking them, and two of the figures were wrong in ways that looked plausible on screen:

  * **Capacity was counted per booking rather than per departure.** Summing `max_participants`
    across a departure's bookings multiplied its seat count by how many bookings it took, so a
    departure that genuinely ran 58% full was reported at 11%. Every offering looked empty.
  * **Upcoming revenue was a structural zero.** It was a FILTER on `start_time >= now()` inside a
    window that ends today, so it could never match a row.

The money rules under test:

    net revenue = amounts paid on bookings that still stand
                + cancellation fees retained on those that were cancelled

A refund is never revenue, and a cancelled booking still earns whatever the policy kept.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.activity import Activity
from app.models.activity_schedule import ActivitySchedule
from app.models.booking import Booking
from app.models.payment import Payment
from app.services.cancellation import build_policy_snapshot
from app.services.reports import build_dashboard
from tests.conftest import add_member, auth, make_company, make_user


def _now():
    return datetime.now(timezone.utc)


@pytest.fixture()
def world(db, activity_type, location, guide_user):
    """One company with a priced departure, plus a rival whose money must never leak in."""
    owner = guide_user
    company, team = make_company(db, owner=owner, name="Reports Co", tier="pro")
    rival_owner = make_user(db, role="guide", email="rival@example.cl")
    rival, rival_team = make_company(db, owner=rival_owner, name="Rival Co", tier="pro")

    def new_activity(title, team_, creator):
        a = Activity(
            title=title,
            description="d",
            activity_type=activity_type.id,
            created_by=creator.id,
            location_id=location.id,
            team_id=team_.id,
            is_shared=False,
            gallery=[],
        )
        db.add(a)
        db.flush()
        return a

    def new_departure(activity, selling, *, days, seats=10, price=100000):
        start = _now() + timedelta(days=days)
        s = ActivitySchedule(
            activity_id=activity.id,
            start_time=start,
            end_time=start + timedelta(hours=6),
            price=price,
            status="confirmed",
            min_participants=1,
            max_participants=seats,
            selling_company_id=selling.id,
        )
        db.add(s)
        db.flush()
        return s

    def book(schedule, *, seats, paid, status="confirmed", fee=None, refund=None):
        traveller = make_user(db, role="client")
        b = Booking(
            user_id=traveller.id,
            activity_schedule_id=schedule.id,
            status=status,
            participants_count=seats,
            participants=[],
            attendance_status="attended" if status == "confirmed" else "not_attended",
            policy_snapshot=build_policy_snapshot(),
            cancellation_fee=Decimal(str(fee)) if fee is not None else None,
            refund_amount=Decimal(str(refund)) if refund is not None else None,
            refund_status="succeeded" if refund else None,
            cancelled_at=_now() if status == "cancelled" else None,
            cancelled_by_party="client" if status == "cancelled" else None,
        )
        db.add(b)
        db.flush()
        if paid:
            db.add(
                Payment(
                    booking_id=b.id,
                    amount=Decimal(str(paid)),
                    currency="CLP",
                    status="succeeded",
                    provider="demo",
                    provider_ref=f"demo-{b.id}",
                )
            )
            db.flush()
        return b

    act = new_activity("Trek", team, owner)
    rival_act = new_activity("Rival Trek", rival_team, rival_owner)

    return {
        "company": company,
        "team": team,
        "owner": owner,
        "rival": rival,
        "rival_owner": rival_owner,
        "rival_act": rival_act,
        "act": act,
        "new_departure": new_departure,
        "book": book,
    }


# --- the money -------------------------------------------------------------------------------
def test_net_revenue_counts_paid_bookings_and_retained_fees_only(db, world):
    """A refund is not revenue; a cancellation fee is."""
    past = world["new_departure"](world["act"], world["company"], days=-10, price=100000)

    world["book"](past, seats=1, paid=100000)                                   # stands: 100k
    world["book"](past, seats=1, paid=100000, status="cancelled",
                  fee=30000, refund=70000)                                      # kept: 30k

    d = build_dashboard(db, world["company"].id, months=6)

    assert d["kpis"]["net_revenue"] == 130000.0, "100k standing + 30k retained"
    assert d["kpis"]["refunded"] == 70000.0
    assert d["kpis"]["fees_kept"] == 30000.0
    # The naive reading -- sum every payment -- would have said 200000 and overstated the period
    # by the whole refund.
    assert d["kpis"]["net_revenue"] != 200000.0


def test_an_unpaid_booking_earns_nothing_but_still_counts_as_a_booking(db, world):
    past = world["new_departure"](world["act"], world["company"], days=-5)
    world["book"](past, seats=2, paid=None, status="pending")

    d = build_dashboard(db, world["company"].id, months=6)
    assert d["kpis"]["net_revenue"] == 0.0
    assert d["kpis"]["bookings"] == 1
    assert d["kpis"]["participants"] == 2


def test_another_companys_revenue_never_leaks_in(db, world):
    mine = world["new_departure"](world["act"], world["company"], days=-7)
    theirs = world["new_departure"](world["rival_act"], world["rival"], days=-7)
    world["book"](mine, seats=1, paid=50000)
    world["book"](theirs, seats=1, paid=999000)

    d = build_dashboard(db, world["company"].id, months=6)
    assert d["kpis"]["net_revenue"] == 50000.0, "the rival's 999k must not appear"


# --- capacity, the bug that made every offering look empty -------------------------------------
def test_fill_rate_counts_seats_once_per_departure(db, world):
    """Four bookings on one 10-seat departure is 10 seats offered, not 40.

    Counting capacity per booking is what reported a 58%-full departure as 11%.
    """
    past = world["new_departure"](world["act"], world["company"], days=-3, seats=10)
    for _ in range(4):
        world["book"](past, seats=2, paid=100000)   # 8 of 10 seats sold across 4 bookings

    d = build_dashboard(db, world["company"].id, months=6)

    offering = next(o for o in d["top_offerings"] if o["title"] == "Trek")
    assert offering["departures"] == 1
    assert offering["participants"] == 8
    assert offering["fill_rate"] == pytest.approx(0.8), "8 of 10 seats, not 8 of 40"
    assert d["kpis"]["avg_fill_rate"] == pytest.approx(0.8)


def test_fill_rate_ignores_cancelled_seats(db, world):
    past = world["new_departure"](world["act"], world["company"], days=-3, seats=10)
    world["book"](past, seats=5, paid=100000)
    world["book"](past, seats=5, paid=100000, status="cancelled", fee=0, refund=100000)

    d = build_dashboard(db, world["company"].id, months=6)
    offering = next(o for o in d["top_offerings"] if o["title"] == "Trek")
    assert offering["fill_rate"] == pytest.approx(0.5), "a cancelled seat did not travel"


# --- forward-looking figures, the other structural bug ------------------------------------------
def test_upcoming_revenue_sees_departures_beyond_the_window(db, world):
    """It used to be a FILTER inside a window ending today, so it was always zero."""
    ahead = world["new_departure"](world["act"], world["company"], days=30)
    world["book"](ahead, seats=2, paid=250000)

    d = build_dashboard(db, world["company"].id, months=6)

    assert d["kpis"]["upcoming_revenue"] == 250000.0
    assert d["kpis"]["upcoming_bookings"] == 1
    assert d["kpis"]["upcoming_departures"] == 1
    assert d["kpis"]["net_revenue"] == 0.0, "a trip that has not run is not earned yet"


def test_cancelled_upcoming_bookings_are_not_committed_revenue(db, world):
    ahead = world["new_departure"](world["act"], world["company"], days=20)
    world["book"](ahead, seats=1, paid=100000, status="cancelled", fee=0, refund=100000)

    d = build_dashboard(db, world["company"].id, months=6)
    assert d["kpis"]["upcoming_revenue"] == 0.0


# --- the endpoint ------------------------------------------------------------------------------
def test_company_admin_can_read_their_own_reports(client, db, world):
    past = world["new_departure"](world["act"], world["company"], days=-2)
    world["book"](past, seats=1, paid=100000)
    db.commit()

    r = client.get("/api/reports/dashboard", headers=auth(world["owner"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["company_name"] == "Reports Co"
    assert body["kpis"]["net_revenue"] == 100000.0


def test_a_field_guide_cannot_read_company_revenue(client, db, world):
    """Membership is not enough: this endpoint returns revenue and per-guide workload."""
    grunt = make_user(db, role="guide", email="grunt@example.cl")
    add_member(db, team=world["team"], company=world["company"], user=grunt, role_level=4)
    db.commit()

    r = client.get("/api/reports/dashboard", headers=auth(grunt))
    assert r.status_code == 403, r.text


def test_one_company_cannot_read_anothers_reports(client, db, world):
    db.commit()
    r = client.get(
        f"/api/reports/dashboard?company_id={world['company'].id}",
        headers=auth(world["rival_owner"]),
    )
    assert r.status_code == 403, r.text


def test_platform_admin_can_read_any_company(client, db, world):
    admin = make_user(db, role="admin", email="platform@example.cl")
    db.commit()
    r = client.get(
        f"/api/reports/dashboard?company_id={world['company'].id}", headers=auth(admin)
    )
    assert r.status_code == 200, r.text


def test_someone_who_administers_nothing_is_told_so(client, db):
    nobody = make_user(db, role="guide", email="nobody@example.cl")
    db.commit()
    r = client.get("/api/reports/dashboard", headers=auth(nobody))
    assert r.status_code == 403
    assert "administer" in r.json()["detail"].lower()


# --- why the catalogue is (in)visible -----------------------------------------------------------
# The public rule in app.services.catalogue hides an offering unless it has an upcoming,
# non-cancelled departure from a company that can take money. That is deliberate, but it fails
# silently: an operator publishes something, it never appears, and nothing says why. On the
# deployed database this showed as an empty catalogue with no way to tell whether the cause was
# missing data, past departures or incomplete payment onboarding.
def test_a_healthy_catalogue_reports_everything_listed(db, world):
    world["new_departure"](world["act"], world["company"], days=14)

    cat = build_dashboard(db, world["company"].id, months=6)["catalogue"]
    assert cat["total"] == 1
    assert cat["listed"] == 1
    assert cat["no_upcoming_departure"] == 0
    assert cat["blocked_on_payments"] == 0
    assert cat["can_take_payment"] is True


def test_payment_onboarding_is_named_as_the_reason(db, world):
    """The production case: offerings exist with real departures, and none are visible."""
    from app.models.company_payment_account import CompanyPaymentAccount

    world["new_departure"](world["act"], world["company"], days=14)
    account = (
        db.query(CompanyPaymentAccount)
        .filter(CompanyPaymentAccount.company_id == world["company"].id)
        .first()
    )
    account.charges_enabled = False
    db.flush()

    cat = build_dashboard(db, world["company"].id, months=6)["catalogue"]
    assert cat["total"] == 1
    assert cat["listed"] == 0
    assert cat["blocked_on_payments"] == 1, "the departure exists; payments are what block it"
    assert cat["no_upcoming_departure"] == 0, "do not blame the calendar for a payments problem"
    assert cat["can_take_payment"] is False


def test_a_missing_departure_is_named_as_the_reason(db, world):
    world["new_departure"](world["act"], world["company"], days=-30)  # already ran

    cat = build_dashboard(db, world["company"].id, months=6)["catalogue"]
    assert cat["listed"] == 0
    assert cat["no_upcoming_departure"] == 1
    assert cat["blocked_on_payments"] == 0, "payments are fine; there is nothing to sell"
    assert cat["can_take_payment"] is True


def test_the_two_reasons_do_not_double_count(db, world):
    """One offering of each kind, so a total that does not add up is visible immediately."""
    from app.models.activity import Activity

    world["new_departure"](world["act"], world["company"], days=14)        # listed
    stale = Activity(
        title="Stale",
        description="d",
        activity_type=world["act"].activity_type,
        created_by=world["owner"].id,
        location_id=world["act"].location_id,
        team_id=world["team"].id,
        is_shared=False,
        gallery=[],
    )
    db.add(stale)
    db.flush()
    world["new_departure"](stale, world["company"], days=-5)               # no upcoming

    cat = build_dashboard(db, world["company"].id, months=6)["catalogue"]
    assert cat["total"] == 2
    assert cat["listed"] == 1
    assert cat["no_upcoming_departure"] == 1
    assert cat["blocked_on_payments"] == 0
    assert cat["listed"] + cat["no_upcoming_departure"] + cat["blocked_on_payments"] == cat["total"]


def test_another_companys_catalogue_is_not_counted(db, world):
    world["new_departure"](world["act"], world["company"], days=14)
    world["new_departure"](world["rival_act"], world["rival"], days=14)

    cat = build_dashboard(db, world["company"].id, months=6)["catalogue"]
    assert cat["total"] == 1, "the rival's activity is not part of this company's catalogue"
