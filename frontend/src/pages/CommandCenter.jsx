// Command Center - the portal's home screen.
// One view of the whole platform: basin map with every river site, the latest flow and trend
// of each site, the selected site's hydrograph with its next-day forecast, model skill,
// monitoring status, unusual-day alerts and pipeline activity.
// "Latest" always means latest AVAILABLE data, and every value shows its date and data type:
// WAPDA measurements end in Dec 2024, GloFAS runs to yesterday, ERA5 ~5 days behind.
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApi } from "../useApi";
import Chart, { readColors, useColors } from "../components/Chart.jsx";
import { PageTitle } from "../components/Layout.jsx";
import { ALERT_COLORS, BASEMAP, INDUS_BOUNDS, RIVER_COLOR, maplibregl, pointerOn, popupContent } from "../components/mapStyle.js";
import { Card, DataTypeBadge, Disclaimer, ErrorBox, Loading, SectionHeading, Sparkline, StatTile, StatusPill } from "../components/ui.jsx";
import { ALGORITHM_NAMES, addDays, fmtDate, fmtDateTime, fmtNumber, fmtPercent, titleCase } from "../format";
import { TYPE_LABELS, dashFor, splitByType } from "../series";

const SITE_ORDER = ["kalabagh", "sukkur", "tarbela", "mangla", "nowshera", "marala", "system"];
const STALE_DAYS = 30;
const variableFor = (s) => (s.variables.includes("discharge") ? "discharge" : "inflow");
const typeColor = (t) => (t === "observed_gauge" ? "var(--observed)" : "var(--modelled)");
const daysBetween = (a, b) => Math.round((new Date(b) - new Date(a)) / 86_400_000);
const todayIso = () => new Date().toISOString().slice(0, 10);

export default function CommandCenter() {
  const stations = useApi(api.stations);
  const list = useMemo(() => (stations.data || []).slice()
    .sort((a, b) => SITE_ORDER.indexOf(a.site_id) - SITE_ORDER.indexOf(b.site_id)), [stations.data]);

  return (
    <>
      <PageTitle eyebrow="Indus River Basin · Operations" title="Command Center"
                 description="River sites, next-day flow forecasts, flood history, alerts and system health in one view. Values are the latest AVAILABLE data - each shows its date and whether it is measured or modelled." />
      <ErrorBox error={stations.error} />
      {stations.loading && <Loading label="Connecting to HydroAI..." />}
      {list.length > 0 && <Console stations={list} />}
    </>
  );
}

// Last 180 days of flow for every site (one request each), shared by the list and the detail chart.
function useAllSeries(stations) {
  const [series, setSeries] = useState({});
  useEffect(() => {
    let live = true;
    stations.forEach((s) => {
      if (!s.last_date) return;
      api.observations({ site_id: s.site_id, variable: variableFor(s), start: addDays(s.last_date, -179) })
        .then((d) => live && setSeries((prev) => ({ ...prev, [s.site_id]: d })))
        .catch((error) => live && setSeries((prev) => ({ ...prev, [s.site_id]: { error } })));
    });
    return () => { live = false; };
  }, [stations]);
  return series;
}

function Console({ stations }) {
  const [selected, setSelected] = useState("kalabagh");
  const [mapInfo, setMapInfo] = useState(null);
  const series = useAllSeries(stations);
  const health = useApi(api.health, []);
  const models = useApi(() => api.models(), []);
  const anomalies = useApi(() => api.anomalies({ limit: 5000 }), []);
  const monitoring = useApi(api.monitoring, []);
  const pipeline = useApi(api.pipelineStatus, []);
  const history = useApi(api.pipelineHistory, []);

  const station = stations.find((s) => s.site_id === selected) || stations[0];
  const selectedModels = (models.data || []).filter((m) => m.selected);
  const measured = stations.filter((s) => s.data_type === "observed_gauge").length;
  const bestSkill = selectedModels.reduce((best, m) =>
    (m.metrics_test?.rmse_skill_vs_persistence ?? -Infinity) > (best?.metrics_test?.rmse_skill_vs_persistence ?? -Infinity) ? m : best, null);
  const rows = pipeline.data?.tables.reduce((n, t) => n + t.rows, 0);
  const ifCount = anomalies.data?.anomalies.filter((a) => a.method === "isolation_forest").length;

  return (
    <div className="space-y-6">
      {/* ---- KPI ribbon ---- */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
        <StatTile label="River sites" value={stations.length}
                  detail={`${measured} measured · ${stations.length - measured} modelled`} />
        <StatTile label="Models in production" loading={health.loading} error={health.error}
                  value={health.data && Object.keys(health.data.models).length}
                  detail="next-day flow · Kalabagh, Sukkur, Tarbela" />
        <StatTile label="Best forecast skill" loading={models.loading} error={models.error}
                  value={bestSkill && fmtPercent(bestSkill.metrics_test.rmse_skill_vs_persistence)}
                  detail={bestSkill && `${titleCase(bestSkill.site_id)} · vs "tomorrow = today"`} />
        <StatTile label="Unusual days found" loading={anomalies.loading} error={anomalies.error}
                  value={anomalies.data && fmtNumber(anomalies.data.count)}
                  detail={anomalies.data && `${fmtNumber(ifCount)} by Isolation Forest`} />
        <StatTile label="Flood events on record" loading={!mapInfo} value={mapInfo?.events}
                  detail="GDACS, 1997-2025" />
        <StatTile label="Database" loading={pipeline.loading} error={pipeline.error}
                  value={rows !== undefined && `${fmtNumber(rows / 1e6, 2)}M`} unit="rows"
                  detail={pipeline.data && `${pipeline.data.tables.length} tables, 4 layers`} />
      </div>

      {/* ---- Map + site list ---- */}
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_380px]">
        <BasinMap stations={stations} selected={selected} onSelect={setSelected} onLoaded={setMapInfo} />
        <SiteList stations={stations} series={series} selected={selected} onSelect={setSelected} />
      </div>

      {/* ---- Selected site ---- */}
      <SiteDetail key={station.site_id} station={station} series={series[station.site_id]}
                  model={selectedModels.find((m) => m.site_id === station.site_id)} />

      {/* ---- Intelligence + operations ---- */}
      <SectionHeading eyebrow="Intelligence & operations" title="Models, monitoring and activity" />
      <div className="grid gap-6 lg:grid-cols-2 2xl:grid-cols-4">
        <SkillCard models={models} />
        <MonitoringCard monitoring={monitoring} />
        <AlertFeed anomalies={anomalies} />
        <ActivityCard history={history} pipeline={pipeline} />
      </div>

      <Disclaimer />
    </div>
  );
}

// ---------------------------------------------------------------- map
function BasinMap({ stations, selected, onSelect, onLoaded }) {
  const container = useRef(null);
  const map = useRef(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState(null);
  const colors = useRef(readColors()).current;

  useEffect(() => {
    const m = new maplibregl.Map({ container: container.current, style: BASEMAP, bounds: INDUS_BOUNDS,
                                   fitBoundsOptions: { padding: 20 }, attributionControl: { compact: true } });
    map.current = m;
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    m.on("error", (e) => console.error("Map error:", e.error?.message || e));
    let frame;

    m.on("load", async () => {
      try {
        const [floods, catchments, rivers] = await Promise.all([
          api.floodMaps(), api.catchments(), api.rivers({ min_upland_km2: 5000 })]);
        const byLayer = (layer) => ({ type: "FeatureCollection", features: floods.features.filter((f) => f.properties.layer === layer) });
        const sites = { type: "FeatureCollection", features: stations.filter((s) => s.latitude !== null).map((s) => ({
          type: "Feature", geometry: { type: "Point", coordinates: [s.longitude, s.latitude] }, properties: s })) };

        m.addSource("catchments", { type: "geojson", data: catchments });
        m.addSource("rivers", { type: "geojson", data: rivers });
        m.addSource("flood-extent", { type: "geojson", data: byLayer("flood_extent") });
        m.addSource("flood-events", { type: "geojson", data: byLayer("flood_event") });
        m.addSource("sites", { type: "geojson", data: sites });

        m.addLayer({ id: "catchments", type: "line", source: "catchments",
                     paint: { "line-color": colors.ink3, "line-opacity": 0.6, "line-dasharray": [3, 2],
                              "line-width": ["case", ["==", ["get", "catchment_id"], "indus_basin"], 1.6, 0.9] } });
        m.addLayer({ id: "flood-extent", type: "fill", source: "flood-extent",
                     paint: { "fill-color": colors.flood, "fill-opacity": 0.38 } });
        const width = ["interpolate", ["linear"], ["get", "upland_skm"], 5000, 0.7, 100000, 1.8, 800000, 3.6];
        m.addLayer({ id: "rivers-glow", type: "line", source: "rivers",
                     paint: { "line-color": RIVER_COLOR, "line-opacity": 0.35, "line-blur": 4, "line-width": ["*", width, 4] } });
        m.addLayer({ id: "rivers", type: "line", source: "rivers", paint: { "line-color": RIVER_COLOR, "line-width": width } });
        m.addLayer({ id: "flood-events", type: "circle", source: "flood-events",
                     paint: { "circle-radius": 4.5, "circle-opacity": 0.9, "circle-stroke-width": 1, "circle-stroke-color": "#060b16",
                              "circle-color": ["match", ["get", "alert_level"], "Red", ALERT_COLORS.Red, "Orange", ALERT_COLORS.Orange, ALERT_COLORS.Green] } });
        const siteColor = ["match", ["get", "data_type"], "observed_gauge", colors.observed, colors.modelled];
        m.addLayer({ id: "sites-halo", type: "circle", source: "sites",
                     paint: { "circle-radius": 14, "circle-color": siteColor, "circle-opacity": 0.25, "circle-blur": 0.6 } });
        m.addLayer({ id: "sites-selected", type: "circle", source: "sites", filter: ["==", ["get", "site_id"], ""],
                     paint: { "circle-radius": 15, "circle-color": "rgba(0,0,0,0)", "circle-stroke-width": 2, "circle-stroke-color": colors.accent } });
        m.addLayer({ id: "sites", type: "circle", source: "sites",
                     paint: { "circle-radius": 6.5, "circle-color": "#060b16", "circle-stroke-width": 3.5, "circle-stroke-color": siteColor } });
        // Site names as small HTML labels (a symbol layer would need a separate font server).
        sites.features.forEach((f) => {
          const el = document.createElement("div");
          el.textContent = f.properties.site_id.toUpperCase();
          const above = f.properties.site_id === "tarbela";   // Tarbela and Nowshera are close: put one label above
          el.style.cssText = "font:600 10px/1 Inter,Segoe UI,sans-serif;letter-spacing:.08em;color:#e8eef8;"
            + `text-shadow:0 0 3px #060b16,0 0 6px #060b16;pointer-events:none;${above ? "margin-bottom" : "margin-top"}:16px`;
          new maplibregl.Marker({ element: el, anchor: above ? "bottom" : "top" }).setLngLat(f.geometry.coordinates).addTo(m);
        });

        m.on("click", "sites", (e) => onSelect(e.features[0].properties.site_id));
        pointerOn(m, "sites");
        m.on("click", "flood-events", (e) => {
          const p = e.features[0].properties;
          new maplibregl.Popup({ maxWidth: "280px" }).setLngLat(e.lngLat).setDOMContent(popupContent(p.name || "Flood event", [
            ["Dates", `${fmtDate(p.start_date)} - ${fmtDate(p.end_date)}`], ["GDACS alert", p.alert_level], ["Severity", p.severity_text]],
            p.report_url)).addTo(m);
        });
        pointerOn(m, "flood-events");

        // Gentle "breathing" halo on the river sites (skipped when the user prefers reduced motion).
        if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
          const start = performance.now();
          const tick = (t) => {
            const phase = ((t - start) % 2400) / 2400;
            if (m.getLayer("sites-halo")) {
              m.setPaintProperty("sites-halo", "circle-radius", 9 + phase * 14);
              m.setPaintProperty("sites-halo", "circle-opacity", 0.38 * (1 - phase));
            }
            frame = requestAnimationFrame(tick);
          };
          frame = requestAnimationFrame(tick);
        }

        const extent = floods.features.find((f) => f.properties.layer === "flood_extent")?.properties;
        onLoaded({ events: byLayer("flood_event").features.length, extent });
        setReady(true);
      } catch (err) {
        setError(err);
      }
    });
    return () => { cancelAnimationFrame(frame); m.remove(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stations]);

  useEffect(() => {
    if (ready) map.current.setFilter("sites-selected", ["==", ["get", "site_id"], selected]);
  }, [ready, selected]);

  return (
    <div className="panel panel-glow relative h-[600px] overflow-hidden rounded-2xl">
      <div ref={container} className="h-full w-full" aria-label="Map of the Indus River Basin with river sites and flood history" />
      {!ready && !error && <div className="absolute inset-0 flex items-center justify-center bg-surface-0/60"><Loading label="Loading basin map..." /></div>}
      {error && <div className="absolute inset-x-4 top-4"><ErrorBox error={error} /></div>}
      <div className="panel absolute left-4 top-4 rounded-xl px-4 py-3 text-[12px]">
        <p className="label-caps mb-2">Basin map</p>
        <ul className="space-y-1.5 text-ink-2">
          <li className="flex items-center gap-2"><span className="h-3 w-3 rounded-full border-[3px]" style={{ borderColor: "var(--observed)" }} />Measured site (WAPDA)</li>
          <li className="flex items-center gap-2"><span className="h-3 w-3 rounded-full border-[3px]" style={{ borderColor: "var(--modelled)" }} />Modelled site (GloFAS)</li>
          <li className="flex items-center gap-2"><span className="flex gap-0.5">{Object.values(ALERT_COLORS).map((c) =>
            <span key={c} className="h-2 w-2 rounded-full" style={{ background: c }} />)}</span>Flood event (GDACS alert)</li>
          <li className="flex items-center gap-2"><span className="h-3 w-3 rounded-sm" style={{ background: "var(--flood)", opacity: 0.6 }} />Flood water 2022 (satellite)</li>
          <li className="flex items-center gap-2"><span className="h-[3px] w-3 rounded" style={{ background: RIVER_COLOR }} />Rivers</li>
        </ul>
        <p className="mt-2 text-[11px] text-ink-3">Click a site to inspect it.</p>
      </div>
      <Link to="/flood-map" className="panel absolute bottom-4 left-4 rounded-lg px-3 py-1.5 text-[12.5px] font-medium text-accent hover:text-ink-1">
        Full flood map →
      </Link>
    </div>
  );
}

// ---------------------------------------------------------------- site list
function SiteList({ stations, series, selected, onSelect }) {
  return (
    <section className="panel flex max-h-[600px] flex-col rounded-2xl">
      <header className="flex items-center justify-between border-b border-line px-5 py-4">
        <div>
          <h2 className="text-[15px] font-semibold">River sites</h2>
          <p className="text-[12px] text-ink-3">Latest available flow · last 90 days</p>
        </div>
        <span className="label-caps">{stations.length} sites</span>
      </header>
      <ul className="flex-1 space-y-1.5 overflow-y-auto p-2.5">
        {stations.map((s) => {
          const d = series[s.site_id];
          const values = d?.values || [];
          const last = values.at(-1);
          const weekAgo = values.at(-8);
          const change = last && weekAgo?.value ? (last.value - weekAgo.value) / weekAgo.value : null;
          const stale = s.last_date && daysBetween(s.last_date, todayIso()) > STALE_DAYS;
          const active = s.site_id === selected;
          return (
            <li key={s.site_id}>
              <button type="button" onClick={() => onSelect(s.site_id)} aria-pressed={active}
                      className={`w-full rounded-xl border px-3.5 py-3 text-left transition-colors ${
                        active ? "border-accent/60 bg-accent-soft" : "border-transparent hover:border-line-strong hover:bg-surface-2/60"}`}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-[13.5px] font-semibold text-ink-1">{titleCase(s.site_id)}
                      <span className="ml-1.5 font-normal text-ink-3">{s.river}</span></p>
                    <p className="text-[11.5px] text-ink-3">{variableFor(s)} · {fmtDate(last?.date || s.last_date)}
                      {stale && <span className="ml-1.5 rounded bg-surface-3 px-1.5 py-px text-[10.5px] text-ink-2" title="Measurements published by WAPDA end on this date">historical</span>}
                    </p>
                  </div>
                  <DataTypeBadge type={last?.data_type || s.data_type} />
                </div>
                <div className="mt-2 flex items-end justify-between gap-3">
                  <p className="tabular text-[20px] font-semibold leading-none text-ink-1">
                    {d ? fmtNumber(last?.value) : <span className="inline-block h-5 w-14 animate-pulse rounded bg-surface-3" />}
                    <span className="ml-1 text-[11.5px] font-normal text-ink-3">m³/s</span>
                    {change !== null && (
                      <span className="ml-2 text-[11.5px] font-medium text-ink-2" title="Change from 7 days earlier">
                        {change >= 0 ? "▲" : "▼"} {Math.abs(change * 100).toFixed(0)}% 7d
                      </span>
                    )}
                  </p>
                  <Sparkline values={values.slice(-90).map((v) => v.value)} color={typeColor(s.data_type)}
                             dashed={last?.data_type === "modelled_operational"} width={104} />
                </div>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

// ---------------------------------------------------------------- selected site
function SiteDetail({ station, series, model }) {
  const c = useColors();
  const forecast = useApi(() => (station.has_forecast_model ? api.forecast(station.site_id) : Promise.resolve(null)), [station.site_id]);
  const f = forecast.data;

  const traces = useMemo(() => {
    if (!series?.values) return [];
    const t = splitByType(series.values).map((seg) => ({
      x: seg.x, y: seg.y, type: "scatter", mode: "lines", line: { color: c.series1, width: 2, dash: dashFor(seg.type) },
      fill: "tozeroy", fillcolor: "rgba(57,135,229,0.08)",
      name: TYPE_LABELS[seg.type] || "Flow", hovertemplate: "%{y:,.0f} m³/s<extra></extra>",
    }));
    if (f) {
      t.push({ x: [f.based_on_date, f.issued_for_date], y: [f.persistence_m3s, f.predicted_m3s], type: "scatter", mode: "lines+markers",
               line: { color: c.series2, width: 2, dash: "dot" }, marker: { size: [0, 11], symbol: "diamond", color: c.series2,
               line: { color: c.surface, width: 2 } }, name: `Next-day forecast (${ALGORITHM_NAMES[f.model.algorithm]})`,
               hovertemplate: "%{y:,.0f} m³/s<extra>Forecast</extra>" });
    }
    return t;
  }, [series, f, c]);

  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_380px]">
      <Card glow title={`${station.name}`}
            subtitle={`${titleCase(variableFor(station))} · last 180 days of available data${station.data_type === "observed_gauge" ? " · measured by WAPDA" : " · GloFAS model output"}`}
            action={<DataTypeBadge type={series?.values?.at(-1)?.data_type || station.data_type} />}>
        {!series ? <Loading /> : series.error ? <ErrorBox error={series.error} /> : (
          <Chart data={traces} height={300} label={`${station.name} flow`}
                 layout={{ yaxis: { title: "m³/s", rangemode: "tozero" }, xaxis: { type: "date" },
                           annotations: f ? [{ x: f.issued_for_date, y: f.predicted_m3s, text: `Forecast ${fmtNumber(f.predicted_m3s)}`,
                             showarrow: true, arrowhead: 0, arrowcolor: c.series2, ax: -50, ay: -36,
                             font: { color: c.ink1, size: 11.5 }, bgcolor: c.surface2, bordercolor: c.borderStrong, borderpad: 4 }] : [] }} />
        )}
      </Card>

      <Card glow title="Next-day forecast" subtitle={station.has_forecast_model ? "From the production model" : undefined}
            action={f && <DataTypeBadge type={f.input_data_type} />}>
        {!station.has_forecast_model ? (
          <div className="space-y-3 text-[13px] text-ink-2">
            <p>No forecast model for <strong className="text-ink-1">{titleCase(station.site_id)}</strong>. This site provides
              {station.data_type === "observed_gauge" ? " measured data " : " model data "} for monitoring and anomaly detection.</p>
            <p className="text-ink-3">Forecast models exist for Kalabagh, Sukkur and Tarbela.</p>
          </div>
        ) : forecast.loading ? <Loading /> : forecast.error ? <ErrorBox error={forecast.error} /> : f && (
          <div className="space-y-4">
            <div>
              <p className="label-caps">Predicted flow · {fmtDate(f.issued_for_date)}</p>
              <p className="tabular mt-1 text-[38px] font-semibold leading-none text-ink-1">{fmtNumber(f.predicted_m3s)}
                <span className="ml-1.5 text-[15px] font-normal text-ink-3">m³/s</span></p>
            </div>
            <dl className="grid grid-cols-2 gap-3 text-[12.5px]">
              {[["Today", `${fmtNumber(f.persistence_m3s)} m³/s`, fmtDate(f.based_on_date)],
                ["Change", `${f.predicted_m3s >= f.persistence_m3s ? "+" : ""}${fmtNumber(f.predicted_m3s - f.persistence_m3s)} m³/s`, "vs today"],
                ["Actual", f.actual_m3s !== null ? `${fmtNumber(f.actual_m3s)} m³/s` : "not yet known", f.actual_m3s !== null ? `error ${fmtNumber(f.predicted_m3s - f.actual_m3s)}` : ""],
                ["Model skill", model ? fmtPercent(model.metrics_test.rmse_skill_vs_persistence) : "-", "vs persistence, test"],
              ].map(([k, v, sub]) => (
                <div key={k} className="rounded-lg border border-line bg-surface-2/60 px-3 py-2">
                  <dt className="label-caps">{k}</dt>
                  <dd className="tabular mt-0.5 text-[14px] font-medium text-ink-1">{v}</dd>
                  {sub && <dd className="text-[11px] text-ink-3">{sub}</dd>}
                </div>
              ))}
            </dl>
            <p className="text-[11.5px] text-ink-3">
              {ALGORITHM_NAMES[f.model.algorithm]} · version {f.model.model_version} · starts from {TYPE_LABELS[f.input_data_type] || f.input_data_type}.
              {f.within_training_period && " The model saw this date while training."}
            </p>
            <Link to="/forecasting" className="inline-block text-[12.5px] font-medium text-accent hover:text-ink-1">Open AI Forecasting →</Link>
          </div>
        )}
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- bottom cards
function SkillCard({ models }) {
  const rows = (models.data || []).filter((m) => m.selected);
  const max = Math.max(0.01, ...rows.map((m) => m.metrics_test?.rmse_skill_vs_persistence || 0));
  return (
    <Card title="Forecast skill" subtitle='RMSE better than "tomorrow = today", test years'
          action={<Link to="/models" className="text-[12.5px] font-medium text-accent hover:text-ink-1">Models →</Link>}>
      <ErrorBox error={models.error} />
      {models.loading ? <Loading /> : (
        <ul className="space-y-4">
          {rows.map((m) => {
            const skill = m.metrics_test?.rmse_skill_vs_persistence || 0;
            return (
              <li key={m.model_id}>
                <div className="flex items-baseline justify-between text-[12.5px]">
                  <span className="font-medium text-ink-1">{titleCase(m.site_id)}
                    <span className="ml-1.5 font-normal text-ink-3">{ALGORITHM_NAMES[m.algorithm]}</span></span>
                  <span className="tabular font-semibold text-ink-1">{fmtPercent(skill)}</span>
                </div>
                <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-surface-3">
                  <div className="h-full rounded-full" style={{ width: `${Math.max(2, (skill / max) * 100)}%`,
                       background: "linear-gradient(90deg, var(--series-1), #22d3ee)" }} />
                </div>
                <p className="mt-1 text-[11px] text-ink-3">{m.target_data_type === "observed_gauge" ? "Measured target (WAPDA)" : "GloFAS reanalysis target"} · NSE {m.metrics_test?.nse?.toFixed(3)}</p>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

function MonitoringCard({ monitoring }) {
  const d = monitoring.data;
  const perf = (d?.model_performance.checks || []).filter((c) => c.window_days === 30);
  return (
    <Card title="Monitoring" subtitle="Runs with every pipeline refresh"
          action={<Link to="/data" className="text-[12.5px] font-medium text-accent hover:text-ink-1">Details →</Link>}>
      <ErrorBox error={monitoring.error} />
      {monitoring.loading ? <Loading /> : d && (
        <div className="space-y-4 text-[12.5px]">
          <div className="grid grid-cols-2 gap-3">
            <div className="rounded-lg border border-line bg-surface-2/60 px-3 py-2">
              <p className="label-caps">Data quality</p>
              <div className="mt-1"><StatusPill status={d.data_quality.overall} /></div>
            </div>
            <div className="rounded-lg border border-line bg-surface-2/60 px-3 py-2">
              <p className="label-caps">Model performance</p>
              <div className="mt-1"><StatusPill status={d.model_performance.overall} /></div>
            </div>
          </div>
          <div>
            <p className="label-caps mb-1.5">Live skill, last 30 days</p>
            <ul className="space-y-1.5">
              {perf.map((c) => (
                <li key={c.site_id} className="flex items-center justify-between gap-2">
                  <span className="text-ink-1">{titleCase(c.site_id)}</span>
                  <span className="flex items-center gap-3">
                    <span className="tabular text-ink-2">{c.skill_vs_persistence !== null ? fmtPercent(c.skill_vs_persistence) : "-"}</span>
                    <StatusPill status={c.status} />
                  </span>
                </li>
              ))}
              {perf.length === 0 && <li className="text-ink-3">No scored forecasts yet.</li>}
            </ul>
          </div>
          <p className="text-[11px] text-ink-3">Checked {fmtDateTime(d.data_quality.checked_at)}</p>
        </div>
      )}
    </Card>
  );
}

// Consecutive days with the same site + method + flag become one alert ("28 Feb - 4 Mar, 5 days").
function groupRuns(list) {
  const sorted = list.slice().sort((a, b) => `${a.site_id}${a.method}${a.flag}${a.date}`.localeCompare(`${b.site_id}${b.method}${b.flag}${b.date}`));
  const runs = [];
  sorted.forEach((a) => {
    const prev = runs.at(-1);
    if (prev && prev.site_id === a.site_id && prev.method === a.method && prev.flag === a.flag
        && daysBetween(prev.end, a.date) === 1) {
      prev.end = a.date; prev.days += 1; prev.in_flood_event ||= a.in_flood_event;
      prev.peak = Math.max(prev.peak ?? -Infinity, a.value ?? -Infinity);
    } else {
      runs.push({ ...a, start: a.date, end: a.date, days: 1, peak: a.value });
    }
  });
  return runs.sort((a, b) => (a.end < b.end ? 1 : -1));
}

function AlertFeed({ anomalies }) {
  const items = useMemo(() => groupRuns(anomalies.data?.anomalies || []).slice(0, 7), [anomalies.data]);
  return (
    <Card title="Alert feed" subtitle="Most recent unusual days"
          action={<Link to="/overview" className="text-[12.5px] font-medium text-accent hover:text-ink-1">All →</Link>}>
      <ErrorBox error={anomalies.error} />
      {anomalies.loading ? <Loading /> : (
        <ol className="relative space-y-3 border-l border-line-strong pl-4">
          {items.map((a) => (
            <li key={`${a.site_id}-${a.start}-${a.method}-${a.flag}`} className="relative">
              <span className="absolute -left-[21px] top-1 h-2.5 w-2.5 rounded-full border-2 border-surface-1"
                    style={{ background: a.method === "isolation_forest" ? "var(--satellite)" : "var(--warn)" }} aria-hidden="true" />
              <p className="text-[12.5px] text-ink-1"><span className="font-semibold">{titleCase(a.site_id)}</span>
                <span className="ml-1.5 text-ink-3">{a.days > 1 ? `${fmtDate(a.start)} - ${fmtDate(a.end)} · ${a.days} days` : fmtDate(a.start)}</span></p>
              <p className="text-[11.5px] text-ink-2">
                {a.method === "isolation_forest" ? "Isolation Forest" : `Rule: ${titleCase(a.flag)}`}
                {a.in_flood_event ? " · inside a flood event" : ""}
                {Number.isFinite(a.peak) ? ` · ${a.days > 1 ? "up to " : ""}${fmtNumber(a.peak)} m³/s` : ""}
              </p>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

function ActivityCard({ history, pipeline }) {
  // Times come with different UTC offsets, so compare them as dates, not as text.
  const events = (history.data || []).slice().sort((a, b) => new Date(b.time) - new Date(a.time)).slice(0, 6);
  return (
    <Card title="Pipeline activity" subtitle={pipeline.data ? `Model version ${pipeline.data.latest_model_version}` : "Data refresh steps"}
          action={<Link to="/models" className="text-[12.5px] font-medium text-accent hover:text-ink-1">MLOps →</Link>}>
      <ErrorBox error={history.error} />
      {history.loading ? <Loading /> : (
        <ol className="space-y-3">
          {events.map((e) => (
            <li key={`${e.time}-${e.step}`} className="flex gap-3">
              <span className="mt-1 h-2 w-2 shrink-0 rounded-full bg-ok" aria-hidden="true" />
              <div className="min-w-0">
                <p className="text-[12.5px] text-ink-1">{e.step}</p>
                <p className="truncate text-[11px] text-ink-3" title={e.detail}>{fmtDateTime(e.time)} · {e.detail}</p>
              </div>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}
