"""
queries.py
Connects DuckDB to PostgreSQL via the postgres scanner extension,
runs the three required OLAP queries, and exports Parquet files.
"""

import os
import duckdb
import pandas as pd

# ─── Config ───────────────────────────────────────────────────────────────────

DB_HOST     = os.getenv("DB_HOST",     "postgres")
DB_PORT     = os.getenv("DB_PORT",     "5432")
DB_NAME     = os.getenv("DB_NAME",     "ea_db")
DB_USER     = os.getenv("DB_USER",     "ea_user")
DB_PASSWORD = os.getenv("DB_PASSWORD", "ea_password")

PG_CONN = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASSWORD}"
OUTPUT_DIR = "/app/analytics/parquet"

os.makedirs(OUTPUT_DIR, exist_ok=True)


def get_duck() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("INSTALL postgres; LOAD postgres;")
    con.execute(f"ATTACH '{PG_CONN}' AS pg (TYPE postgres, READ_ONLY);")
    return con


# ─── Query 1: Retention Curve ─────────────────────────────────────────────────
# % of Observers who became Active within 3 months of first Reading Group

RETENTION_QUERY = """
WITH first_reading AS (
    -- First Reading Group attended per member
    SELECT
        a.member_id,
        MIN(e.event_date) AS first_reading_date
    FROM pg.public.attendance a
    JOIN pg.public.events e ON e.id = a.event_id
    WHERE e.event_type = 'Reading Group'
    GROUP BY a.member_id
),
observers AS (
    -- All members who were ever Observers (started in engagement history)
    SELECT DISTINCT member_id
    FROM pg.public.member_engagement_history
    WHERE level = 'Observer'
),
promoted AS (
    -- Observers who became Active within 90 days of their first Reading Group
    SELECT fr.member_id
    FROM first_reading fr
    JOIN pg.public.member_engagement_history h
        ON h.member_id = fr.member_id
        AND h.level = 'Active'
    WHERE h.start_date::date <= fr.first_reading_date + INTERVAL '90 days'
)
SELECT
    COUNT(DISTINCT o.member_id)                                     AS total_observers,
    COUNT(DISTINCT p.member_id)                                     AS converted_to_active,
    ROUND(
        COUNT(DISTINCT p.member_id) * 100.0 / NULLIF(COUNT(DISTINCT o.member_id), 0),
        2
    )                                                               AS retention_pct
FROM observers o
LEFT JOIN promoted p ON p.member_id = o.member_id;
"""

# ─── Query 2: Burn Rate ────────────────────────────────────────────────────────
# Monthly grant expenditure by cause area

BURN_RATE_QUERY = """
SELECT
    DATE_TRUNC('month', g.granted_at::TIMESTAMP)  AS month_date,
    ca.name                                        AS cause_area,
    SUM(g.amount)                                  AS total_spent
FROM pg.public.grants g
JOIN pg.public.cause_areas ca ON ca.id = g.cause_area_id
GROUP BY month_date, cause_area
ORDER BY month_date, total_spent DESC;
"""

# ─── Query 3: Engagement Growth Over Time ─────────────────────────────────────
# Count of members at each level per month (based on engagement history)

ENGAGEMENT_GROWTH_QUERY = """
WITH calendar AS (
    -- Monthly spine: use range between known dates
    SELECT DISTINCT
        strftime(
            (DATE '2022-01-01' + (n || ' months')::INTERVAL)::TIMESTAMP,
            '%Y-%m'
        ) AS month
    FROM range(0, 60) AS t(n)
    WHERE DATE '2022-01-01' + (n || ' months')::INTERVAL <= NOW()
),
level_counts AS (
    SELECT
        strftime(h.start_date::TIMESTAMP, '%Y-%m') AS month,
        h.level,
        COUNT(DISTINCT h.member_id)                AS member_count
    FROM pg.public.member_engagement_history h
    GROUP BY month, level
)
SELECT
    c.month,
    COALESCE(lc.level, 'Observer') AS level,
    COALESCE(lc.member_count, 0)   AS member_count
FROM calendar c
LEFT JOIN level_counts lc ON lc.month = c.month
ORDER BY c.month, level;
"""


# ─── Runner ───────────────────────────────────────────────────────────────────

def run_and_save(con, name: str, query: str) -> pd.DataFrame:
    print(f"  Running: {name}...")
    df = con.execute(query).df()
    # Normalize month columns to plain YYYY-MM strings
    for col in df.columns:
        if "month" in col.lower() and df[col].dtype != object:
            df[col] = pd.to_datetime(df[col]).dt.strftime("%Y-%m")
    if "month_date" in df.columns:
        df = df.rename(columns={"month_date": "month"})
    path = f"{OUTPUT_DIR}/{name}.parquet"
    df.to_parquet(path, index=False)
    print(f"    ✓ {len(df)} rows → {path}")
    return df


def main():
    print("─" * 60)
    print("EA Management System — OLAP Analytics (DuckDB)")
    print("─" * 60)

    con = get_duck()

    results = {}
    results["retention_curve"]     = run_and_save(con, "retention_curve",     RETENTION_QUERY)
    results["burn_rate"]           = run_and_save(con, "burn_rate",           BURN_RATE_QUERY)
    results["engagement_growth"]   = run_and_save(con, "engagement_growth",   ENGAGEMENT_GROWTH_QUERY)

    print("\n── Preview: Retention Curve ──")
    print(results["retention_curve"].to_string(index=False))

    print("\n── Preview: Burn Rate (top 5) ──")
    print(results["burn_rate"].head().to_string(index=False))

    print("\n── Preview: Engagement Growth (top 10) ──")
    print(results["engagement_growth"].head(10).to_string(index=False))

    print("\n✅ All Parquet files written.")
    con.close()


if __name__ == "__main__":
    main()
