"""
HydroAI - live forecast for TOMORROW (Kalabagh, Sukkur)
=======================================================

The production models predict the next day from today's flow and weather. Two inputs arrive late:
- GloFAS operational flow ends 1-2 days before today;
- ERA5 weather ends ~5 days before today (NASA POWER ~4 days).

So, from the last day with real (operational) GloFAS flow, the model is run ONE DAY AT A TIME up to
tomorrow. Each step feeds its own prediction back in as the next day's flow ("recursive" forecast),
and the weather for days without ERA5 comes from the ECMWF forecast (fetch_forecasts.py):
- ERA5 where it exists, ECMWF after it. ECMWF temperature and soil moisture are shifted per point by
  their mean difference from ERA5 on the days both exist (ECMWF runs ~2 C warmer over the mountains;
  the models were trained on ERA5 only). Rain, snowfall and ET0 are used as they are.
- NASA POWER (4 of the inputs): rain comes from ECMWF; soil wetness and snow depth change slowly and
  are held at their last published value. Both are recorded with every forecast.

Sukkur also uses Kalabagh's flow as an input: at each step it gets Kalabagh's forecast for that day.
GloFAS's own forecast for the same day is stored next to HydroAI's, as an independent comparison.

Nothing here changes the models or their test scores. The results are FORECASTS (data_type
'modelled_forecast'), written to ml.live_forecasts with the inputs they used, and scored against
GloFAS operational flow once it arrives (see the API's /forecasts/tomorrow).

Tarbela is not forecast live: WAPDA's published measurements end on 19 Dec 2024.

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python ai-ml/forecasting/live_forecast.py
"""

import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import text

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "data-engineering" / "feature_engineering"))
import build_gold as gold  # noqa: E402  (same feature code as training)

LIVE_SITES = ["kalabagh", "sukkur"]          # order matters: Sukkur uses Kalabagh's flow
ADJUSTED = ["temp_mean_c", "temp_max_c", "soil_moisture_7_28cm"]   # shifted to match ERA5
NASA_HELD = ["soil_wetness_root", "snow_depth_cm"]                   # slow states held at last value


def production_models(connection) -> dict:
    rows = connection.execute(text("""
        SELECT * FROM ml.model_runs m WHERE selected AND site_id = ANY(:sites)
          AND model_version = (SELECT MAX(model_version) FROM ml.model_runs WHERE site_id = m.site_id)"""),
        {"sites": LIVE_SITES}).mappings().all()
    models = {}
    for row in rows:
        features = row["features"] if isinstance(row["features"], list) else json.loads(row["features"])
        models[row["site_id"]] = {"row": dict(row), "features": features,
                                  "estimator": joblib.load(PROJECT_ROOT / row["model_file"])}
    missing = set(LIVE_SITES) - set(models)
    if missing:
        sys.exit(f"No production model for {', '.join(sorted(missing))} - run train_next_day.py.")
    return models


def read(connection) -> dict:
    q = lambda sql, **p: pd.read_sql(text(sql), connection, params=p)  # noqa: E731
    run = connection.execute(text("SELECT MAX(run_date) FROM public.weather_forecast_daily")).scalar()
    if run is None:
        sys.exit("No forecast weather loaded - run data-engineering/ingestion/fetch_forecasts.py first.")
    data = {
        "run": run,
        "discharge": q("SELECT obs_date, location_id, discharge_m3s, data_type FROM silver.discharge_daily"),
        "era5": q("SELECT * FROM silver.weather_era5_daily"),
        "nasa": q("SELECT * FROM silver.weather_nasa_daily"),
        "ifs": q("SELECT * FROM public.weather_forecast_daily WHERE run_date = :r", r=run),
        "glofas_fc": q("SELECT obs_date, site_id, discharge_m3s FROM public.discharge_forecast_daily WHERE run_date = "
                       "(SELECT MAX(run_date) FROM public.discharge_forecast_daily)"),
        "points": q("""SELECT c.site_id, p.point_id, p.grid_cell_elevation_m
                       FROM public.catchments c JOIN public.weather_points p ON ST_Contains(c.geom, p.geom)
                       WHERE c.site_id IS NOT NULL"""),
    }
    for name in ("discharge", "era5", "nasa", "ifs", "glofas_fc"):
        data[name]["obs_date"] = pd.to_datetime(data[name]["obs_date"])
    return data


def blended_weather(data: dict, until: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """ERA5 + bias-adjusted ECMWF (weather), NASA + ECMWF rain + held slow states (nasa), and a note."""
    era5, ifs, nasa = data["era5"], data["ifs"].copy(), data["nasa"]
    complete = era5.dropna(subset=gold.ERA5_COLUMNS)
    era5_end = complete.groupby("location_id")["obs_date"].max()

    # Per-point shift on the overlap days (ECMWF minus ERA5), applied to ECMWF values.
    overlap = complete.merge(ifs, on=["obs_date", "location_id"], suffixes=("_era5", "_ifs"))
    shifts = {col: (overlap[f"{col}_ifs"] - overlap[f"{col}_era5"]).groupby(overlap["location_id"]).mean()
              for col in ADJUSTED}
    for col in ADJUSTED:
        ifs[col] = ifs[col] - ifs["location_id"].map(shifts[col]).fillna(0.0)

    extra = ifs[(ifs["obs_date"] > ifs["location_id"].map(era5_end)) & (ifs["obs_date"] <= until)]
    weather = pd.concat([complete, extra[["obs_date", "location_id", *gold.ERA5_COLUMNS]]], ignore_index=True)

    nasa_end = nasa.dropna(subset=gold.NASA_COLUMNS).groupby("location_id")["obs_date"].max()
    fill = ifs[(ifs["obs_date"] > ifs["location_id"].map(nasa_end)) & (ifs["obs_date"] <= until)][["obs_date", "location_id", "precipitation_mm"]]
    last = nasa.sort_values("obs_date").groupby("location_id")[NASA_HELD].last()
    fill = fill.join(last, on="location_id")
    nasa_all = pd.concat([nasa[["obs_date", "location_id", *gold.NASA_COLUMNS]], fill], ignore_index=True)

    note = {
        "era5_until": str(era5_end.min().date()),
        "ecmwf_from": str((era5_end.min() + timedelta(days=1)).date()),
        "ecmwf_run_date": str(data["run"]),
        "ecmwf_shift_mean": {col: round(float(shifts[col].mean()), 3) for col in ADJUSTED},
        "overlap_days": int(overlap["obs_date"].nunique()),
        "nasa_until": str(nasa_end.min().date()),
        "nasa_held": NASA_HELD,
    }
    return weather, nasa_all, note


def features_for(site: str, day: pd.Timestamp, q: pd.Series, upstream_q: pd.Series | None,
                 weather: pd.DataFrame, nasa: pd.DataFrame, points: pd.DataFrame) -> pd.Series:
    """The model inputs for one day, built with the same functions as the Gold layer."""
    config = gold.SITES[site]
    site_points = points[points["site_id"] == site]
    ids = sorted(site_points["point_id"])
    high = sorted(site_points.loc[site_points["grid_cell_elevation_m"] >= gold.HIGH_ELEVATION_M, "point_id"])
    groups = [gold.discharge_features(q, "q")]
    if config["upstream_river"]:
        groups.append(gold.discharge_features(upstream_q, f"{config['upstream_river']}_q"))
    groups += [gold.era5_features(gold.basin_mean(weather, ids, gold.ERA5_COLUMNS), "era5_up"),
               gold.era5_features(gold.basin_mean(weather, high, gold.ERA5_COLUMNS), "era5_high"),
               gold.nasa_features(gold.basin_mean(nasa, ids, gold.NASA_COLUMNS), gold.basin_mean(nasa, high, gold.NASA_COLUMNS))]
    row = pd.concat([g.reindex([day]) for g in groups], axis=1).iloc[0]
    doy = day.day_of_year
    row["doy_sin"], row["doy_cos"], row["month"] = np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25), day.month
    return row


def main() -> None:
    engine = gold.connect()
    run_date = datetime.now(timezone.utc).date()
    tomorrow = pd.Timestamp(run_date + timedelta(days=1))
    with engine.connect() as connection:
        models = production_models(connection)
        data = read(connection)
    weather, nasa, note = blended_weather(data, tomorrow)

    flows = {s: data["discharge"][data["discharge"]["location_id"] == s].set_index("obs_date")["discharge_m3s"].sort_index().asfreq("D")
             for s in LIVE_SITES}
    last_real = min(flows[s].last_valid_index() for s in LIVE_SITES)
    flows = {s: f.loc[:last_real].copy() for s, f in flows.items()}
    start_values = {s: float(f.iloc[-1]) for s, f in flows.items()}
    glofas = data["glofas_fc"].set_index(["site_id", "obs_date"])["discharge_m3s"]

    rows = []
    day = last_real
    while day < tomorrow:
        target = day + timedelta(days=1)
        for site in LIVE_SITES:
            m = models[site]
            upstream = flows.get(gold.SITES[site]["upstream_river"]) if gold.SITES[site]["upstream_river"] else None
            x = features_for(site, day, flows[site], upstream, weather, nasa, data["points"])
            missing = [f for f in m["features"] if pd.isna(x.get(f))]
            if missing:
                sys.exit(f"[{site}] inputs missing for {day.date()}: {', '.join(missing[:6])} - check the forecast weather.")
            change = float(m["estimator"].predict(pd.DataFrame([x[m["features"]].astype(float)]))[0])
            predicted = max(float(flows[site].loc[day]) + change, 0.0)
            flows[site].loc[target] = predicted       # fed back as the next day's flow
            flows[site] = flows[site].asfreq("D")
            rows.append({
                "run_date": run_date, "site_id": site, "issued_for_date": target.date(),
                "lead_days": (target - last_real).days, "based_on_flow_date": last_real.date(),
                "based_on_flow_m3s": round(start_values[site], 2), "predicted_m3s": round(predicted, 2),
                "glofas_forecast_m3s": None if (site, target) not in glofas.index else round(float(glofas[(site, target)]), 2),
                "model_id": m["row"]["model_id"], "model_version": m["row"]["model_version"],
                "weather_inputs": json.dumps(note), "data_type": "modelled_forecast",
                "created_at": datetime.now(timezone.utc),
            })
        day = target

    frame = pd.DataFrame(rows)
    with engine.begin() as connection:
        connection.execute(text("""CREATE TABLE IF NOT EXISTS ml.live_forecasts (
            run_date DATE NOT NULL, site_id TEXT NOT NULL, issued_for_date DATE NOT NULL, lead_days INT NOT NULL,
            based_on_flow_date DATE NOT NULL, based_on_flow_m3s DOUBLE PRECISION, predicted_m3s DOUBLE PRECISION,
            glofas_forecast_m3s DOUBLE PRECISION, model_id TEXT, model_version TEXT, weather_inputs JSONB,
            data_type TEXT NOT NULL, created_at TIMESTAMPTZ, PRIMARY KEY (run_date, site_id, issued_for_date))"""))
        connection.execute(text("COMMENT ON TABLE ml.live_forecasts IS 'Live recursive forecasts to tomorrow "
                                "(ERA5 + bias-adjusted ECMWF weather). FORECASTS, scored later against GloFAS operational flow.'"))
        connection.execute(text("DELETE FROM ml.live_forecasts WHERE run_date = :d"), {"d": run_date})
        frame.astype({"weather_inputs": object}).to_sql("live_forecasts", connection, schema="ml", if_exists="append", index=False,
                                                       dtype={"weather_inputs": __import__("sqlalchemy").dialects.postgresql.JSONB})
    engine.dispose()

    print(f"Live forecast run {run_date}: from GloFAS flow on {last_real.date()} to {tomorrow.date()} "
          f"({(tomorrow - last_real).days} step(s)); weather ERA5 to {note['era5_until']}, ECMWF from {note['ecmwf_from']} "
          f"(shift {note['ecmwf_shift_mean']}); NASA held from {note['nasa_until']}")
    for r in rows:
        if r["issued_for_date"] == tomorrow.date():
            print(f"  {r['site_id']:9s} tomorrow {r['issued_for_date']}: HydroAI {r['predicted_m3s']:,.0f} m3/s, "
                  f"GloFAS forecast {r['glofas_forecast_m3s'] or '-'}, last real flow {r['based_on_flow_m3s']:,.0f}")


if __name__ == "__main__":
    main()
