"""
HydroAI - experiment tracking and model registry with MLflow
============================================================

Every trained model is recorded as one MLflow "run": its settings, validation and test
scores, data fingerprint, the model itself and the site's chart. The model selected on the
validation years is registered in the MLflow Model Registry as

    hydroai-next-day-<site>   with the alias  "production"

so it is always clear which model version serves forecasts, and older versions stay
available for comparison or rollback.

Where MLflow stores things (set MLFLOW_TRACKING_URI in .env to change):
    default  sqlite:///<HydroAI>/mlflow.db   runs, metrics, registry
             <HydroAI>/mlartifacts/           model files and charts

View the results:
    .\\.venv\\Scripts\\mlflow.exe ui --backend-store-uri sqlite:///mlflow.db --port 5000
    then open http://localhost:5000

Tracking is an extra: if MLflow is missing or fails, training still completes and a
warning is printed. The models in models/ and ml.model_runs remain the source of truth
for the API.
"""

import os
import warnings
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = "hydroai-next-day-flow"


def _numeric(prefix: str, values: dict) -> dict:
    return {f"{prefix}_{k}": float(v) for k, v in values.items() if isinstance(v, (int, float)) and v is not None}


os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")


def track_site(site: str, version: str, trained: dict, settings: dict, results: dict, selected: str,
               feature_names: list[str], gold_fingerprint: str, data_type: str, figure: Path,
               periods: dict, example_inputs) -> None:
    try:
        import mlflow
        from mlflow.models import infer_signature
        from mlflow.tracking import MlflowClient
    except ImportError:
        print("   (MLflow not installed - tracking skipped)")
        return
    try:
        import logging
        logging.getLogger("mlflow.sklearn").setLevel(logging.ERROR)   # pickle notice explained below
        uri = os.getenv("MLFLOW_TRACKING_URI", f"sqlite:///{(PROJECT_ROOT / 'mlflow.db').as_posix()}")
        mlflow.set_tracking_uri(uri)
        if mlflow.get_experiment_by_name(EXPERIMENT) is None:
            # Local file store: keep artifacts next to the project. A tracking SERVER (Docker:
            # http://mlflow:5000) stores artifacts itself.
            local = not uri.startswith("http")
            mlflow.create_experiment(EXPERIMENT, **({"artifact_location": (PROJECT_ROOT / "mlartifacts").as_uri()}
                                                    if local else {}))
        mlflow.set_experiment(EXPERIMENT)
        client = MlflowClient()
        for kind, model in trained.items():
            with mlflow.start_run(run_name=f"{site}-{kind}-{version}") as run:
                mlflow.set_tags({"site": site, "algorithm": kind, "model_version": version,
                                 "selected": str(kind == selected), "target_data_type": data_type,
                                 "model_id": f"next_day_{site}_{kind}_{version}"})
                mlflow.log_params({"site": site, "algorithm": kind, "n_features": len(feature_names),
                                   "gold_fingerprint": gold_fingerprint[:16], **periods,
                                   **{f"setting_{k}": v for k, v in settings[kind].items()}})
                mlflow.log_metrics({**_numeric("val", results["validation"][kind]),
                                    **_numeric("test", results["test"][kind])})
                mlflow.log_artifact(str(figure), artifact_path="figures")
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    signature = infer_signature(example_inputs, model.predict(example_inputs))
                    # cloudpickle: XGBoost models are not supported by the safer skops format. These
                    # files are only ever loaded from our own MLflow store, never from outside.
                    logged = mlflow.sklearn.log_model(model, name="model", signature=signature,
                                                      serialization_format="cloudpickle")
                if kind == selected:
                    name = f"hydroai-next-day-{site}"
                    registered = mlflow.register_model(logged.model_uri, name)
                    client.set_registered_model_alias(name, "production", registered.version)
                    client.set_model_version_tag(name, registered.version, "model_version", version)
                    print(f"   MLflow: registered {name} v{registered.version} (alias 'production')")
    except Exception as error:   # tracking must never break training
        print(f"   (MLflow tracking failed, training results are still saved: {error})")
