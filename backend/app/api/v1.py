"""
API version 1 routes (all under /api/v1).

Each function: checks the query parameters (FastAPI + Pydantic do this from the type
hints), borrows a database connection, calls a service, and returns a validated response.
Errors raised by services are turned into proper HTTP errors in app/main.py.
"""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Connection

from app.database.session import get_connection
from app.schemas import (AnomalyList, DischargePrediction, DischargePredictionRequest, FeatureCollection,
                         ModelRun, Monitoring, ObservationSeries, PipelineEvent, PipelineStatus, PredictionSeries,
                         QualitySummary, RainfallSeries, Station, TomorrowForecast)
from app.services import BadRequestError
from app.services import (anomalies, live, management, maps, monitoring, observations, pipeline, predictions,
                          rainfall, stations)

router = APIRouter(prefix="/api/v1")
DB = Annotated[Connection, Depends(get_connection)]
Start = Annotated[date | None, Query(description="First day (YYYY-MM-DD). Default: first available.")]
End = Annotated[date | None, Query(description="Last day (YYYY-MM-DD). Default: last available.")]
Tolerance = Annotated[float, Query(ge=0, le=0.1, description="Simplification in degrees (0 = full detail)")]


@router.get("/stations", response_model=list[Station], tags=["Stations"],
            summary="All river sites: GloFAS model points (modelled) and WAPDA sites (observed)")
def get_stations(db: DB):
    return stations.list_stations(db)


@router.get("/observations", response_model=ObservationSeries, tags=["Observations"],
            summary="Daily river data for one site, with quality flags")
def get_observations(db: DB, site_id: str, start: Start = None, end: End = None,
                     variable: Annotated[Literal["discharge", "inflow", "outflow", "reservoir_level"] | None,
                                         Query(description="Default: discharge (GloFAS) or inflow (WAPDA)")] = None):
    return observations.get_observations(db, site_id, variable, start, end)


@router.get("/rainfall", response_model=RainfallSeries, tags=["Weather"],
            summary="Daily rainfall for a weather point or a catchment average (modelled reanalysis)")
def get_rainfall(db: DB, point_id: str | None = None,
                 site_id: Annotated[str | None, Query(description="Average over this site's catchment")] = None,
                 source: Literal["era5", "nasa"] = "era5", start: Start = None, end: End = None):
    return rainfall.get_rainfall(db, point_id, site_id, source, start, end)


@router.get("/predictions", response_model=PredictionSeries, tags=["Predictions"],
            summary="Stored next-day predictions on the test years, next to the actual values")
def get_predictions(db: DB, site_id: str,
                    algorithm: Annotated[Literal["linear_regression", "random_forest", "xgboost", "persistence"] | None,
                                         Query(description="Default: the model selected on validation years")] = None,
                    model_version: str | None = None, start: Start = None, end: End = None):
    return predictions.get_predictions(db, site_id, algorithm, model_version, start, end)


@router.post("/predictions/discharge", response_model=DischargePrediction, tags=["Predictions"],
             summary="Run the site's selected model to predict next-day flow")
def post_discharge_prediction(db: DB, request: DischargePredictionRequest):
    return predictions.predict_discharge(db, request.site_id, request.based_on_date)


@router.get("/forecasts/tomorrow", response_model=TomorrowForecast, tags=["Predictions"],
            summary="Live forecast for tomorrow (Kalabagh, Sukkur), with GloFAS's forecast and the track record")
def get_tomorrow(db: DB):
    return live.get_tomorrow(db)


@router.get("/anomalies", response_model=AnomalyList, tags=["Anomalies"],
            summary="Unusual days: cleaning rules and Isolation Forest (with flood comparison)")
def get_anomalies(db: DB, site_id: str | None = None,
                  flag: Annotated[str | None, Query(description="jump, flatline, zero_flow, low_flow or entry_error")] = None,
                  method: Annotated[Literal["rules", "isolation_forest"] | None,
                                    Query(description="Default: both")] = None,
                  start: Start = None, end: End = None,
                  limit: Annotated[int, Query(ge=1, le=5000)] = 500):
    return anomalies.get_anomalies(db, site_id, flag, method, start, end, limit)


@router.get("/flood-maps", response_model=FeatureCollection, tags=["Maps"],
            summary="Satellite flood extent (2022) and recorded flood events, as GeoJSON")
def get_flood_maps(db: DB, include_events: bool = True, simplify: Tolerance = 0.005):
    return maps.get_flood_maps(db, include_events, simplify)


@router.get("/catchments", response_model=FeatureCollection, tags=["Maps"],
            summary="Catchment outline of each site and the whole Indus basin, as GeoJSON")
def get_catchments(db: DB, simplify: Tolerance = 0.01):
    return maps.get_catchments(db, simplify)


@router.get("/rivers", response_model=FeatureCollection, tags=["Maps"],
            summary="Indus river network, as GeoJSON")
def get_rivers(db: DB, min_upland_km2: Annotated[float, Query(ge=1000)] = 10000, simplify: Tolerance = 0.005):
    return maps.get_rivers(db, min_upland_km2, simplify)

@router.get("/boundaries", response_model=FeatureCollection, tags=["Maps"],
            summary="Pakistan administrative boundaries (national to union council), as GeoJSON")
def get_boundaries(db: DB,
                   level: Literal["national", "province", "division", "district", "tehsil", "union_council"] = "province",
                   bbox: Annotated[str | None, Query(pattern=r"^-?\d+(\.\d+)?(,-?\d+(\.\d+)?){3}$",
                                                     description="min_lon,min_lat,max_lon,max_lat - only areas touching "
                                                                 "this box. Required for union councils.")] = None,
                   simplify: Tolerance = 0.005):
    box = tuple(float(v) for v in bbox.split(",")) if bbox else None
    if box and (box[0] >= box[2] or box[1] >= box[3]):
        raise BadRequestError("bbox must be min_lon,min_lat,max_lon,max_lat with min < max.")
    return maps.get_boundaries(db, level, box, simplify)


@router.get("/pipeline/status", response_model=PipelineStatus, tags=["Pipeline"],
            summary="Rows, date ranges and freshness of every data layer, and the latest model")
def get_pipeline_status(db: DB):
    return pipeline.get_pipeline_status(db)


@router.get("/pipeline/history", response_model=list[PipelineEvent], tags=["Pipeline"],
            summary="When each pipeline step last ran, newest first")
def get_pipeline_history(db: DB):
    return management.pipeline_history(db)


@router.get("/monitoring", response_model=Monitoring, tags=["Pipeline"],
            summary="Latest data-quality checks, model-performance checks and live forecasts")
def get_monitoring(db: DB):
    return monitoring.get_monitoring(db)


@router.get("/models", response_model=list[ModelRun], tags=["Predictions"],
            summary="Trained models with their validation and test scores")
def get_models(db: DB, site_id: str | None = None,
               latest_only: Annotated[bool, Query(description="Only the newest model version per site")] = True):
    return management.list_models(db, site_id, latest_only)


@router.get("/quality/summary", response_model=QualitySummary, tags=["Pipeline"],
            summary="Key results of the latest data-cleaning quality report")
def get_quality_summary():
    return management.quality_summary()
