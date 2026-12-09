"""
HydroAI - Stage 4: Build the Gold layer (ML-ready features)
===========================================================

Reads the cleaned Silver tables from PostgreSQL (schema "silver") and builds one
feature table per site for NEXT-DAY discharge prediction. Results go to the database
(schema "gold") and to data/gold/ as Parquet + CSV.

Sites and targets
-----------------
site      target                                   data type            period
kalabagh  GloFAS discharge, Indus at Kalabagh      modelled_reanalysis  1997-2025
sukkur    GloFAS discharge, Indus at Sukkur        modelled_reanalysis  1997-2025
tarbela   WAPDA measured inflow to Tarbela Dam     observed_gauge       2016-2024

Kalabagh is the main MVP site (longest record, cleanest series). Tarbela is the
check on REAL measurements: same method, observed target.

Which weather points belong to a site
-------------------------------------
Taken from the map, not by hand: every weather point lying inside the site's
HydroSHEDS catchment (table public.catchments, built by load_hydrosheds_to_db.py).
"High" points are those with ERA5 grid elevation >= HIGH_ELEVATION_M (snow/glacier zone).

Prediction setup (avoiding data leakage)
----------------------------------------
A row for date t describes the situation at the END of day t; the target is the
value on day t+1. Features use only data from day t and earlier. Rolling windows
(3/7/30 days) all end on day t.
- GloFAS and ERA5 days are UTC days -> weather of day t is used as-is for GloFAS sites.
- WAPDA days are Pakistan local days (UTC+5). ERA5's UTC day t ends at 05:00 PKT on
  day t+1, i.e. it overlaps the target day by 5 hours. To be safe, weather features
  for WAPDA sites are shifted by one extra day (WEATHER_LAG_DAYS = 1).
- NASA POWER days are local solar time (end about 19:00 UTC) - safe for GloFAS sites;
  also shifted by one day for WAPDA sites.

Honest limitation: this is a HINDCAST set-up. It assumes yesterday's ERA5/NASA weather
is known, but ERA5 is published about 5 days late. A live system would have to use
weather forecasts or near-real-time products instead (Stage 9).

Columns that are NOT features (kept for evaluation and traceability)
--------------------------------------------------------------------
target_q_next_m3s       the value to predict (day t+1)
target_was_filled       True if day t+1 was gap-filled in Silver (exclude when scoring)
target_flagged          True if day t+1 carries a quality flag (jump, flatline, zero, entry error)
target_data_type        type of the day-t+1 value: modelled_reanalysis (GloFAS consolidated),
                        modelled_operational (GloFAS recent days - NOT used for training or
                        scoring) or observed_gauge (WAPDA)
input_data_type         type of today's flow value q_t (same categories)
site_id

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/feature_engineering/build_gold.py
"""

import hashlib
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
GOLD_DIR = PROJECT_ROOT / "data" / "gold"
GOLD_SCHEMA = "gold"
HIGH_ELEVATION_M = 1400   # "high mountain" points: snow and glacier melt zone

SITES = {
    "kalabagh": {"target_source": "glofas", "upstream_river": None, "weather_lag_days": 0},
    "sukkur":   {"target_source": "glofas", "upstream_river": "kalabagh", "weather_lag_days": 0},
    "tarbela":  {"target_source": "wapda",  "upstream_river": None, "weather_lag_days": 1},
}
ERA5_COLUMNS = ["precipitation_mm", "snowfall_cm", "temp_mean_c", "temp_max_c", "et0_mm", "soil_moisture_7_28cm"]
NASA_COLUMNS = ["precipitation_mm", "snow_depth_cm", "soil_wetness_root"]


def connect():
    load_dotenv(PROJECT_ROOT / ".env")
    password = os.getenv("POSTGRES_PASSWORD", "")
    if not password or password == "PUT_YOUR_PASSWORD_HERE":
        sys.exit("No database password set. Open HydroAI\\.env and set POSTGRES_PASSWORD.")
    return create_engine(URL.create(
        "postgresql+psycopg", username=os.getenv("POSTGRES_USER", "postgres"), password=password,
        host=os.getenv("POSTGRES_HOST", "localhost"), port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "hydro")))


def frame_fingerprint(df: pd.DataFrame) -> str:
    """SHA-256 of a table's contents, so every Gold file can be traced to the exact Silver data used."""
    return hashlib.sha256(pd.util.hash_pandas_object(df, index=False).to_numpy().tobytes()).hexdigest()


def read_inputs(engine) -> dict:
    queries = {
        "discharge": "SELECT * FROM silver.discharge_daily",
        "era5": "SELECT * FROM silver.weather_era5_daily",
        "nasa": "SELECT * FROM silver.weather_nasa_daily",
        "wapda": "SELECT * FROM silver.observed_daily_wapda",
        "catchment_points": """
            SELECT c.site_id, p.point_id, p.grid_cell_elevation_m
            FROM public.catchments c JOIN public.weather_points p ON ST_Contains(c.geom, p.geom)
            WHERE c.site_id IS NOT NULL""",
    }
    try:
        with engine.connect() as connection:
            data = {name: pd.read_sql(sql, connection) for name, sql in queries.items()}
    except OperationalError as error:
        sys.exit(f"Could not read Silver tables - run build_silver.py first.\n{error.orig}")
    for name in ("discharge", "era5", "nasa", "wapda"):
        data[name]["obs_date"] = pd.to_datetime(data[name]["obs_date"])
    return data


def discharge_features(q: pd.Series, prefix: str) -> pd.DataFrame:
    """History of one discharge series (index = date)."""
    f = pd.DataFrame(index=q.index)
    f[f"{prefix}_t"] = q
    for lag in (1, 2, 3, 7):
        f[f"{prefix}_lag{lag}"] = q.shift(lag)
    for window in (3, 7, 30):
        f[f"{prefix}_mean_{window}d"] = q.rolling(window).mean()
    f[f"{prefix}_change_1d"] = q - q.shift(1)
    f[f"{prefix}_change_3d"] = q - q.shift(3)
    return f


def basin_mean(table: pd.DataFrame, point_ids: list[str], columns: list[str]) -> pd.DataFrame:
    """Average the given points into one daily series per variable."""
    subset = table[table["location_id"].isin(point_ids)]
    return subset.groupby("obs_date")[columns].mean().sort_index().asfreq("D")


def era5_features(mean: pd.DataFrame, prefix: str) -> pd.DataFrame:
    f = pd.DataFrame(index=mean.index)
    rain = mean["precipitation_mm"]
    f[f"{prefix}_rain_1d"] = rain
    for window in (3, 7, 30):
        f[f"{prefix}_rain_{window}d"] = rain.rolling(window).sum()
    f[f"{prefix}_snowfall_7d"] = mean["snowfall_cm"].rolling(7).sum()
    f[f"{prefix}_snowfall_30d"] = mean["snowfall_cm"].rolling(30).sum()
    f[f"{prefix}_temp_1d"] = mean["temp_mean_c"]
    f[f"{prefix}_temp_7d"] = mean["temp_mean_c"].rolling(7).mean()
    f[f"{prefix}_tmax_1d"] = mean["temp_max_c"]
    # Degree-days: warmth above 0 C summed over a week drives snow and glacier melt.
    f[f"{prefix}_degree_days_7d"] = mean["temp_mean_c"].clip(lower=0).rolling(7).sum()
    f[f"{prefix}_soil_moist_deep"] = mean["soil_moisture_7_28cm"]
    f[f"{prefix}_et0_7d"] = mean["et0_mm"].rolling(7).sum()
    return f


def nasa_features(all_mean: pd.DataFrame, high_mean: pd.DataFrame) -> pd.DataFrame:
    f = pd.DataFrame(index=all_mean.index)
    f["nasa_up_rain_7d"] = all_mean["precipitation_mm"].rolling(7).sum()
    f["nasa_up_soil_wetness_root"] = all_mean["soil_wetness_root"]
    # Snow only from high points: NASA snow at lowland points is flagged as implausible in Silver.
    f["nasa_high_snow_depth"] = high_mean["snow_depth_cm"]
    f["nasa_high_snow_depth_change_7d"] = high_mean["snow_depth_cm"] - high_mean["snow_depth_cm"].shift(7)
    return f


def target_series(site: str, config: dict, data: dict) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    """Target values, was-filled flags, quality flags and data type of each day (index = date).
    The data type is per DAY: GloFAS switches from consolidated reanalysis to operational values
    after the reanalysis ends, and training must use only reanalysis targets."""
    if config["target_source"] == "glofas":
        table = data["discharge"][data["discharge"]["location_id"] == site].set_index("obs_date").sort_index()
        q = table["discharge_m3s"]
        filled = table["was_filled"]
        flagged = table[["flag_flatline", "flag_jump", "flag_zero_flow", "flag_low_flow"]].any(axis=1)
    else:
        table = data["wapda"][data["wapda"]["location_id"] == site].set_index("obs_date").sort_index()
        q = table["inflow_m3s"]
        filled = table["inflow_m3s_filled"]                       # inflow only, not level/outflow
        flagged = table[["inflow_m3s_entry_error", "flag_jump"]].any(axis=1)
    return q.asfreq("D"), filled.asfreq("D"), flagged.asfreq("D"), table["data_type"].asfreq("D")


def build_site(site: str, config: dict, data: dict) -> tuple[pd.DataFrame, dict]:
    q, was_filled, flagged, day_type = target_series(site, config, data)

    points = data["catchment_points"][data["catchment_points"]["site_id"] == site]
    if points.empty:
        sys.exit(f"No weather points inside the {site} catchment - check public.catchments.")
    point_ids = sorted(points["point_id"])
    high_ids = sorted(points.loc[points["grid_cell_elevation_m"] >= HIGH_ELEVATION_M, "point_id"])

    weather = {
        "era5_catchment": era5_features(basin_mean(data["era5"], point_ids, ERA5_COLUMNS), "era5_up"),
        "era5_high": era5_features(basin_mean(data["era5"], high_ids, ERA5_COLUMNS), "era5_high"),
        "nasa_catchment": nasa_features(basin_mean(data["nasa"], point_ids, NASA_COLUMNS),
                                        basin_mean(data["nasa"], high_ids, NASA_COLUMNS)),
    }
    lag = config["weather_lag_days"]
    weather = {name: frame.shift(lag) for name, frame in weather.items()}  # see "avoiding data leakage"

    groups = {"own_discharge": discharge_features(q, "q")}
    if config["upstream_river"]:
        upstream = data["discharge"][data["discharge"]["location_id"] == config["upstream_river"]]
        upstream_q = upstream.set_index("obs_date")["discharge_m3s"].sort_index().asfreq("D")
        groups["upstream_discharge"] = discharge_features(upstream_q, f"{config['upstream_river']}_q")
    groups.update(weather)

    calendar = pd.DataFrame(index=q.index)
    day_of_year = q.index.day_of_year
    calendar["doy_sin"] = np.sin(2 * np.pi * day_of_year / 365.25)
    calendar["doy_cos"] = np.cos(2 * np.pi * day_of_year / 365.25)
    calendar["month"] = q.index.month
    groups["calendar"] = calendar

    features = pd.concat(groups.values(), axis=1, join="inner")   # only dates every source covers
    features = features.loc[q.index.min():q.index.max()]
    feature_names = [c for frame in groups.values() for c in frame.columns]

    features["target_q_next_m3s"] = q.shift(-1).reindex(features.index)   # tomorrow's value
    features["target_was_filled"] = was_filled.shift(-1).reindex(features.index)
    features["target_flagged"] = flagged.shift(-1).reindex(features.index)
    features["target_data_type"] = day_type.shift(-1).reindex(features.index)
    features["input_data_type"] = day_type.reindex(features.index)      # type of today's flow (q_t)
    features["site_id"] = site
    features.index.name = "obs_date"

    rows_before = len(features)
    # Keep the LAST day even though its target (tomorrow) is not known yet: it is the row a
    # live forecast is made from. Training drops rows whose target is empty.
    features = features.dropna(subset=feature_names)
    features["target_was_filled"] = features["target_was_filled"].fillna(False).astype(bool)
    features["target_data_type"] = features["target_data_type"].fillna(features["input_data_type"])
    features["target_flagged"] = features["target_flagged"].fillna(False).astype(bool)

    info = {
        "target": f"{'WAPDA observed inflow' if config['target_source'] == 'wapda' else 'GloFAS discharge'} on day t+1",
        "target_data_type": "observed_gauge" if config["target_source"] == "wapda" else "modelled_reanalysis",
        "rows_by_target_data_type": {k: int(v) for k, v in features["target_data_type"].value_counts().items()},
        "rows": len(features),
        "rows_without_target_yet": int(features["target_q_next_m3s"].isna().sum()),
        "rows_dropped_for_windows_or_target": rows_before - len(features),
        "first_date": features.index.min().strftime("%Y-%m-%d"),
        "last_date": features.index.max().strftime("%Y-%m-%d"),
        "target_filled_days": int(features["target_was_filled"].sum()),
        "target_flagged_days": int(features["target_flagged"].sum()),
        "weather_lag_days": lag,
        "catchment_weather_points": point_ids,
        "high_elevation_points": high_ids,
        "feature_groups": {name: list(frame.columns) for name, frame in groups.items()},
        "n_features": len(feature_names),
    }
    return features.reset_index(), info


def save_to_db(engine, tables: dict[str, pd.DataFrame], catalogue: dict) -> None:
    """Write all Gold tables in ONE transaction; rebuilt each run from Silver."""
    with engine.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {GOLD_SCHEMA}"))
        for name, frame in tables.items():
            frame = frame.assign(obs_date=pd.to_datetime(frame["obs_date"]).dt.date)
            frame.to_sql(name, connection, schema=GOLD_SCHEMA, if_exists="replace", index=False, chunksize=5_000)
            connection.execute(text(f"ALTER TABLE {GOLD_SCHEMA}.{name} ADD PRIMARY KEY (obs_date)"))
        connection.execute(text(f"""CREATE TABLE IF NOT EXISTS {GOLD_SCHEMA}.feature_catalogue (
                                        built_at TIMESTAMPTZ PRIMARY KEY DEFAULT now(), catalogue JSONB NOT NULL)"""))
        connection.execute(text(f"INSERT INTO {GOLD_SCHEMA}.feature_catalogue (catalogue) VALUES (CAST(:c AS jsonb))"),
                           {"c": json.dumps(catalogue)})


def main() -> None:
    engine = connect()
    print("Reading Silver tables from PostgreSQL ...")
    data = read_inputs(engine)

    catalogue = {
        "created": date.today().isoformat(),
        "layer": "gold",
        "task": "next-day river flow (target_q_next_m3s = value on day t+1)",
        "leakage_rule": "features use data up to and including day t only (WAPDA sites: weather up to t-1)",
        "setting": "hindcast - assumes recent ERA5/NASA weather is known; ERA5 is published ~5 days late",
        "silver_inputs_fingerprint": {name: frame_fingerprint(data[name])
                                      for name in ("discharge", "era5", "nasa", "wapda")},
        "sites": {},
    }
    GOLD_DIR.mkdir(parents=True, exist_ok=True)
    tables = {}
    for site, config in SITES.items():
        table, info = build_site(site, config, data)
        name = f"features_next_day_{site}"
        path = GOLD_DIR / f"{name}.parquet"
        table.to_parquet(path, index=False)
        table.to_csv(path.with_suffix(".csv"), index=False)
        info["file"] = path.name
        info["fingerprint"] = frame_fingerprint(table)
        catalogue["sites"][site] = info
        tables[name] = table
        print(f"[{site}] target: {info['target']} ({info['target_data_type']})")
        print(f"   {info['rows']:,} rows x {info['n_features']} features, {info['first_date']} to {info['last_date']}"
              f"  (target filled {info['target_filled_days']}, flagged {info['target_flagged_days']} days)")
        print(f"   catchment points: {', '.join(info['catchment_weather_points'])}")
        print(f"   high points (>= {HIGH_ELEVATION_M} m): {', '.join(info['high_elevation_points'])}"
              f"   weather lag: {info['weather_lag_days']} day(s)")

    (GOLD_DIR / "feature_catalogue.json").write_text(json.dumps(catalogue, indent=2), encoding="utf-8")
    save_to_db(engine, tables, catalogue)
    engine.dispose()
    print(f"\nSaved to data/gold/ and database schema '{GOLD_SCHEMA}': {', '.join(tables)} + feature_catalogue")


if __name__ == "__main__":
    main()
