# HydroAI - Setup and Operations Guide

[← Back to the project page](../README.md)

HydroAI collects open hydrological data for Pakistan's Indus River Basin, cleans it, trains
machine-learning models that estimate **next-day river flow**, detects unusual days, and shows
everything in a web dashboard with maps and charts.

> **Research prototype - not a validated flood-warning system.** Flow estimates are model output.
> Do not use them for safety decisions.

## Measured or modelled - always labelled

Every value in the database, API and dashboard carries a `data_type`:

| data_type | Meaning | Sources |
|---|---|---|
| `observed_gauge` | Measured at a gauge or reservoir | WAPDA (2016-03-01 to 2024-12-19) |
| `modelled_reanalysis` | Consistent model reconstruction | GloFAS consolidated reanalysis (1997 to 2025-05-31), ERA5, NASA POWER |
| `modelled_operational` | GloFAS values from the operational system for recent days | GloFAS (2025-06-01 onward) - forecast input only, never used to train or score models |
| `satellite_derived` | Derived from satellite images | NOAA VIIRS 2022 flood extent |
| `recorded_event_catalogue` | Catalogue of recorded events | GDACS flood events |

## How it fits together

```text
Open data sources ──► data/raw (Bronze, untouched + checksums) ──► PostgreSQL/PostGIS "public"
                                                                        │
                       build_silver.py  (clean, flag, never delete) ◄───┘
                                │
                     PostgreSQL "silver" ──► build_gold.py (features) ──► PostgreSQL "gold"
                                                                                │
         train_next_day.py (persistence, Linear Regression, Random Forest, XGBoost)
         detect_anomalies.py (Isolation Forest)          ──► models/*.joblib + PostgreSQL "ml"
                                                                                │
                                          FastAPI (backend/, port 8000) ◄───────┘
                                                    │
                                          React dashboard (frontend/, port 5173)
```

## Requirements

- Windows 10/11 (the scripts are PowerShell; the Python code also runs elsewhere)
- Python 3.12 or newer (developed on 3.14)
- PostgreSQL 18 with the PostGIS extension (Stack Builder or the PostGIS bundle installer)
- Node.js 20 or newer
- About 1 GB of disk space for raw data

## First-time setup

Run everything from the `HydroAI` folder.

```powershell
# 1. Python environment
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. Settings: copy the examples; set your PostgreSQL password and your Mapbox public token (pk.)
Copy-Item .env.example .env
Copy-Item frontend\.env.example frontend\.env
notepad .env; notepad frontend\.env

# 3. Dashboard packages
cd frontend; npm install; cd ..
```

### Build the data (first time, about 30-60 minutes)

The Open-Meteo API limits requests per hour. The weather downloads skip files already saved,
so if a limit is reached, wait and run the same command again.

```powershell
$py = ".\.venv\Scripts\python.exe"
# Downloads (raw / Bronze)
& $py data-engineering/ingestion/fetch_glofas_discharge.py --product consolidated   # 1997 - May 2025
& $py data-engineering/ingestion/fetch_glofas_discharge.py --product operational    # Jun 2025 - yesterday
& $py data-engineering/ingestion/fetch_openmeteo_weather.py                         # ERA5, 12 points
& $py data-engineering/ingestion/fetch_nasa_power.py                                # NASA POWER, 12 points
& $py data-engineering/ingestion/fetch_open_files.py                                # WAPDA, HydroSHEDS, VIIRS, GDACS, boundaries

# Load into PostgreSQL (creates the "hydro" database and PostGIS tables)
& $py data-engineering/ingestion/load_discharge_to_db.py
& $py data-engineering/ingestion/load_weather_to_db.py
& $py data-engineering/ingestion/load_nasa_power_to_db.py
& $py data-engineering/ingestion/load_wapda_to_db.py
& $py data-engineering/ingestion/load_hydrosheds_to_db.py
& $py data-engineering/ingestion/load_flood_data_to_db.py
& $py data-engineering/ingestion/load_admin_boundaries_to_db.py      # Pakistan boundaries, national to union council

# Clean, build features, train, detect anomalies
& $py scripts/run_pipeline.py --no-download --retrain
```

## Daily use

```powershell
.\scripts\start_dev.ps1            # checks prerequisites, starts API + dashboard, opens the browser
```

- Dashboard: <http://localhost:5173>
- API documentation (try every endpoint): <http://localhost:8000/docs>

If port 8000 is used by another program, `start_dev.ps1` picks the next free port and points
the dashboard at it.

### Refresh the data

```powershell
.\.venv\Scripts\python.exe scripts/run_pipeline.py             # download recent data, rebuild layers
.\.venv\Scripts\python.exe scripts/run_pipeline.py --retrain   # ...and retrain models (new version)
```

Routine refreshes and retraining are separate on purpose. Each run is logged in
`outputs/pipeline_runs/` and shown on the dashboard's Data Management page. The run stops at
the first failed step, so no layer is ever built from broken input.

## Automation and MLOps (Stage 9)

### Scheduling, two options

| Option | Schedule | How |
|---|---|---|
| Windows Task Scheduler (no Docker needed) | daily 10:00, routine refresh | `.\scripts\schedule_windows.ps1` (`-At 09:30` to change, `-Remove` to delete) |
| Airflow (in Docker) | `hydroai_daily` 10:30 PKT, `hydroai_retrain` Sundays 11:30 PKT | <http://localhost:8081> |

The Airflow daily run starts 30 minutes after the Windows task, so the two never write the
same raw files at once. Retraining runs only in its own DAG (or with `run_pipeline.py --retrain`).

### Docker

```powershell
docker compose up -d --build        # database, API, dashboard, MLflow, Airflow
.\scripts\docker_init_db.ps1        # first time: copy the local "hydro" database into the container
docker compose down                 # stop (data stays in Docker volumes)
```

| Address | Service |
|---|---|
| <http://localhost:8080> | dashboard |
| <http://localhost:8800/docs> | API |
| <http://localhost:5000> | MLflow: experiments and model registry |
| <http://localhost:8081> | Airflow: schedules and run history (local use only, no login) |
| `localhost:5433` | PostGIS database in Docker |

### Model tracking and versioning (MLflow)

Every training run logs each model's settings, scores, data fingerprint, model file and chart.
The model chosen on the validation years is registered as `hydroai-next-day-<site>` with the
alias **production**. Locally the store is `mlflow.db` (view it with
`.\.venv\Scripts\mlflow.exe ui --backend-store-uri sqlite:///mlflow.db`); in Docker it is the
MLflow server.

### Monitoring

| What | Where | Run by |
|---|---|---|
| Data quality: freshness, completeness, physical ranges, unusual flow for the season | `ml.data_quality_checks` | every pipeline run |
| Forecast log: one live forecast per site per run, with model and input data type | `ml.forecast_log` | every pipeline run |
| Model performance: forecasts scored when actual values arrive; **warning** when a model is worse than persistence | `ml.performance_checks` | every pipeline run |

All three appear at the top of the dashboard's **Data Management** page and at `GET /api/v1/monitoring`.

### Live forecast for tomorrow

Every routine run (with downloads) also forecasts **tomorrow** at Kalabagh and Sukkur:

| Step | Script | Writes |
|---|---|---|
| Download ECMWF weather forecast (12 points, incl. the days ERA5 has not published) and GloFAS's own discharge forecast | `data-engineering/ingestion/fetch_forecasts.py` | `data/raw/forecasts/<date>/`, `public.weather_forecast_daily`, `public.discharge_forecast_daily` |
| Step the production model day by day from the last real GloFAS flow to tomorrow | `ai-ml/forecasting/live_forecast.py` | `ml.live_forecasts` |
| Backtest the step-by-step method on the test years (with `--retrain`) | `ai-ml/forecasting/backtest_live.py` | `outputs/metrics/live_backtest.json` |

- ERA5 is used where it exists, ECMWF after it. ECMWF temperature and soil moisture are shifted per
  point by their mean difference from ERA5 on the days both exist (ECMWF runs about 2.5 C warmer here).
- NASA POWER inputs: rain from ECMWF, soil wetness and snow depth held at their last value.
- Everything is stored as `modelled_forecast`; GloFAS's forecast is a comparison only, never an input.
- Backtest (test years 2020 - May 2025, ERA5 weather, so a best case): skill vs "flow stays the same"
  Kalabagh +35 / +43 / +39 % and Sukkur +69 / +57 / +56 % at 1 / 2 / 3 days ahead.
- Earlier "tomorrow" forecasts are scored against GloFAS operational flow when it arrives
  (`GET /api/v1/forecasts/tomorrow`, `track_record`).
- Tarbela is not forecast live: WAPDA's published measurements end on 2024-12-19.

### Continuous integration

`.github/workflows/ci.yml` runs on every push. It runs the unit tests, compiles all Python
files, builds the dashboard and builds the Docker images. The database tests skip themselves
on GitHub, where there is no data. The project's repository is
https://github.com/iSyed0/HydroIntelligence-Portal - every `git push` to it runs the checks
(results under the repository's **Actions** tab).

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests -v
```

The tests use the real database, so PostgreSQL must be running and the data built. They check
the API endpoints, that the API's forecast equals running the model file directly, that no
score uses GloFAS operational values, and that failures (database down, missing model file,
bad input) give clear error messages.

## API (all under `/api/v1`)

| Endpoint | Returns |
|---|---|
| `GET /stations` | River sites, measured (WAPDA) and modelled (GloFAS) |
| `GET /observations?site_id=` | Daily flow or reservoir level, with quality flags and data type per value |
| `GET /rainfall?site_id=` or `?point_id=` | Daily rain for a catchment average or one weather point (ERA5 / NASA) |
| `GET /predictions?site_id=` | Stored next-day predictions on the test years, next to actual values |
| `POST /predictions/discharge` | Runs the site's selected model now; returns model version and data types |
| `GET /models?site_id=` | Trained models with validation and test scores |
| `GET /forecasts/tomorrow` | Live forecast for tomorrow (Kalabagh, Sukkur): step-by-step path, GloFAS forecast, weather inputs, backtest, track record |
| `GET /anomalies` | Unusual days: cleaning rules and Isolation Forest, with flood comparison |
| `GET /flood-maps`, `/catchments`, `/rivers` | GeoJSON map layers |
| `GET /boundaries?level=&bbox=` | Pakistan boundaries: national, province, division, district, tehsil, union_council (bbox required) |
| `GET /pipeline/status`, `/pipeline/history`, `/quality/summary` | Data freshness, run history, data quality |
| `GET /health` | Database, model files and data freshness, with plain-language problems |

## Project structure

```text
HydroAI/
├── backend/app/            FastAPI: main.py, api/ (routes), services/ (queries, models), schemas/
├── frontend/               React + Vite + Tailwind dashboard (Plotly charts, Mapbox GL JS maps)
├── data-engineering/
│   ├── ingestion/          fetch_* (download) and load_* (into PostgreSQL) scripts
│   ├── validation/         check_discharge_data.py
│   ├── transformation/     build_silver.py  (cleaning and flags)
│   └── feature_engineering/build_gold.py    (model inputs)
├── ai-ml/
│   ├── forecasting/        train_next_day.py, live_forecast.py, backtest_live.py
│   └── anomaly_detection/  detect_anomalies.py
├── scripts/                run_pipeline.py, start_dev.ps1
├── data/                   raw/ (Bronze), processed/ (Silver files), gold/   - not in Git
├── models/                 trained models (.joblib + .json metadata)        - not in Git
├── outputs/                metrics, figures, quality reports, pipeline logs - not in Git
├── tests/                  API and integration tests
└── docs/problem_statement.md
```

## Model results (version 20261209T0434, test years never used for training)

| Site | Target | Best model | Better than "tomorrow = today" (RMSE) |
|---|---|---|---|
| Kalabagh | GloFAS reanalysis, 2020 - May 2025 | Random Forest | +29.4 % |
| Sukkur | GloFAS reanalysis, 2020 - May 2025 | Linear Regression | +62.5 % (uses Kalabagh's flow upstream) |
| Tarbela | WAPDA measured inflow, 2022-2024 | XGBoost | +21.0 % |

Sudden flood peaks are still predicted late or too low.

## Data sources and licences

| Dataset | Licence / terms |
|---|---|
| Copernicus GloFAS v4 (via Open-Meteo Flood API) | Not recorded at download - check the provider's terms |
| ECMWF ERA5 (via Open-Meteo Historical Weather API) | Not recorded at download - check the provider's terms |
| NASA POWER (MERRA-2 based) | Not recorded at download - check the provider's terms |
| WAPDA River Flows and Levels | Published openly; no licence stated - cite WAPDA |
| HydroSHEDS HydroBASINS / HydroRIVERS | Free use with attribution |
| NOAA VIIRS flood extent 2022 (via HDX) | CC BY-SA |
| GDACS flood events | Free use with attribution |
| Basemaps: Mapbox (dark, streets, terrain, satellite, 3D) | Mapbox terms of service; © Mapbox © OpenStreetMap, imagery © its providers. Needs a free Mapbox public token: `VITE_MAPBOX_TOKEN` in `frontend/.env` and `.env` |
| OCHA COD-AB Pakistan boundaries | CC BY-IGO. Jammu and Kashmir is a separate disputed area, as published |
| ALHASAN Systems union councils | CC0; community-compiled, not official |

## Known limitations

- **WAPDA measurements end on 2024-12-19.** The WAPDA website links no newer workbook.
- **ERA5 is published about 5 days late.** The live forecast for tomorrow fills the gap with ECMWF
  forecast weather (bias-adjusted to ERA5) and steps the model forward up to 3 days; its accuracy is
  lower than the test-year scores and is tracked as forecasts are scored.
- **Accuracy drops on GloFAS operational input** (measured by monitoring, Jun 2025 - Dec 2026).
  Kalabagh beats persistence by 16 % on operational values, against 29 % on the reanalysis test
  years; Sukkur by 60 % against 62 %.
- **Tarbela has about 5 years of training data.**
- **The 2022 flood extent is "Not yet field validated"**, according to its publisher.
- **GDACS events cover all of Pakistan**, so the anomaly comparison with floods is a rough check.

## Troubleshooting

| Problem | Fix |
|---|---|
| Dashboard: "HydroAI API not reachable" | Start with `scripts\start_dev.ps1`. Another program on port 8000 can also cause this |
| Docker map shows no layers | Hard-refresh the browser (Ctrl+F5). An old cached copy of the map worker may be in use |
| Dashboard: "Database unavailable" | Start the PostgreSQL service and check `POSTGRES_PASSWORD` in `.env` |
| `/health` lists a missing model file | `python ai-ml/forecasting/train_next_day.py` |
| Open-Meteo "limit exceeded" | Wait an hour and rerun; finished files are skipped |
| HydroSHEDS download resets | `fetch_open_files.py` falls back to `curl.exe` automatically |
