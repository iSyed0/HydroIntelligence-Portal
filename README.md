# HydroAI - Hydrological Intelligence for the Indus River Basin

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

# 2. Settings: copy the example and set your PostgreSQL password
Copy-Item .env.example .env
notepad .env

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
& $py data-engineering/ingestion/fetch_open_files.py                                # WAPDA, HydroSHEDS, VIIRS, GDACS

# Load into PostgreSQL (creates the "hydro" database and PostGIS tables)
& $py data-engineering/ingestion/load_discharge_to_db.py
& $py data-engineering/ingestion/load_weather_to_db.py
& $py data-engineering/ingestion/load_nasa_power_to_db.py
& $py data-engineering/ingestion/load_wapda_to_db.py
& $py data-engineering/ingestion/load_hydrosheds_to_db.py
& $py data-engineering/ingestion/load_flood_data_to_db.py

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
| `GET /anomalies` | Unusual days: cleaning rules and Isolation Forest, with flood comparison |
| `GET /flood-maps`, `/catchments`, `/rivers` | GeoJSON map layers |
| `GET /pipeline/status`, `/pipeline/history`, `/quality/summary` | Data freshness, run history, data quality |
| `GET /health` | Database, model files and data freshness, with plain-language problems |

## Project structure

```text
HydroAI/
├── backend/app/            FastAPI: main.py, api/ (routes), services/ (queries, models), schemas/
├── frontend/               React + Vite + Tailwind dashboard (Plotly charts, MapLibre map)
├── data-engineering/
│   ├── ingestion/          fetch_* (download) and load_* (into PostgreSQL) scripts
│   ├── validation/         check_discharge_data.py
│   ├── transformation/     build_silver.py  (cleaning and flags)
│   └── feature_engineering/build_gold.py    (model inputs)
├── ai-ml/
│   ├── forecasting/        train_next_day.py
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
| Map tiles: OpenStreetMap | © OpenStreetMap contributors; free tile server is for light use only - set `VITE_BASEMAP_TILES` in `frontend/.env` for a public site |

## Known limitations

- **WAPDA measurements end on 2024-12-19.** The WAPDA website links no newer workbook.
- **ERA5 is published about 5 days late**, so the latest forecast starts about 5 days behind
  today. A live system would need weather forecasts.
- **Model accuracy on GloFAS operational input has not been measured.** The models were scored on
  the reanalysis only.
- **Tarbela has about 5 years of training data.**
- **The 2022 flood extent is "Not yet field validated"**, according to its publisher.
- **GDACS events cover all of Pakistan**, so the anomaly comparison with floods is a rough check.

## Troubleshooting

| Problem | Fix |
|---|---|
| Dashboard: "HydroAI API not reachable" | Start with `scripts\start_dev.ps1`. Another program on port 8000 can also cause this |
| Dashboard: "Database unavailable" | Start the PostgreSQL service and check `POSTGRES_PASSWORD` in `.env` |
| `/health` lists a missing model file | `python ai-ml/forecasting/train_next_day.py` |
| Open-Meteo "limit exceeded" | Wait an hour and rerun; finished files are skipped |
| HydroSHEDS download resets | `fetch_open_files.py` falls back to `curl.exe` automatically |
