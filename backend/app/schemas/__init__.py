"""
Pydantic schemas: the exact shape of every API response and request.

FastAPI uses them to validate input (wrong types/dates -> HTTP 422 with an explanation),
to check output, and to write the interactive documentation at /docs.

DataType is on every data response so a modelled value can never be mistaken for a
measured one. 'modelled_operational' = GloFAS values from the operational system for recent
days (after the consolidated reanalysis ends); shown and used as forecast input, never for training.
"""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

DataType = Literal["modelled_reanalysis", "modelled_operational", "observed_gauge", "satellite_derived",
                   "recorded_event_catalogue"]

DISCLAIMER = ("Research prototype. Next-day flow estimates from a machine-learning model; "
              "not a validated flood-warning system. Do not use for safety decisions.")


class Station(BaseModel):
    site_id: str
    name: str
    river: str | None
    latitude: float | None
    longitude: float | None
    data_type: DataType
    source: str
    operator: str | None = Field(None, description="Agency for measured sites; None for model grid points")
    location_note: str | None = None
    catchment_area_km2: float | None = None
    variables: list[str]
    first_date: date | None
    last_date: date | None
    has_forecast_model: bool


class ObservationValue(BaseModel):
    date: date
    value: float | None
    was_filled: bool = Field(description="True if this value was gap-filled during cleaning")
    data_type: DataType
    flags: list[str] = Field(description="Quality flags from cleaning, e.g. jump, flatline, entry_error")


class ObservationSeries(BaseModel):
    site_id: str
    variable: str
    unit: str
    data_type: DataType = Field(description="Main data type of the series; see data_types and each value")
    data_types: dict[str, dict[str, Any]] = Field(description="Each data type in the series with its date range")
    source: str
    count: int
    values: list[ObservationValue]


class RainfallValue(BaseModel):
    date: date
    precipitation_mm: float | None
    snowfall_cm: float | None = None


class RainfallSeries(BaseModel):
    location: str = Field(description="Weather point id, or '<site>_catchment' for a catchment average")
    points_used: list[str]
    weather_source: Literal["era5", "nasa"]
    source: str
    data_type: DataType
    time_standard: str
    count: int
    total_mm: float
    values: list[RainfallValue]


class ModelInfo(BaseModel):
    model_id: str
    model_version: str
    algorithm: str
    target_data_type: DataType
    trained_until: date
    metrics_test: dict[str, Any]


class PredictionValue(BaseModel):
    issued_for_date: date
    based_on_date: date
    predicted_m3s: float
    persistence_m3s: float | None
    actual_m3s: float | None


class PredictionSeries(BaseModel):
    site_id: str
    model: ModelInfo
    split: str = Field(description="'test' = years the model never saw while training")
    count: int
    values: list[PredictionValue]
    disclaimer: str = DISCLAIMER


class DischargePredictionRequest(BaseModel):
    site_id: str = Field(examples=["kalabagh"])
    based_on_date: date | None = Field(
        None, description="Last day of data to use; predicts the next day. Default: latest available day.")


class DischargePrediction(BaseModel):
    site_id: str
    based_on_date: date
    issued_for_date: date
    predicted_m3s: float
    persistence_m3s: float = Field(description="Baseline: tomorrow = today")
    actual_m3s: float | None = Field(description="Known value for that day, if any (for checking)")
    actual_data_type: DataType
    input_data_type: DataType = Field(description="Data type of the latest flow value the forecast starts from")
    within_training_period: bool = Field(
        description="True if the model saw this date while training - the result is then not a fair test")
    model: ModelInfo
    generated_at: datetime
    disclaimer: str = DISCLAIMER


class Anomaly(BaseModel):
    site_id: str
    date: date
    method: Literal["rules", "isolation_forest"]
    flag: str
    value: float | None
    data_type: DataType
    description: str
    score: float | None = Field(None, description="Isolation Forest score (higher = more unusual)")
    in_flood_event: bool | None = Field(None, description="Inside a GDACS flood event window (+/- 3 days)")


class AnomalyList(BaseModel):
    method: str
    count: int
    flood_comparison: dict[str, dict[str, Any]] | None = Field(
        None, description="Isolation Forest vs GDACS flood events, per site (research question 3)")
    anomalies: list[Anomaly]


class GeoJSONFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: dict[str, Any] | None
    properties: dict[str, Any]


class FeatureCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[GeoJSONFeature]
    notes: list[str] = []


class TableStatus(BaseModel):
    table: str
    layer: str
    rows: int
    first_date: date | None
    last_date: date | None
    last_loaded_at: datetime | None


class PipelineStatus(BaseModel):
    database_ok: bool
    tables: list[TableStatus]
    gold_built_at: datetime | None
    latest_model_version: str | None
    latest_model_trained_at: datetime | None
    latest_quality_report: str | None
    checked_at: datetime


class ModelRun(BaseModel):
    model_id: str
    model_version: str
    site_id: str
    algorithm: str
    selected: bool = Field(description="Best on the validation years - the model used for forecasts")
    target_data_type: DataType
    train_start: date
    train_end: date
    test_start: date
    test_end: date
    metrics_validation: dict[str, Any]
    metrics_test: dict[str, Any]
    settings: dict[str, Any]
    n_features: int
    created_at: datetime


class QualitySummary(BaseModel):
    report_file: str
    created: date
    tables: dict[str, dict[str, int]]
    discharge_flags: dict[str, dict[str, Any]]
    wapda_entry_errors: list[dict[str, Any]]
    wapda_jump_days: dict[str, int]
    nasa_lowland_snow_days: dict[str, int]
    precipitation_era5_vs_nasa: dict[str, dict[str, Any]]
    temperature_order_violations: dict[str, int]
    settings: dict[str, Any]


class PipelineEvent(BaseModel):
    time: datetime
    step: str
    detail: str


class DataQualityCheck(BaseModel):
    checked_at: datetime
    source: str
    check_name: str
    status: Literal["ok", "warning", "fail", "info"]
    value: float | None
    message: str


class PerformanceCheck(BaseModel):
    checked_at: datetime
    site_id: str
    model_id: str
    window_days: int
    scored: int
    first_day: date | None
    last_day: date | None
    actual_data_types: str | None
    mae: float | None
    rmse: float | None
    persistence_rmse: float | None
    skill_vs_persistence: float | None
    status: Literal["ok", "warning", "no_data"]
    message: str


class LoggedForecast(BaseModel):
    site_id: str
    based_on_date: date
    issued_for_date: date
    model_id: str
    predicted_m3s: float
    persistence_m3s: float
    input_data_type: DataType
    mode: Literal["live", "backfill"]
    issued_at: datetime


class MonitoringSection(BaseModel):
    checked_at: datetime | None
    overall: Literal["ok", "warning", "fail", "no_data"]
    checks: list[dict[str, Any]]


class Monitoring(BaseModel):
    data_quality: MonitoringSection
    model_performance: MonitoringSection
    recent_forecasts: list[LoggedForecast]


class Health(BaseModel):
    service: Literal["hydroai-api"] = Field("hydroai-api", description="Identifies this API (another program may use the same port)")
    status: Literal["ok", "degraded", "down"]
    database: bool
    models: dict[str, dict[str, Any]] = Field(description="Selected model per site and whether its file exists")
    data_last_date: dict[str, date | None] = Field(description="Newest day in each main input table")
    problems: list[str] = Field(description="Plain-language problems; empty when everything is fine")
    version: str


class LiveStep(BaseModel):
    date: date
    lead_days: int = Field(description="Days after the last real GloFAS flow")
    predicted_m3s: float
    glofas_forecast_m3s: float | None = Field(description="GloFAS's own forecast for the day (comparison only)")


class LiveSiteForecast(BaseModel):
    site_id: str
    issued_for_date: date = Field(description="Tomorrow")
    predicted_m3s: float
    glofas_forecast_m3s: float | None
    lead_days: int
    based_on_flow_date: date = Field(description="Last day with real (operational) GloFAS flow")
    based_on_flow_m3s: float
    model_id: str
    model_version: str
    steps: list[LiveStep]
    backtest: dict[str, Any] | None = Field(description="Test-year scores of the step-by-step method at this lead (ERA5 weather: best case)")


class TomorrowForecast(BaseModel):
    run_date: date
    data_type: Literal["modelled_forecast"]
    weather_inputs: dict[str, Any]
    backtest_note: str | None
    backtest_period: list[str] | None
    sites: list[LiveSiteForecast]
    track_record: dict[str, dict[str, Any]] = Field(description="Earlier 'tomorrow' forecasts scored against GloFAS operational flow")
    not_forecast: dict[str, str]
