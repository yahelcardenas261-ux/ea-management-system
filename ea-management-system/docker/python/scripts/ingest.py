"""
ingest.py
Bulk-loads synthetic records into PostgreSQL using psycopg2 execute_values.
Also calls the AllocateGrant stored procedure and demonstrates the ROLLBACK.
"""

import json
import os
import sys
import psycopg2
from psycopg2.extras import execute_values

# ─── Connection ───────────────────────────────────────────────────────────────

DB_CONFIG = {
    "host":     os.getenv("DB_HOST",     "postgres"),
    "port":     int(os.getenv("DB_PORT", "5432")),
    "dbname":   os.getenv("DB_NAME",     "ea_db"),
    "user":     os.getenv("DB_USER",     "ea_user"),
    "password": os.getenv("DB_PASSWORD", "ea_password"),
}

DATA_DIR = "/app/scripts/data"


def load_json(name: str) -> list[dict]:
    with open(f"{DATA_DIR}/{name}.json") as f:
        return json.load(f)


def get_conn():
    return psycopg2.connect(**DB_CONFIG)


# ─── Loaders ──────────────────────────────────────────────────────────────────

def ingest_members(conn, members: list[dict]):
    print(f"  Inserting {len(members)} members...")
    with conn.cursor() as cur:
        execute_values(
            cur,
            """
            INSERT INTO members (id, full_name, email, major, enrollment_date, current_level)
            VALUES %s
            ON CONFLICT (id) DO NOTHING
            """,
            [(m["id"], m["full_name"], m["email"], m["major"],
              m["enrollment_date"], m["current_level"]) for m in members],
        )
        cur.execute("SELECT setval('members_id_seq', (SELECT MAX(id) FROM members))")
    conn.commit()


def ingest_events(conn, events: list[dict]):
    print(f"  Inserting {len(events)} events...")
    with conn.cursor() as cur:
        execute_values(
            cur,
            """
            INSERT INTO events (id, title, event_type, event_date, max_capacity, organizer_id)
            VALUES %s
            ON CONFLICT (id) DO NOTHING
            """,
            [(e["id"], e["title"], e["event_type"], e["event_date"],
              e["max_capacity"], e["organizer_id"]) for e in events],
        )
        cur.execute("SELECT setval('events_id_seq', (SELECT MAX(id) FROM events))")
    conn.commit()


def seed_engagement_history(conn, members: list[dict]):
    print("  Seeding initial engagement history (Observer)...")
    with conn.cursor() as cur:
        execute_values(
            cur,
            """
            INSERT INTO member_engagement_history (member_id, level, start_date, end_date)
            VALUES %s
            ON CONFLICT DO NOTHING
            """,
            [(m["id"], "Observer", m["enrollment_date"], None) for m in members],
        )
    conn.commit()


def ingest_attendance(conn, records: list[dict]):
    """
    Insert attendance one by one so triggers fire per row.
    Each insert is its own transaction to handle trigger exceptions gracefully.
    """
    print(f"  Inserting {len(records)} attendance records (triggers active)...")
    ok = skipped = 0
    for rec in records:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO attendance (id, member_id, event_id)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (member_id, event_id) DO NOTHING
                    """,
                    (rec["id"], rec["member_id"], rec["event_id"]),
                )
            conn.commit()
            ok += 1
        except Exception:
            conn.rollback()
            skipped += 1

    with conn.cursor() as cur:
        cur.execute("SELECT setval('attendance_id_seq', COALESCE((SELECT MAX(id) FROM attendance), 1))")
    conn.commit()
    print(f"    ✓ {ok} inserted, {skipped} skipped (capacity/date rules)")


def ingest_projects(conn, projects: list[dict]):
    print(f"  Inserting {len(projects)} projects...")
    with conn.cursor() as cur:
        execute_values(
            cur,
            """
            INSERT INTO projects (id, title, description, cause_area_id, lead_member_id, allocated_budget)
            VALUES %s
            ON CONFLICT (id) DO NOTHING
            """,
            [(p["id"], p["title"], p["description"], p["cause_area_id"],
              p["lead_member_id"], p["allocated_budget"]) for p in projects],
        )
        cur.execute("SELECT setval('projects_id_seq', (SELECT MAX(id) FROM projects))")
    conn.commit()


def ingest_grants(conn, grants: list[dict]):
    """
    Calls the AllocateGrant stored procedure for each grant.
    The last grant (flagged _demo_rollback) is expected to fail.
    """
    print(f"  Processing {len(grants)} grant allocations via stored procedure...")
    for g in grants:
        is_demo = g.get("_demo_rollback", False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "CALL allocate_grant(%s, %s, %s)",
                    (g["project_id"], g["amount"], g["cause_area_id"]),
                )
            conn.commit()
            print(f"    ✓ Grant → project {g['project_id']}: ${g['amount']:.2f}")
        except Exception as e:
            conn.rollback()
            tag = " [ROLLBACK DEMO — EXPECTED]" if is_demo else " [ERROR]"
            print(f"    ✗ Grant → project {g['project_id']}: ${g['amount']:.2f}{tag}")
            print(f"      Reason: {e}")


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    print("─" * 60)
    print("EA Management System — Bulk Ingestion")
    print("─" * 60)

    members    = load_json("members")
    events     = load_json("events")
    attendance = load_json("attendance")
    projects   = load_json("projects")
    grants     = load_json("grants")

    conn = get_conn()
    conn.autocommit = False

    try:
        ingest_members(conn, members)
        ingest_events(conn, events)
        seed_engagement_history(conn, members)
        ingest_attendance(conn, attendance)
        ingest_projects(conn, projects)
        ingest_grants(conn, grants)

        print("\n✅ Ingestion complete.")

    except Exception as e:
        conn.rollback()
        print(f"\n❌ Fatal error: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
