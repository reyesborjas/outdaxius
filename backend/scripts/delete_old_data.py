# backend/scripts/delete_old_data.py
"""
One-off: delete everything the demo seeder did not create, except the owner's account.

Runs in a single transaction and aborts unless it removes exactly the rows that were listed and
approved (list_old_data, 2026-12-26), and unless every demo row is still there afterwards.
"""
from __future__ import annotations

from sqlalchemy import text

from app.db.session import engine
from scripts import demo_data as D

KEEP = "reyesborjas@gmail.com"
EXPECTED = {
    "bookings": 4, "activity_schedules": 12, "program_schedules": 3, "activities": 18,
    "programs": 13, "company": 5, "teams": 5, "users": 6, "locations": 17, "types": 10,
}
DEMO_USERS = "(SELECT id FROM users WHERE email LIKE '%.demo')"
OLD_USERS = "(SELECT id FROM users WHERE email NOT LIKE '%.demo')"
OLD_COMPANIES = "(SELECT id FROM company WHERE name <> ALL(:companies))"
OLD_TEAMS = f"(SELECT id FROM teams WHERE company_id IN {OLD_COMPANIES})"
OLD_ACTS = f"(SELECT id FROM activities WHERE created_by IN {OLD_USERS})"
OLD_PROGS = f"(SELECT id FROM programs WHERE created_by IN {OLD_USERS} OR created_by IS NULL)"
OLD_ASCH = f"(SELECT id FROM activity_schedules WHERE activity_id IN {OLD_ACTS})"
OLD_PSCH = f"(SELECT id FROM program_schedules WHERE program_id IN {OLD_PROGS})"
OLD_BOOKINGS = (
    f"(SELECT id FROM bookings WHERE user_id IN {OLD_USERS} "
    f"OR activity_schedule_id IN {OLD_ASCH} OR program_schedule_id IN {OLD_PSCH})"
)
# Children before parents.
STEPS = [
    ("payments", f"booking_id IN {OLD_BOOKINGS}"),
    ("bookings", f"id IN {OLD_BOOKINGS}"),
    ("assignments", f"activity_schedule_id IN {OLD_ASCH}"),
    ("reviews", f"program_id IN {OLD_PROGS} OR user_id IN {OLD_USERS}"),
    ("activity_schedules", f"activity_id IN {OLD_ACTS}"),
    ("program_schedules", f"program_id IN {OLD_PROGS}"),
    ("programactivities", f"program_id IN {OLD_PROGS} OR activity_id IN {OLD_ACTS}"),
    ("activities", f"id IN {OLD_ACTS}"),
    ("programs", f"id IN {OLD_PROGS}"),
    ("membership_requests", f"company_id IN {OLD_COMPANIES}"),
    ("invitation_codes", f"company_id IN {OLD_COMPANIES}"),
    ("company_payment_accounts", f"company_id IN {OLD_COMPANIES}"),
    ("team_members", f"team_id IN {OLD_TEAMS}"),
    ("teams", f"company_id IN {OLD_COMPANIES}"),
    ("company_members", f"companyid IN {OLD_COMPANIES}"),
    ("company", "name <> ALL(:companies)"),
    ("users", "email NOT LIKE '%.demo' AND email <> :keep"),
    ("locations", "display_name <> ALL(:locations)"),
    ("types", "type_name <> ALL(:types)"),
]
DEMO_COUNTS = f"""
SELECT (SELECT count(*) FROM company WHERE name = ANY(:companies)),
       (SELECT count(*) FROM users WHERE email LIKE '%.demo'),
       (SELECT count(*) FROM activities WHERE created_by IN {DEMO_USERS}),
       (SELECT count(*) FROM programs WHERE created_by IN {DEMO_USERS}),
       (SELECT count(*) FROM bookings WHERE user_id IN {DEMO_USERS}),
       (SELECT count(*) FROM payments), (SELECT count(*) FROM assignments)
"""


def main() -> int:
    params = {
        "keep": KEEP,
        "companies": [c["name"] for c in D.COMPANIES],
        "locations": [r[0] for r in D.LOCATIONS],
        "types": [r[0] for r in D.TYPES],
    }

    def run(conn, sql):
        return conn.execute(text(sql), {k: v for k, v in params.items() if f":{k}" in sql})

    with engine.begin() as conn:  # any exception below rolls everything back
        before = tuple(run(conn, DEMO_COUNTS).one())
        deleted = {t: run(conn, f"DELETE FROM {t} WHERE {where}").rowcount for t, where in STEPS}
        wrong = {t: (deleted[t], n) for t, n in EXPECTED.items() if deleted[t] != n}
        if wrong:
            raise SystemExit(f"Aborted, nothing deleted. (found, approved): {wrong}")
        after = tuple(run(conn, DEMO_COUNTS).one())
        if before != after:
            raise SystemExit(f"Aborted, nothing deleted. Demo rows changed: {before} -> {after}")
        kept = run(conn, "SELECT count(*) FROM users WHERE email = :keep AND role = 'admin'").scalar()
        if kept != 1:
            raise SystemExit("Aborted, nothing deleted. The owner's account is missing.")
    print("deleted:", deleted)
    print("demo rows unchanged:", after)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
