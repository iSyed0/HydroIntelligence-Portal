// Pakistan administrative boundaries on a MapLibre map: national, province, division, district,
// tehsil, union council. Shared by the Command Center and the Flood Mapping page.
//
// Data: GET /api/v1/boundaries. Levels national-tehsil come from OCHA COD-AB (official humanitarian
// dataset); union councils from ALHASAN Systems (community-compiled, NOT official). Jammu and Kashmir
// is a separate disputed area, as published by OCHA - drawn dashed and labelled "(disputed)".
//
// Loading: coarse levels are fetched once for the whole country; union councils are fetched only for
// the visible area once zoomed in (there are ~5,900 of them), and re-fetched after the map moves.
import { api } from "../api";
import { LABEL_FONT, hasGlyphs, maplibregl, popupContent } from "./mapStyle.js";

export const BOUNDARY_LEVELS = [
  { id: "national", label: "National", minzoom: 0, simplify: 0.004, line: "#e8eef8", width: 1.8, labelSize: 0 },
  { id: "province", label: "Provinces", minzoom: 0, simplify: 0.004, line: "#c3cde0", width: 1.2, labelSize: 12.5 },
  { id: "division", label: "Divisions", minzoom: 5, simplify: 0.004, line: "#9aa7bf", width: 0.9, dash: [6, 3], labelSize: 11 },
  { id: "district", label: "Districts", minzoom: 5.5, simplify: 0.003, line: "#8794ad", width: 0.8, labelSize: 11 },
  { id: "tehsil", label: "Tehsils", minzoom: 7, simplify: 0.002, line: "#6f7d99", width: 0.6, dash: [3, 2], labelSize: 10.5 },
  { id: "union_council", label: "Union councils", minzoom: 9, simplify: 0.0005, line: "#5d6b86", width: 0.5, labelSize: 10, bbox: true },
];
export const BOUNDARY_DEFAULTS = { national: true, province: true, division: false, district: false, tehsil: false, union_council: false };
export const BOUNDARY_NOTE = "Boundaries: OCHA COD-AB (CC BY-IGO). Union councils: ALHASAN Systems, community-compiled, not official. "
  + "Jammu and Kashmir is shown as disputed, as published by OCHA. No official position implied.";

const EMPTY = { type: "FeatureCollection", features: [] };
const LEVEL_NAMES = { national: "Country", province: "Province", division: "Division", district: "District", tehsil: "Tehsil", union_council: "Union council" };

// Add sources and (hidden) layers for every level, below `beforeId` (e.g. the rivers layer).
export function addBoundaryLayers(map, beforeId) {
  const labels = hasGlyphs(map);
  BOUNDARY_LEVELS.forEach((lvl) => {
    map.addSource(`b-${lvl.id}`, { type: "geojson", data: EMPTY });
    map.addSource(`b-${lvl.id}-pt`, { type: "geojson", data: EMPTY });
    // Invisible fill: makes the inside of each area clickable.
    map.addLayer({ id: `b-${lvl.id}-hit`, type: "fill", source: `b-${lvl.id}`, minzoom: lvl.minzoom,
                   layout: { visibility: "none" }, paint: { "fill-color": "#000", "fill-opacity": 0 } }, beforeId);
    const paint = { "line-color": lvl.line, "line-width": lvl.width, "line-opacity": 0.85 };
    map.addLayer({ id: `b-${lvl.id}-line`, type: "line", source: `b-${lvl.id}`, minzoom: lvl.minzoom,
                   filter: ["!", ["get", "disputed"]], layout: { visibility: "none", "line-join": "round" },
                   paint: lvl.dash ? { ...paint, "line-dasharray": lvl.dash } : paint }, beforeId);
    // Disputed areas (Jammu and Kashmir, as published by OCHA): always a short dash.
    map.addLayer({ id: `b-${lvl.id}-disputed`, type: "line", source: `b-${lvl.id}`, minzoom: lvl.minzoom,
                   filter: ["get", "disputed"], layout: { visibility: "none", "line-join": "round" },
                   paint: { ...paint, "line-opacity": 0.7, "line-dasharray": [2, 2] } }, beforeId);
    if (labels && lvl.labelSize) {
      map.addLayer({ id: `b-${lvl.id}-label`, type: "symbol", source: `b-${lvl.id}-pt`, minzoom: lvl.minzoom + (lvl.id === "province" ? 3.5 : 0.8),
                     layout: { visibility: "none", "text-font": LABEL_FONT, "text-size": lvl.labelSize,
                               "text-field": ["case", ["get", "disputed"], ["concat", ["get", "name"], "\n(disputed)"], ["get", "name"]],
                               "text-transform": lvl.id === "province" ? "uppercase" : "none",
                               "text-letter-spacing": lvl.id === "province" ? 0.12 : 0.02, "text-max-width": 8 },
                     paint: { "text-color": lvl.line, "text-halo-color": "#060b16", "text-halo-width": 1.4 } });
    }
  });

  // Click inside an area: popup for the most detailed visible level at that point.
  map.on("click", (e) => {
    if (map.queryRenderedFeatures(e.point, { layers: ["sites", "flood-events", "stations"].filter((l) => map.getLayer(l)) }).length) return;
    const layers = BOUNDARY_LEVELS.map((l) => `b-${l.id}-hit`).filter((id) => map.getLayoutProperty(id, "visibility") === "visible");
    const hits = map.queryRenderedFeatures(e.point, { layers });
    if (!hits.length) return;
    const order = BOUNDARY_LEVELS.map((l) => l.id);
    const p = hits.sort((a, b) => order.indexOf(b.properties.level) - order.indexOf(a.properties.level))[0].properties;
    new maplibregl.Popup({ maxWidth: "300px" }).setLngLat(e.lngLat).setDOMContent(popupContent(
      `${p.name}${p.disputed ? " (disputed)" : ""}`,
      [["Level", LEVEL_NAMES[p.level]], ["Tehsil", p.level !== "tehsil" ? p.tehsil : null],
       ["District", p.level !== "district" ? p.district : null], ["Division", p.level !== "division" ? p.division : null],
       ["Province", p.level !== "province" ? p.province : null],
       ["Area", p.area_km2 != null ? `${Number(p.area_km2).toLocaleString("en-GB")} km²` : null],
       ["Source", p.official ? "OCHA COD-AB (official humanitarian dataset)" : "ALHASAN Systems (community data, not official)"]])).addTo(map);
  });
}

// Keep layers and data in step with the switches and the map view. Returns a cleanup function.
export function syncBoundaries(map, visible, onError) {
  const cache = syncBoundaries.cache.get(map) || {};
  syncBoundaries.cache.set(map, cache);
  cache.visible = visible;
  let ucTimer, ucAbort = 0;

  // While our province labels are on, hide the basemap's own state labels INSIDE Pakistan only
  // (otherwise "SINDH", "PUNJAB" ... appear twice). Indian states etc. keep their labels.
  // A coarse outline (fetched once, ~0.05 degree tolerance) is plenty for this and keeps the "within" test
  // cheap: every basemap label in every tile is checked against it. Only re-applied when it changes.
  const dedupeStateLabels = () => {
    if (!map.getLayer("place_state")) return;
    const want = Boolean(cache.visible?.province && cache.pakistan);
    if (cache.dedupeOn === want) return;
    if (!("stateFilter" in cache)) cache.stateFilter = map.getFilter("place_state");
    const original = cache.stateFilter;
    map.setFilter("place_state", want ? ["all", ...(original ? [original] : []), ["!", ["within", cache.pakistan]]] : original);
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
    if (!on || lvl.bbox || cache[lvl.id]) return;
    cache[lvl.id] = api.boundaries({ level: lvl.id, simplify: lvl.simplify })
      .then((fc) => setData(lvl, fc))
      .catch((error) => { delete cache[lvl.id]; onError?.(error); });
  });

  dedupeStateLabels();
  if (visible.union_council) { loadUnionCouncils(); map.on("moveend", onMove); }
  return () => { clearTimeout(ucTimer); map.off("moveend", onMove); };
}
syncBoundaries.cache = new WeakMap();
