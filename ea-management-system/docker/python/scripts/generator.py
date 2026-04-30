"""
generator.py
Generates synthetic records for the EA Management System.
Outputs JSON files consumed by ingest.py.
"""

import json
import random
from datetime import date, timedelta
from faker import Faker

fake = Faker()
random.seed(42)
Faker.seed(42)

# ─── Configuration ────────────────────────────────────────────────────────────
N_MEMBERS   = 120
N_EVENTS    = 40
N_PROJECTS  = 15
CAUSE_IDS   = list(range(1, 6))   # matches seed data in init.sql
MAJORS      = [
    "Computer Science", "Data Science", "Philosophy",
    "Biology", "Economics", "Physics", "Psychology",
    "Environmental Science", "Mathematics", "Engineering"
]
ENGAGEMENT_LEVELS = ["Observer", "Active", "Core Organizer", "Alumni"]

# ─── Helpers ──────────────────────────────────────────────────────────────────

def random_date(start: date, end: date) -> date:
    delta = (end - start).days
    return start + timedelta(days=random.randint(0, delta))


# ─── Members ──────────────────────────────────────────────────────────────────

def generate_members(n: int) -> list[dict]:
    members = []
    for i in range(1, n + 1):
        enrollment = random_date(date(2022, 1, 1), date(2024, 6, 1))
        members.append({
            "id":              i,
            "full_name":       fake.name(),
            "email":           fake.unique.email(),
            "major":           random.choice(MAJORS),
            "enrollment_date": enrollment.isoformat(),
            "current_level":   "Observer",   # start everyone as Observer; triggers handle promotion
        })
    return members


# ─── Events ───────────────────────────────────────────────────────────────────

def generate_events(n: int, member_ids: list[int]) -> list[dict]:
    events = []
    for i in range(1, n + 1):
        etype    = random.choice(["Workshop", "Reading Group"])
        capacity = 50 if etype == "Workshop" else 20
        # Keep event_date in the past so attendance triggers don't raise
        edate    = random_date(date(2022, 6, 1), date(2024, 12, 31))
        events.append({
            "id":           i,
            "title":        f"{fake.bs().title()} {'Workshop' if etype == 'Workshop' else 'Reading Group'}",
            "event_type":   etype,
            "event_date":   edate.isoformat(),
            "max_capacity": capacity,
            "organizer_id": random.choice(member_ids),
        })
    return events


# ─── Attendance ───────────────────────────────────────────────────────────────

def generate_attendance(
    members: list[dict],
    events: list[dict]
) -> list[dict]:
    """
    Assigns attendance records.
    - Respects max_capacity per event.
    - Guarantees enough early-event attendance so the Observer→Active
      trigger fires for some members (useful for the retention curve query).
    """
    records   = []
    att_id    = 1
    used: dict[int, set] = {e["id"]: set() for e in events}   # event_id → set of member_ids

    # Sort events by date so "early" events are processed first
    sorted_events = sorted(events, key=lambda e: e["event_date"])

    for member in members:
        enroll = date.fromisoformat(member["enrollment_date"])
        # Events that fall within 90 days of enrollment (for Observer→Active logic)
        early_events = [
            e for e in sorted_events
            if date.fromisoformat(e["event_date"]) <= enroll + timedelta(days=90)
               and date.fromisoformat(e["event_date"]) >= enroll
        ]
        # How many early events this member will attend (0-4)
        n_early = random.randint(0, min(4, len(early_events)))
        attended_early = random.sample(early_events, n_early)

        # Additional random events (past enrollment, any time)
        all_past = [
            e for e in sorted_events
            if date.fromisoformat(e["event_date"]) >= enroll
        ]
        remaining = [e for e in all_past if e not in attended_early]
        n_extra   = random.randint(0, min(6, len(remaining)))
        attended_extra = random.sample(remaining, n_extra)

        for event in attended_early + attended_extra:
            eid = event["id"]
            if (member["id"] not in used[eid]
                    and len(used[eid]) < event["max_capacity"]):
                records.append({
                    "id":        att_id,
                    "member_id": member["id"],
                    "event_id":  eid,
                })
                used[eid].add(member["id"])
                att_id += 1

    return records


# ─── Projects ─────────────────────────────────────────────────────────────────

def generate_projects(n: int, member_ids: list[int]) -> list[dict]:
    topics = [
        "Malaria Nets Distribution Study",
        "AI Safety Introductory Curriculum",
        "Factory Farming Awareness Campaign",
        "Global Poverty Mapping Tool",
        "Biosecurity Risk Assessment",
        "Climate Intervention Research",
        "Mental Health in LMIC Report",
        "Existential Risk Reading Curriculum",
        "Cause Prioritization Framework",
        "Wild Animal Suffering Database",
        "Nuclear Policy Brief",
        "Longevity Research Review",
        "EA Outreach University Tour",
        "Open Philanthropy Grant Analysis",
        "Forecasting Tournament Platform",
    ]
    return [
        {
            "id":              i,
            "title":           topics[i - 1],
            "description":     fake.paragraph(nb_sentences=3),
            "cause_area_id":   random.choice(CAUSE_IDS),
            "lead_member_id":  random.choice(member_ids),
            "allocated_budget": 0.00,
        }
        for i in range(1, n + 1)
    ]


# ─── Grants ───────────────────────────────────────────────────────────────────

def generate_grants(projects: list[dict]) -> list[dict]:
    """
    Generates grant calls (project_id, amount, cause_area_id).
    Total must NOT exceed $10,000 seed balance so the normal inserts succeed.
    One extra grant with amount > remaining balance is added to demo the ROLLBACK.
    """
    grants     = []
    running    = 0.0
    budget     = 9500.0   # keep $500 in reserve; last grant will exceed what's left

    for project in projects[:-1]:   # leave last project for the ROLLBACK demo
        max_grant = min(1500.0, budget - running)
        if max_grant <= 50:
            break
        amount = round(random.uniform(50, max_grant), 2)
        grants.append({
            "project_id":    project["id"],
            "amount":        amount,
            "cause_area_id": project["cause_area_id"],
        })
        running += amount

    # ROLLBACK demo: intentionally exceed remaining balance
    remaining = 10000.0 - running
    grants.append({
        "project_id":    projects[-1]["id"],
        "amount":        round(remaining + 500.0, 2),   # guaranteed to fail
        "cause_area_id": projects[-1]["cause_area_id"],
        "_demo_rollback": True,    # ingest.py uses this flag
    })

    return grants


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    print("Generating synthetic data...")

    members    = generate_members(N_MEMBERS)
    member_ids = [m["id"] for m in members]

    events     = generate_events(N_EVENTS, member_ids)
    attendance = generate_attendance(members, events)
    projects   = generate_projects(N_PROJECTS, member_ids)
    grants     = generate_grants(projects)

    datasets = {
        "members":    members,
        "events":     events,
        "attendance": attendance,
        "projects":   projects,
        "grants":     grants,
    }

    for name, data in datasets.items():
        path = f"/app/scripts/data/{name}.json"
        with open(path, "w") as f:
            json.dump(data, f, indent=2)
        print(f"  ✓ {name}: {len(data)} records → {path}")

    print("Done.")


if __name__ == "__main__":
    import os
    os.makedirs("/app/scripts/data", exist_ok=True)
    main()
