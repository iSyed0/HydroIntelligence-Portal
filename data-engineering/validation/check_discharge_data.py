"""
HydroAI - Data quality check for daily discharge
================================================

Reads discharge_daily from PostgreSQL and checks it, WITHOUT changing anything.
Fixing problems is a separate, later step (cleaning). This script only reports.

Checks per station
------------------
1. Completeness      - every calendar day present, no gaps, no duplicate days
2. Missing values    - NULL discharge
3. Impossible values - negative discharge
4. Zero flow         - days of exactly 0 m3/s, grouped into periods
5. Flatlines         - the same value repeated many days in a row (stuck data)
6. Sudden jumps      - largest day-to-day changes, for manual review
7. Raw-file match    - database values identical to the downloaded raw files
8. Seasonality       - monthly averages (the Indus should peak in Jul-Aug)
9. Annual peaks      - the highest day of each year (2010 and 2022 were major floods)

Outputs
-------
Printed report in the terminal, plus:
outputs/quality_reports/discharge_quality_<date>.json   machine-readable results
outputs/figures/discharge_overview.png                  time series + monthly pattern

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/validation/check_discharge_data.py
"""

import json
import os
import sys
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw to a file, no window needed
import matplotlib.pyplot as plt
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "glofas"
REPORT_DIR = PROJECT_ROOT / "outputs" / "quality_reports"
FIGURE_DIR = PROJECT_ROOT / "outputs" / "figures"

FLATLINE_MIN_DAYS = 5      # this many identical values in a row is reported
TOP_JUMPS_TO_SHOW = 5      # how many of the largest daily changes to list


def connect():
    """Create a database engine from the settings in .env."""
    load_dotenv(PROJECT_ROOT / ".env")
    url = URL.create(
        "postgresql+psycopg",
        username=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "hydro"),
    )
    return create_engine(url)


def load_from_database(engine) -> pd.DataFrame:
    """Read every daily discharge row into a DataFrame."""
    query = """
        SELECT station_id, obs_date, discharge_m3s, data_type, source, raw_file
        FROM discharge_daily
        ORDER BY station_id, obs_date
    """
    try:
        table = pd.read_sql(query, engine, parse_dates=["obs_date"])
    except OperationalError as error:
        sys.exit(f"Could not read from the database: {error.orig}")
    if table.empty:
        sys.exit("discharge_daily is empty. Run load_discharge_to_db.py first.")
    return table


def group_consecutive_days(dates: pd.Series) -> list[dict]:
    """Turn a list of dates into periods, e.g. 5 separate days in a row -> one period of 5 days."""
    if dates.empty:
        return []
    dates = dates.sort_values().reset_index(drop=True)
    period_number = (dates.diff() != pd.Timedelta(days=1)).cumsum()  # new number at each break
    periods = []
    for _, block in dates.groupby(period_number):
        periods.append({"start": block.iloc[0].date().isoformat(),
                        "end": block.iloc[-1].date().isoformat(),
                        "days": len(block)})
    return periods


def find_flatlines(series: pd.Series, min_days: int) -> list[dict]:
    """Find runs where exactly the same non-zero value repeats for min_days or more."""
    run_number = (series != series.shift()).cumsum()  # new number whenever the value changes
    flatlines = []
    for _, run in series.groupby(run_number):
        value = run.iloc[0]
        if len(run) >= min_days and pd.notna(value) and value != 0:  # zero runs are reported separately
            flatlines.append({"start": run.index[0].date().isoformat(),
                              "end": run.index[-1].date().isoformat(),
                              "days": len(run), "value_m3s": float(value)})
    return flatlines


def compare_with_raw_file(station_rows: pd.DataFrame) -> dict:
    """Check that database values are identical to the raw JSON they were loaded from."""
    raw_file = station_rows["raw_file"].iloc[0]
    payload = json.loads((RAW_DIR / raw_file).read_text(encoding="utf-8"))
    raw = pd.Series(payload["daily"]["river_discharge"],
                    index=pd.to_datetime(payload["daily"]["time"]), dtype="float64")
    database = station_rows.set_index("obs_date")["discharge_m3s"]

    same_dates = raw.index.equals(database.index)
    # Two missing values count as equal; otherwise values must match exactly.
    mismatches = 0 if not same_dates else int(((raw != database) & ~(raw.isna() & database.isna())).sum())
    return {"raw_file": raw_file, "same_dates": bool(same_dates), "value_mismatches": mismatches}


def check_station(station_id: str, rows: pd.DataFrame) -> dict:
    """Run every check for one station and return the results as a dictionary."""
    discharge = rows.set_index("obs_date")["discharge_m3s"]

    full_calendar = pd.date_range(discharge.index.min(), discharge.index.max(), freq="D")
    missing_dates = full_calendar.difference(discharge.index)

    daily_change = discharge.diff().dropna()
    largest_changes = daily_change.abs().nlargest(TOP_JUMPS_TO_SHOW)
    jumps = [{"date": day.date().isoformat(),
              "from_m3s": round(float(discharge.shift(1)[day]), 2),
              "to_m3s": round(float(discharge[day]), 2),
              "change_m3s": round(float(daily_change[day]), 2)} for day in largest_changes.index]

    monthly_mean = discharge.groupby(discharge.index.month).mean().round(1)
    annual_peak_dates = discharge.groupby(discharge.index.year).idxmax()
    annual_peaks = [{"year": int(year), "date": day.date().isoformat(), "peak_m3s": round(float(discharge[day]), 1)}
                    for year, day in annual_peak_dates.items()]

    return {
        "station_id": station_id,
        "data_types": sorted(rows["data_type"].unique().tolist()),
        "sources": sorted(rows["source"].unique().tolist()),
        "first_date": discharge.index.min().date().isoformat(),
        "last_date": discharge.index.max().date().isoformat(),
        "rows": int(len(rows)),
        "expected_days": int(len(full_calendar)),
        "missing_dates": int(len(missing_dates)),
        "duplicate_dates": int(discharge.index.duplicated().sum()),
        "null_values": int(discharge.isna().sum()),
        "negative_values": int((discharge < 0).sum()),
        "zero_value_days": int((discharge == 0).sum()),
        "zero_value_periods": group_consecutive_days(discharge.index[discharge == 0].to_series()),
        "flatlines": find_flatlines(discharge, FLATLINE_MIN_DAYS),
        "statistics_m3s": {k: round(float(v), 2) for k, v in discharge.describe().items() if k != "count"},
        "largest_daily_changes": jumps,
        "monthly_mean_m3s": {int(m): float(v) for m, v in monthly_mean.items()},
        "peak_month": int(monthly_mean.idxmax()),
        "annual_peaks": annual_peaks,
        "raw_file_check": compare_with_raw_file(rows),
    }


def print_report(result: dict) -> None:
    """Print one station's results in a readable form, with PASS / CHECK markers."""
    def mark(ok: bool) -> str:
        return "PASS " if ok else "CHECK"

    r = result
    print(f"\n=== {r['station_id'].upper()} ===  ({', '.join(r['data_types'])})")
    print(f"  Period        : {r['first_date']} to {r['last_date']}")
    print(f"  [{mark(r['missing_dates'] == 0 and r['rows'] == r['expected_days'])}] Completeness : "
          f"{r['rows']} rows / {r['expected_days']} calendar days, {r['missing_dates']} missing dates")
    print(f"  [{mark(r['duplicate_dates'] == 0)}] Duplicates   : {r['duplicate_dates']}")
    print(f"  [{mark(r['null_values'] == 0)}] Null values  : {r['null_values']}")
    print(f"  [{mark(r['negative_values'] == 0)}] Negatives    : {r['negative_values']}")
    print(f"  [{mark(r['zero_value_days'] == 0)}] Zero flow    : {r['zero_value_days']} days")
    for period in r["zero_value_periods"]:
        print(f"                   {period['start']} to {period['end']} ({period['days']} days)")
    print(f"  [{mark(not r['flatlines'])}] Flatlines    : {len(r['flatlines'])} runs of >= {FLATLINE_MIN_DAYS} identical values")
    for flat in r["flatlines"][:5]:
        print(f"                   {flat['start']} to {flat['end']} ({flat['days']} days at {flat['value_m3s']})")
    raw = r["raw_file_check"]
    print(f"  [{mark(raw['same_dates'] and raw['value_mismatches'] == 0)}] Raw match    : "
          f"{raw['value_mismatches']} differences vs {raw['raw_file']}")

    s = r["statistics_m3s"]
    print(f"  Statistics    : min {s['min']}, median {s['50%']}, mean {s['mean']}, max {s['max']} m3/s")
    print(f"  Peak month    : {r['peak_month']}  (monthly means: "
          + ", ".join(f"{m}:{v:.0f}" for m, v in r["monthly_mean_m3s"].items()) + ")")
    print("  Largest daily changes (review these):")
    for jump in r["largest_daily_changes"]:
        print(f"                   {jump['date']}: {jump['from_m3s']} -> {jump['to_m3s']} ({jump['change_m3s']:+})")
    top_years = sorted(r["annual_peaks"], key=lambda p: p["peak_m3s"], reverse=True)[:5]
    print("  Highest annual peaks: " + ", ".join(f"{p['date']} ({p['peak_m3s']:.0f})" for p in top_years))


def draw_overview(table: pd.DataFrame, figure_path: Path) -> None:
    """Plot the full time series and the average yearly cycle for every station."""
    stations = sorted(table["station_id"].unique())
    figure, axes = plt.subplots(len(stations), 2, figsize=(15, 4 * len(stations)),
                                gridspec_kw={"width_ratios": [3, 1]}, squeeze=False)
    for row_axes, station_id in zip(axes, stations):
        discharge = table[table["station_id"] == station_id].set_index("obs_date")["discharge_m3s"]

        row_axes[0].plot(discharge.index, discharge.values, linewidth=0.6)
        row_axes[0].set_title(f"{station_id} - daily discharge (GloFAS modelled reanalysis)")
        row_axes[0].set_ylabel("Discharge (m³/s)")
        row_axes[0].grid(alpha=0.3)

        monthly = discharge.groupby(discharge.index.month).mean()
        row_axes[1].bar(monthly.index, monthly.values)
        row_axes[1].set_title(f"{station_id} - average by month")
        row_axes[1].set_xticks(range(1, 13))
        row_axes[1].set_xlabel("Month")
        row_axes[1].grid(alpha=0.3, axis="y")

    figure.tight_layout()
    figure.savefig(figure_path, dpi=120)
    plt.close(figure)


def main() -> None:
    engine = connect()
    table = load_from_database(engine)
    engine.dispose()

    results = [check_station(station_id, rows.reset_index(drop=True))
               for station_id, rows in table.groupby("station_id")]
    for result in results:
        print_report(result)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    FIGURE_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / f"discharge_quality_{date.today().isoformat()}.json"
    report_path.write_text(json.dumps({"checked_on": date.today().isoformat(), "stations": results}, indent=2),
                           encoding="utf-8")
    figure_path = FIGURE_DIR / "discharge_overview.png"
    draw_overview(table, figure_path)

    print(f"\nReport saved : {report_path.relative_to(PROJECT_ROOT)}")
    print(f"Figure saved : {figure_path.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
