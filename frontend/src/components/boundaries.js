// Pakistan administrative boundaries on a Mapbox map: national, province, division, district,
// tehsil, union council. Shared by the Command Center and the Flood Mapping page.
//
// Data: GET /api/v1/boundaries. Levels national-tehsil come from OCHA COD-AB (official humanitarian
// dataset); union councils from ALHASAN Systems (community-compiled, NOT official). Jammu and Kashmir
// is a separate disputed area, as published by OCHA - drawn dashed and labelled "(disputed)".
//
// Loading: coarse levels are fetched once for the whole country; union councils are fetched only for
// the visible area once zoomed in (there are ~5,900 of them), and re-fetched after the map moves.
// Changing the map style removes custom layers: the page calls addBoundaryLayers() again and then
// syncBoundaries(), which puts the already-downloaded data back (no new request).
import { api } from "../api";
import { LABEL_FONT, mapTheme, mapboxgl, popupContent } from "./mapStyle.js";

// line = colour on dark maps (dark, night, satellite); lineLight = colour on light maps (streets, terrain ...).
export const BOUNDARY_LEVELS = [
  { id: "national", label: "National", minzoom: 0, simplify: 0.004, line: "#e8eef8", lineLight: "#1f2937", width: 1.8, labelSize: 0 },
  { id: "province", label: "Provinces", minzoom: 0, simplify: 0.004, line: "#c3cde0", lineLight: "#334155", width: 1.2, labelSize: 12.5 },
  { id: "division", label: "Divisions", minzoom: 5, simplify: 0.004, line: "#9aa7bf", lineLight: "#475569", width: 0.9, dash: [6, 3], labelSize: 11 },
  { id: "district", label: "Districts", minzoom: 5.5, simplify: 0.003, line: "#8794ad", lineLight: "#52607a", width: 0.8, labelSize: 11 },
  { id: "tehsil", label: "Tehsils", minzoom: 7, simplify: 0.002, line: "#6f7d99", lineLight: "#64748b", width: 0.6, dash: [3, 2], labelSize: 10.5 },
  { id: "union_council", label: "Union councils", minzoom: 9, simplify: 0.0005, line: "#7d8aa3", lineLight: "#7b8798", width: 0.5, labelSize: 10, bbox: true },
];
export const BOUNDARY_DEFAULTS = { national: true, province: true, division: false, district: false, tehsil: false, union_council: false };
export const BOUNDARY_NOTE = "Boundaries: OCHA COD-AB (CC BY-IGO). Union councils: ALHASAN Systems, community-compiled, not official. "
  + "Jammu and Kashmir is shown as disputed, as published by OCHA. No official position implied.";

const EMPTY = { type: "FeatureCollection", features: [] };
const UNNAMED_UC = "Unnamed union council";   // the source has no name for 169 union councils
const LEVEL_NAMES = { national: "Country", province: "Province", division: "Division", district: "District", tehsil: "Tehsil", union_council: "Union council" };
const STATE_LABEL_LAYERS = ["state-label", "place_state"];   // basemap province/state labels (Mapbox, OpenMapTiles)

const cacheFor = (map) => {
  if (!syncBoundaries.cache.has(map)) syncBoundaries.cache.set(map, { applied: new Set() });
  return syncBoundaries.cache.get(map);
};

// Add sources and (hidden) layers for every level, below `beforeId` (e.g. the flood layer).
// Call again after every map-style change.
export function addBoundaryLayers(map, beforeId) {
  const light = mapTheme(map) === "light";
  const halo = light ? "#ffffff" : "#060b16";
  const cache = cacheFor(map);
  cache.applied = new Set();                      // the new sources are empty
  delete cache.dedupeOn; delete cache.stateFilter; delete cache.stateLayer;   // the new style has its own label layers
  BOUNDARY_LEVELS.forEach((lvl) => {
    const color = light ? lvl.lineLight : lvl.line;
    map.addSource(`b-${lvl.id}`, { type: "geojson", data: EMPTY });
    map.addSource(`b-${lvl.id}-pt`, { type: "geojson", data: EMPTY });
    // Invisible fill: makes the inside of each area clickable.
    map.addLayer({ id: `b-${lvl.id}-hit`, type: "fill", source: `b-${lvl.id}`, minzoom: lvl.minzoom,
                   layout: { visibility: "none" }, paint: { "fill-color": "#000", "fill-opacity": 0 } }, beforeId);
    const paint = { "line-color": color, "line-width": lvl.width, "line-opacity": 0.9 };
    map.addLayer({ id: `b-${lvl.id}-line`, type: "line", source: `b-${lvl.id}`, minzoom: lvl.minzoom,
                   filter: ["!", ["get", "disputed"]], layout: { visibility: "none", "line-join": "round" },
                   paint: lvl.dash ? { ...paint, "line-dasharray": lvl.dash } : paint }, beforeId);
    // Disputed areas (Jammu and Kashmir, as published by OCHA): always a short dash.
    map.addLayer({ id: `b-${lvl.id}-disputed`, type: "line", source: `b-${lvl.id}`, minzoom: lvl.minzoom,
                   filter: ["get", "disputed"], layout: { visibility: "none", "line-join": "round" },
                   paint: { ...paint, "line-opacity": 0.75, "line-dasharray": [2, 2] } }, beforeId);
    if (lvl.labelSize) {
      // Labels sit on top of everything. Areas without a name in the source get no label (their popup says so).
      map.addLayer({ id: `b-${lvl.id}-label`, type: "symbol", source: `b-${lvl.id}-pt`, minzoom: lvl.minzoom + (lvl.id === "province" ? 3.5 : 0.8),
                     filter: ["!=", ["get", "name"], UNNAMED_UC],
                     layout: { visibility: "none", "text-font": LABEL_FONT, "text-size": lvl.labelSize,
                               "text-field": ["case", ["get", "disputed"], ["concat", ["get", "name"], "\n(disputed)"], ["get", "name"]],
                               "text-transform": lvl.id === "province" ? "uppercase" : "none",
                               "text-letter-spacing": lvl.id === "province" ? 0.12 : 0.02, "text-max-width": 8 },
                     paint: { "text-color": color, "text-halo-color": halo, "text-halo-width": 1.4 } });
    }
  });
}

// Click inside an area: popup for the most detailed visible level at that point. Call once per map.
export function bindBoundaryPopup(map) {
  map.on("click", (e) => {
    const above = ["sites", "flood-events", "stations"].filter((l) => map.getLayer(l));
    if (above.length && map.queryRenderedFeatures(e.point, { layers: above }).length) return;
    const layers = BOUNDARY_LEVELS.map((l) => `b-${l.id}-hit`)
      .filter((id) => map.getLayer(id) && map.getLayoutProperty(id, "visibility") === "visible");
    if (!layers.length) return;
    const hits = map.queryRenderedFeatures(e.point, { layers });
    if (!hits.length) return;
    const order = BOUNDARY_LEVELS.map((l) => l.id);
    const p = hits.sort((a, b) => order.indexOf(b.properties.level) - order.indexOf(a.properties.level))[0].properties;
    const title = p.name === UNNAMED_UC ? "Union council (no name in the source data)" : p.name;
    new mapboxgl.Popup({ maxWidth: "300px" }).setLngLat(e.lngLat).setDOMContent(popupContent(
      `${title}${p.disputed ? " (disputed)" : ""}`,
      [["Level", LEVEL_NAMES[p.level]], ["Tehsil", p.level !== "tehsil" ? p.tehsil : null],
       ["District", p.level !== "district" ? p.district : null], ["Division", p.level !== "division" ? p.division : null],
       ["Province", p.level !== "province" ? p.province : null],
       ["Area", p.area_km2 != null ? `${Number(p.area_km2).toLocaleString("en-GB")} km²` : null],
       ["Source", p.official ? "OCHA COD-AB (official humanitarian dataset)" : "ALHASAN Systems (community data, not official)"]])).addTo(map);
  });
}

// Keep layers and data in step with the switches and the map view. Returns a cleanup function.
export function syncBoundaries(map, visible, onError) {
  const cache = cacheFor(map);
  cache.visible = visible;
  let ucTimer, ucAbort = 0;

  // While our province labels are on, hide the basemap's own state labels INSIDE Pakistan only
  // (otherwise "SINDH", "PUNJAB" ... appear twice). Indian states etc. keep their labels.
  // A coarse outline (fetched once, ~0.05 degree tolerance) keeps the "within" test cheap.
  // The 3D (Standard) styles keep their labels inside the style itself, so nothing is hidden there.
  const dedupeStateLabels = () => {
    if (!("stateLayer" in cache)) cache.stateLayer = STATE_LABEL_LAYERS.find((id) => map.getLayer(id)) || null;
    const layer = cache.stateLayer;
    if (!layer) return;
    const want = Boolean(cache.visible?.province && cache.pakistan);
    if (cache.dedupeOn === want) return;
    if (!("stateFilter" in cache)) cache.stateFilter = map.getFilter(layer);
    const original = cache.stateFilter;
    map.setFilter(layer, want ? ["all", ...(original ? [original] : []), ["!", ["within", cache.pakistan]]] : original);
    cache.dedupeOn = want;
  };
  if (!cache.outline) {
    cache.outline = api.boundaries({ level: "national", simplify: 0.05 })
      .then((fc) => { cache.pakistan = fc.features.find((f) => f.properties.code === "PAK")?.geometry; dedupeStateLabels(); })
      .catch(() => { delete cache.outline; });
  }

  const setData = (lvl, fc) => {
    map.getSource(`b-${lvl.id}`)?.setData(fc);
    map.getSource(`b-${lvl.id}-pt`)?.setData({ type: "FeatureCollection", features: fc.features
      .filter((f) => f.properties.label_lon != null)
      .map((f) => ({ type: "Feature", geometry: { type: "Point", coordinates: [f.properties.label_lon, f.properties.label_lat] },
                     properties: f.properties })) });
  };

  const loadUnionCouncils = () => {
    const lvl = BOUNDARY_LEVELS.find((l) => l.id === "union_council");
    if (!visible.union_council || map.getZoom() < lvl.minzoom) return;
    const b = map.getBounds();
    const pad = 0.15;   // fetch a little beyond the view so small pans need no new request
    const w = b.getEast() - b.getWest(), h = b.getNorth() - b.getSouth();
    const bbox = [b.getWest() - w * pad, b.getSouth() - h * pad, b.getEast() + w * pad, b.getNorth() + h * pad].map((v) => v.toFixed(3)).join(",");
    const request = ++ucAbort;
    api.boundaries({ level: "union_council", bbox, simplify: map.getZoom() >= 10.5 ? 0.0003 : lvl.simplify })
      .then((fc) => request === ucAbort && setData(lvl, fc))
      .catch((error) => onError?.(error));
  };
  const onMove = () => { clearTimeout(ucTimer); ucTimer = setTimeout(loadUnionCouncils, 300); };

  BOUNDARY_LEVELS.forEach((lvl) => {
    const on = Boolean(visible[lvl.id]);
    [`b-${lvl.id}-hit`, `b-${lvl.id}-line`, `b-${lvl.id}-disputed`, `b-${lvl.id}-label`].forEach((id) =>
      map.getLayer(id) && map.setLayoutProperty(id, "visibility", on ? "visible" : "none"));
    if (!on || lvl.bbox) return;
    if (!cache[lvl.id]) {
      cache[lvl.id] = api.boundaries({ level: lvl.id, simplify: lvl.simplify })
        .catch((error) => { delete cache[lvl.id]; onError?.(error); return null; });
    }
    if (!cache.applied.has(lvl.id)) {          // first time, or the style changed: put the data in the sources
      cache.applied.add(lvl.id);
      cache[lvl.id].then((fc) => (fc ? setData(lvl, fc) : cache.applied.delete(lvl.id)));
    }
  });

  dedupeStateLabels();
  if (visible.union_council) { loadUnionCouncils(); map.on("moveend", onMove); }
  return () => { clearTimeout(ucTimer); map.off("moveend", onMove); };
}
syncBoundaries.cache = new WeakMap();
