"""
HydroAI - data-quality monitoring (Stage 9)
===========================================

Runs after every pipeline refresh and records each check in ml.data_quality_checks, so the
history of data quality is kept and shown on the dashboard.

Checks per source
-----------------
freshness     newest day vs. today, compared with the source's normal publication delay
completeness  missing values in the last 30 days (Silver, all locations)
range         raw values in the last 30 days outside physical limits (Bronze)
unusual       last 30 days' river flow compared with the same time of year in all past years:
              below the 2nd or above the 98th percentile is reported (real drought/flood,
              or a data problem - worth a look either way)

Status: ok / warning / fail. "fail" = data too old or largely missing - forecasts made from
it should not be trusted until fixed.

Usage (from the HydroAI folder):  python data-engineering/validation/monitor_data_quality.py
"""

import os
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECENT_DAYS = 30

# source -> (Silver table, location column filter, value column, normal delay in days, Bronze range checks)
SOURCES = {
    "glofas": ("silver.discharge_daily", "discharge_m3s", 3,
               "SELECT COUNT(*) FROM public.discharge_daily WHERE obs_date > :since AND discharge_m3s < 0"),
    "era5": ("silver.weather_era5_daily", "precipitation_mm", 8,
             """SELECT COUNT(*) FROM public.weather_daily WHERE obs_date > :since AND
                (precipitation_mm < 0 OR precipitation_mm > 500 OR temp_mean_c NOT BETWEEN -80 AND 60)"""),
    "nasa": ("silver.weather_nasa_daily", "precipitation_mm", 8,
             """SELECT COUNT(*) FROM public.nasa_power_daily WHERE obs_date > :since AND
                (precipitation_mm < 0 OR precipitation_mm > 500 OR temp_mean_c NOT BETWEEN -80 AND 60)"""),
}

TABLE_SQL = """
CREATE SCHEMA IF NOT EXISTS ml;
CREATE TABLE IF NOT EXISTS ml.data_quality_checks (
    checked_at  TIMESTAMPTZ NOT NULL,
    source      TEXT NOT NULL,
    check_name  TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('ok', 'warning', 'fail', 'info')),
    value       DOUBLE PRECISION,
    message     TEXT NOT NULL,
    PRIMARY KEY (checked_at, source, check_name)
);
"""


def connect():
    load_dotenv(PROJECT_ROOT / ".env")
    return create_engine(URL.create(
        "postgresql+psycopg", username=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD", ""), host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5432")), database=os.getenv("POSTGRES_DB", "hydro")))


def run_checks(connection) -> list[dict]:
    today = date.today()
    checks = []

    def add(source, name, status, value, message):
        checks.append({"source": source, "check_name": name, "status": status, "value": value, "message": message})

    for source, (table, column, delay, range_sql) in SOURCES.items():
        last = connection.execute(text(f"SELECT MAX(obs_date) FROM {table}")).scalar()
        age = (today - last).days if last else None
        if age is None:
            add(source, "freshness", "fail", None, "No data at all.")
        else:
            status = "ok" if age <= delay else "warning" if age <= 3 * delay else "fail"
            add(source, "freshness", status, age, f"Newest day {last} is {age} day{'' if age == 1 else 's'} old (normal delay up to {delay} days).")

        since = last - pd.Timedelta(days=RECENT_DAYS) if last else today
        total, missing = connection.execute(text(f"""
            SELECT COUNT(*), COUNT(*) FILTER (WHERE {column} IS NULL) FROM {table} WHERE obs_date > :since"""),
            {"since": since}).one()
        share = missing / total if total else 1.0
        status = "ok" if share == 0 else "warning" if share < 0.05 else "fail"
        add(source, "completeness", status, round(share * 100, 2),
            f"{missing} of {total} values missing in the last {RECENT_DAYS} days ({share:.1%}).")

        bad = connection.execute(text(range_sql), {"since": since}).scalar()
        add(source, "range", "ok" if bad == 0 else "warning", bad,
            f"{bad} raw value(s) outside physical limits in the last {RECENT_DAYS} days.")

    # Unusual river flow for the time of year (GloFAS sites and WAPDA inflows).
    flows = pd.concat([
        pd.read_sql(text("SELECT location_id, obs_date, discharge_m3s AS q FROM silver.discharge_daily"), connection),
        pd.read_sql(text("SELECT location_id, obs_date, inflow_m3s AS q FROM silver.observed_daily_wapda "
                         "WHERE location_id <> 'system'"), connection)])
    flows["obs_date"] = pd.to_datetime(flows["obs_date"])
    for site, part in flows.groupby("location_id"):
        part = part.dropna().set_index("obs_date")["q"]
        end = part.index.max()
        recent = part[part.index > end - pd.Timedelta(days=RECENT_DAYS)].mean()
        past = [part[(part.index > end.replace(year=y) - pd.Timedelta(days=RECENT_DAYS)) &
                     (part.index <= end.replace(year=y))].mean()
                for y in range(part.index.min().year + 1, end.year)]
        past = pd.Series([p for p in past if pd.notna(p)])
        if len(past) < 5:
            continue
        pct = (past < recent).mean() * 100
        # With few years (WAPDA: 7) being the highest or lowest is common, so only warn on a long record.
        enough = len(past) >= 15
        status = "warning" if enough and (pct < 2 or pct > 98) else "info"
        add(f"flow:{site}", "unusual_for_season", status, round(pct, 1),
            f"Mean flow of the 30 days to {end.date()} ({recent:,.0f} m3/s) is at the {pct:.0f}th percentile "
            f"of the same period in {len(past)} earlier years" + ("." if enough else " (short record - for information)."))
    return checks


def main() -> None:
    engine = connect()
    checked_at = datetime.now(timezone.utc)
    with engine.begin() as connection:
        connection.execute(text(TABLE_SQL))
        checks = run_checks(connection)
        connection.execute(text("""INSERT INTO ml.data_quality_checks (checked_at, source, check_name, status, value, message)
                                   VALUES (:checked_at, :source, :check_name, :status, :value, :message)"""),
                           [{**c, "checked_at": checked_at} for c in checks])
    engine.dispose()
    for c in checks:
        print(f"  {c['status'].upper():7} {c['source']:15} {c['check_name']:18} {c['message']}")
    worst = "fail" if any(c["status"] == "fail" for c in checks) else \
        "warning" if any(c["status"] == "warning" for c in checks) else "ok"
    print(f"\nData quality: {worst.upper()} ({len(checks)} checks saved to ml.data_quality_checks)")


if __name__ == "__main__":
    main()
