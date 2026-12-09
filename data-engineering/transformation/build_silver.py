"""
HydroAI - Stage 2: Build the Silver layer (cleaned, validated data)
===================================================================

Reads the Bronze data already loaded into PostgreSQL (database in .env, "hydro"),
cleans and validates it, and writes analysis-ready tables to data/processed/.

Bronze -> Silver steps (same for every table)
---------------------------------------------
1. Standardise   - one row per (location, date), dates as real dates, snake_case
                   column names that include the unit, a "source" column.
2. Duplicates    - drop exact duplicate keys (should be none: the DB has primary keys).
3. Completeness  - re-index to a full daily calendar so any missing day becomes visible.
4. Range checks  - physically impossible values (negative rain, soil moisture > 1,
                   temperatures outside -80..60 C) are set to missing and counted.
5. Gap filling   - gaps of up to MAX_FILL_DAYS days are filled by linear interpolation
                   (rain/snow gaps are filled with 0 only if both neighbours are 0,
                   otherwise left missing); every filled value is flagged.
6. Flags         - suspicious-but-possible values are FLAGGED, never removed:
                   discharge flatlines and extreme day-to-day jumps. Floods are real
                   events, so large values are kept.
7. Report        - outputs/quality_reports/silver_quality_<date>.json

Nothing here changes the Bronze data (raw files and DB tables are read-only).

8. WAPDA checks  - single-day data-entry errors in the OBSERVED WAPDA series are set
                   to missing (then filled from the neighbouring days and flagged):
                   an isolated 0 flow between two flowing days, and a reservoir level
                   that jumps away and straight back (e.g. 1550 -> 1150 -> 1550 ft).
                   The original value stays in the database (observed_daily).
9. NASA snow     - snow depth at lowland points (ERA5 grid elevation < LOWLAND_M) is
                   flagged as implausible: NASA's coarse 0.5 deg cells mix in nearby hills.

Important data notes carried into Silver
----------------------------------------
- GloFAS, ERA5 and NASA POWER are MODELLED / REANALYSIS data.
- WAPDA (observed_daily_wapda) is OBSERVED gauge / reservoir data, 2016-03-01 onward.
- GloFAS and ERA5 days are UTC days. NASA POWER days are LOCAL SOLAR TIME
  (ends about 19:00 UTC at these longitudes). Kept as-is and recorded in the
  "time_standard" column; a daily value from day D is still complete before the
  end of UTC day D, so it can be used as a same-day feature without leakage.

Outputs
-------
data/processed/discharge_daily.parquet  (+ .csv)
data/processed/weather_era5_daily.parquet  (+ .csv)
data/processed/weather_nasa_daily.parquet  (+ .csv)
data/processed/weather_points.parquet   (point metadata incl. upstream_of)
data/processed/observed_daily_wapda.parquet  (+ .csv)  OBSERVED, one row per site and day

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/transformation/build_silver.py
"""

import json
import os
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SILVER_DIR = PROJECT_ROOT / "data" / "processed"
REPORT_DIR = PROJECT_ROOT / "outputs" / "quality_reports"

MAX_FILL_DAYS = 3          # longer gaps stay missing
FLATLINE_MIN_DAYS = 5      # identical discharge this many days in a row is flagged
JUMP_RATIO = 2.0           # flow more than doubling or halving in one day is flagged
LOW_FLOW_M3S = 50.0        # below this the Indus main stem is near-empty (model artefact or drought)
LOWLAND_M = 500            # NASA snow depth at points below this grid elevation is flagged
LEVEL_SPIKE_M = 15.0       # reservoir level jumping this far away for one day and back = entry error
LEVEL_NEIGHBOUR_M = 1.5    # ... provided the day before and the day after agree within this

# Physical limits. A value outside these is impossible, not just unusual.
VALID_RANGES = {
    "discharge_m3s": (0, None),
    "precipitation_mm": (0, 500),
    "snowfall_cm": (0, 300),
    "temp_mean_c": (-80, 60),
    "temp_max_c": (-80, 60),
    "temp_min_c": (-80, 60),
    "et0_mm": (0, 30),
    "soil_moisture_0_7cm": (0, 1),
    "soil_moisture_7_28cm": (0, 1),
    "soil_wetness_surface": (0, 1),
    "soil_wetness_root": (0, 1),
    "snow_depth_cm": (0, 5000),
    "evapotranspiration_mj_m2": (-50, 50),
    "inflow_m3s": (0, None),
    "outflow_m3s": (0, None),
    "reservoir_level_m": (0, None),
}
# Accumulated quantities: interpolating them would invent rain, so they are only
# filled when the gap is surrounded by zeros.
ACCUMULATED = {"precipitation_mm", "snowfall_cm"}


def connect():
    """Create a database engine from the settings in .env."""
    load_dotenv(PROJECT_ROOT / ".env")
    password = os.getenv("POSTGRES_PASSWORD", "")
    if not password or password == "PUT_YOUR_PASSWORD_HERE":
        sys.exit("No database password set. Open HydroAI\\.env and set POSTGRES_PASSWORD.")
    url = URL.create("postgresql+psycopg", username=os.getenv("POSTGRES_USER", "postgres"),
                     password=password, host=os.getenv("POSTGRES_HOST", "localhost"),
                     port=int(os.getenv("POSTGRES_PORT", "5432")),
                     database=os.getenv("POSTGRES_DB", "hydro"))
    return create_engine(url)


def read_bronze(engine) -> dict[str, pd.DataFrame]:
    """Read the three Bronze tables plus the weather point list."""
    queries = {
        # One row per site and day: the GloFAS consolidated REANALYSIS where it exists, otherwise
        # the OPERATIONAL value (recent days). Each row keeps its own data_type, so the two are
        # never confused downstream (training uses only modelled_reanalysis targets).
        "discharge": """SELECT DISTINCT ON (station_id, obs_date)
                               station_id AS location_id, obs_date, discharge_m3s, data_type, source
                        FROM discharge_daily
                        ORDER BY station_id, obs_date,
                                 CASE data_type WHEN 'modelled_reanalysis' THEN 0 ELSE 1 END""",
        "era5": """SELECT point_id AS location_id, obs_date, precipitation_mm, snowfall_cm, temp_mean_c,
                          temp_max_c, temp_min_c, et0_mm, soil_moisture_0_7cm, soil_moisture_7_28cm,
                          data_type, source
                   FROM weather_daily""",
        "nasa": """SELECT point_id AS location_id, obs_date, precipitation_mm, temp_mean_c, temp_max_c,
                          temp_min_c, soil_wetness_surface, soil_wetness_root, snow_depth_cm,
                          evapotranspiration_mj_m2, time_standard, data_type, source
                   FROM nasa_power_daily""",
        "points": """SELECT point_id, name, latitude, longitude, grid_cell_latitude, grid_cell_longitude,
                            grid_cell_elevation_m, upstream_of
                     FROM weather_points""",
        "wapda": """SELECT site_id AS location_id, obs_date, variable, value, data_type, source
                    FROM observed_daily""",
    }
    try:
        with engine.connect() as connection:
            return {name: pd.read_sql(sql, connection) for name, sql in queries.items()}
    except OperationalError as error:
        sys.exit(f"Could not connect to PostgreSQL. Is it running and is .env correct?\n{error.orig}")


def clean_table(df: pd.DataFrame, value_columns: list[str], time_standard: str,
                per_column_flags: bool = False) -> tuple[pd.DataFrame, dict]:
    """Apply steps 1-5 to one table. Returns the cleaned table and a per-location report.
    was_filled = any value in the row was gap-filled. With per_column_flags, each value column
    also gets its own <column>_filled flag (used for WAPDA, where one row holds several variables)."""
    df = df.copy()
    df["obs_date"] = pd.to_datetime(df["obs_date"])
    report = {}

    duplicates = int(df.duplicated(["location_id", "obs_date"]).sum())
    df = df.drop_duplicates(["location_id", "obs_date"], keep="last")

    cleaned_parts = []
    for location_id, part in df.groupby("location_id", sort=True):
        part = part.set_index("obs_date").sort_index()
        full_index = pd.date_range(part.index.min(), part.index.max(), freq="D", name="obs_date")
        missing_days = int(len(full_index) - len(part))
        part = part.reindex(full_index)
        for column in ("data_type", "source"):
            part[column] = part[column].ffill().bfill()
        part["location_id"] = location_id
        part["time_standard"] = time_standard

        location_report = {"days": len(part), "missing_days_in_calendar": missing_days, "columns": {}}
        filled_any = pd.Series(False, index=part.index)
        for column in value_columns:
            low, high = VALID_RANGES.get(column, (None, None))
            invalid = pd.Series(False, index=part.index)
            if low is not None:
                invalid |= part[column] < low
            if high is not None:
                invalid |= part[column] > high
            part.loc[invalid, column] = np.nan
            missing_before = int(part[column].isna().sum())

            if column in ACCUMULATED:
                # Fill short gaps with 0 only where it was dry on both sides.
                before, after = part[column].ffill(), part[column].bfill()
                gap_ok = part[column].isna() & (before == 0) & (after == 0)
                gap_ok &= _short_gap_mask(part[column])
                filled = part[column].where(~gap_ok, 0.0)
            else:
                # Fill ONLY gaps of at most MAX_FILL_DAYS. (interpolate(limit=3) alone would fill the
                # first 3 days of a LONGER gap too - inventing data. Found by tests/test_unit.py.)
                interpolated = part[column].interpolate(method="time", limit_area="inside")
                filled = part[column].where(~_short_gap_mask(part[column]), interpolated)
            was_filled = part[column].isna() & filled.notna()
            filled_any |= was_filled
            part[column] = filled
            if per_column_flags:
                part[f"{column}_filled"] = was_filled

            location_report["columns"][column] = {
                "invalid_set_missing": int(invalid.sum()),
                "missing_before_fill": missing_before,
                "filled": int(was_filled.sum()),
                "still_missing": int(part[column].isna().sum()),
            }
        part["was_filled"] = filled_any
        report[location_id] = location_report
        cleaned_parts.append(part.reset_index())

    cleaned = pd.concat(cleaned_parts, ignore_index=True)
    return cleaned, {"duplicate_keys_dropped": duplicates, "locations": report}


def _short_gap_mask(series: pd.Series) -> pd.Series:
    """True for missing values that belong to a run of at most MAX_FILL_DAYS missing days."""
    is_missing = series.isna()
    run_id = (is_missing != is_missing.shift()).cumsum()
    run_length = is_missing.groupby(run_id).transform("sum")
    return is_missing & (run_length <= MAX_FILL_DAYS)


def flag_discharge(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Add flatline and jump flags to discharge. Values are not changed."""
    parts, report = [], {}
    for location_id, part in df.groupby("location_id", sort=True):
        part = part.sort_values("obs_date").copy()
        q = part["discharge_m3s"]

        same_as_previous = q.diff().eq(0)
        run_id = (~same_as_previous).cumsum()
        run_length = q.groupby(run_id).transform("size")
        part["flag_flatline"] = run_length >= FLATLINE_MIN_DAYS

        # A big river rarely more than doubles or halves in one day. Ratios are only
        # computed when both days carry real flow, so near-zero noise is not flagged.
        previous = q.shift()
        both_flowing = (q >= LOW_FLOW_M3S) & (previous >= LOW_FLOW_M3S)
        ratio = q / previous
        part["flag_jump"] = both_flowing & ((ratio > JUMP_RATIO) | (ratio < 1 / JUMP_RATIO))

        part["flag_zero_flow"] = q.eq(0)
        part["flag_low_flow"] = q.lt(LOW_FLOW_M3S)
        report[location_id] = {
            "flatline_days": int(part["flag_flatline"].sum()),
            "jump_days": int(part["flag_jump"].sum()),
            "zero_flow_days": int(part["flag_zero_flow"].sum()),
            "low_flow_days": int(part["flag_low_flow"].sum()),
            "low_flow_years": sorted(part.loc[part["flag_low_flow"], "obs_date"].dt.year.unique().tolist()),
            "jump_dates": part.loc[part["flag_jump"], "obs_date"].dt.strftime("%Y-%m-%d").tolist()[:20],
            "min_m3s": round(float(q.min()), 2),
            "mean_m3s": round(float(q.mean()), 2),
            "max_m3s": round(float(q.max()), 2),
            "max_date": part.loc[q.idxmax(), "obs_date"].strftime("%Y-%m-%d"),
        }
        parts.append(part)
    return pd.concat(parts, ignore_index=True), report


def wapda_wide(long: pd.DataFrame) -> pd.DataFrame:
    """observed_daily (one row per site/variable/day) -> one row per site and day, SI units in the names."""
    names = {"inflow": "inflow_m3s", "outflow": "outflow_m3s", "reservoir_level": "reservoir_level_m"}
    wide = long.pivot_table(index=["location_id", "obs_date"], columns="variable", values="value",
                            aggfunc="first").rename(columns=names).reset_index()
    wide.columns.name = None
    for column in names.values():
        if column not in wide:
            wide[column] = np.nan
    labels = long.groupby("location_id")[["data_type", "source"]].first()
    return wide.join(labels, on="location_id")


def remove_wapda_entry_errors(wide: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Set obvious single-day data-entry errors to missing and record them. Real values are untouched."""
    parts, removed = [], []
    for location_id, part in wide.groupby("location_id", sort=True):
        part = part.sort_values("obs_date").copy()
        part["flag_entry_error"] = False   # any variable on this day had an entry error
        for column in ("inflow_m3s", "outflow_m3s", "reservoir_level_m"):
            v, before, after = part[column], part[column].shift(1), part[column].shift(-1)
            if column == "reservoir_level_m":
                bad = ((v - (before + after) / 2).abs() > LEVEL_SPIKE_M) & ((before - after).abs() < LEVEL_NEIGHBOUR_M)
                reason = "level jumps away for one day and straight back"
            else:
                bad = v.eq(0) & before.gt(0) & after.gt(0)
                reason = "isolated zero flow between two flowing days"
            for day, value in zip(part.loc[bad, "obs_date"], v[bad]):
                removed.append({"site": location_id, "column": column, "date": str(pd.Timestamp(day).date()),
                                "value_removed": round(float(value), 3), "reason": reason})
            part.loc[bad, column] = np.nan
            part[f"{column}_entry_error"] = bad   # which variable exactly
            part["flag_entry_error"] |= bad
        parts.append(part)
    return pd.concat(parts, ignore_index=True), {"values_set_missing": removed}


def precipitation_comparison(era5: pd.DataFrame, nasa: pd.DataFrame, points: pd.DataFrame) -> dict:
    """Mean yearly rain per point in both reanalyses. Neither is ground truth; this only shows where they disagree."""
    yearly = {}
    for label, table in (("era5_mm_per_year", era5), ("nasa_mm_per_year", nasa)):
        yearly[label] = (table.groupby("location_id")["precipitation_mm"].mean() * 365.25).round(0)
    comparison = pd.DataFrame(yearly)
    comparison["era5_to_nasa_ratio"] = (comparison["era5_mm_per_year"] / comparison["nasa_mm_per_year"]).round(2)
    elevation = points.set_index("point_id")["grid_cell_elevation_m"]
    comparison["grid_elevation_m"] = elevation.reindex(comparison.index).round(0)
    return comparison.sort_values("grid_elevation_m").to_dict(orient="index")


SILVER_SCHEMA = "silver"
SILVER_KEYS = {"discharge_daily": "location_id, obs_date", "weather_era5_daily": "location_id, obs_date",
               "weather_nasa_daily": "location_id, obs_date", "observed_daily_wapda": "location_id, obs_date",
               "weather_points": "point_id"}


def save_to_db(engine, tables: dict[str, pd.DataFrame]) -> dict[str, int]:
    """Write all Silver tables into the 'silver' schema in ONE transaction (all or nothing).
    The tables are rebuilt each run because they are derived entirely from the Bronze tables."""
    counts = {}
    with engine.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SILVER_SCHEMA}"))
        for name, frame in tables.items():
            frame = frame.copy()
            if "obs_date" in frame:
                frame["obs_date"] = pd.to_datetime(frame["obs_date"]).dt.date
            frame.to_sql(name, connection, schema=SILVER_SCHEMA, if_exists="replace", index=False,
                         chunksize=10_000)  # batched inserts; "multi" would exceed PostgreSQL's 65,535-parameter limit
            connection.execute(text(f"ALTER TABLE {SILVER_SCHEMA}.{name} ADD PRIMARY KEY ({SILVER_KEYS[name]})"))
            counts[name] = len(frame)
        connection.execute(text(f"COMMENT ON SCHEMA {SILVER_SCHEMA} IS "
                                "'Cleaned + flagged data built by build_silver.py from the Bronze tables in public. "
                                "Check the data_type column: modelled_reanalysis vs observed_gauge.'"))
    return counts


def save(df: pd.DataFrame, name: str) -> Path:
    """Write Parquet (for the pipeline) and CSV (easy to open in Excel)."""
    SILVER_DIR.mkdir(parents=True, exist_ok=True)
    path = SILVER_DIR / f"{name}.parquet"
    df.to_parquet(path, index=False)
    df.to_csv(SILVER_DIR / f"{name}.csv", index=False)
    return path


def main() -> None:
    engine = connect()
    print("Reading Bronze tables from PostgreSQL ...")
    bronze = read_bronze(engine)
    for name in ("discharge", "era5", "nasa", "wapda"):
        print(f"  {name:10s}: {len(bronze[name]):,} rows")

    discharge, discharge_report = clean_table(bronze["discharge"], ["discharge_m3s"], "UTC")
    discharge, flag_report = flag_discharge(discharge)

    era5_columns = ["precipitation_mm", "snowfall_cm", "temp_mean_c", "temp_max_c", "temp_min_c",
                    "et0_mm", "soil_moisture_0_7cm", "soil_moisture_7_28cm"]
    era5, era5_report = clean_table(bronze["era5"], era5_columns, "UTC")

    nasa_columns = ["precipitation_mm", "temp_mean_c", "temp_max_c", "temp_min_c", "soil_wetness_surface",
                    "soil_wetness_root", "snow_depth_cm", "evapotranspiration_mj_m2"]
    nasa_time_standard = bronze["nasa"]["time_standard"].dropna().iloc[0]
    nasa, nasa_report = clean_table(bronze["nasa"].drop(columns="time_standard"), nasa_columns,
                                    nasa_time_standard)
    lowland = bronze["points"].loc[bronze["points"]["grid_cell_elevation_m"] < LOWLAND_M, "point_id"].tolist()
    nasa["flag_snow_lowland"] = nasa["location_id"].isin(lowland) & nasa["snow_depth_cm"].gt(0)
    lowland_snow = nasa[nasa["flag_snow_lowland"]].groupby("location_id").size().to_dict()

    # WAPDA: OBSERVED data. Remove entry errors first, then the same cleaning as the other tables.
    wapda_columns = ["inflow_m3s", "outflow_m3s", "reservoir_level_m"]
    wapda, entry_errors = remove_wapda_entry_errors(wapda_wide(bronze["wapda"]))
    wapda, wapda_report = clean_table(wapda, wapda_columns, "local day as reported by WAPDA (PKT)",
                                      per_column_flags=True)
    for flag in ["flag_entry_error"] + [f"{c}_entry_error" for c in wapda_columns] + [f"{c}_filled" for c in wapda_columns]:
        wapda[flag] = wapda[flag].fillna(False).astype(bool)
    wapda_flow_flags = {}
    for location_id, part in wapda.groupby("location_id"):
        q, previous = part["inflow_m3s"], part["inflow_m3s"].shift()
        both = (q >= LOW_FLOW_M3S) & (previous >= LOW_FLOW_M3S)
        jump = both & (((q / previous) > JUMP_RATIO) | ((q / previous) < 1 / JUMP_RATIO))
        wapda.loc[part.index, "flag_jump"] = jump
        wapda_flow_flags[location_id] = {"inflow_jump_days": int(jump.sum()),
                                         "jump_dates": part.loc[jump, "obs_date"].dt.strftime("%Y-%m-%d").tolist()[:20]}
    wapda["flag_jump"] = wapda["flag_jump"].astype(bool)

    # Cross-check: temp_min <= temp_mean <= temp_max (small tolerance for model rounding).
    consistency = {}
    for label, table in (("era5", era5), ("nasa", nasa)):
        bad = (table["temp_min_c"] > table["temp_mean_c"] + 0.5) | (table["temp_mean_c"] > table["temp_max_c"] + 0.5)
        consistency[label] = int(bad.sum())

    points = bronze["points"].copy()
    points["upstream_of"] = points["upstream_of"].apply(list)

    paths = [save(discharge, "discharge_daily"), save(era5, "weather_era5_daily"),
             save(nasa, "weather_nasa_daily"), save(wapda, "observed_daily_wapda")]
    SILVER_DIR.mkdir(parents=True, exist_ok=True)
    points.to_parquet(SILVER_DIR / "weather_points.parquet", index=False)
    db_counts = save_to_db(engine, {"discharge_daily": discharge, "weather_era5_daily": era5,
                                    "weather_nasa_daily": nasa, "observed_daily_wapda": wapda,
                                    "weather_points": points})
    engine.dispose()

    report = {
        "created": date.today().isoformat(),
        "layer": "silver",
        "settings": {"max_fill_days": MAX_FILL_DAYS, "flatline_min_days": FLATLINE_MIN_DAYS,
                     "jump_ratio": JUMP_RATIO, "low_flow_m3s": LOW_FLOW_M3S, "valid_ranges": VALID_RANGES},
        "discharge": {**discharge_report, "flags": flag_report},
        "weather_era5": era5_report,
        "weather_nasa": {**nasa_report, "time_standard": nasa_time_standard,
                         "lowland_points": lowland, "lowland_snow_days_flagged": lowland_snow},
        "observed_wapda": {**wapda_report, "entry_errors": entry_errors, "flags": wapda_flow_flags},
        "precipitation_era5_vs_nasa": precipitation_comparison(era5, nasa, bronze["points"]),
        "temperature_order_violations": consistency,
        "note": ("GloFAS, ERA5 and NASA POWER are modelled/reanalysis data. "
                 "observed_daily_wapda is OBSERVED gauge/reservoir data from WAPDA."),
    }
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / f"silver_quality_{date.today().isoformat()}.json"
    report_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    print("\nSilver layer summary")
    for label, sub in (("discharge", discharge_report), ("era5", era5_report), ("nasa", nasa_report),
                       ("wapda", wapda_report)):
        totals = {"missing_days": 0, "invalid": 0, "filled": 0, "still_missing": 0}
        for loc in sub["locations"].values():
            totals["missing_days"] += loc["missing_days_in_calendar"]
            for col in loc["columns"].values():
                if col["missing_before_fill"] == loc["days"]:
                    continue  # variable not measured at this site (e.g. no reservoir level at Nowshera)
                totals["invalid"] += col["invalid_set_missing"]
                totals["filled"] += col["filled"]
                totals["still_missing"] += col["still_missing"]
        print(f"  {label:10s} locations={len(sub['locations']):2d} duplicates={sub['duplicate_keys_dropped']} "
              f"missing_days={totals['missing_days']} invalid={totals['invalid']} "
              f"filled={totals['filled']} still_missing={totals['still_missing']}")
    for station, flags in flag_report.items():
        print(f"  {station:10s} flatline_days={flags['flatline_days']} jump_days={flags['jump_days']} "
              f"zero_flow_days={flags['zero_flow_days']} low_flow_days={flags['low_flow_days']} {flags['low_flow_years']} peak {flags['max_m3s']} m3/s on {flags['max_date']}")
    print(f"  temperature min<=mean<=max violations: {consistency}")
    print(f"  NASA snow flagged at lowland points {lowland}: {lowland_snow} days")
    print("  WAPDA entry errors set to missing (original kept in observed_daily):")
    for item in entry_errors["values_set_missing"]:
        print(f"    {item['site']:9} {item['column']:18} {item['date']}  was {item['value_removed']}  ({item['reason']})")
    print(f"  WAPDA inflow jump days: { {k: v['inflow_jump_days'] for k, v in wapda_flow_flags.items()} }")
    print("  Yearly rain, ERA5 vs NASA (mm):")
    for point, row in report["precipitation_era5_vs_nasa"].items():
        print(f"    {point:13} {row['grid_elevation_m']:>6.0f} m  ERA5 {row['era5_mm_per_year']:>6.0f}  "
              f"NASA {row['nasa_mm_per_year']:>6.0f}  ratio {row['era5_to_nasa_ratio']}")
    print("\nSaved:")
    for path in paths:
        print(f"  {path.relative_to(PROJECT_ROOT)}  (+ .csv)")
    print(f"  {report_path.relative_to(PROJECT_ROOT)}")
    print(f"\nWritten to database schema '{SILVER_SCHEMA}':")
    for name, rows in db_counts.items():
        print(f"  {SILVER_SCHEMA}.{name:22} {rows:>8,} rows")


if __name__ == "__main__":
    main()
