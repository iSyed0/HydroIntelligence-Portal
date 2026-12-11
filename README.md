<div align="center">

# 🌊 HydroAI

### Hydrological intelligence for Pakistan's Indus River Basin

Open river, weather and satellite data → cleaned, layered database → machine-learning
next-day flow estimates and anomaly detection → web dashboard with charts and flood maps.

![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18%20%2B%20PostGIS-4169E1?logo=postgresql&logoColor=white)
![scikit-learn](https://img.shields.io/badge/scikit--learn-F7931E?logo=scikitlearn&logoColor=white)
![MLflow](https://img.shields.io/badge/MLflow-0194E2?logo=mlflow&logoColor=white)
![Airflow](https://img.shields.io/badge/Airflow-017CEE?logo=apacheairflow&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![Status](https://img.shields.io/badge/status-research%20prototype-orange)
![License](https://img.shields.io/badge/license-MIT-green)
[![CI](https://github.com/iSyed0/HydroIntelligence-Portal/actions/workflows/ci.yml/badge.svg)](https://github.com/iSyed0/HydroIntelligence-Portal/actions/workflows/ci.yml)

<img src="docs/images/command.png" alt="HydroAI Command Center: basin map, river sites, KPIs" width="100%">

</div>

> [!WARNING]
> **Research prototype - not a validated flood-warning system.** Flow estimates are model
> output. Do not use them for safety decisions.

## Highlights

- **10 open data sources, one database.** GloFAS river discharge, ERA5 and NASA POWER weather,
  WAPDA gauge measurements, HydroSHEDS basins and rivers, VIIRS satellite flood extent,
  GDACS flood events and Pakistan's administrative boundaries (national to union council),
  stored in PostgreSQL/PostGIS.
- **Bronze → Silver → Gold layers.** Raw files are kept untouched with checksums. Cleaning
  *flags* problems instead of deleting them, and model features are built only from clean
  layers. Every layer is in the database.
- **Measured vs modelled, always labelled.** Every value carries a `data_type`
  (`observed_gauge`, `modelled_reanalysis`, `modelled_operational`, `satellite_derived`, ...),
  shown as a badge in the dashboard and a field in the API.
- **Next-day flow forecasting.** Linear Regression, Random Forest and XGBoost are compared
  against a *"tomorrow = today"* baseline on chronological train / validation / test years.
  Every prediction is traceable to its model version and input data.
- **Live forecast for tomorrow.** Kalabagh and Sukkur are forecast to tomorrow every day: the model
  steps forward from the last real GloFAS flow, using ERA5 and then bias-adjusted ECMWF forecast
  weather. GloFAS's own forecast is shown beside it, and the step-by-step method is backtested on
  the test years (+35-69 % one day ahead, +39-56 % three days ahead, best case).
- **Anomaly detection.** Isolation Forest plus cleaning rules, checked against recorded flood
  events.
- **Production-style MLOps.** Daily scheduled refresh with retraining kept separate, MLflow
  model registry, data-quality and model-performance monitoring, Docker Compose and GitHub
  Actions CI.

## Screenshots

A dark "control-room" portal with seven pages:

| Page | What it shows |
|---|---|
| **Command Center** | Basin map, every river site with latest flow and trend, tomorrow's forecast (HydroAI and GloFAS), skill, monitoring, alerts, pipeline activity |
| **River Monitoring** | Daily flow / reservoir level with catchment rain, quality flags and model predictions |
| **Flood Mapping** | 2022 satellite flood water, 26 recorded flood events, rivers, catchments |
| **AI Forecasting** | Run the production model for any date; compare with persistence and the actual value |
| **Models & MLOps** | Leaderboard per site, live performance, forecast log, pipeline schedule, links to MLflow / Airflow |
| **Basin Overview** · **Data Management** | Headline numbers, data sources, layer freshness, data-quality checks |

| Models & MLOps | Flood mapping |
|:---:|:---:|
| <img src="docs/images/models.png" alt="Models and MLOps page"> | <img src="docs/images/floodmap.png" alt="Flood mapping page"> |
| **River monitoring** | **AI forecasting** |
| <img src="docs/images/rivers.png" alt="River monitoring page"> | <img src="docs/images/forecasting.png" alt="AI forecasting page"> |

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Open data sources"]
        A1[GloFAS discharge]
        A2[ERA5 / NASA POWER weather]
        A3[WAPDA gauges]
        A4[HydroSHEDS, VIIRS, GDACS]
    end

    subgraph DB["PostgreSQL + PostGIS"]
        B[(Bronze<br/>raw tables)]
        S[(Silver<br/>cleaned + flagged)]
        G[(Gold<br/>model features)]
        M[(ml<br/>runs, predictions,<br/>anomalies, monitoring)]
    end

    Sources --> B --> S --> G
    G --> T[Training<br/>LR · RF · XGBoost]
    G --> I[Isolation Forest]
    T --> M
    I --> M
    T --> R[MLflow registry]
    M --> API[FastAPI]
    G --> API
    API --> UI[React dashboard<br/>Plotly · Mapbox GL]

    O[Airflow / Task Scheduler] -.daily.-> Sources
    O -.weekly retrain.-> T
```

## Results

Test years were never used for training or model selection. Skill is the RMSE improvement over
the *"tomorrow = today"* persistence baseline.

| Site | Target data | Best model | Skill vs persistence |
|---|---|---|---:|
| Indus at Kalabagh | GloFAS reanalysis, 2020 - May 2025 | Random Forest | **+29.4 %** |
| Indus at Sukkur | GloFAS reanalysis, 2020 - May 2025 | Linear Regression | **+62.5 %** |
| Tarbela inflow | WAPDA **measured**, 2022 - 2024 | XGBoost | **+21.0 %** |

On recent **operational** GloFAS input, which the models never trained on, measured skill is lower:
Kalabagh +16 % and Sukkur +60 %. Sudden flood peaks are still predicted about a day late.

## Tech stack

| Layer | Tools |
|---|---|
| Data engineering | Python, pandas, GeoPandas, SQLAlchemy |
| Database | PostgreSQL 18, PostGIS 3.7 |
| Machine learning | scikit-learn, XGBoost, MLflow |
| Backend | FastAPI, Pydantic |
| Frontend | React 19, Vite, Tailwind CSS 4, Plotly, Mapbox GL JS |
| Automation | Apache Airflow 3, Windows Task Scheduler |
| DevOps | Docker Compose, nginx, GitHub Actions |

## Quick start

```powershell
git clone https://github.com/iSyed0/HydroIntelligence-Portal.git
cd HydroIntelligence-Portal
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env          # then set your PostgreSQL password and Mapbox token (pk.) in .env
Copy-Item frontend\.env.example frontend\.env   # Mapbox token again, for the dev server
cd frontend; npm install; cd ..
```

The data itself is **not** stored in Git. It's downloaded from the original providers. To
build it once (about 30-60 minutes) and run the platform, follow the
**[Setup and Operations Guide](docs/GUIDE.md)**:

```powershell
.\run_portal.bat                     # one click: starts Docker + everything, opens the portal (:8080)
.\run_portal.bat stop                # stop it (data is kept)
.\scripts\start_dev.ps1              # or: API + dashboard on your machine, without Docker
```

| Service | Local | Docker |
|---|---|---|
| Dashboard | http://localhost:5173 | http://localhost:8080 |
| API docs | http://localhost:8000/docs | http://localhost:8800/docs |
| MLflow | - | http://localhost:5000 |
| Airflow | - | http://localhost:8081 |

## Project structure

```text
├── backend/              FastAPI app: routes, services, schemas
├── frontend/             React dashboard
├── data-engineering/     ingestion → validation → Silver → Gold features
├── ai-ml/                forecasting, anomaly detection, MLflow tracking, monitoring
├── dags/                 Airflow DAGs (daily refresh, weekly retrain)
├── docker/               Dockerfiles, nginx config
├── scripts/              pipeline runner, dev launcher, scheduler, Docker DB init
├── tests/                unit, API and integration tests (pytest)
└── docs/                 guide, problem statement, screenshots
```

## Data sources

| Dataset | Type in HydroAI | Terms |
|---|---|---|
| Copernicus GloFAS v4 (via Open-Meteo) | modelled reanalysis / operational | check provider terms |
| ECMWF ERA5 (via Open-Meteo) | modelled reanalysis | check provider terms |
| NASA POWER (MERRA-2) | modelled reanalysis | check provider terms |
| WAPDA River Flows and Levels | observed gauge | published openly, cite WAPDA |
| HydroSHEDS HydroBASINS / HydroRIVERS | derived geospatial | free with attribution |
| NOAA VIIRS flood extent 2022 (HDX) | satellite derived, not field validated | CC BY-SA |
| GDACS flood events | event catalogue | free with attribution |
| OCHA COD-AB Pakistan boundaries (national to tehsil) | derived geospatial; J&K shown as disputed, as published | CC BY-IGO |
| ALHASAN Systems union councils | community-compiled, **not official** | CC0 |
| Mapbox basemaps: dark, streets, terrain, satellite, 3D (English labels) | basemap | Mapbox terms; © Mapbox © OpenStreetMap; needs a free public token |

## Limitations

- WAPDA measurements available online end on **2024-12-19**.
- ERA5 weather is published about **5 days late**, so the latest forecast starts behind today.
- Tarbela has only about five years of measured training data.
- The 2022 satellite flood extent is not field validated, and GDACS events cover all of
  Pakistan, so the anomaly-to-flood comparison is a rough check.

See the [guide](docs/GUIDE.md#known-limitations) for the full list, and
[docs/problem_statement.md](docs/problem_statement.md) for the research questions.

## License

The code is released under the [MIT License](LICENSE). The datasets are **not** included and
remain under their providers' own terms (see [Data sources](#data-sources)).
