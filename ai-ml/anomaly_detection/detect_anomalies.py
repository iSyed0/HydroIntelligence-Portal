"""
HydroAI - Anomaly detection with Isolation Forest (research question 3)
=======================================================================

Question: do days that an unsupervised model finds "unusual" line up with recorded floods?

Method
------
For each river series (GloFAS Kalabagh and Sukkur; WAPDA inflows at Tarbela, Mangla,
Nowshera and Marala) every day is described by:
  log_flow        log of the flow (so big and small rivers are comparable)
  change_1d/3d    change in log flow over 1 and 3 days (sudden rises and falls)
  seasonal_z      how far today's log flow is from the usual level for that day of the
                  year (median and spread of all years, +/- 7 days)
  rain_3d         3-day ERA5 rain averaged over the site's catchment (if it has one)
An Isolation Forest (scikit-learn) isolates days that are easy to separate from the rest.
The CONTAMINATION share of days (1 %) with the most unusual scores is marked as anomalies.
Each anomaly gets a plain-language reason: the input that is furthest from normal.

Evaluation against recorded floods
----------------------------------
GDACS flood events for Pakistan (public.flood_events) are compared with the anomalies:
- share of anomalies that fall inside a GDACS event window (+/- 3 days)
- share of GDACS events that contain at least one anomaly at the site
GDACS events cover the whole country, so a site may simply not be affected by a given
event - this is a rough, honest check, not a validation of a warning system.

Outputs
-------
database ml.anomalies                         one row per site and anomalous day
outputs/metrics/anomalies_<version>.json      settings and the flood comparison

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python ai-ml/anomaly_detection/detect_anomalies.py
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from dotenv import load_dotenv
from sklearn.ensemble import IsolationForest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]
METRICS_DIR = PROJECT_ROOT / "outputs" / "metrics"
CONTAMINATION = 0.01        # share of days marked as anomalies
EVENT_WINDOW_DAYS = 3       # an anomaly "matches" a flood event if within this many days of it
RANDOM_SEED = 42
FEATURES = ["log_flow", "change_1d", "change_3d", "seasonal_z", "rain_3d"]
REASONS = {
    "log_flow": "unusually {} flow overall",
    "change_1d": "unusually sharp one-day {}",
    "change_3d": "unusually sharp three-day {}",
    "seasonal_z": "flow far {} normal for the time of year",
    "rain_3d": "unusually {} catchment rain",
}

TABLE_SQL = """
CREATE SCHEMA IF NOT EXISTS ml;
CREATE TABLE IF NOT EXISTS ml.anomalies (
    model_version   TEXT NOT NULL,
    method          TEXT NOT NULL,
    site_id         TEXT NOT NULL,
    obs_date        DATE NOT NULL,
    value_m3s       DOUBLE PRECISION,
    data_type       TEXT NOT NULL,
    anomaly_score   DOUBLE PRECISION NOT NULL,   -- higher = more unusual
    reason          TEXT NOT NULL,
    in_gdacs_event  BOOLEAN NOT NULL,
    gdacs_event_id  TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (model_version, site_id, obs_date)
);
"""


def connect():
    load_dotenv(PROJECT_ROOT / ".env")
    password = os.getenv("POSTGRES_PASSWORD", "")
    if not password:
        sys.exit("No database password set. Open HydroAI\\.env and set POSTGRES_PASSWORD.")
    return create_engine(URL.create(
        "postgresql+psycopg", username=os.getenv("POSTGRES_USER", "postgres"), password=password,
        host=os.getenv("POSTGRES_HOST", "localhost"), port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "hydro")))


def read_series(connection) -> dict[str, pd.DataFrame]:
    """Daily flow per site (with data type) from the Silver tables."""
    glofas = pd.read_sql(text("SELECT location_id, obs_date, discharge_m3s AS flow, data_type "
                              "FROM silver.discharge_daily"), connection)
    wapda = pd.read_sql(text("SELECT location_id, obs_date, inflow_m3s AS flow, data_type "
                             "FROM silver.observed_daily_wapda WHERE location_id <> 'system'"), connection)
    frames = pd.concat([glofas, wapda])
    frames["obs_date"] = pd.to_datetime(frames["obs_date"])
    return {site: part.set_index("obs_date").sort_index() for site, part in frames.groupby("location_id")}


def catchment_rain(connection) -> dict[str, pd.Series]:
    rows = pd.read_sql(text("""
        SELECT c.site_id, w.obs_date, AVG(w.precipitation_mm) AS rain
        FROM public.catchments c
        JOIN public.weather_points p ON ST_Contains(c.geom, p.geom)
        JOIN silver.weather_era5_daily w ON w.location_id = p.point_id
        WHERE c.site_id IS NOT NULL
        GROUP BY c.site_id, w.obs_date"""), connection)
    rows["obs_date"] = pd.to_datetime(rows["obs_date"])
    return {site: part.set_index("obs_date")["rain"].sort_index() for site, part in rows.groupby("site_id")}


def day_features(series: pd.DataFrame, rain: pd.Series | None) -> pd.DataFrame:
    log_flow = np.log1p(series["flow"].clip(lower=0))
    f = pd.DataFrame(index=series.index)
    f["log_flow"] = log_flow
    f["change_1d"] = log_flow.diff(1)
    f["change_3d"] = log_flow.diff(3)
    # Seasonal z-score: compare with the same time of year in all years (+/- 7 days window).
    doy = f.index.day_of_year
    medians, spreads = {}, {}
    for d in range(1, 367):
        window = np.abs(((doy - d + 183) % 366) - 183) <= 7
        values = log_flow[window]
        medians[d] = values.median()
        spreads[d] = max(values.quantile(0.75) - values.quantile(0.25), 1e-3)
    f["seasonal_z"] = (log_flow - doy.map(medians).to_numpy()) / doy.map(spreads).to_numpy()
    f["rain_3d"] = rain.rolling(3).sum().reindex(f.index) if rain is not None else 0.0
    return f.dropna()


def explain(row: pd.Series, typical: pd.Series, spread: pd.Series) -> str:
    """The input furthest from its typical value, in plain words."""
    z = ((row - typical) / spread.replace(0, 1)).abs()
    feature = z.idxmax()
    direction = row[feature] > typical[feature]
    word = {"log_flow": ("high", "low"), "change_1d": ("rise", "fall"), "change_3d": ("rise", "fall"),
            "seasonal_z": ("above", "below"), "rain_3d": ("heavy", "light")}[feature][0 if direction else 1]
    return REASONS[feature].format(word)


def main() -> None:
    version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M")
    engine = connect()
    with engine.connect() as connection:
        series = read_series(connection)
        rain = catchment_rain(connection)
        events = pd.read_sql(text("SELECT event_id, start_date, end_date, alert_level FROM public.flood_events"),
                             connection, parse_dates=["start_date", "end_date"])

    rows, summary = [], {}
    for site, data in series.items():
        features = day_features(data, rain.get(site))
        model = IsolationForest(n_estimators=300, contamination=CONTAMINATION, random_state=RANDOM_SEED)
        model.fit(features[FEATURES])
        score = -model.score_samples(features[FEATURES])          # higher = more unusual
        flagged = model.predict(features[FEATURES]) == -1
        typical, spread = features[FEATURES].median(), features[FEATURES].std()

        # Which flagged days fall inside a GDACS flood event window?
        in_event, event_ids = [], []
        for day in features.index[flagged]:
            hit = events[(events["start_date"] - pd.Timedelta(days=EVENT_WINDOW_DAYS) <= day) &
                         (events["end_date"] + pd.Timedelta(days=EVENT_WINDOW_DAYS) >= day)]
            in_event.append(not hit.empty)
            event_ids.append(hit["event_id"].iloc[0] if not hit.empty else None)

        for (day, values), s, inside, event_id in zip(features[flagged].iterrows(), score[flagged], in_event, event_ids):
            rows.append({"model_version": version, "method": "isolation_forest", "site_id": site,
                         "obs_date": day.date(), "value_m3s": float(data.at[day, "flow"]),
                         "data_type": data.at[day, "data_type"], "anomaly_score": round(float(s), 4),
                         "reason": explain(values[FEATURES], typical, spread),
                         "in_gdacs_event": inside, "gdacs_event_id": event_id})

        period = (features.index.min(), features.index.max())
        events_in_period = events[(events["start_date"] >= period[0]) & (events["start_date"] <= period[1])]
        flagged_days = features.index[flagged]
        events_with_anomaly = sum(
            ((flagged_days >= e.start_date - pd.Timedelta(days=EVENT_WINDOW_DAYS)) &
             (flagged_days <= e.end_date + pd.Timedelta(days=EVENT_WINDOW_DAYS))).any()
            for e in events_in_period.itertuples())
        # Chance baseline: share of ALL days that fall in a flood window. Anomalies only "match"
        # floods meaningfully if their share is clearly higher than this.
        all_days = features.index
        in_window_all = np.zeros(len(all_days), dtype=bool)
        for e in events.itertuples():
            in_window_all |= ((all_days >= e.start_date - pd.Timedelta(days=EVENT_WINDOW_DAYS)) &
                              (all_days <= e.end_date + pd.Timedelta(days=EVENT_WINDOW_DAYS)))
        baseline = in_window_all.mean()
        summary[site] = {
            "share_of_all_days_inside_events": round(float(baseline), 3),
            "times_more_than_chance": round(float((sum(in_event) / max(flagged.sum(), 1)) / baseline), 1) if baseline else None,
            "data_type": data["data_type"].mode().iloc[0],
            "days": len(features), "period": [str(period[0].date()), str(period[1].date())],
            "anomalies": int(flagged.sum()),
            "anomalies_inside_gdacs_events": int(sum(in_event)),
            "share_of_anomalies_inside_events": round(sum(in_event) / max(flagged.sum(), 1), 3),
            "gdacs_events_in_period": len(events_in_period),
            "gdacs_events_with_an_anomaly": int(events_with_anomaly),
        }
        s = summary[site]
        print(f"[{site:9}] {s['anomalies']:3} anomalies in {s['days']:,} days; "
              f"{s['anomalies_inside_gdacs_events']} inside GDACS flood windows "
              f"({s['share_of_anomalies_inside_events']:.0%} vs {s['share_of_all_days_inside_events']:.0%} of all days "
              f"= {s['times_more_than_chance']}x chance); "
              f"{s['gdacs_events_with_an_anomaly']}/{s['gdacs_events_in_period']} events contain an anomaly")

    with engine.begin() as connection:
        connection.execute(text(TABLE_SQL))
        connection.execute(text("""
            INSERT INTO ml.anomalies (model_version, method, site_id, obs_date, value_m3s, data_type, anomaly_score,
                                      reason, in_gdacs_event, gdacs_event_id)
            VALUES (:model_version, :method, :site_id, :obs_date, :value_m3s, :data_type, :anomaly_score,
                    :reason, :in_gdacs_event, :gdacs_event_id)"""), rows)
    engine.dispose()

    METRICS_DIR.mkdir(parents=True, exist_ok=True)
    path = METRICS_DIR / f"anomalies_{version}.json"
    path.write_text(json.dumps({
        "model_version": version, "method": "IsolationForest", "scikit_learn": sklearn.__version__,
        "settings": {"contamination": CONTAMINATION, "features": FEATURES, "event_window_days": EVENT_WINDOW_DAYS,
                     "n_estimators": 300, "random_state": RANDOM_SEED},
        "note": "GDACS events cover all of Pakistan; a site may not be affected by every event.",
        "sites": summary}, indent=2), encoding="utf-8")
    print(f"\nSaved {len(rows)} anomalies to ml.anomalies (version {version}) and {path.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
