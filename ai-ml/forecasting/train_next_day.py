"""
HydroAI - Stage 5: Train and evaluate next-day discharge models
===============================================================

Reads the Gold feature tables (data/gold/) and, for each river site, trains and
compares four ways of predicting tomorrow's discharge:

  1. Persistence baseline   tomorrow = today (the bar every model must beat)
  2. Linear Regression
  3. Random Forest
  4. XGBoost

How the models predict
----------------------
The ML models predict the CHANGE in flow (tomorrow - today) and add it to today's
flow. Tree models cannot predict values outside what they saw in training, so
predicting the change lets them follow floods bigger than any training example.
Persistence is exactly "predicted change = 0", so the comparison is fair.

Chronological split (no shuffling - the future must never leak into training)
-----------------------------------------------------------------------------
                 kalabagh / sukkur (GloFAS)     tarbela (WAPDA observed)
  train          1997 - 2015                    Mar 2016 - 2020
  validation     2016 - 2019                    2021
  test           2020 - 2025                    2022 - 2024
Validation is used to choose settings and the "selected" model. After selection each
model is refitted on train+validation and scored ONCE on the test years. Both test
periods include the 2022 flood.

Days whose target was gap-filled in Silver (target_was_filled) are left out of
training and scoring. Flagged days (jumps etc.) are kept: big jumps are often floods.
Days whose target is a GloFAS OPERATIONAL value (after the consolidated reanalysis ends,
2025-05-31) are also left out: they are a different model product. The GloFAS test
period is therefore 2020-01-01 to 2025-05-31.

Metrics
-------
MAE, RMSE (m3/s), R2 and NSE (Nash-Sutcliffe Efficiency; for a single series it is
computed the same way as R2, reported under both names as hydrologists expect),
high-flow MAE (days above the training 90th percentile), monsoon (Jul-Sep) RMSE,
and RMSE skill vs persistence (1 - RMSE_model / RMSE_persistence; > 0 = better).

IMPORTANT: kalabagh/sukkur targets are GloFAS MODELLED discharge (a model of a model);
tarbela's target is WAPDA OBSERVED inflow. None of this is a validated flood-warning system.

Outputs
-------
models/next_day_<site>_<model>_<version>.joblib     trained model
models/next_day_<site>_<model>_<version>.json       metadata: features, periods, data checksums, metrics
outputs/metrics/next_day_metrics_<date>.json        all metrics
outputs/predictions/next_day_<site>_test.parquet    test-period predictions of every model
outputs/figures/actual_vs_predicted_<site>.png      charts
MLflow (Stage 9):      every model as a run; the selected one registered as hydroai-next-day-<site>
                       with alias "production" (see ai-ml/tracking.py)
database schema "ml":  ml.model_runs   one row per trained model (version, data fingerprints, metrics)
                       ml.predictions  test-period predictions of every model, per day

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python ai-ml/forecasting/train_next_day.py
"""

import hashlib
import json
import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import sklearn
import xgboost
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBRegressor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # ai-ml/ - for tracking.py
from tracking import track_site   # MLflow experiment tracking + model registry (Stage 9)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GOLD_DIR = PROJECT_ROOT / "data" / "gold"
MODEL_DIR = PROJECT_ROOT / "models"
METRICS_DIR = PROJECT_ROOT / "outputs" / "metrics"
PREDICTION_DIR = PROJECT_ROOT / "outputs" / "predictions"
FIGURE_DIR = PROJECT_ROOT / "outputs" / "figures"

SPLITS = {   # site -> (last day of train, last day of validation); everything later is test
    "kalabagh": ("2015-12-31", "2019-12-31"),
    "sukkur":   ("2015-12-31", "2019-12-31"),
    "tarbela":  ("2020-12-31", "2021-12-31"),
}
TARGET = "target_q_next_m3s"
TODAY = "q_t"
NOT_FEATURES = {"obs_date", "site_id", TARGET, "target_was_filled", "target_flagged", "target_data_type",
                "input_data_type"}
TRAINABLE_TARGETS = {"modelled_reanalysis", "observed_gauge"}   # never train or score on GloFAS operational values
RANDOM_SEED = 42

# Small, sensible search spaces - tuned on the validation years only.
RANDOM_FOREST_OPTIONS = [
    {"n_estimators": 400, "min_samples_leaf": 1, "max_features": 0.5},
    {"n_estimators": 400, "min_samples_leaf": 5, "max_features": 0.5},
    {"n_estimators": 400, "min_samples_leaf": 5, "max_features": 1.0},
]
XGBOOST_OPTIONS = [
    {"max_depth": 4, "learning_rate": 0.03, "subsample": 0.8, "colsample_bytree": 0.8},
    {"max_depth": 6, "learning_rate": 0.03, "subsample": 0.8, "colsample_bytree": 0.8},
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def connect():
    load_dotenv(PROJECT_ROOT / ".env")
    password = os.getenv("POSTGRES_PASSWORD", "")
    if not password or password == "PUT_YOUR_PASSWORD_HERE":
        sys.exit("No database password set. Open HydroAI\\.env and set POSTGRES_PASSWORD.")
    return create_engine(URL.create(
        "postgresql+psycopg", username=os.getenv("POSTGRES_USER", "postgres"), password=password,
        host=os.getenv("POSTGRES_HOST", "localhost"), port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "hydro")))


ML_TABLES_SQL = """
CREATE SCHEMA IF NOT EXISTS ml;
CREATE TABLE IF NOT EXISTS ml.model_runs (
    model_id          TEXT PRIMARY KEY,
    model_version     TEXT NOT NULL,
    site_id           TEXT NOT NULL,
    algorithm         TEXT NOT NULL,
    selected          BOOLEAN NOT NULL,
    target_data_type  TEXT NOT NULL,
    train_start DATE, train_end DATE, test_start DATE, test_end DATE,
    metrics_validation JSONB, metrics_test JSONB,
    settings          JSONB,
    features          JSONB,
    gold_fingerprint  TEXT NOT NULL,
    model_file        TEXT NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ml.predictions (
    model_version     TEXT NOT NULL,
    site_id           TEXT NOT NULL,
    algorithm         TEXT NOT NULL,      -- 'persistence' or an ML model
    issued_for_date   DATE NOT NULL,      -- the day being predicted
    based_on_date     DATE NOT NULL,      -- last day of data used
    predicted_m3s     DOUBLE PRECISION NOT NULL,
    actual_m3s        DOUBLE PRECISION,
    actual_data_type  TEXT NOT NULL,      -- modelled_reanalysis or observed_gauge
    split             TEXT NOT NULL,      -- 'test'
    PRIMARY KEY (model_version, site_id, algorithm, issued_for_date)
);
"""


def save_to_db(run_rows: list[dict], prediction_rows: pd.DataFrame) -> None:
    """Record the trained models and their test predictions in ONE transaction."""
    engine = connect()
    with engine.begin() as connection:
        connection.execute(text(ML_TABLES_SQL))
        connection.execute(text("""
            INSERT INTO ml.model_runs (model_id, model_version, site_id, algorithm, selected, target_data_type,
                train_start, train_end, test_start, test_end, metrics_validation, metrics_test, settings,
                features, gold_fingerprint, model_file)
            VALUES (:model_id, :model_version, :site_id, :algorithm, :selected, :target_data_type,
                :train_start, :train_end, :test_start, :test_end, CAST(:metrics_validation AS jsonb),
                CAST(:metrics_test AS jsonb), CAST(:settings AS jsonb), CAST(:features AS jsonb),
                :gold_fingerprint, :model_file)"""), run_rows)
        prediction_rows.to_sql("predictions", connection, schema="ml", if_exists="append", index=False,
                               chunksize=5_000)
    engine.dispose()


def metrics(observed: np.ndarray, predicted: np.ndarray, high_flow_threshold: float,
            persistence_rmse: float | None = None, dates: pd.Series | None = None) -> dict:
    """Standard error measures for one model on one period."""
    rmse = float(np.sqrt(mean_squared_error(observed, predicted)))
    nse = 1 - np.sum((observed - predicted) ** 2) / np.sum((observed - observed.mean()) ** 2)
    high = observed >= high_flow_threshold
    result = {
        "mae": round(float(mean_absolute_error(observed, predicted)), 2),
        "rmse": round(rmse, 2),
        "r2": round(float(r2_score(observed, predicted)), 5),
        "nse": round(float(nse), 5),
        "high_flow_days": int(high.sum()),
        "high_flow_mae": round(float(mean_absolute_error(observed[high], predicted[high])), 2) if high.any() else None,
    }
    if dates is not None:   # monsoon = predicted day in July-September
        monsoon = (pd.to_datetime(dates) + pd.Timedelta(days=1)).dt.month.isin([7, 8, 9]).to_numpy()
        if monsoon.any():
            result["monsoon_rmse"] = round(float(np.sqrt(mean_squared_error(observed[monsoon], predicted[monsoon]))), 2)
    if persistence_rmse:
        result["rmse_skill_vs_persistence"] = round(1 - rmse / persistence_rmse, 4)
    return result


def make_model(kind: str, options: dict, n_estimators: int | None = None):
    """Create an untrained model of the given kind."""
    if kind == "linear_regression":
        return make_pipeline(StandardScaler(), LinearRegression())
    if kind == "random_forest":
        return RandomForestRegressor(**options, n_jobs=-1, random_state=RANDOM_SEED)
    if kind == "xgboost":
        return XGBRegressor(**options, n_estimators=n_estimators or 3000, objective="reg:squarederror",
                            tree_method="hist", n_jobs=-1, random_state=RANDOM_SEED)
    raise ValueError(kind)


def tune(kind: str, x_train, y_train, x_val, y_val) -> tuple[dict, int | None]:
    """Pick settings with the lowest validation RMSE (on the predicted change)."""
    if kind == "linear_regression":
        return {}, None
    if kind == "random_forest":
        scores = []
        for options in RANDOM_FOREST_OPTIONS:
            model = make_model(kind, options).fit(x_train, y_train)
            scores.append(np.sqrt(mean_squared_error(y_val, model.predict(x_val))))
        return RANDOM_FOREST_OPTIONS[int(np.argmin(scores))], None
    best = (np.inf, None, None)
    for options in XGBOOST_OPTIONS:
        model = make_model(kind, options)
        model.set_params(early_stopping_rounds=100, eval_metric="rmse")
        model.fit(x_train, y_train, eval_set=[(x_val, y_val)], verbose=False)
        score = model.best_score
        if score < best[0]:
            best = (score, options, model.best_iteration + 1)
    return best[1], best[2]


def feature_importance(model, kind: str, names: list[str]) -> pd.Series | None:
    if kind in ("random_forest", "xgboost"):
        return pd.Series(model.feature_importances_, index=names).sort_values(ascending=False)
    return None


def plot_site(site: str, test: pd.DataFrame, predictions: dict, selected: str,
              importance: pd.Series | None, metrics_test: dict, actual_label: str) -> Path:
    """Three panels: flood-season time series, scatter, feature importance."""
    fig, axes = plt.subplots(1, 3, figsize=(20, 6), gridspec_kw={"width_ratios": [2.2, 1, 1.2]})
    dates = test["obs_date"] + pd.Timedelta(days=1)  # predictions are for the next day
    observed = test[TARGET].to_numpy()

    # 1. 2022 monsoon (the major flood) if present, else the whole test period.
    window = ((dates >= "2022-05-01") & (dates <= "2022-10-31")).to_numpy()
    if not window.any():
        window = np.ones(len(dates), dtype=bool)
    ax = axes[0]
    ax.plot(dates[window], observed[window], color="black", linewidth=2, label=actual_label)
    ax.plot(dates[window], predictions["persistence"][window], color="tab:gray", linestyle="--",
            linewidth=1.2, label="Persistence (tomorrow = today)")
    ax.plot(dates[window], predictions[selected][window], color="tab:blue", linewidth=1.4,
            label=f"{selected.replace('_', ' ').title()} (selected)")
    ax.set_title(f"{site.title()} - next-day flow, May-Oct 2022 (test period)")
    ax.set_ylabel("Flow (m3/s)")
    ax.legend()
    ax.grid(alpha=0.3)

    # 2. Scatter of the whole test period.
    ax = axes[1]
    ax.scatter(observed, predictions[selected], s=4, alpha=0.4, color="tab:blue")
    limit = max(observed.max(), predictions[selected].max()) * 1.05
    ax.plot([0, limit], [0, limit], color="black", linewidth=1)
    m = metrics_test[selected]
    period = f"{dates.min().year}-{dates.max().year}"
    ax.set_title(f"Test {period}: NSE {m['nse']:.4f}, RMSE {m['rmse']:.0f} m3/s")
    ax.set_xlabel("Actual (m3/s)")
    ax.set_ylabel("Predicted (m3/s)")
    ax.grid(alpha=0.3)

    # 3. Feature importance of the selected (or best tree) model.
    ax = axes[2]
    if importance is not None:
        top = importance.head(15)[::-1]
        ax.barh(top.index, top.values, color="tab:blue")
        ax.set_title("Top 15 inputs (tree model importance)")
    else:
        ax.axis("off")
    fig.tight_layout()
    FIGURE_DIR.mkdir(parents=True, exist_ok=True)
    path = FIGURE_DIR / f"actual_vs_predicted_{site}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run_site(site: str, version: str, run_rows: list, prediction_frames: list) -> dict:
    gold_path = GOLD_DIR / f"features_next_day_{site}.parquet"
    data = pd.read_parquet(gold_path).sort_values("obs_date").reset_index(drop=True)
    data["obs_date"] = pd.to_datetime(data["obs_date"])
    gold_fingerprint = hashlib.sha256(gold_path.read_bytes()).hexdigest()
    data_type = data["target_data_type"].mode().iloc[0]
    actual_label = ("WAPDA observed inflow" if data_type == "observed_gauge"
                    else "GloFAS (modelled, not a gauge)")
    data = data.dropna(subset=[TARGET])               # latest day: tomorrow not known yet
    operational = int((~data["target_data_type"].isin(TRAINABLE_TARGETS)).sum())
    data = data[data["target_data_type"].isin(TRAINABLE_TARGETS)]   # consolidated reanalysis / observed only
    excluded = int(data["target_was_filled"].sum())
    data = data[~data["target_was_filled"]]           # gap-filled targets: not used to train or score
    feature_names = [c for c in data.columns if c not in NOT_FEATURES]

    train_end, validation_end = SPLITS[site]
    train = data[data["obs_date"] <= train_end]
    val = data[(data["obs_date"] > train_end) & (data["obs_date"] <= validation_end)]
    train_val = data[data["obs_date"] <= validation_end]
    test = data[data["obs_date"] > validation_end]
    high_flow_threshold = float(train[TARGET].quantile(0.90))

    def change(frame):  # what the ML models learn: tomorrow minus today
        return frame[TARGET] - frame[TODAY]

    def score(frame, predicted, persistence_rmse=None):
        return metrics(frame[TARGET].to_numpy(), predicted, high_flow_threshold, persistence_rmse, frame["obs_date"])

    results = {"validation": {}, "test": {}}
    test_predictions = {"persistence": test[TODAY].to_numpy()}
    val_persistence_rmse = float(np.sqrt(mean_squared_error(val[TARGET], val[TODAY])))
    test_persistence_rmse = float(np.sqrt(mean_squared_error(test[TARGET], test[TODAY])))
    results["validation"]["persistence"] = score(val, val[TODAY].to_numpy())
    results["test"]["persistence"] = score(test, test[TODAY].to_numpy())

    trained, settings, importances = {}, {}, {}
    for kind in ("linear_regression", "random_forest", "xgboost"):
        options, n_estimators = tune(kind, train[feature_names], change(train), val[feature_names], change(val))
        # Validation score with the chosen settings (trained on train only).
        model = make_model(kind, options, n_estimators).fit(train[feature_names], change(train))
        val_pred = np.clip(val[TODAY].to_numpy() + model.predict(val[feature_names]), 0, None)
        results["validation"][kind] = score(val, val_pred, val_persistence_rmse)
        # Final model: refit on train + validation, score once on the untouched test years.
        model = make_model(kind, options, n_estimators).fit(train_val[feature_names], change(train_val))
        test_pred = np.clip(test[TODAY].to_numpy() + model.predict(test[feature_names]), 0, None)
        results["test"][kind] = score(test, test_pred, test_persistence_rmse)
        test_predictions[kind] = test_pred
        trained[kind] = model
        settings[kind] = {**options, **({"n_estimators": n_estimators} if n_estimators else {})}
        importances[kind] = feature_importance(model, kind, feature_names)
        print(f"   {kind:18s} val RMSE {results['validation'][kind]['rmse']:8.1f}   "
              f"test RMSE {results['test'][kind]['rmse']:8.1f}")

    # The selected model is the best on VALIDATION (the test years play no part in the choice).
    selected = min(trained, key=lambda k: results["validation"][k]["rmse"])
    print(f"   selected on validation: {selected}")

    # Save every trained model with metadata so each prediction is traceable.
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    saved = {}
    for kind, model in trained.items():
        model_id = f"next_day_{site}_{kind}_{version}"
        joblib.dump(model, MODEL_DIR / f"{model_id}.joblib")
        metadata = {
            "model_id": model_id,
            "model_version": version,
            "site_id": site,
            "algorithm": kind,
            "selected": kind == selected,
            "target": "flow on day t+1 (m3/s); model output = q_t + predicted change",
            "target_data_type": data_type,
            "features": feature_names,
            "settings": settings[kind],
            "trained_on": {"start": train_val["obs_date"].min().strftime("%Y-%m-%d"),
                           "end": train_val["obs_date"].max().strftime("%Y-%m-%d"), "rows": len(train_val)},
            "tested_on": {"start": test["obs_date"].min().strftime("%Y-%m-%d"),
                          "end": test["obs_date"].max().strftime("%Y-%m-%d"), "rows": len(test)},
            "metrics_validation": results["validation"][kind],
            "metrics_test": results["test"][kind],
            "gold_file": gold_path.name,
            "gold_fingerprint": gold_fingerprint,
            "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "library_versions": {"python": platform.python_version(), "scikit-learn": sklearn.__version__,
                                 "xgboost": xgboost.__version__, "pandas": pd.__version__},
        }
        (MODEL_DIR / f"{model_id}.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        saved[kind] = model_id
        run_rows.append({
            "model_id": model_id, "model_version": version, "site_id": site, "algorithm": kind,
            "selected": kind == selected, "target_data_type": data_type,
            "train_start": train_val["obs_date"].min().date(), "train_end": train_val["obs_date"].max().date(),
            "test_start": test["obs_date"].min().date(), "test_end": test["obs_date"].max().date(),
            "metrics_validation": json.dumps(results["validation"][kind]),
            "metrics_test": json.dumps(results["test"][kind]),
            "settings": json.dumps(settings[kind]), "features": json.dumps(feature_names),
            "gold_fingerprint": gold_fingerprint, "model_file": f"models/{model_id}.joblib",
        })

    PREDICTION_DIR.mkdir(parents=True, exist_ok=True)
    issued_for = (test["obs_date"] + pd.Timedelta(days=1)).dt.date.to_numpy()
    prediction_table = pd.DataFrame({
        "issued_for_date": issued_for,
        "based_on_date": test["obs_date"].dt.date.to_numpy(),
        "site_id": site,
        "actual_q_m3s": test[TARGET].to_numpy(),
        "actual_data_type": data_type,
        **{f"pred_{k}_m3s": v for k, v in test_predictions.items()},
        "model_version": version,
    })
    prediction_table.to_parquet(PREDICTION_DIR / f"next_day_{site}_test.parquet", index=False)
    for kind, values in test_predictions.items():
        prediction_frames.append(pd.DataFrame({
            "model_version": version, "site_id": site, "algorithm": kind,
            "issued_for_date": issued_for, "based_on_date": test["obs_date"].dt.date.to_numpy(),
            "predicted_m3s": values, "actual_m3s": test[TARGET].to_numpy(),
            "actual_data_type": data_type, "split": "test",
        }))

    importance = importances[selected] if importances[selected] is not None else importances["xgboost"]
    figure = plot_site(site, test, test_predictions, selected, importance, results["test"], actual_label)
    track_site(site, version, trained, settings, results, selected, feature_names, gold_fingerprint, data_type,
               figure, {"train_start": str(train_val["obs_date"].min().date()), "train_end": validation_end,
                        "test_start": str(test["obs_date"].min().date()), "test_end": str(test["obs_date"].max().date())},
               test[feature_names].head(5))
    return {
        "selected_model": selected,
        "target_data_type": data_type,
        "split": {"train_end": train_end, "validation_end": validation_end},
        "filled_target_days_excluded": excluded,
        "operational_target_days_excluded": operational,
        "high_flow_threshold_m3s": round(high_flow_threshold, 1),
        "rows": {"train": len(train), "validation": len(val), "test": len(test)},
        "metrics": results,
        "saved_models": saved,
        "top_features": importance.head(10).round(4).to_dict() if importance is not None else None,
        "figure": str(figure.relative_to(PROJECT_ROOT)),
    }


def main() -> None:
    missing = [site for site in SPLITS if not (GOLD_DIR / f"features_next_day_{site}.parquet").exists()]
    if missing:
        raise SystemExit(f"Gold files missing for {missing} - run data-engineering/feature_engineering/build_gold.py first.")
    version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M")

    print(f"Model version {version}\n")
    summary = {"model_version": version,
               "note": "kalabagh/sukkur targets are GloFAS modelled discharge; tarbela target is WAPDA observed inflow.",
               "sites": {}}
    run_rows, prediction_frames = [], []
    for site in SPLITS:
        print(f"[{site}]  train <= {SPLITS[site][0]} < validation <= {SPLITS[site][1]} < test")
        summary["sites"][site] = run_site(site, version, run_rows, prediction_frames)

    METRICS_DIR.mkdir(parents=True, exist_ok=True)
    metrics_path = METRICS_DIR / f"next_day_metrics_{version}.json"
    metrics_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    save_to_db(run_rows, pd.concat(prediction_frames, ignore_index=True))

    print("\nTEST PERIOD (never used for training or model choice)")
    header = (f"{'site':9s} {'model':20s} {'MAE':>8s} {'RMSE':>8s} {'NSE':>8s} {'hi-flow MAE':>12s} "
              f"{'monsoon RMSE':>13s} {'skill vs persist':>17s}")
    print(header)
    print("-" * len(header))
    for site, result in summary["sites"].items():
        for model, m in result["metrics"]["test"].items():
            marker = " *" if model == result["selected_model"] else ""
            skill = m.get("rmse_skill_vs_persistence")
            print(f"{site:9s} {model + marker:20s} {m['mae']:8.1f} {m['rmse']:8.1f} {m['nse']:8.4f} "
                  f"{m['high_flow_mae']:12.1f} {m.get('monsoon_rmse', float('nan')):13.1f} "
                  f"{('' if skill is None else f'{skill:+.1%}'):>17s}")
    print("(* = selected on validation years)")
    print(f"\nSaved metrics: {metrics_path.relative_to(PROJECT_ROOT)}")
    for site, result in summary["sites"].items():
        print(f"Saved figure : {result['figure']}")
    print(f"Saved models : models/next_day_*_{version}.joblib (+ .json)")
    print(f"Database     : ml.model_runs (+{len(run_rows)} rows), ml.predictions")


if __name__ == "__main__":
    main()
