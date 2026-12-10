// Page 4 - Flood Mapping: interactive Mapbox map (style picker: dark, streets, terrain, satellite, 3D) with the 2022 satellite flood extent,
// recorded flood events, catchments, rivers and river sites. Click anything for details.
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { readColors } from "../components/Chart.jsx";
import { PageTitle } from "../components/Layout.jsx";
import { ALERT_COLORS, INDUS_BOUNDS, RIVER_COLOR, createMap, mapboxgl, pointerOn, popupContent, setBasemap, setTerrain, styleReady } from "../components/mapStyle.js";
import BasemapPicker, { useBasemap } from "../components/BasemapPicker.jsx";
import { BOUNDARY_DEFAULTS, BOUNDARY_LEVELS, BOUNDARY_NOTE, addBoundaryLayers, bindBoundaryPopup, syncBoundaries } from "../components/boundaries.js";
import { Card, ErrorBox, Loading, Note } from "../components/ui.jsx";
import { fmtDate, fmtNumber, titleCase } from "../format";

const LAYERS = [
  { id: "flood-extent", label: "Flood water, Jul-Aug 2022 (satellite)", swatch: "fill" },
  { id: "flood-events", label: "Recorded flood events (GDACS)", swatch: "alerts" },
  { id: "stations", label: "River sites", swatch: "sites" },
  { id: "rivers", label: "Rivers (HydroSHEDS)", swatch: "line" },
  { id: "catchments", label: "Catchment outlines", swatch: "dash" },
];

export default function FloodMapping() {
  const container = useRef(null);
  const map = useRef(null);
  const [visible, setVisible] = useState(Object.fromEntries(LAYERS.map((l) => [l.id, l.id !== "catchments"])));
  const [status, setStatus] = useState({ loading: true, error: null, extent: null, events: 0 });
  const [styleKey, setStyleKey] = useState(0);   // goes up after every style (re)load, so the switches are re-applied
  const colors = useRef(readColors()).current;
  const [bounds, setBounds] = useState(BOUNDARY_DEFAULTS);
  const style = useBasemap();
  const initialStyle = useRef({ basemap: style.basemap, terrain: style.terrain }).current;

  useEffect(() => {
    let m, data = null, live = true;

    // Our layers: added once the data and the style are both ready, and again after every style change.
    const addOverlays = () => {
      if (!data || !styleReady(m) || m.getSource("stations")) return;
      m.addSource("catchments", { type: "geojson", data: data.catchments });
      m.addSource("rivers", { type: "geojson", data: data.rivers });
      m.addSource("flood-extent", { type: "geojson", data: data.extent });
      m.addSource("flood-events", { type: "geojson", data: data.events });
      m.addSource("stations", { type: "geojson", data: data.sites });

      m.addLayer({ id: "catchments", type: "line", source: "catchments",
                   paint: { "line-color": colors.ink2, "line-width": ["case", ["==", ["get", "catchment_id"], "indus_basin"], 2, 1.2],
                            "line-dasharray": [3, 2] } });
      m.addLayer({ id: "flood-extent", type: "fill", source: "flood-extent",
                   paint: { "fill-color": colors.flood, "fill-opacity": 0.55 } });
      addBoundaryLayers(m, "flood-extent");
      m.addLayer({ id: "rivers", type: "line", source: "rivers",
                   paint: { "line-color": RIVER_COLOR,
                            "line-width": ["interpolate", ["linear"], ["get", "upland_skm"], 5000, 0.8, 100000, 2, 800000, 4] } });
      m.addLayer({ id: "flood-events", type: "circle", source: "flood-events",
                   paint: { "circle-radius": 7, "circle-stroke-width": 2, "circle-stroke-color": colors.surface,
                            "circle-color": ["match", ["get", "alert_level"], "Red", ALERT_COLORS.Red,
                                             "Orange", ALERT_COLORS.Orange, ALERT_COLORS.Green] } });
      // River sites are RINGS (event points are solid dots), so an amber modelled site is never
      // mistaken for a GDACS "Orange" alert.
      m.addLayer({ id: "stations", type: "circle", source: "stations",
                   paint: { "circle-radius": 7, "circle-color": colors.surface, "circle-stroke-width": 4,
                            "circle-stroke-color": ["match", ["get", "data_type"], "observed_gauge", colors.observed, colors.modelled] } });
      setStyleKey((k) => k + 1);
    };

    try {
      m = createMap({ container: container.current, bounds: INDUS_BOUNDS, ...initialStyle, onStyle: addOverlays });
    } catch (error) {
      setStatus({ loading: false, error, extent: null, events: 0 });
      return undefined;
    }
    map.current = m;
    m.addControl(new mapboxgl.NavigationControl({ visualizePitch: true }), "top-right");
    m.addControl(new mapboxgl.ScaleControl({ unit: "metric" }), "bottom-left");
    m.on("error", (e) => console.error("Map error:", e.error?.message || e));

    Promise.all([api.floodMaps(), api.catchments(), api.rivers({ min_upland_km2: 5000 }), api.stations()])
      .then(([floods, catchments, rivers, stations]) => {
        if (!live) return;
        const byLayer = (layer) => ({ type: "FeatureCollection",
                                      features: floods.features.filter((f) => f.properties.layer === layer) });
        const sites = { type: "FeatureCollection", features: stations.filter((s) => s.latitude !== null).map((s) => ({
          type: "Feature", geometry: { type: "Point", coordinates: [s.longitude, s.latitude] }, properties: s })) };
        data = { catchments, rivers, sites, extent: byLayer("flood_extent"), events: byLayer("flood_event") };
        addOverlays();

        // Click handlers stay on the map across style changes, so they are registered once.
        const popup = (layer, build) => {
          m.on("click", layer, (e) => {
            const f = e.features[0];
            new mapboxgl.Popup({ maxWidth: "300px" }).setLngLat(e.lngLat).setDOMContent(build(f.properties)).addTo(m);
          });
          pointerOn(m, layer);
        };
        popup("stations", (p) => popupContent(p.name, [
          ["Data", p.data_type === "observed_gauge" ? "Measured (WAPDA)" : "Modelled (GloFAS grid point)"],
          ["Catchment", p.catchment_area_km2 ? `${fmtNumber(p.catchment_area_km2)} km²` : null],
          ["Record", `${fmtDate(p.first_date)} - ${fmtDate(p.last_date)}`],
          ["Forecast model", p.has_forecast_model ? "yes" : "no"],
          ["Note", p.location_note]]));
        popup("flood-events", (p) => popupContent(p.name || "Flood event", [
          ["Dates", `${fmtDate(p.start_date)} - ${fmtDate(p.end_date)}`],
          ["GDACS alert", p.alert_level], ["Severity", p.severity_text], ["GLIDE", p.glide]], p.report_url));
        popup("flood-extent", (p) => popupContent("Satellite-detected flood water", [
          ["Period", `${fmtDate(p.period_start)} - ${fmtDate(p.period_end)}`],
          ["Sensor", p.sensor], ["Area", `${fmtNumber(p.area_km2_computed)} km²`],
          ["Validation", p.validation_status], ["Licence", p.licence]]));
        popup("catchments", (p) => popupContent(titleCase(p.catchment_id), [
          ["Area", `${fmtNumber(p.area_km2)} km²`], ["Sub-basins", p.subbasin_count]]));
        bindBoundaryPopup(m);

        setStatus({ loading: false, error: null, extent: data.extent.features[0]?.properties, events: data.events.features.length });
      })
      .catch((error) => live && setStatus({ loading: false, error, extent: null, events: 0 }));
    return () => { live = false; m.remove(); map.current = null; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [colors]);

  // Map style and 3D terrain.
  useEffect(() => { if (map.current) setBasemap(map.current, style.basemap); }, [style.basemap]);
  useEffect(() => { if (map.current) setTerrain(map.current, style.terrain); }, [style.terrain]);

  // Administrative boundaries (fetched on demand).
  useEffect(() => {
    if (status.loading || !map.current?.getLayer("b-national-line")) return undefined;
    return syncBoundaries(map.current, bounds, (error) => setStatus((s) => ({ ...s, error })));
  }, [bounds, status.loading, styleKey]);

  // Show / hide layers when the checkboxes change.
  useEffect(() => {
    const m = map.current;
    if (!m || status.loading) return;
    LAYERS.forEach(({ id }) => m.getLayer(id) && m.setLayoutProperty(id, "visibility", visible[id] ? "visible" : "none"));
  }, [visible, status.loading, styleKey]);

  const swatch = (kind) => {
    if (kind === "fill") return <span className="h-3.5 w-3.5 rounded-sm" style={{ background: colors.flood, opacity: 0.7 }} />;
    if (kind === "line") return <span className="h-[3px] w-4 rounded" style={{ background: RIVER_COLOR }} />;
    if (kind === "dash") return <span className="w-4 border-t-2 border-dashed" style={{ borderColor: colors.ink2 }} />;
    if (kind === "alerts") return <span className="flex gap-0.5">{Object.values(ALERT_COLORS).map((c) =>
      <span key={c} className="h-2.5 w-2.5 rounded-full" style={{ background: c }} />)}</span>;
    return <span className="flex gap-0.5">
      <span className="h-3 w-3 rounded-full border-[3px]" style={{ borderColor: colors.observed }} />
      <span className="h-3 w-3 rounded-full border-[3px]" style={{ borderColor: colors.modelled }} /></span>;
  };

  return (
    <>
      <PageTitle title="Flood Mapping"
                 description="Satellite-detected flood water from the 2022 floods, recorded flood events since 1997, and the river sites and catchments used by the models. Click any feature for details." />
      <div className="grid gap-6 xl:grid-cols-[1fr_320px]">
        <div className="panel relative h-[640px] overflow-hidden rounded-2xl">
          <div ref={container} className="h-full w-full" aria-label="Flood map of the Indus River Basin" />
          {status.loading && <div className="absolute inset-0 flex items-center justify-center bg-surface-1/70">
            <Loading label="Loading map layers..." /></div>}
        </div>
        <div className="space-y-6">
          <ErrorBox error={status.error} />
          <Card title="Map style" subtitle="Basemap © Mapbox © OpenStreetMap · English labels">
            <BasemapPicker {...style} />
          </Card>
          <Card title="Layers">
            <div className="space-y-2.5">
              {LAYERS.map((l) => (
                <label key={l.id} className="flex cursor-pointer items-center gap-3 text-[13px] text-ink-1">
                  <input type="checkbox" checked={visible[l.id]} className="h-4 w-4 accent-series-1"
                         onChange={(e) => setVisible({ ...visible, [l.id]: e.target.checked })} />
                  <span className="flex w-6 justify-center">{swatch(l.swatch)}</span>
                  {l.label}
                </label>
              ))}
            </div>
            <div className="mt-4 space-y-1 border-t border-line pt-3 text-[12px] text-ink-3">
              <p><span className="font-medium text-ink-2">River sites (rings):</span> green-teal = measured (WAPDA), amber = modelled (GloFAS).</p>
              <p><span className="font-medium text-ink-2">Flood events (solid dots):</span> colour = GDACS alert level (green, orange, red).</p>
            </div>
          </Card>
          <Card title="Boundaries" subtitle="Pakistan, national to union council">
            <div className="space-y-2.5">
              {BOUNDARY_LEVELS.map((l) => (
                <label key={l.id} className="flex cursor-pointer items-center gap-3 text-[13px] text-ink-1">
                  <input type="checkbox" checked={bounds[l.id]} className="h-4 w-4 accent-cyan-400"
                         onChange={(e) => setBounds({ ...bounds, [l.id]: e.target.checked })} />
                  <span className="flex w-6 justify-center"><span className="w-4 border-t-2" style={{ borderColor: l.line, borderStyle: l.dash ? "dashed" : "solid" }} /></span>
                  <span className="flex-1">{l.label}</span>
                  {l.minzoom > 0 && <span className="text-[11px] text-ink-3">zoom {l.minzoom}+</span>}
                </label>
              ))}
            </div>
            <p className="mt-3 border-t border-line pt-3 text-[11.5px] text-ink-3">{BOUNDARY_NOTE} Click inside an area for its details.</p>
          </Card>
          {status.extent && (
            <Card title="2022 flood extent">
              <dl className="space-y-2 text-[13px]">
                <div className="flex justify-between"><dt className="text-ink-3">Period</dt>
                  <dd className="text-ink-1">{fmtDate(status.extent.period_start)} - {fmtDate(status.extent.period_end)}</dd></div>
                <div className="flex justify-between"><dt className="text-ink-3">Water area</dt>
                  <dd className="tabular text-ink-1">{fmtNumber(status.extent.area_km2_computed)} km²</dd></div>
                <div className="flex justify-between"><dt className="text-ink-3">Sensor</dt>
                  <dd className="text-ink-1">{status.extent.sensor}</dd></div>
                <div className="flex justify-between"><dt className="text-ink-3">Recorded events</dt>
                  <dd className="tabular text-ink-1">{status.events} (1997-2025)</dd></div>
              </dl>
            </Card>
          )}
          <Note tone="warning">
            The flood extent is satellite-derived (class "{status.extent?.water_class || "Flood Water"}") and labelled
            <strong> "{status.extent?.validation_status || "Not yet field validated"}"</strong> by its publisher.
            Licence CC BY-SA. Event points mark one representative location per event, not the flooded area.
            Shapes are simplified for display; the area figure comes from the full-detail shape.
          </Note>
        </div>
      </div>
    </>
  );
}
