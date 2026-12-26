# backend/scripts/list_old_data.py
"""
List what is in the database that the demo seeder did not create. Read-only.

Used to decide what to clean up. The report names people and emails, and this repository's Actions
logs are public, so it is only ever printed encrypted to a public key supplied by whoever asked.

Usage:
    REPORT_PUBLIC_KEY=<base64 of a PEM RSA public key> python -m scripts.list_old_data
"""
from __future__ import annotations

import base64
import json
import os

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from sqlalchemy import text

from app.db.session import engine
from scripts import demo_data as D

COMPANIES = """
SELECT c.name, c.license_tier AS tier, u.email AS creator, c.createdat::date::text AS created,
  (SELECT count(*) FROM company_members m WHERE m.companyid = c.id) AS members,
  (SELECT count(*) FROM activities a JOIN teams t ON t.id = a.team_id WHERE t.company_id = c.id) AS activities,
  (SELECT count(*) FROM programs p JOIN teams t ON t.id = p.team_id WHERE t.company_id = c.id) AS programs,
  (SELECT count(*) FROM activity_schedules s WHERE s.selling_company_id = c.id)
  + (SELECT count(*) FROM program_schedules s WHERE s.selling_company_id = c.id) AS departures
FROM company c LEFT JOIN users u ON u.id = c.createdby
WHERE c.name <> ALL(:companies) ORDER BY c.createdat
"""
USERS = """
SELECT u.display_name AS name, u.email, u.role::text AS role, u.created_at::date::text AS created,
  (SELECT count(*) FROM activities a WHERE a.created_by = u.id) AS activities,
  (SELECT count(*) FROM programs p WHERE p.created_by = u.id) AS programs,
  (SELECT count(*) FROM bookings b WHERE b.user_id = u.id) AS bookings
FROM users u WHERE u.email NOT LIKE '%.demo' ORDER BY u.created_at
"""
OFFERINGS = """
SELECT x.title, u.email AS creator, c.name AS company, x.departures FROM (
  SELECT a.title, a.created_by, a.team_id,
    (SELECT count(*) FROM activity_schedules s WHERE s.activity_id = a.id) AS departures
  FROM {table} a) x
LEFT JOIN users u ON u.id = x.created_by
LEFT JOIN teams t ON t.id = x.team_id LEFT JOIN company c ON c.id = t.company_id
WHERE u.email IS NULL OR u.email NOT LIKE '%.demo' ORDER BY x.title
"""
OLD_BOOKINGS = """
SELECT u.email, b.status::text AS status, b.created_at::date::text AS created,
  (SELECT coalesce(sum(p.amount), 0)::text FROM payments p WHERE p.booking_id = b.id) AS paid
FROM bookings b LEFT JOIN users u ON u.id = b.user_id
WHERE u.email IS NULL OR u.email NOT LIKE '%.demo' ORDER BY b.created_at
"""
LOCATIONS = """
SELECT l.display_name AS name,
  (SELECT count(*) FROM activities a JOIN users u ON u.id = a.created_by
   WHERE a.location_id = l.id AND u.email LIKE '%.demo') AS used_by_demo
FROM locations l WHERE l.display_name <> ALL(:locations) ORDER BY 1
"""
TYPES = """
SELECT y.type_name AS name,
  (SELECT count(*) FROM activities a JOIN users u ON u.id = a.created_by
   WHERE a.activity_type = y.id AND u.email LIKE '%.demo') AS used_by_demo
FROM types y WHERE y.type_name <> ALL(:types) ORDER BY 1
"""


def build_report() -> dict:
    params = {
        "companies": [c["name"] for c in D.COMPANIES],
        "locations": [row[0] for row in D.LOCATIONS],
        "types": [row[0] for row in D.TYPES],
    }
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))

        def rows(sql: str) -> list[dict]:
            used = {k: v for k, v in params.items() if f":{k}" in sql}
            return [dict(r) for r in conn.execute(text(sql), used).mappings()]

        tables = [
            r["table_name"]
            for r in rows(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY 1"
            )
        ]
        return {
            "companies": rows(COMPANIES),
            "users": rows(USERS),
            "activities": rows(OFFERINGS.format(table="activities")),
            "programs": rows(
                OFFERINGS.format(table="programs").replace(
                    "activity_schedules s WHERE s.activity_id", "program_schedules s WHERE s.program_id"
                )
            ),
            "bookings": rows(OLD_BOOKINGS),
            "locations": rows(LOCATIONS),
            "types": rows(TYPES),
            "table_totals": {
                t: conn.execute(text(f'SELECT count(*) FROM "{t}"')).scalar() for t in tables
            },
        }


def main() -> int:
    public_key = serialization.load_pem_public_key(base64.b64decode(os.environ["REPORT_PUBLIC_KEY"]))
    session_key = Fernet.generate_key()
    wrapped = public_key.encrypt(
        session_key,
        padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )
    body = Fernet(session_key).encrypt(json.dumps(build_report(), ensure_ascii=False).encode())
    print("REPORT_KEY " + base64.b64encode(wrapped).decode())
    print("REPORT_BODY " + body.decode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
