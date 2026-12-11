"""
HydroAI - backtest of the live (recursive) forecast
===================================================

The live forecast runs the next-day model several times in a row, feeding each prediction back in
as the next day's flow (live_forecast.py). This checks how good that is 1, 2 and 3 days ahead, on
the TEST years only (never used for training or model selection), against "flow stays the same"
(persistence from the start day).

Weather here is ERA5 (known afterwards), not a forecast, because past ECMWF forecasts are not
archived in HydroAI. The scores are therefore an UPPER BOUND for the live forecast: real forecast
weather adds its own error. Results: outputs/metrics/live_backtest.json and the console.

Usage: python ai-ml/forecasting/backtest_live.py [--every 3]
"""

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import text

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))
import live_forecast as live  # noqa: E402

gold = live.gold
LEADS = (1, 2, 3)
WINDOW = 45   # days of history the features need (30-day windows + 7-day lags)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--every", type=int, default=3, help="Use every n-th test day as a start day.")
    args = parser.parse_args()
    engine = gold.connect()
    with engine.connect() as connection:
        models = live.production_models(connection)
        data = live.read(connection)
        test = connection.execute(text("""SELECT site_id, test_start, test_end FROM ml.model_runs m
            WHERE selected AND model_version = (SELECT MAX(model_version) FROM ml.model_runs WHERE site_id = m.site_id)
              AND site_id = ANY(:s)"""), {"s": live.LIVE_SITES}).mappings().all()
    engine.dispose()
    start = max(pd.Timestamp(r["test_start"]) for r in test)
    end = min(pd.Timestamp(r["test_end"]) for r in test) - timedelta(days=max(LEADS))

    era5 = data["era5"].dropna(subset=gold.ERA5_COLUMNS)
    nasa = data["nasa"]
    disc = data["discharge"]
    reanalysis = {s: disc[(disc["location_id"] == s) & (disc["data_type"] == "modelled_reanalysis")]
                  .set_index("obs_date")["discharge_m3s"].sort_index().asfreq("D") for s in live.LIVE_SITES}

    records = []
    days = pd.date_range(start, end, freq=f"{args.every}D")
    for i, d0 in enumerate(days):
        lo = d0 - timedelta(days=WINDOW)
        w = era5[(era5["obs_date"] >= lo) & (era5["obs_date"] <= d0 + timedelta(days=max(LEADS)))]
        n = nasa[(nasa["obs_date"] >= lo) & (nasa["obs_date"] <= d0 + timedelta(days=max(LEADS)))]
        flows = {s: reanalysis[s].loc[lo:d0].copy() for s in live.LIVE_SITES}
        if any(f.isna().any() or len(f) < WINDOW for f in flows.values()):
            continue
        day = d0
        for lead in LEADS:
            target = day + timedelta(days=1)
            for site in live.LIVE_SITES:
                m = models[site]
                up = gold.SITES[site]["upstream_river"]
                x = live.features_for(site, day, flows[site], flows[up] if up else None, w, n, data["points"])
                change = float(m["estimator"].predict(pd.DataFrame([x[m["features"]].astype(float)]))[0])
                pred = max(float(flows[site].loc[day]) + change, 0.0)
                flows[site].loc[target] = pred
                flows[site] = flows[site].asfreq("D")
                actual = reanalysis[site].get(target)
                if actual is not None and not np.isnan(actual):
                    records.append({"site": site, "lead": lead, "start": d0, "pred": pred,
                                    "actual": float(actual), "persist": float(reanalysis[site].loc[d0])})
            day = target
        if i % 50 == 0:
            print(f"  {i}/{len(days)} start days ...", flush=True)

    r = pd.DataFrame(records)
    summary = {"test_period": [str(start.date()), str(end.date())], "start_days": int(r["start"].nunique()),
               "weather": "ERA5 (observed afterwards) - upper bound for the live forecast", "sites": {}}
    for (site, lead), g in r.groupby(["site", "lead"]):
        rmse = float(np.sqrt(((g["pred"] - g["actual"]) ** 2).mean()))
        rmse_p = float(np.sqrt(((g["persist"] - g["actual"]) ** 2).mean()))
        mae = float((g["pred"] - g["actual"]).abs().mean())
        summary["sites"].setdefault(site, {})[f"lead_{lead}"] = {
            "n": len(g), "rmse": round(rmse, 1), "persistence_rmse": round(rmse_p, 1), "mae": round(mae, 1),
            "skill_vs_persistence": round(1 - rmse / rmse_p, 4)}
        print(f"{site:9s} {lead} day(s) ahead: RMSE {rmse:7.1f}  persistence {rmse_p:7.1f}  skill {1 - rmse / rmse_p:+.1%}  (n={len(g)})")
    out = PROJECT_ROOT.parents[1] / "outputs" / "metrics" / "live_backtest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Saved {out.relative_to(PROJECT_ROOT.parents[1])}")


if __name__ == "__main__":
    main()
