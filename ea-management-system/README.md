# EA University Group Management System

**Effective Altruism Chapter — Data Engineering Final Project**  
Universidad Politécnica de Yucatán · TSU en Ciencia de Datos · 2024

---

## Quick Start

```bash
git clone <your-repo-url>
cd ea-management-system
docker-compose up --build
```

Then open **http://localhost:8501** for the Streamlit dashboard.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│                    Docker Compose Network                     │
│                                                              │
│  ┌──────────┐    ┌──────────────┐    ┌──────────────────┐  │
│  │PostgreSQL│◄───│   Pipeline   │    │    Analytics     │  │
│  │  :5432   │    │(generator +  │    │   (DuckDB +      │  │
│  │          │    │  ingest.py)  │    │   queries.py)    │  │
│  └──────────┘    └──────────────┘    └────────┬─────────┘  │
│       ▲                                        │ Parquet    │
│       └────────────────────────────────────────┘           │
│                                                ▼            │
│                                    ┌──────────────────┐    │
│                                    │    Dashboard     │    │
│                                    │  Streamlit :8501 │    │
│                                    └──────────────────┘    │
└─────────────────────────────────────────────────────────────┘
```

---

## Database Schema (3NF)

### Core Tables

| Table | Description |
|---|---|
| `members` | Chapter members with enrollment info and current engagement level |
| `member_engagement_history` | SCD Type 2 — full history of level transitions with timestamps |
| `events` | Workshops and Reading Groups with capacity |
| `attendance` | Many-to-many between members and events |
| `projects` | High-impact projects linked to cause areas |
| `grants` | Financial allocations to projects |
| `chapter_account` | Master financial account (single-row, locked on update) |
| `audit_log` | Immutable log of all financial transactions |
| `cause_areas` | Lookup table: Global Health, Existential Risks, etc. |

### Normalization Justification

- **1NF**: All attributes are atomic; no repeating groups.
- **2NF**: All non-key attributes depend on the full primary key (no partial dependencies).
- **3NF**: No transitive dependencies. `cause_area_id` in `grants` references a separate lookup table rather than storing the name inline.

---

## Business Rules

### Constraints & Triggers

| Rule | Implementation |
|---|---|
| Event capacity enforcement | `trg_check_event_capacity` (BEFORE INSERT on attendance) |
| No future event registration | Same trigger — checks `event_date > CURRENT_DATE` |
| Grant blocked if insufficient funds | `trg_check_grant_funds` (BEFORE INSERT on grants) |
| Observer → Active promotion | `trg_auto_promote_active` (AFTER INSERT on attendance) |

### Engagement Level Rules

| Transition | Trigger Condition |
|---|---|
| Observer → Active | ≥ 3 events attended within 90 days of enrollment |
| Active → Core Organizer | Manual (admin stored procedure) + 6 months as Active |
| Core Organizer → Alumni | Graduation date or 12 months inactivity |

### Stored Procedure: `AllocateGrant(project_id, amount, cause_area_id)`

Single ACID transaction that:
1. Locks `chapter_account` row with `FOR UPDATE`
2. Inserts into `grants` (fires `trg_check_grant_funds`)
3. Deducts from `chapter_account.balance`
4. Updates `projects.allocated_budget`
5. Writes to `audit_log`
6. ROLLBACKs entirely if balance is insufficient

---

## Historical Tracking (SCD Type 2)

`member_engagement_history` stores every level transition:

```sql
-- Who were Core Organizers during Spring 2023?
SELECT m.full_name, h.level, h.start_date, h.end_date
FROM member_engagement_history h
JOIN members m ON m.id = h.member_id
WHERE h.level = 'Core Organizer'
  AND h.start_date <= '2023-06-30'
  AND (h.end_date IS NULL OR h.end_date >= '2023-01-01');
```

---

## OLAP Queries (DuckDB)

### 1. Retention Curve
Percentage of Observers who became Active within 90 days of their first Reading Group.

### 2. Burn Rate
Monthly grant expenditure grouped by cause area, exported as `burn_rate.parquet`.

### 3. Engagement Growth
Member count per level per month using historical state data, exported as `engagement_growth.parquet`.

All outputs are saved to `/app/analytics/parquet/`.

---

## Seed Parameters

| Parameter | Value | Rationale |
|---|---|---|
| Initial balance | $10,000 | Realistic EA chapter seed grant |
| Workshop capacity | 50 | Standard classroom size |
| Reading Group capacity | 20 | Optimal discussion group size |
| Synthetic members | 120 | Realistic mid-size university chapter |
| Synthetic events | 40 | ~2 years of weekly activity |

---

## File Structure

```
ea-management-system/
├── docker/
│   ├── postgres/
│   │   └── init.sql          # DDL, Triggers, Procedures
│   └── python/
│       ├── Dockerfile
│       ├── requirements.txt
│       └── scripts/
│           ├── generator.py  # Synthetic data generation
│           └── ingest.py     # Bulk ingestion + ROLLBACK demo
├── analytics/
│   ├── queries.py            # DuckDB OLAP + Parquet export
│   └── dashboard/
│       ├── Dockerfile
│       └── app.py            # Streamlit dashboard
├── docs/
│   └── diagrams/             # ER diagrams (see below)
├── docker-compose.yml
└── README.md
```
