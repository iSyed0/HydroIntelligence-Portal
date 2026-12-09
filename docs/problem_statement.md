# HydroAI — Problem Statement

**Project:** HydroAI – AI-Powered Hydrological Intelligence Platform
**Study area:** Indus River Basin, Pakistan (upper catchment in Pakistan, India, China and Afghanistan)

## 1. Background

The Indus River supplies most of Pakistan's irrigation, drinking water and hydropower. Its flow is
strongly seasonal: low in winter, rising with snow and glacier melt in spring, and peaking with the
monsoon in July–August. Extreme high flows, such as the 2010 and 2022 floods, have caused major
loss of life and damage, while low flows threaten agriculture and water supply.

## 2. Problem

Hydrological and climate data for the Indus are scattered across many agencies, formats and
websites. Observed river-gauge records are only partly public, often as PDF bulletins rather than
downloadable datasets. Global modelled datasets (GloFAS river discharge, ERA5 weather, satellite
rainfall and snow cover) are freely available, but they are rarely combined, quality-checked and
compared with local observations in one place.

As a result, there is no open, reproducible platform that brings these data together, checks their
quality, uses them to forecast river discharge, and shows the results clearly — while being
transparent about which numbers are modelled estimates and which are real measurements.

## 3. Main research question

> **How accurately can machine-learning models, trained on open reanalysis and satellite data,
> predict next-day river discharge on the Indus main stem, compared with a simple persistence
> baseline (tomorrow's flow = today's flow)?**

## 4. Sub-questions

1. Which inputs — past discharge, upstream rainfall, snowfall, temperature, soil moisture and snow
   cover — improve next-day predictions beyond past discharge alone?
2. How does prediction accuracy change between seasons (winter low flow, snowmelt, monsoon) and
   during extreme events such as the 2010 and 2022 floods?
3. Can unsupervised anomaly detection (Isolation Forest) identify unusual hydrological conditions,
   and do the flagged periods match recorded flood events?
4. Where observed gauge data (WAPDA / IRSA) can be obtained, how closely does modelled discharge
   (GloFAS) agree with it?

## 5. Objectives

1. Build an automated pipeline that collects, cleans and validates open hydrological and climate
   data for the Indus Basin (Bronze → Silver → Gold layers).
2. Store the data in a PostgreSQL / PostGIS database with full source traceability.
3. Train and compare a persistence baseline, Linear Regression, Random Forest and XGBoost for
   next-day discharge, using chronological train / validation / test splits.
4. Evaluate models with MAE, RMSE, R² and Nash–Sutcliffe Efficiency (NSE).
5. Serve data and predictions through a FastAPI backend and a React dashboard with maps.

## 6. Data

| Data | Source | Type |
|---|---|---|
| Daily river discharge | Copernicus GloFAS | Modelled reanalysis |
| Rainfall, snowfall, temperature, soil moisture | ECMWF ERA5 / ERA5-Land (Copernicus CDS) | Modelled reanalysis |
| Satellite rainfall, snow cover, soil moisture | NASA (GPM IMERG, MODIS, SMAP) | Satellite-derived |
| Observed river flows (where obtainable) | WAPDA, IRSA, FFD | Observed |

Modelled and satellite data are always labelled as such and are never presented as gauge observations.

## 7. Scope and limitations

- **In scope:** next-day discharge prediction at selected Indus main-stem sites; anomaly detection;
  data-quality reporting; visualisation.
- **Out of scope:** this project is **not a validated flood-warning system**. Discharge prediction alone
  does not capture rain-driven flooding away from the river (as in Sindh in 2022), and predictions are
  trained on modelled, not observed, discharge unless gauge data becomes available.
- The first study site is the Indus near Kalabagh (1997–2025). Sukkur is included but its modelled
  values show irrigation-related artefacts (zero-flow days in June 2001 and 2002).

## 8. Success criteria

- The best model achieves lower RMSE and higher NSE than the persistence baseline on a held-out
  test period that was never used for training or model selection.
- Every prediction can be traced to its input data and model version.
- The full pipeline can be re-run from raw data to dashboard on a new computer.
