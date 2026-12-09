// Data sources used by HydroAI. Source names, licences and links are copied from the
// .meta.json files written when each dataset was downloaded (data/raw/**). Where no
// licence was recorded at download time, licence is null and the page says so.

export const SOURCES = [
  {
    name: "GloFAS river discharge - consolidated reanalysis",
    provider: "Copernicus GloFAS v4 consolidated reanalysis via Open-Meteo Flood API",
    used: "Daily discharge at Kalabagh and Sukkur, 1997 - 31 May 2025 (model training and testing)",
    dataType: "modelled_reanalysis",
    licence: null,
    link: "https://open-meteo.com/en/docs/flood-api",
  },
  {
    name: "GloFAS river discharge - operational",
    provider: "Copernicus GloFAS v4 operational run via Open-Meteo Flood API",
    used: "Recent daily discharge, 1 Jun 2025 onward - forecast input only, never used for training",
    dataType: "modelled_operational",
    licence: null,
    link: "https://open-meteo.com/en/docs/flood-api",
  },
  {
    name: "ERA5 weather",
    provider: "ECMWF ERA5 via Open-Meteo Historical Weather API",
    used: "Daily rain, snowfall, temperature, soil moisture and ET0 at 12 points, 1997 onward (about 5 days behind today)",
    dataType: "modelled_reanalysis",
    licence: null,
    link: "https://open-meteo.com/en/docs/historical-weather-api",
  },
  {
    name: "NASA POWER",
    provider: "NASA POWER Daily API (MERRA-2 based)",
    used: "Daily rain, temperature, soil wetness and snow depth at 12 points, 1997 onward (a few days behind today)",
    dataType: "modelled_reanalysis",
    licence: null,
    link: "https://power.larc.nasa.gov/",
  },
  {
    name: "WAPDA River Flows and Levels",
    provider: "WAPDA (Water and Power Development Authority)",
    used: "Measured Tarbela and Mangla levels, inflows and outflows; Kabul at Nowshera; Chenab at Marala; 2016-2024",
    dataType: "observed_gauge",
    licence: "Published openly by WAPDA; no licence stated - cite WAPDA as the source",
    link: "https://www.wapda.gov.pk/river-flow",
  },
  {
    name: "HydroSHEDS HydroBASINS and HydroRIVERS",
    provider: "HydroSHEDS (WWF / McGill University)",
    used: "Indus basin, site catchments (level 8 sub-basins) and river network",
    dataType: "derived_geospatial",
    licence: "HydroSHEDS licence: free for non-commercial and commercial use with attribution",
    link: "https://www.hydrosheds.org/",
  },
  {
    name: "VIIRS flood extent, Pakistan 2022",
    provider: "NOAA VIIRS flood extent via HDX (UNOSAT dataset page)",
    used: "Flood-water extent, 1 July - 31 August 2022 (not yet field validated)",
    dataType: "satellite_derived",
    licence: "CC BY-SA (Creative Commons Attribution Share-Alike)",
    link: "https://data.humdata.org/dataset/satellite-detected-water-extents-between-01-and-29-august-2022-over-pakistan",
  },
  {
    name: "GDACS flood events",
    provider: "GDACS - Global Disaster Alert and Coordination System (UN OCHA / European Commission JRC)",
    used: "Recorded flood events in Pakistan, 1997-2025",
    dataType: "recorded_event_catalogue",
    licence: "GDACS terms of use: free use with attribution",
    link: "https://www.gdacs.org/",
  },
];
