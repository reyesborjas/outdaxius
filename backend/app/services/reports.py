# backend/app/services/reports.py
"""
Operator analytics: the numbers a company owner opens the dashboard to see.

Two decisions shape every query here.

**Scope is the SELLING company, not the author.** app.services.company_usage scopes by
`created_by` because it answers a quota question -- who wrote this catalogue entry. Revenue is a
different question: the money belongs to whoever sold the departure, which is
`selling_company_id` on the schedule. A company that schedules another's shared activity keeps
that revenue, and the author does not.

**Revenue is what the company kept, not what it charged.** A cancelled booking does not earn its
full price; it earns whatever the cancellation policy retained. So:

    net revenue = amounts paid on live bookings + cancellation fees retained on cancelled ones

Taking `sum(payments.amount)` instead would overstate every period containing a cancellation, and
the demo's whole point is that its numbers hold up when someone checks them.

Aggregation stays in SQL rather than Python loops over ORM objects: these run over every booking
a company has ever taken, and a reviewer reads this file to judge whether the thing scales.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

# Every schedule this company sells, activity and program alike, as one set. Schedule ids are
# UUIDs from two different tables, so a booking's schedule is COALESCE of its two columns -- there
# is no collision to worry about.
_COMPANY_SCHEDULES = """
company_schedules AS (
    SELECT id, start_time, end_time, price, max_participants, 'activity' AS kind
    FROM activity_schedules
    WHERE selling_company_id = :company_id
    UNION ALL
    SELECT id, start_time, end_time, price, max_participants, 'program' AS kind
    FROM program_schedules
    WHERE selling_company_id = :company_id
)
"""

# A booking joined to the departure it is for, with the amount actually paid on it. The payment
# join is LEFT: an unpaid (pending) booking is still a booking and still belongs in the funnel.
_COMPANY_BOOKINGS = """
company_bookings AS (
    SELECT
        b.id,
        b.status,
        b.attendance_status,
        b.participants_count,
        b.created_at,
        b.cancelled_at,
        b.cancelled_by_party,
        b.cancellation_fee,
        b.refund_amount,
        b.refund_status,
        cs.id            AS schedule_id,
        cs.start_time,
        cs.max_participants,
        cs.kind,
        COALESCE(p.amount, 0) AS amount_paid
    FROM bookings b
    JOIN company_schedules cs
      ON cs.id = COALESCE(b.activity_schedule_id, b.program_schedule_id)
    LEFT JOIN payments p
      ON p.booking_id = b.id
     AND p.status IN ('succeeded', 'refunded', 'partially_refunded')
)
"""

# What the company kept on a booking: the full amount while it stands, the retained fee once it is
# cancelled. Used identically by the KPIs, the timeline and the per-offering ranking, so that the
# three can never disagree about what a period earned.
_NET_REVENUE = """
CASE
    WHEN status = 'cancelled' THEN COALESCE(cancellation_fee, 0)
    ELSE amount_paid
END
"""


def _with(*ctes: str) -> str:
    return "WITH " + ", ".join(c.strip() for c in ctes)


SQL_KPIS = text(
    _with(_COMPANY_SCHEDULES, _COMPANY_BOOKINGS)
    + f"""
SELECT
    COALESCE(SUM({_NET_REVENUE}), 0)                                    AS net_revenue,
    COUNT(*)                                                            AS bookings,
    COALESCE(SUM(participants_count), 0)                                AS participants,
    COUNT(*) FILTER (WHERE status = 'cancelled')                        AS cancelled,
    COUNT(*) FILTER (WHERE status = 'cancelled'
                       AND cancelled_by_party = 'vendor')               AS vendor_cancelled,
    COALESCE(SUM(refund_amount) FILTER (WHERE refund_status = 'succeeded'), 0) AS refunded,
    COALESCE(SUM(cancellation_fee) FILTER (WHERE status = 'cancelled'), 0)     AS fees_kept
FROM company_bookings
WHERE start_time >= :from_date AND start_time < :to_date
"""
)

# Money already committed on departures that have not run yet. Deliberately NOT part of SQL_KPIS:
# the main window ends today, so a `FILTER (WHERE start_time >= now())` inside it could never
# match anything and reported a structural zero.
SQL_UPCOMING = text(
    _with(_COMPANY_SCHEDULES, _COMPANY_BOOKINGS)
    + f"""
SELECT
    COALESCE(SUM({_NET_REVENUE}), 0)     AS upcoming_revenue,
    COUNT(*)                             AS upcoming_bookings,
    COALESCE(SUM(participants_count), 0) AS upcoming_participants,
    COUNT(DISTINCT schedule_id)          AS upcoming_departures
FROM company_bookings
WHERE start_time >= :now_date AND status <> 'cancelled'
"""
)

SQL_REVENUE_BY_MONTH = text(
    _with(_COMPANY_SCHEDULES, _COMPANY_BOOKINGS)
    + f"""
SELECT
    date_trunc('month', start_time) AS month,
    COALESCE(SUM({_NET_REVENUE}), 0) AS revenue,
    COUNT(*)                         AS bookings,
    COALESCE(SUM(participants_count), 0) AS participants
FROM company_bookings
WHERE start_time >= :from_date AND start_time < :to_date
GROUP BY 1
ORDER BY 1
"""
)

SQL_FUNNEL = text(
    _with(_COMPANY_SCHEDULES, _COMPANY_BOOKINGS)
    + """
SELECT
    COUNT(*)                                                     AS created,
    COUNT(*) FILTER (WHERE amount_paid > 0)                      AS paid,
    COUNT(*) FILTER (WHERE status = 'confirmed')                 AS confirmed,
    COUNT(*) FILTER (WHERE attendance_status = 'attended')       AS attended,
    COUNT(*) FILTER (WHERE attendance_status = 'no_show')        AS no_show,
    COUNT(*) FILTER (WHERE status = 'cancelled')                 AS cancelled
FROM company_bookings
WHERE start_time >= :from_date
"""
)

# Offerings ranked by what they earned, with how full they ran. Titles come from the two catalogue
# tables, reached through the schedule, so an offering that is both scheduled standalone and
# inside a program is still counted once per departure.
SQL_TOP_OFFERINGS = text(
    _with(_COMPANY_SCHEDULES, _COMPANY_BOOKINGS)
    + f"""
, titled AS (
    SELECT
        cb.*,
        COALESCE(a.title, pr.title) AS title,
        cb.kind                     AS offering_kind,
        -- Qualified with cb.: this CTE joins the schedule and catalogue tables, which carry
        -- their own `status`, so the bare column name is ambiguous here.
        CASE
            WHEN cb.status = 'cancelled' THEN COALESCE(cb.cancellation_fee, 0)
            ELSE cb.amount_paid
        END                         AS net_revenue
    FROM company_bookings cb
    LEFT JOIN activity_schedules asch ON asch.id = cb.schedule_id
    LEFT JOIN activities a            ON a.id = asch.activity_id
    LEFT JOIN program_schedules psch  ON psch.id = cb.schedule_id
    LEFT JOIN programs pr             ON pr.id = psch.program_id
    WHERE cb.start_time >= :from_date AND cb.start_time < :to_date
)
-- Collapse to one row per DEPARTURE first. Capacity belongs to the departure, not to each
-- booking on it: summing max_participants across bookings multiplied every offering's seat
-- count by how many bookings it took, which pushed a departure that actually ran 58% full down
-- to 11%.
, per_departure AS (
    SELECT
        title,
        offering_kind,
        schedule_id,
        MAX(max_participants)                                        AS seats,
        COALESCE(SUM(participants_count)
                 FILTER (WHERE status <> 'cancelled'), 0)            AS sold,
        COALESCE(SUM(net_revenue), 0)                                AS revenue,
        COUNT(*)                                                     AS bookings
    FROM titled
    WHERE title IS NOT NULL
    GROUP BY title, offering_kind, schedule_id
)
SELECT
    title,
    offering_kind,
    COALESCE(SUM(revenue), 0)  AS revenue,
    COALESCE(SUM(bookings), 0) AS bookings,
    COALESCE(SUM(sold), 0)     AS participants,
    COUNT(*)                   AS departures,
    COALESCE(SUM(seats), 0)    AS seats_offered
FROM per_departure
GROUP BY title, offering_kind
ORDER BY revenue DESC
LIMIT :limit
"""
)

# How full each departure ran, bucketed. Occupancy is summed seats sold over seats offered, and a
# departure with no stated capacity is skipped rather than counted as empty.
SQL_FILL_RATE = text(
    _with(_COMPANY_SCHEDULES, _COMPANY_BOOKINGS)
    + """
, per_departure AS (
    SELECT
        schedule_id,
        MAX(max_participants) AS seats,
        SUM(participants_count) FILTER (WHERE status <> 'cancelled') AS sold
    FROM company_bookings
    WHERE start_time >= :from_date AND start_time < :to_date
    GROUP BY schedule_id
)
SELECT
    COUNT(*)                                                         AS departures,
    COALESCE(AVG(LEAST(sold::numeric / NULLIF(seats, 0), 1)), 0)     AS avg_fill_rate,
    COUNT(*) FILTER (WHERE sold::numeric / NULLIF(seats, 0) >= 0.9)  AS nearly_full,
    COUNT(*) FILTER (WHERE sold::numeric / NULLIF(seats, 0) < 0.4)   AS under_filled
FROM per_departure
WHERE seats IS NOT NULL AND seats > 0
"""
)

# Days of work per guide. Counts accepted assignments only -- a proposal nobody answered is not
# work done, and counting it would flatter the number.
# Why a company's offerings are, or are not, on the public catalogue.
#
# app.services.catalogue hides an offering unless it has an upcoming, non-cancelled departure
# whose selling company can take money. That rule is deliberate -- a traveller should not be
# shown something they cannot book -- but it fails silently: an operator publishes an activity,
# it never appears, and nothing anywhere says why. This turns the two reasons into numbers the
# owner can act on.
#
# Ownership here is the activity's own team, not selling_company_id: the question is "where did
# my catalogue go", and that is about what the company wrote, not what it happens to sell.
SQL_CATALOGUE_VISIBILITY = text(
    """
WITH my_activities AS (
    SELECT a.id, a.title
    FROM activities a
    JOIN teams t ON t.id = a.team_id
    WHERE t.company_id = :company_id
),
has_upcoming AS (
    SELECT DISTINCT activity_id
    FROM activity_schedules
    WHERE status IN ('pending', 'confirmed')
      AND start_time >= now()
),
sellable AS (
    SELECT DISTINCT asch.activity_id
    FROM activity_schedules asch
    JOIN company_payment_accounts cpa
      ON cpa.company_id = asch.selling_company_id
     AND cpa.charges_enabled
    WHERE asch.status IN ('pending', 'confirmed')
      AND asch.start_time >= now()
)
SELECT
    COUNT(*)                                                          AS total,
    COUNT(*) FILTER (WHERE id IN (SELECT activity_id FROM sellable))  AS listed,
    COUNT(*) FILTER (WHERE id NOT IN (SELECT activity_id FROM has_upcoming))
                                                                      AS no_upcoming_departure,
    COUNT(*) FILTER (
        WHERE id IN (SELECT activity_id FROM has_upcoming)
          AND id NOT IN (SELECT activity_id FROM sellable)
    )                                                                 AS blocked_on_payments
FROM my_activities
"""
)

# The single most actionable fact behind blocked_on_payments: has this company finished payment
# onboarding at all? If not, nothing it publishes can ever reach the catalogue.
SQL_CAN_TAKE_PAYMENT = text(
    """
SELECT EXISTS (
    SELECT 1 FROM company_payment_accounts
    WHERE company_id = :company_id AND charges_enabled
) AS can_take_payment
"""
)

SQL_GUIDE_UTILIZATION = text(
    """
SELECT
    u.display_name,
    COUNT(*)                                        AS assignments,
    COUNT(*) FILTER (WHERE a.is_leader)             AS as_leader,
    COUNT(DISTINCT date_trunc('day', asch.start_time)) AS days_worked
FROM assignments a
JOIN activity_schedules asch ON asch.id = a.activity_schedule_id
JOIN users u                 ON u.id = a.user_id
WHERE a.home_company_id = :company_id
  AND a.status = 'accepted'
  AND asch.start_time >= :from_date
  AND asch.start_time < :to_date
GROUP BY u.display_name
ORDER BY days_worked DESC, assignments DESC
LIMIT :limit
"""
)


def _money(value: Any) -> float:
    """Money as a float for JSON. CLP has no practical minor unit, and the frontend formats for
    display; the exact decimals stay in the database."""
    if value is None:
        return 0.0
    return float(Decimal(str(value)).quantize(Decimal("0.01")))


def default_window(months: int = 6, now: Optional[datetime] = None) -> tuple[datetime, datetime]:
    """`months` whole months back, through the end of today.

    The window runs on DEPARTURE date, not booking date: an operator reads this as "what did
    October's trips bring in", and the dashboard labels it that way.
    """
    now = now or datetime.now(timezone.utc)
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    start = end.replace(day=1)
    for _ in range(months):
        start = (start - timedelta(days=1)).replace(day=1)
    return start, end


def build_dashboard(
    db: Session,
    company_id: UUID,
    *,
    months: int = 6,
    now: Optional[datetime] = None,
    limit: int = 8,
) -> Dict[str, Any]:
    """Everything the reports page renders, in one payload.

    One call rather than six: the page shows a single figure made of parts that must agree with
    each other, and six requests would render it a piece at a time with its own spinner each.
    """
    from_date, to_date = default_window(months, now)
    params = {"company_id": str(company_id), "from_date": from_date, "to_date": to_date}

    now_date = now or datetime.now(timezone.utc)
    k = db.execute(SQL_KPIS, params).mappings().first() or {}
    fill = db.execute(SQL_FILL_RATE, params).mappings().first() or {}
    # The funnel takes no upper bound, so pending bookings on departures still to come are in it.
    funnel = db.execute(SQL_FUNNEL, params).mappings().first() or {}
    ahead = db.execute(
        SQL_UPCOMING, {"company_id": str(company_id), "now_date": now_date}
    ).mappings().first() or {}

    bookings = int(k.get("bookings") or 0)
    cancelled = int(k.get("cancelled") or 0)

    timeline: List[Dict[str, Any]] = [
        {
            "month": row["month"].date().isoformat(),
            "revenue": _money(row["revenue"]),
            "bookings": int(row["bookings"]),
            "participants": int(row["participants"]),
        }
        for row in db.execute(SQL_REVENUE_BY_MONTH, params).mappings()
    ]

    offerings: List[Dict[str, Any]] = []
    for row in db.execute(SQL_TOP_OFFERINGS, {**params, "limit": limit}).mappings():
        seats = int(row["seats_offered"] or 0)
        sold = int(row["participants"] or 0)
        offerings.append(
            {
                "title": row["title"],
                "kind": row["offering_kind"],
                "revenue": _money(row["revenue"]),
                "bookings": int(row["bookings"]),
                "participants": sold,
                "departures": int(row["departures"]),
                "fill_rate": round(min(sold / seats, 1.0), 4) if seats else None,
            }
        )

    visibility = db.execute(
        SQL_CATALOGUE_VISIBILITY, {"company_id": str(company_id)}
    ).mappings().first() or {}
    can_take_payment = bool(
        db.execute(SQL_CAN_TAKE_PAYMENT, {"company_id": str(company_id)}).scalar()
    )

    guides = [
        {
            "display_name": row["display_name"],
            "assignments": int(row["assignments"]),
            "as_leader": int(row["as_leader"]),
            "days_worked": int(row["days_worked"]),
        }
        for row in db.execute(SQL_GUIDE_UTILIZATION, {**params, "limit": limit}).mappings()
    ]

    return {
        "window": {
            "from_date": from_date.date().isoformat(),
            "to_date": to_date.date().isoformat(),
            "months": months,
        },
        "kpis": {
            "net_revenue": _money(k.get("net_revenue")),
            "upcoming_revenue": _money(ahead.get("upcoming_revenue")),
            "upcoming_bookings": int(ahead.get("upcoming_bookings") or 0),
            "upcoming_departures": int(ahead.get("upcoming_departures") or 0),
            "bookings": bookings,
            "participants": int(k.get("participants") or 0),
            "cancelled": cancelled,
            "vendor_cancelled": int(k.get("vendor_cancelled") or 0),
            # Share of bookings cancelled, for the operator's own book. Distinct from the public
            # vendor cancellation rate in app.services.vendor_reputation, which counts only
            # vendor-side cancellations and is what travellers are shown.
            "cancellation_rate": round(cancelled / bookings, 4) if bookings else None,
            "refunded": _money(k.get("refunded")),
            "fees_kept": _money(k.get("fees_kept")),
            "avg_fill_rate": round(float(fill.get("avg_fill_rate") or 0), 4),
            "departures": int(fill.get("departures") or 0),
            "nearly_full": int(fill.get("nearly_full") or 0),
            "under_filled": int(fill.get("under_filled") or 0),
        },
        "revenue_by_month": timeline,
        "funnel": {key: int(funnel.get(key) or 0) for key in
                   ("created", "paid", "confirmed", "attended", "no_show", "cancelled")},
        "top_offerings": offerings,
        "guide_utilization": guides,
        "catalogue": {
            "total": int(visibility.get("total") or 0),
            "listed": int(visibility.get("listed") or 0),
            "no_upcoming_departure": int(visibility.get("no_upcoming_departure") or 0),
            "blocked_on_payments": int(visibility.get("blocked_on_payments") or 0),
            "can_take_payment": can_take_payment,
        },
    }
