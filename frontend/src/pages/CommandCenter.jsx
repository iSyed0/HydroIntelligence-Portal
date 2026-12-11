// Command Center - "Tactical HUD" layout.
// A full-screen basin map with floating, collapsible glass panels:
//   top bar      logo, PKT clock, system status, Briefing, Focus mode (Ctrl + \)
//   left rail    navigation + map layer switches; collapses to an icon dock
//   KPI strip    six headline numbers; rolls up with the ^ tab
//   right drawer "Telemetry": every river site with latest flow and a 90-day sparkline.
//                Clicking a site (on the map or in the list) flies the map to it and expands
//                its card with the next-day forecast and a hydrograph. Several cards can stay open.
//   briefing     forecast skill, monitoring, alert feed, pipeline activity
// When panels open or close the map padding changes, so the basin re-centres in the visible area.
// "Latest" always means latest AVAILABLE data; every value shows its date and data type.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, NavLink } from "react-router-dom";
import { api } from "../api";
import { useApi } from "../useApi";
import Chart, { readColors, useColors } from "../components/Chart.jsx";
import { ApiStatus, Clock, GROUPS, ICONS, Icon, Logo, TOOL_LINKS } from "../components/Layout.jsx";
import { ALERT_COLORS, INDUS_BOUNDS, RIVER_COLOR, BASEMAPS, createMap, mapboxgl, pointerOn, popupContent, setBasemap, setTerrain, styleReady } from "../components/mapStyle.js";
import BasemapPicker, { useBasemap } from "../components/BasemapPicker.jsx";
import { BOUNDARY_DEFAULTS, BOUNDARY_LEVELS, BOUNDARY_NOTE, addBoundaryLayers, bindBoundaryPopup, syncBoundaries } from "../components/boundaries.js";
import { DataTypeBadge, ErrorBox, Loading, Sparkline, StatusPill } from "../components/ui.jsx";
import { ALGORITHM_NAMES, addDays, fmtDate, fmtDateTime, fmtNumber, fmtPercent, titleCase } from "../format";
import { TYPE_LABELS, dashFor, splitByType } from "../series";

const SITE_ORDER = ["kalabagh", "sukkur", "tarbela", "mangla", "nowshera", "marala", "system"];
const STALE_DAYS = 30;
const GAP = 16, BAR_H = 52, RAIL_OPEN = 260, RAIL_CLOSED = 52, DRAWER_W = 360, KPI_H = 82;
const variableFor = (s) => (s.variables.includes("discharge") ? "discharge" : "inflow");
const typeColor = (t) => (t === "observed_gauge" ? "var(--observed)" : "var(--modelled)");
const daysBetween = (a, b) => Math.round((new Date(b) - new Date(a)) / 86_400_000);
const todayIso = () => new Date().toISOString().slice(0, 10);
// "9 Dec" for dates in the current year, "20 Dec 2024" otherwise (so old data never looks current).
const dayMonth = (d) => (d && d.startsWith(todayIso().slice(0, 4)) ? fmtDate(d).replace(/ \d{4}$/, "") : fmtDate(d));
const narrow = () => typeof window !== "undefined" && window.innerWidth < 1024;

const MAP_LAYERS = [
  { id: "measured", label: "Measured sites (WAPDA)", swatch: "ring-observed" },
  { id: "modelled", label: "Modelled sites (GloFAS)", swatch: "ring-modelled" },
  { id: "events", label: "Flood events (GDACS)", swatch: "alerts" },
  { id: "extent", label: "Flood water 2022 (satellite)", swatch: "fill" },
  { id: "rivers", label: "Rivers (HydroSHEDS)", swatch: "line" },
  { id: "catchments", label: "Catchment outlines", swatch: "dash" },
];

export default function CommandCenter() {
  const stations = useApi(api.stations);
  const list = useMemo(() => (stations.data || []).slice()
    .sort((a, b) => SITE_ORDER.indexOf(a.site_id) - SITE_ORDER.indexOf(b.site_id)), [stations.data]);
  if (stations.error) return <div className="p-8"><ErrorBox error={stations.error} /></div>;
  if (!list.length) return <div className="flex h-screen items-center justify-center"><Loading label="Connecting to HydroAI..." /></div>;
  return <Hud stations={list} />;
}

// Last 180 days of flow for every site (one request each), shared by the drawer cards.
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

function Hud({ stations }) {
  const [railOpen, setRailOpen] = useState(() => !narrow());
  const [drawerOpen, setDrawerOpen] = useState(() => !narrow());
  const [kpiOpen, setKpiOpen] = useState(() => !narrow());
  const [focus, setFocus] = useState(false);
  const [briefing, setBriefing] = useState(false);
  const [selected, setSelected] = useState(null);
  const [expanded, setExpanded] = useState(() => new Set());   // cards start closed; click to open
  const [layers, setLayers] = useState(Object.fromEntries(MAP_LAYERS.map((l) => [l.id, l.id !== "catchments"])));
  const [bounds, setBounds] = useState(BOUNDARY_DEFAULTS);
  const [mapInfo, setMapInfo] = useState(null);
  const [stylesOpen, setStylesOpen] = useState(false);
  const style = useBasemap();
  const flyRef = useRef(null);

  const series = useAllSeries(stations);
  const health = useApi(api.health, []);
  const models = useApi(() => api.models(), []);
  const anomalies = useApi(() => api.anomalies({ limit: 5000 }), []);
  const monitoring = useApi(api.monitoring, []);
  const pipeline = useApi(api.pipelineStatus, []);
  const history = useApi(api.pipelineHistory, []);
  const tomorrow = useApi(api.tomorrow, []);
  const selectedModels = (models.data || []).filter((m) => m.selected);

  // Keyboard: Ctrl + \ = focus mode, Esc = close the briefing.
  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "\\") { e.preventDefault(); setFocus((f) => !f); }
      if (e.key === "Escape") { setBriefing(false); setStylesOpen(false); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const showRail = !focus, showDrawer = !focus && drawerOpen, showKpi = !focus && kpiOpen;
  const railW = showRail ? (railOpen ? RAIL_OPEN : RAIL_CLOSED) : 0;
  const top = GAP + BAR_H + 10;
  const padding = useMemo(() => ({
    left: GAP + railW + (railW ? GAP : 0),
    right: showDrawer ? GAP + DRAWER_W + GAP : GAP + 32,
    top: top + (showKpi ? KPI_H + 10 : 0) + 10,
    bottom: 64,
  }), [railW, showDrawer, showKpi, top]);

  // Select a site: fly the map there, open the drawer and expand its card.
  const selectSite = useCallback((siteId, { fromMap = false } = {}) => {
    setSelected(siteId);
    setExpanded((prev) => new Set(prev).add(siteId));
    if (fromMap) { setDrawerOpen(true); setFocus(false); }
    flyRef.current?.(siteId);
    requestAnimationFrame(() => document.getElementById(`site-${siteId}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" }));
  }, []);

  const toggleCard = (siteId) => {
    const opening = !expanded.has(siteId);
    setExpanded((prev) => {
      const next = new Set(prev);
      if (opening) next.add(siteId); else next.delete(siteId);
      return next;
    });
    if (opening) { setSelected(siteId); flyRef.current?.(siteId); }
  };

  return (
    <div className="fixed inset-0 overflow-hidden bg-surface-0">
      <BasinMap stations={stations} padding={padding} layers={layers} bounds={bounds} selected={selected}
                basemap={style.basemap} terrain={style.terrain}
                onSelect={(id) => selectSite(id, { fromMap: true })} onLoaded={setMapInfo} flyRef={flyRef} />

      {/* ---- top bar ---- */}
      <header className="hud-panel absolute flex items-center gap-4 px-3 py-2" style={{ left: GAP, top: GAP, height: BAR_H }}>
        <Link to="/" className="flex items-center gap-2.5 pr-1" aria-label="HydroAI Command Center">
          <Logo size="h-8 w-8" />
          <span className="hidden sm:block">
            <span className="block text-[14.5px] font-semibold leading-tight tracking-tight">Hydro<span className="text-accent">AI</span></span>
            <span className="block text-[10.5px] text-ink-3">Indus Basin Command Center</span>
          </span>
        </Link>
        <span className="hidden h-6 w-px bg-line-strong md:block" aria-hidden="true" />
        <div className="hidden md:block"><Clock /></div>
        <ApiStatus />
        <button type="button" onClick={() => setBriefing(true)}
                className="hidden rounded-full border border-line-strong px-3 py-1.5 text-[12.5px] font-medium text-ink-1 hover:border-accent/60 sm:block">
          Briefing
        </button>
        <button type="button" onClick={() => setFocus((f) => !f)} aria-pressed={focus} title="Focus mode (Ctrl + \)"
                className={`rounded-full border px-3 py-1.5 text-[12.5px] font-medium ${focus ? "border-accent/60 bg-accent-soft text-accent" : "border-line-strong text-ink-1 hover:border-accent/60"}`}>
          {focus ? "Exit focus" : "Focus"}<kbd className="ml-2 hidden font-mono text-[10.5px] text-ink-3 lg:inline">Ctrl+\</kbd>
        </button>
      </header>

      {/* ---- left rail ---- */}
      {showRail && (
        <LeftRail open={railOpen} onToggle={() => setRailOpen((o) => !o)} layers={layers} setLayers={setLayers}
                  bounds={bounds} setBounds={setBounds}
                  style={{ left: GAP, top, bottom: GAP, width: railW }} />
      )}

      {/* ---- KPI strip ---- */}
      {!focus && (
        <div className="absolute transition-all" style={{ left: padding.left, right: showDrawer ? GAP + DRAWER_W + GAP : GAP + 40, top }}>
          {showKpi ? (
            <div className="relative">
              <KpiStrip stations={stations} health={health} models={models} anomalies={anomalies} mapInfo={mapInfo} />
              <button type="button" onClick={() => setKpiOpen(false)} aria-label="Hide summary numbers"
                      className="hud-panel absolute -bottom-3 left-1/2 -translate-x-1/2 rounded-full px-3 py-0.5 text-[11px] text-ink-2 hover:text-ink-1">⌃</button>
            </div>
          ) : (
            <button type="button" onClick={() => setKpiOpen(true)}
                    className="hud-panel mx-auto block rounded-full px-3 py-1 text-[11.5px] font-medium text-ink-2 hover:text-ink-1">
              Show KPIs ⌄
            </button>
          )}
        </div>
      )}

      {/* ---- right drawer ---- */}
      {!focus && (showDrawer ? (
        <aside className="hud-panel absolute flex flex-col" style={{ right: GAP, top: GAP, bottom: 44, width: `min(${DRAWER_W}px, calc(100vw - ${2 * GAP}px))` }}
               aria-label="Telemetry">
          <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
            <div>
              <p className="text-[14.5px] font-semibold">Telemetry <span className="font-normal text-ink-3">({stations.length})</span></p>
              <p className="text-[11.5px] text-ink-3">Latest available flow · 90-day trend</p>
            </div>
            <div className="flex items-center gap-1.5">
              <button type="button" onClick={() => setBriefing(true)} className="rounded-md border border-line-strong px-2 py-1 text-[11.5px] text-ink-1 hover:border-accent/60">Briefing</button>
              <button type="button" onClick={() => setDrawerOpen(false)} aria-label="Collapse telemetry"
                      className="rounded-md px-2 py-1 text-ink-2 hover:bg-surface-2 hover:text-ink-1">›</button>
            </div>
          </header>
          <ul className="flex-1 space-y-2 overflow-y-auto p-2.5">
            {stations.map((s) => (
              <SiteCard key={s.site_id} station={s} series={series[s.site_id]} open={expanded.has(s.site_id)}
                        active={selected === s.site_id} onToggle={() => toggleCard(s.site_id)}
                        model={selectedModels.find((m) => m.site_id === s.site_id)}
                        live={monitoring.data?.model_performance.checks.find((c) => c.site_id === s.site_id && c.window_days === 30)}
                        tomorrow={tomorrow.data} />
            ))}
          </ul>
          <p className="border-t border-line px-4 py-2 text-[10.5px] text-ink-3">Click a site to fly to it. Several cards can stay open.</p>
        </aside>
      ) : (
        <button type="button" onClick={() => setDrawerOpen(true)}
                className="hud-panel vertical-tab absolute right-4 top-1/2 -translate-y-1/2 px-2 py-4 text-[11px] font-semibold uppercase tracking-[0.14em] text-ink-1 hover:text-accent">
          Telemetry ({stations.length})
        </button>
      ))}

      {/* ---- bottom pill: map controls + disclaimer ---- */}
      <div className="hud-panel absolute bottom-4 left-1/2 flex -translate-x-1/2 items-center gap-1 px-1.5 py-1 text-[11.5px]">
        <MapButton label="Zoom out" onClick={() => flyRef.current?.("zoom-out")}>−</MapButton>
        <MapButton label="Zoom in" onClick={() => flyRef.current?.("zoom-in")}>+</MapButton>
        <MapButton label="Whole basin" onClick={() => { setSelected(null); flyRef.current?.("basin"); }}>⌂</MapButton>
        <button type="button" onClick={() => setStylesOpen((o) => !o)} aria-expanded={stylesOpen} title="Map style: dark, streets, terrain, satellite, 3D"
                className={`ml-1 rounded-lg px-2 py-1 text-[11.5px] font-medium ${stylesOpen ? "bg-accent-soft text-accent" : "text-ink-1 hover:bg-surface-3"}`}>
          Map: {BASEMAPS.find((b) => b.id === style.basemap)?.label}{style.terrain ? " · 3D" : ""}
        </button>
        <span className="mx-1.5 hidden h-4 w-px bg-line-strong sm:block" aria-hidden="true" />
        <span className="hidden pr-2 text-ink-3 sm:block">Research prototype · not a flood-warning system</span>
      </div>

      {stylesOpen && (
        <div className="hud-panel absolute bottom-16 left-1/2 w-[min(400px,calc(100vw-32px))] -translate-x-1/2 p-3" role="dialog" aria-label="Map style">
          <div className="mb-2 flex items-center justify-between">
            <p className="label-caps">Map style</p>
            <button type="button" onClick={() => setStylesOpen(false)} aria-label="Close map styles"
                    className="rounded-md px-1.5 text-ink-2 hover:bg-surface-2 hover:text-ink-1">×</button>
          </div>
          <BasemapPicker {...style} />
          <p className="mt-1.5 text-[10.5px] text-ink-3">Basemap © Mapbox © OpenStreetMap; satellite imagery © its providers (see the map credits). Labels in English.</p>
        </div>
      )}

      {briefing && (
        <Briefing onClose={() => setBriefing(false)} models={models} monitoring={monitoring} anomalies={anomalies}
                  history={history} pipeline={pipeline} />
      )}
    </div>
  );
}

function MapButton({ label, onClick, children }) {
  return (
    <button type="button" onClick={onClick} aria-label={label} title={label}
            className="flex h-7 w-7 items-center justify-center rounded-lg text-[15px] text-ink-1 hover:bg-surface-3">{children}</button>
  );
}

// ---------------------------------------------------------------- map
function BasinMap({ stations, padding, layers, bounds, selected, basemap, terrain, onSelect, onLoaded, flyRef }) {
  const container = useRef(null);
  const map = useRef(null);
  const labels = useRef([]);
  const [ready, setReady] = useState(false);
  const [styleKey, setStyleKey] = useState(0);   // goes up after every style (re)load, so the switches are re-applied
  const [error, setError] = useState(null);
  const colors = useRef(readColors()).current;
  const paddingRef = useRef(padding);
  paddingRef.current = padding;
  const initialStyle = useRef({ basemap, terrain }).current;

  useEffect(() => {
    let m, frame, data = null, live = true;

    // Our layers. Added once the data and the style are both ready, and again after every
    // map-style change (a new style removes custom layers).
    const addOverlays = () => {
      if (!data || !styleReady(m) || m.getSource("sites")) return;
      m.addSource("catchments", { type: "geojson", data: data.catchments });
      m.addSource("rivers", { type: "geojson", data: data.rivers });
      m.addSource("flood-extent", { type: "geojson", data: data.extent });
      m.addSource("flood-events", { type: "geojson", data: data.events });
      m.addSource("sites", { type: "geojson", data: data.sites });

      m.addLayer({ id: "catchments", type: "line", source: "catchments",
                   paint: { "line-color": colors.ink3, "line-opacity": 0.6, "line-dasharray": [3, 2],
                            "line-width": ["case", ["==", ["get", "catchment_id"], "indus_basin"], 1.6, 0.9] } });
      m.addLayer({ id: "flood-extent", type: "fill", source: "flood-extent", paint: { "fill-color": colors.flood, "fill-opacity": 0.38 } });
      addBoundaryLayers(m, "flood-extent");   // administrative boundaries sit under flood water, rivers and sites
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
                   paint: { "circle-radius": 16, "circle-color": "rgba(0,0,0,0)", "circle-stroke-width": 2, "circle-stroke-color": colors.accent } });
      m.addLayer({ id: "sites", type: "circle", source: "sites",
                   paint: { "circle-radius": 6.5, "circle-color": "#060b16", "circle-stroke-width": 3.5, "circle-stroke-color": siteColor } });
      setStyleKey((k) => k + 1);
    };

    try {
      m = createMap({ container: container.current, bounds: INDUS_BOUNDS, fitBoundsOptions: { padding: paddingRef.current },
                      basemap: initialStyle.basemap, terrain: initialStyle.terrain, onStyle: addOverlays });
    } catch (err) {
      setError(err);
      return undefined;
    }
    map.current = m;
    m.on("error", (e) => console.error("Map error:", e.error?.message || e));

    // Camera commands used by the panels.
    flyRef.current = (target) => {
      if (target === "zoom-in") return m.zoomIn();
      if (target === "zoom-out") return m.zoomOut();
      if (target === "basin") return m.fitBounds(INDUS_BOUNDS, { padding: paddingRef.current, duration: 900 });
      const s = stations.find((x) => x.site_id === target);
      if (s?.latitude != null) m.flyTo({ center: [s.longitude, s.latitude], zoom: 7.4, speed: 1.3, essential: true });
    };

    Promise.all([api.floodMaps(), api.catchments(), api.rivers({ min_upland_km2: 5000 })])
      .then(([floods, catchments, rivers]) => {
        if (!live) return;
        const byLayer = (layer) => ({ type: "FeatureCollection", features: floods.features.filter((f) => f.properties.layer === layer) });
        const sites = { type: "FeatureCollection", features: stations.filter((s) => s.latitude !== null).map((s) => ({
          type: "Feature", geometry: { type: "Point", coordinates: [s.longitude, s.latitude] }, properties: s })) };
        data = { catchments, rivers, sites, extent: byLayer("flood_extent"), events: byLayer("flood_event") };
        addOverlays();

        // Site names as small HTML labels (they survive style changes and stay crisp).
        labels.current = sites.features.map((f) => {
          const el = document.createElement("div");
          el.textContent = f.properties.site_id.toUpperCase();
          const above = f.properties.site_id === "tarbela";   // Tarbela and Nowshera are close: put one label above
          el.style.cssText = "font:600 10px/1 Inter,Segoe UI,sans-serif;letter-spacing:.08em;color:#e8eef8;"
            + `text-shadow:0 0 3px #060b16,0 0 6px #060b16;pointer-events:none;${above ? "margin-bottom" : "margin-top"}:16px`;
          new mapboxgl.Marker({ element: el, anchor: above ? "bottom" : "top" }).setLngLat(f.geometry.coordinates).addTo(m);
          return { el, type: f.properties.data_type };
        });

        // Click handlers are kept by the map across style changes, so they are registered once.
        m.on("click", "sites", (e) => onSelect(e.features[0].properties.site_id));
        pointerOn(m, "sites");
        m.on("click", "flood-events", (e) => {
          const p = e.features[0].properties;
          new mapboxgl.Popup({ maxWidth: "280px" }).setLngLat(e.lngLat).setDOMContent(popupContent(p.name || "Flood event", [
            ["Dates", `${fmtDate(p.start_date)} - ${fmtDate(p.end_date)}`], ["GDACS alert", p.alert_level], ["Severity", p.severity_text]],
            p.report_url)).addTo(m);
        });
        pointerOn(m, "flood-events");
        bindBoundaryPopup(m);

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

        onLoaded({ events: data.events.features.length, extent: data.extent.features[0]?.properties });
        setReady(true);
      })
      .catch((err) => live && setError(err));
    return () => { live = false; cancelAnimationFrame(frame); flyRef.current = null; m.remove(); map.current = null; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stations]);

  // Map style and 3D terrain (choices from the style picker).
  useEffect(() => { if (map.current) setBasemap(map.current, basemap); }, [basemap]);
  useEffect(() => { if (map.current) setTerrain(map.current, terrain); }, [terrain]);

  // Re-centre the basin in the visible area whenever panels open or close.
  useEffect(() => {
    if (ready) map.current.easeTo({ padding, duration: 450 });
  }, [ready, padding]);

  // Administrative boundary switches (data is fetched on demand).
  useEffect(() => {
    if (!ready || !map.current?.getLayer("b-national-line")) return undefined;
    return syncBoundaries(map.current, bounds, setError);
  }, [ready, bounds, styleKey]);

  // Layer switches.
  useEffect(() => {
    const m = map.current;
    if (!ready || !m?.getLayer("sites")) return;
    const vis = (on) => (on ? "visible" : "none");
    m.setLayoutProperty("flood-events", "visibility", vis(layers.events));
    m.setLayoutProperty("flood-extent", "visibility", vis(layers.extent));
    m.setLayoutProperty("rivers", "visibility", vis(layers.rivers));
    m.setLayoutProperty("rivers-glow", "visibility", vis(layers.rivers));
    m.setLayoutProperty("catchments", "visibility", vis(layers.catchments));
    const types = [...(layers.measured ? ["observed_gauge"] : []), ...(layers.modelled ? ["modelled_reanalysis"] : [])];
    const typeFilter = ["in", ["get", "data_type"], ["literal", types]];
    m.setFilter("sites", typeFilter);
    m.setFilter("sites-halo", typeFilter);
    m.setFilter("sites-selected", ["all", typeFilter, ["==", ["get", "site_id"], selected || ""]]);
    labels.current.forEach(({ el, type }) => { el.style.display = types.includes(type) ? "" : "none"; });
  }, [ready, layers, selected, styleKey]);

  return (
    <div className="absolute inset-0">
      <div ref={container} className="h-full w-full" aria-label="Map of the Indus River Basin with river sites and flood history" />
      {!ready && !error && <div className="absolute inset-0 flex items-center justify-center bg-surface-0/60"><Loading label="Loading basin map..." /></div>}
      {error && <div className="absolute left-1/2 top-24 w-[min(560px,90vw)] -translate-x-1/2"><ErrorBox error={error} /></div>}
    </div>
  );
}

// ---------------------------------------------------------------- left rail
function Swatch({ kind }) {
  if (kind === "ring-observed") return <span className="h-3 w-3 rounded-full border-[3px]" style={{ borderColor: "var(--observed)" }} />;
  if (kind === "ring-modelled") return <span className="h-3 w-3 rounded-full border-[3px]" style={{ borderColor: "var(--modelled)" }} />;
  if (kind === "fill") return <span className="h-3 w-3 rounded-sm" style={{ background: "var(--flood)", opacity: 0.7 }} />;
  if (kind === "line") return <span className="h-[3px] w-3.5 rounded" style={{ background: RIVER_COLOR }} />;
  if (kind === "dash") return <span className="w-3.5 border-t-2 border-dashed" style={{ borderColor: "var(--ink-3)" }} />;
  return <span className="flex gap-0.5">{Object.values(ALERT_COLORS).map((c) => <span key={c} className="h-2 w-2 rounded-full" style={{ background: c }} />)}</span>;
}

function LeftRail({ open, onToggle, layers, setLayers, bounds, setBounds, style }) {
  return (
    <nav className="hud-panel absolute flex flex-col overflow-hidden transition-[width] duration-300" style={style} aria-label="Main">
      <div className="flex-1 overflow-y-auto overflow-x-hidden px-2 py-3">
        {GROUPS.map((group) => (
          <div key={group.title} className="mb-3">
            {open && <p className="label-caps px-2.5 pb-1">{group.title}</p>}
            {group.pages.map((page) => (
              <NavLink key={page.to} to={page.to} end={page.to === "/"} title={open ? undefined : page.label}
                       className={({ isActive }) => `flex items-center gap-2.5 rounded-lg py-2 text-[13px] font-medium ${open ? "px-2.5" : "justify-center px-0"} ${
                         isActive ? "bg-accent-soft text-ink-1" : "text-ink-2 hover:bg-surface-2 hover:text-ink-1"}`}>
                {({ isActive }) => (<>
                  <span className={isActive ? "text-accent" : ""}><Icon path={page.icon} /></span>
                  {open && <span className="truncate">{page.label}</span>}
                </>)}
              </NavLink>
            ))}
          </div>
        ))}

        {open && (
          <div className="mt-1 border-t border-line pt-3">
            <p className="label-caps px-2.5 pb-1.5">Map layers</p>
            {MAP_LAYERS.map((l) => (
              <label key={l.id} className="flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[12.5px] text-ink-1 hover:bg-surface-2">
                <input type="checkbox" checked={layers[l.id]} className="h-3.5 w-3.5 accent-cyan-400"
                       onChange={(e) => setLayers((prev) => ({ ...prev, [l.id]: e.target.checked }))} />
                <span className="flex w-5 justify-center"><Swatch kind={l.swatch} /></span>
                <span className="truncate">{l.label}</span>
              </label>
            ))}
            <p className="px-2.5 pt-1.5 text-[10.5px] leading-snug text-ink-3">Rings = river sites. Solid dots = GDACS flood events, coloured by GDACS alert level.</p>
          </div>
        )}

        {open && (
          <div className="mt-3 border-t border-line pt-3">
            <p className="label-caps px-2.5 pb-1.5">Boundaries</p>
            {BOUNDARY_LEVELS.map((l) => (
              <label key={l.id} className="flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[12.5px] text-ink-1 hover:bg-surface-2">
                <input type="checkbox" checked={bounds[l.id]} className="h-3.5 w-3.5 accent-cyan-400"
                       onChange={(e) => setBounds((prev) => ({ ...prev, [l.id]: e.target.checked }))} />
                <span className="flex w-5 justify-center"><span className="w-3.5 border-t-2" style={{ borderColor: l.line, borderStyle: l.dash ? "dashed" : "solid" }} /></span>
                <span className="flex-1 truncate">{l.label}</span>
                {l.minzoom > 0 && <span className="text-[10px] text-ink-3" title="Visible from this zoom level">zoom {l.minzoom}+</span>}
              </label>
            ))}
            <p className="px-2.5 pt-1.5 text-[10.5px] leading-snug text-ink-3">{BOUNDARY_NOTE}</p>
          </div>
        )}

        {open && (
          <div className="mt-3 border-t border-line pt-3">
            <p className="label-caps px-2.5 pb-1">Tools</p>
            {TOOL_LINKS.map((t) => (
              <a key={t.label} href={t.href} target="_blank" rel="noopener noreferrer" title={t.note}
                 className="flex items-center justify-between rounded-lg px-2.5 py-1.5 text-[12.5px] text-ink-2 hover:bg-surface-2 hover:text-ink-1">
                {t.label}<Icon path={ICONS.external} className="h-3.5 w-3.5 text-ink-3" />
              </a>
            ))}
          </div>
        )}
      </div>
      <button type="button" onClick={onToggle} aria-label={open ? "Collapse menu" : "Expand menu"}
              className="border-t border-line py-2 text-[13px] text-ink-2 hover:bg-surface-2 hover:text-ink-1">
        {open ? "‹ Collapse" : "›"}
      </button>
    </nav>
  );
}

// ---------------------------------------------------------------- KPI strip
function Kpi({ label, value, unit, detail, loading, tip }) {
  return (
    <div className="hud-panel min-w-0 px-3.5 py-2.5" title={tip}>
      <p className="label-caps truncate">{label}</p>
      {loading ? <div className="mt-1.5 h-6 w-16 animate-pulse rounded bg-surface-3" /> : (
        <p className="tabular mt-0.5 truncate text-[21px] font-semibold leading-tight text-ink-1">
          {value ?? "-"}{unit && <span className="ml-1 text-[11.5px] font-normal text-ink-3">{unit}</span>}
        </p>
      )}
      <p className="truncate text-[10.5px] text-ink-3" title={detail}>{detail}</p>
    </div>
  );
}

// Six headline numbers. Each one states the period or date it covers, so the strip, the site cards
// and the briefing all tell the same story (no "best of" figures, no undated totals).
function KpiStrip({ stations, health, models, anomalies, mapInfo }) {
  const measured = stations.filter((s) => s.data_type === "observed_gauge");
  const modelled = stations.filter((s) => s.data_type !== "observed_gauge");
  const lastOf = (list) => list.map((s) => s.last_date).filter(Boolean).sort().at(-1);
  const skills = (models.data || []).filter((m) => m.selected).map((m) => m.metrics_test?.rmse_skill_vs_persistence).filter((v) => v != null);
  const dates = health.data?.data_last_date || {};
  const a = anomalies.data?.anomalies || [];
  const years = a.length ? `${a.map((x) => x.date).sort()[0].slice(0, 4)}-${a.map((x) => x.date).sort().at(-1).slice(0, 4)}` : "";
  return (
    <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-6" style={{ minHeight: KPI_H }}>
      <Kpi label="Data as of" loading={health.loading} value={dates.glofas_discharge && dayMonth(dates.glofas_discharge)}
           detail={dates.era5_weather && `weather ${dayMonth(dates.era5_weather)}`}
           tip={dates.era5_weather && `Newest data: GloFAS river flow ${fmtDate(dates.glofas_discharge)}; ERA5 weather ${fmtDate(dates.era5_weather)}; `
             + `WAPDA measurements end ${fmtDate(dates.wapda_observed)} (no newer data published).`} />
      <Kpi label="River sites" value={stations.length}
           detail={`${modelled.length} live · ${measured.length} to ${lastOf(measured)?.slice(0, 4)}`}
           tip={`${modelled.length} modelled sites (GloFAS) up to ${fmtDate(lastOf(modelled))}; ${measured.length} measured sites (WAPDA) up to ${fmtDate(lastOf(measured))}.`} />
      <Kpi label="Models" loading={health.loading} value={health.data && Object.keys(health.data.models).length} detail="next-day flow"
           tip={health.data && `Next-day flow models for ${Object.keys(health.data.models).map(titleCase).join(", ")}.`} />
      <Kpi label="Model skill" loading={models.loading}
           value={skills.length ? `${fmtPercent(Math.min(...skills), 0).replace("%", "")}–${fmtPercent(Math.max(...skills), 0).slice(1, -1)}` : null} unit="%"
           detail="test years" tip={'Range over all 3 models: how much lower the error is than "tomorrow = today" on years never used for training. Live skill is in each site card and the Briefing.'} />
      <Kpi label="Anomalies" loading={anomalies.loading} value={anomalies.data && fmtNumber(anomalies.data.count)}
           detail={years && `flags ${years}`}
           tip="Unusual days flagged by Isolation Forest and cleaning rules, all sites, whole record. A history, not current alerts." />
      <Kpi label="Floods" loading={!mapInfo} value={mapInfo?.events} detail="GDACS 1997-2025" tip="Recorded flood events in Pakistan (GDACS), 1997-2025." />
    </div>
  );
}

// ---------------------------------------------------------------- telemetry card
function SiteCard({ station: s, series, open, active, onToggle, model, live, tomorrow }) {
  const next = tomorrow?.sites.find((x) => x.site_id === s.site_id);
  const values = series?.values || [];
  const last = values.at(-1);
  const weekAgo = values.at(-8);
  const change = last && weekAgo?.value ? (last.value - weekAgo.value) / weekAgo.value : null;
  const stale = s.last_date && daysBetween(s.last_date, todayIso()) > STALE_DAYS;
  return (
    <li id={`site-${s.site_id}`}
        className={`rounded-xl border transition-colors ${active ? "border-accent/60 bg-accent-soft" : open ? "border-line-strong bg-surface-2/50" : "border-transparent hover:border-line-strong hover:bg-surface-2/50"}`}>
      <button type="button" onClick={onToggle} aria-expanded={open} className="w-full px-3.5 py-3 text-left">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="truncate text-[13.5px] font-semibold text-ink-1">{titleCase(s.site_id)}
              <span className="ml-1.5 font-normal text-ink-3">{s.river}</span></p>
            <p className="text-[11px] text-ink-3">{variableFor(s)} · {fmtDate(last?.date || s.last_date)}
              {stale && <span className="ml-1.5 rounded bg-surface-3 px-1.5 py-px text-[10px] text-ink-2" title="Measurements published by WAPDA end on this date">historical</span>}
            </p>
          </div>
          <div className="flex items-center gap-1.5">
            <DataTypeBadge type={last?.data_type || s.data_type} />
            <span className={`text-ink-3 transition-transform ${open ? "rotate-90" : ""}`} aria-hidden="true">›</span>
          </div>
        </div>
        <div className="mt-2 flex items-end justify-between gap-3">
          <p className="tabular text-[19px] font-semibold leading-none text-ink-1">
            {series ? fmtNumber(last?.value) : <span className="inline-block h-5 w-14 animate-pulse rounded bg-surface-3" />}
            <span className="ml-1 text-[11px] font-normal text-ink-3">m³/s</span>
            {change !== null && (
              <span className="ml-2 text-[11px] font-medium text-ink-2" title="Change from 7 days earlier">
                {change >= 0 ? "▲" : "▼"} {Math.abs(change * 100).toFixed(0)}% 7d
              </span>
            )}
          </p>
          <Sparkline values={values.slice(-90).map((v) => v.value)} color={typeColor(s.data_type)}
                     dashed={last?.data_type === "modelled_operational"} width={100} />
        </div>
        {next && (
          <p className="mt-2 flex items-center gap-1.5 text-[11.5px] text-ink-2" title="HydroAI forecast (modelled). Open the card for how it was made.">
            <span className="h-2 w-2 rotate-45" style={{ background: "var(--series-2)" }} aria-hidden="true" />
            Tomorrow, {dayMonth(next.issued_for_date)}: <span className="tabular font-semibold text-ink-1">{fmtNumber(next.predicted_m3s)}</span> m³/s
            <span className="text-ink-3">forecast</span>
          </p>
        )}
      </button>
      {open && <SiteDetail station={s} series={series} model={model} live={live} tomorrow={tomorrow} next={next} />}
    </li>
  );
}

function Tiles({ items }) {
  return (
    <div className="grid grid-cols-3 gap-2 text-[11.5px]">
      {items.map(([k, v, sub, tip]) => (
        <div key={k} className="min-w-0 rounded-lg border border-line bg-surface-1/70 px-2.5 py-1.5" title={tip}>
          <p className="label-caps truncate">{k}</p>
          <p className="tabular text-[15px] font-semibold text-ink-1">{v}</p>
          <p className="truncate text-[10px] text-ink-3">{sub}</p>
        </div>
      ))}
    </div>
  );
}

const signed = (v) => `${v >= 0 ? "+" : ""}${fmtNumber(v)}`;

// Expanded site card.
// 1. Tomorrow (Kalabagh, Sukkur): HydroAI's live forecast, stepped day by day from the last real
//    GloFAS flow with ERA5 + ECMWF forecast weather; GloFAS's own forecast beside it; backtest score.
// 2. Check: the newest forecast that can already be compared with an actual value (ERA5 weather ends
//    ~5 days back; WAPDA measurements end Dec 2024).
function SiteDetail({ station, series, model, live, tomorrow, next }) {
  const c = useColors();
  const forecast = useApi(() => (station.has_forecast_model ? api.forecast(station.site_id) : Promise.resolve(null)), [station.site_id]);
  const f = forecast.data;
  const actual = f && series?.values?.find((v) => v.date === f.issued_for_date);
  const latest = series?.values?.at(-1)?.date;
  const track = tomorrow?.track_record?.[station.site_id];
  const w = tomorrow?.weather_inputs;

  const traces = useMemo(() => {
    if (!series?.values) return [];
    const t = splitByType(series.values).map((seg) => ({
      x: seg.x, y: seg.y, type: "scatter", mode: "lines", line: { color: c.series1, width: 1.8, dash: dashFor(seg.type) },
      fill: "tozeroy", fillcolor: "rgba(57,135,229,0.10)", name: TYPE_LABELS[seg.type] || "Flow",
      hovertemplate: "%{x|%d %b %Y}: %{y:,.0f} m³/s<extra></extra>",
    }));
    if (next) {
      const gl = next.steps.filter((s) => s.glofas_forecast_m3s != null);
      if (gl.length) t.push({ x: gl.map((s) => s.date), y: gl.map((s) => s.glofas_forecast_m3s), type: "scatter", mode: "lines+markers",
                              line: { color: c.ink2, width: 1.5, dash: "dash" }, marker: { size: 5, color: c.ink2 },
                              name: "GloFAS forecast", hovertemplate: "%{x|%d %b}: %{y:,.0f} m³/s<extra>GloFAS forecast</extra>" });
      t.push({ x: [next.based_on_flow_date, ...next.steps.map((s) => s.date)], y: [next.based_on_flow_m3s, ...next.steps.map((s) => s.predicted_m3s)],
               type: "scatter", mode: "lines+markers", line: { color: c.series2, width: 2, dash: "dot" },
               marker: { size: [0, ...next.steps.map((_, i) => (i === next.steps.length - 1 ? 10 : 5))], symbol: "diamond", color: c.series2 },
               name: "HydroAI forecast", hovertemplate: "%{x|%d %b}: %{y:,.0f} m³/s<extra>HydroAI forecast</extra>" });
    } else if (f) {
      t.push({ x: [f.based_on_date, f.issued_for_date], y: [f.persistence_m3s, f.predicted_m3s], type: "scatter", mode: "lines+markers",
               line: { color: c.series2, width: 2, dash: "dot" }, marker: { size: [0, 9], symbol: "diamond", color: c.series2 },
               name: "HydroAI forecast", hovertemplate: "%{x|%d %b %Y}: %{y:,.0f} m³/s<extra>HydroAI forecast</extra>" });
    }
    return t;
  }, [series, f, next, c]);

  return (
    <div className="space-y-3 border-t border-line px-3.5 pb-3.5 pt-3">
      {next ? (
        <section className="space-y-2" aria-label="Forecast for tomorrow">
          <p className="flex items-center justify-between">
            <span className="label-caps text-ink-2">Tomorrow · {dayMonth(next.issued_for_date)}</span>
            <span className="rounded-full border border-line-strong px-2 py-px text-[10px] text-ink-3">forecast</span>
          </p>
          <Tiles items={[
            ["HydroAI", fmtNumber(next.predicted_m3s), `${signed(next.predicted_m3s - next.based_on_flow_m3s)} vs ${dayMonth(next.based_on_flow_date)}`,
             `HydroAI forecast for ${fmtDate(next.issued_for_date)} (m³/s), ${next.lead_days} day steps from the last real flow on ${fmtDate(next.based_on_flow_date)} (${fmtNumber(next.based_on_flow_m3s)} m³/s).`],
            ["GloFAS", next.glofas_forecast_m3s != null ? fmtNumber(next.glofas_forecast_m3s) : "-", "own forecast",
             "Copernicus GloFAS's own forecast for the same day. An independent comparison: it is not an input to HydroAI."],
            ["Backtest", next.backtest ? fmtPercent(next.backtest.skill_vs_persistence, 0) : "-", `${next.lead_days} d ahead, best case`,
             next.backtest ? `Error vs "flow stays the same" over ${next.backtest.n} start days in the test years (${tomorrow.backtest_period?.join(" - ")}), `
               + `${next.lead_days} days ahead, with weather known afterwards (ERA5) - so live accuracy will be lower.` : "Not backtested yet"],
          ]} />
          <p className="text-[10.5px] leading-snug text-ink-3">
            Starts from GloFAS flow on {dayMonth(next.based_on_flow_date)} ({fmtNumber(next.based_on_flow_m3s)} m³/s) and steps {next.lead_days} days ahead.
            {w && <> Weather: ERA5 to {dayMonth(w.era5_until)}, then the ECMWF forecast (temperature lowered {w.ecmwf_shift_mean.temp_mean_c.toFixed(1)} °C to match ERA5).
              NASA soil and snow held at {dayMonth(w.nasa_until)}.</>}
          </p>
          <p className="text-[10.5px] leading-snug text-ink-3">
            {track ? <>Live record, last {track.scored} day{track.scored === 1 ? "" : "s"} to {dayMonth(track.last_day)}: off by {fmtNumber(track.mae_m3s)} m³/s on average,
              vs {fmtNumber(track.persistence_mae_m3s)} for "no change"{track.glofas_mae_m3s != null && <> and {fmtNumber(track.glofas_mae_m3s)} for GloFAS</>}.</>
              : <>Live record: these forecasts are scored once GloFAS flow for the day arrives (about 2 days later).</>}
          </p>
        </section>
      ) : station.has_forecast_model && tomorrow?.not_forecast?.[station.site_id] ? (
        <p className="text-[11px] leading-snug text-ink-3"><span className="font-medium text-ink-2">No forecast for tomorrow.</span> {tomorrow.not_forecast[station.site_id]}</p>
      ) : null}

      {station.has_forecast_model ? (
        forecast.loading ? <Loading label="Running model..." /> : forecast.error ? <ErrorBox error={forecast.error} /> : f && (
          <section className="space-y-2" aria-label="Forecast checked against the actual value">
            <p className="label-caps text-ink-2">{actual ? "Check" : "Newest forecast"} · {dayMonth(f.issued_for_date)}</p>
            <Tiles items={[
              ["Forecast", fmtNumber(f.predicted_m3s), "from day before",
               `Model output for ${fmtDate(f.issued_for_date)} from ${station.data_type === "observed_gauge" ? "measured" : "ERA5"} inputs up to ${fmtDate(f.based_on_date)} `
               + `(${signed(f.predicted_m3s - f.persistence_m3s)} m³/s vs that day).`],
              ["Actual", actual ? fmtNumber(actual.value) : "-", actual ? (actual.data_type === "observed_gauge" ? "WAPDA" : "GloFAS") : "not published",
               actual ? `${TYPE_LABELS[actual.data_type] || actual.data_type} value for ${fmtDate(f.issued_for_date)}` : "No value for that day in the data"],
              ["Skill", model ? fmtPercent(model.metrics_test.rmse_skill_vs_persistence, 0) : "-",
               live?.skill_vs_persistence != null ? `live 30 d: ${fmtPercent(live.skill_vs_persistence)}` : "test years",
               live ? `Test years: RMSE better than "tomorrow = today". Last 30 scored days (${fmtDate(live.first_day)} - ${fmtDate(live.last_day)}): ${fmtPercent(live.skill_vs_persistence)}` : "RMSE better than \"tomorrow = today\" on the test years"],
            ]} />
            <p className="text-[10.5px] leading-snug text-ink-3">
              {station.data_type === "observed_gauge"
                ? `WAPDA measurements end ${fmtDate(latest)}, so this is the newest forecast possible and there is no actual value to compare.`
                : "The newest day with ERA5 weather (about 5 days late), so the forecast can be checked against the actual flow."}
            </p>
          </section>
        )
      ) : (
        <p className="text-[11.5px] text-ink-3">No forecast model for this site - {station.data_type === "observed_gauge" ? "measured" : "model"} data for monitoring and anomaly detection.</p>
      )}

      {!series ? <Loading /> : series.error ? <ErrorBox error={series.error} /> : (
        <div>
          <Chart data={traces} height={150} label={`${station.name} flow, last 180 days${next ? ", with the forecast to tomorrow" : ""}`}
                 layout={{ showlegend: false, margin: { l: 4, r: 4, t: 4, b: 4 }, yaxis: { rangemode: "tozero", tickfont: { size: 10, color: c.ink3 } }, xaxis: { type: "date", tickfont: { size: 10, color: c.ink3 } } }} />
          <p className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[10.5px] text-ink-3" aria-hidden="true">
            <span className="flex items-center gap-1"><span className="h-0.5 w-3.5" style={{ background: "var(--series-1)" }} />flow</span>
            {(next || f) && <span className="flex items-center gap-1"><span className="w-3.5 border-t-2 border-dotted" style={{ borderColor: "var(--series-2)" }} />HydroAI forecast</span>}
            {next?.steps.some((s) => s.glofas_forecast_m3s != null) && <span className="flex items-center gap-1"><span className="w-3.5 border-t-2 border-dashed" style={{ borderColor: "var(--ink-2)" }} />GloFAS forecast</span>}
          </p>
        </div>
      )}
      {f && <p className="text-[10.5px] text-ink-3">{ALGORITHM_NAMES[f.model.algorithm]} · v{f.model.model_version}. Values in m³/s.</p>}
      <div className="flex gap-3 text-[12px] font-medium">
        <Link to={`/rivers?site=${station.site_id}`} className="text-accent hover:text-ink-1">River Monitoring →</Link>
        {station.has_forecast_model && <Link to={`/forecasting?site=${station.site_id}`} className="text-accent hover:text-ink-1">AI Forecasting →</Link>}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- briefing
function Briefing({ onClose, models, monitoring, anomalies, history, pipeline }) {
  return (
    <div className="absolute inset-0 z-40 flex items-start justify-center overflow-y-auto bg-surface-0/55 p-4 pt-20 backdrop-blur-sm"
         onClick={(e) => e.target === e.currentTarget && onClose()} role="dialog" aria-modal="true" aria-label="Briefing">
      <div className="hud-panel w-full max-w-6xl p-5">
        <div className="mb-4 flex items-center justify-between">
          <div>
            <p className="label-caps text-accent">Briefing</p>
            <h2 className="text-[18px] font-semibold tracking-tight">Models, monitoring and activity</h2>
          </div>
          <button type="button" onClick={onClose} className="rounded-lg border border-line-strong px-3 py-1 text-[12.5px] text-ink-1 hover:border-accent/60">Close · Esc</button>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <SkillCard models={models} />
          <MonitoringCard monitoring={monitoring} />
          <AlertFeed anomalies={anomalies} />
          <ActivityCard history={history} pipeline={pipeline} />
        </div>
        <p className="mt-4 text-[11.5px] text-ink-3">Research prototype. Next-day flow values are machine-learning estimates, not a validated flood-warning system.</p>
      </div>
    </div>
  );
}

function BriefCard({ title, subtitle, link, children }) {
  return (
    <section className="rounded-xl border border-line bg-surface-1/70 p-4">
      <header className="mb-3 flex items-start justify-between gap-2">
        <div>
          <h3 className="text-[14px] font-semibold text-ink-1">{title}</h3>
          {subtitle && <p className="text-[11.5px] text-ink-3">{subtitle}</p>}
        </div>
        {link}
      </header>
      {children}
    </section>
  );
}

const more = (to, label) => <Link to={to} className="text-[12px] font-medium text-accent hover:text-ink-1">{label} →</Link>;

function SkillCard({ models }) {
  const rows = (models.data || []).filter((m) => m.selected);
  const max = Math.max(0.01, ...rows.map((m) => m.metrics_test?.rmse_skill_vs_persistence || 0));
  return (
    <BriefCard title="Forecast skill" subtitle='RMSE better than "tomorrow = today", test years' link={more("/models", "Models")}>
      <ErrorBox error={models.error} />
      {models.loading ? <Loading /> : (
        <ul className="space-y-3.5">
          {rows.map((m) => {
            const skill = m.metrics_test?.rmse_skill_vs_persistence || 0;
            return (
              <li key={m.model_id}>
                <div className="flex items-baseline justify-between text-[12.5px]">
                  <span className="font-medium text-ink-1">{titleCase(m.site_id)}<span className="ml-1.5 font-normal text-ink-3">{ALGORITHM_NAMES[m.algorithm]}</span></span>
                  <span className="tabular font-semibold text-ink-1">{fmtPercent(skill)}</span>
                </div>
                <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-surface-3">
                  <div className="h-full rounded-full" style={{ width: `${Math.max(2, (skill / max) * 100)}%`, background: "var(--series-1)" }} />
                </div>
                <p className="mt-1 text-[10.5px] text-ink-3">{m.target_data_type === "observed_gauge" ? "Measured target (WAPDA)" : "GloFAS reanalysis target"} · NSE {m.metrics_test?.nse?.toFixed(3)}</p>
              </li>
            );
          })}
        </ul>
      )}
    </BriefCard>
  );
}

function MonitoringCard({ monitoring }) {
  const d = monitoring.data;
  const perf = (d?.model_performance.checks || []).filter((c) => c.window_days === 30);
  return (
    <BriefCard title="Monitoring" subtitle="Runs with every pipeline refresh" link={more("/data", "Details")}>
      <ErrorBox error={monitoring.error} />
      {monitoring.loading ? <Loading /> : d && (
        <div className="space-y-3 text-[12.5px]">
          <div className="grid grid-cols-2 gap-2.5">
            {[["Data quality", d.data_quality.overall], ["Model performance", d.model_performance.overall]].map(([k, v]) => (
              <div key={k} className="rounded-lg border border-line bg-surface-2/60 px-3 py-2">
                <p className="label-caps">{k}</p><div className="mt-1"><StatusPill status={v} /></div>
              </div>
            ))}
          </div>
          <p className="label-caps">Live skill, last 30 days</p>
          <ul className="space-y-1.5">
            {perf.map((c) => (
              <li key={c.site_id} className="flex items-center justify-between gap-2">
                <span className="text-ink-1">{titleCase(c.site_id)}<span className="ml-1.5 text-[10.5px] text-ink-3">to {fmtDate(c.last_day)}</span></span>
                <span className="flex items-center gap-3">
                  <span className="tabular text-ink-2">{c.skill_vs_persistence !== null ? fmtPercent(c.skill_vs_persistence) : "-"}</span>
                  <StatusPill status={c.status} />
                </span>
              </li>
            ))}
            {perf.length === 0 && <li className="text-ink-3">No scored forecasts yet.</li>}
          </ul>
          <p className="text-[10.5px] text-ink-3">Checked {fmtDateTime(d.data_quality.checked_at)}</p>
        </div>
      )}
    </BriefCard>
  );
}

// Consecutive days with the same site + method + flag become one alert ("28 Feb - 4 Mar, 5 days").
function groupRuns(list) {
  const sorted = list.slice().sort((a, b) => `${a.site_id}${a.method}${a.flag}${a.date}`.localeCompare(`${b.site_id}${b.method}${b.flag}${b.date}`));
  const runs = [];
  sorted.forEach((a) => {
    const prev = runs.at(-1);
    if (prev && prev.site_id === a.site_id && prev.method === a.method && prev.flag === a.flag && daysBetween(prev.end, a.date) === 1) {
      prev.end = a.date; prev.days += 1; prev.in_flood_event ||= a.in_flood_event;
      prev.peak = Math.max(prev.peak ?? -Infinity, a.value ?? -Infinity);
    } else {
      runs.push({ ...a, start: a.date, end: a.date, days: 1, peak: a.value });
    }
  });
  return runs.sort((a, b) => (a.end < b.end ? 1 : -1));
}

function AlertFeed({ anomalies }) {
  const items = useMemo(() => groupRuns(anomalies.data?.anomalies || []).slice(0, 6), [anomalies.data]);
  return (
    <BriefCard title="Alert feed" subtitle="Most recent unusual days" link={more("/overview", "All")}>
      <ErrorBox error={anomalies.error} />
      {anomalies.loading ? <Loading /> : (
        <ol className="relative space-y-2.5 border-l border-line-strong pl-4">
          {items.map((a) => (
            <li key={`${a.site_id}-${a.start}-${a.method}-${a.flag}`} className="relative">
              {/* Isolation Forest = hollow diamond, cleaning rule = solid square: never colour alone */}
              <span className={`absolute -left-[21px] top-1 h-2.5 w-2.5 ${a.method === "isolation_forest" ? "rotate-45 border-2" : ""}`}
                    style={a.method === "isolation_forest" ? { borderColor: "var(--satellite)", background: "var(--surface-1)" } : { background: "var(--warn)" }} aria-hidden="true" />
              <p className="text-[12.5px] text-ink-1"><span className="font-semibold">{titleCase(a.site_id)}</span>
                <span className="ml-1.5 text-ink-3">{a.days > 1 ? `${fmtDate(a.start)} - ${fmtDate(a.end)} · ${a.days} days` : fmtDate(a.start)}</span></p>
              <p className="text-[11px] text-ink-2">
                {a.method === "isolation_forest" ? "Isolation Forest" : `Rule: ${titleCase(a.flag)}`}
                {a.in_flood_event ? " · inside a flood event" : ""}
                {Number.isFinite(a.peak) ? ` · ${a.days > 1 ? "up to " : ""}${fmtNumber(a.peak)} m³/s` : ""}
              </p>
            </li>
          ))}
        </ol>
      )}
    </BriefCard>
  );
}

function ActivityCard({ history, pipeline }) {
  // Times come with different UTC offsets, so compare them as dates, not as text.
  const events = (history.data || []).slice().sort((a, b) => new Date(b.time) - new Date(a.time)).slice(0, 6);
  return (
    <BriefCard title="Pipeline activity" subtitle={pipeline.data ? `Model version ${pipeline.data.latest_model_version}` : "Data refresh steps"}
               link={more("/models", "MLOps")}>
      <ErrorBox error={history.error} />
      {history.loading ? <Loading /> : (
        <ol className="space-y-2.5">
          {events.map((e) => (
            <li key={`${e.time}-${e.step}`} className="flex gap-3">
              <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-ok" aria-hidden="true" />
              <div className="min-w-0">
                <p className="text-[12.5px] text-ink-1">{e.step}</p>
                <p className="truncate text-[10.5px] text-ink-3" title={e.detail}>{fmtDateTime(e.time)} · {e.detail}</p>
              </div>
            </li>
          ))}
        </ol>
      )}
    </BriefCard>
  );
}
