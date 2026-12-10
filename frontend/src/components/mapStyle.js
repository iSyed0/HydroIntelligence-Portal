// Shared Mapbox GL JS setup: map styles (dark, streets, terrain, satellite, 3D ...), English labels,
// optional 3D terrain, Indus bounds, safe popups.
//
// The Mapbox access token comes from VITE_MAPBOX_TOKEN in frontend/.env (git-ignored) or, for
// Docker, from the root .env. It is a PUBLIC token (pk.), so it ends up in the browser bundle by
// design: restrict it to your own URLs in your Mapbox account.
//
// Every page that draws its own layers registers an `onStyle` callback: changing the map style
// removes custom layers, so the page adds them again each time a style finishes loading.
import mapboxgl from "mapbox-gl";
import "mapbox-gl/dist/mapbox-gl.css";

export const MAPBOX_TOKEN = import.meta.env.VITE_MAPBOX_TOKEN || "";
mapboxgl.accessToken = MAPBOX_TOKEN;
export { mapboxgl };

// theme = colour of the map underneath, so our boundary lines and labels stay readable on it.
// swatch = preview colours for the style picker.
export const BASEMAPS = [
  { id: "dark", label: "Dark", style: "mapbox://styles/mapbox/dark-v11", theme: "dark", swatch: ["#0b1a2e", "#1c2436"] },
  { id: "navigation-night", label: "Night navigation", style: "mapbox://styles/mapbox/navigation-night-v1", theme: "dark", swatch: ["#0e2236", "#2a4a6b"] },
  { id: "streets", label: "Streets", style: "mapbox://styles/mapbox/streets-v12", theme: "light", swatch: ["#e8e4dc", "#f6c76b"] },
  { id: "light", label: "Light", style: "mapbox://styles/mapbox/light-v11", theme: "light", swatch: ["#f2f2f0", "#cfd8e0"] },
  { id: "outdoors", label: "Terrain", style: "mapbox://styles/mapbox/outdoors-v12", theme: "light", swatch: ["#dfe8c9", "#b59a74"] },
  { id: "satellite", label: "Satellite", style: "mapbox://styles/mapbox/satellite-v9", theme: "dark", swatch: ["#3b4a2c", "#8a7a5a"] },
  { id: "hybrid", label: "Satellite + labels", style: "mapbox://styles/mapbox/satellite-streets-v12", theme: "dark", swatch: ["#3b4a2c", "#f4d27a"] },
  { id: "standard-night", label: "3D (night)", style: "mapbox://styles/mapbox/standard", config: { basemap: { lightPreset: "night" } }, theme: "dark", swatch: ["#101a33", "#5367a8"] },
  { id: "standard-day", label: "3D (day)", style: "mapbox://styles/mapbox/standard", config: { basemap: { lightPreset: "day" } }, theme: "light", swatch: ["#e6eef5", "#a9c4e0"] },
  { id: "standard-satellite", label: "3D satellite", style: "mapbox://styles/mapbox/standard-satellite", theme: "dark", swatch: ["#2f3d26", "#6f8fb5"] },
];
export const DEFAULT_BASEMAP = "dark";
export const basemapById = (id) => BASEMAPS.find((b) => b.id === id) || BASEMAPS[0];

export const LABEL_FONT = ["DIN Pro Medium", "Arial Unicode MS Regular"];   // Mapbox font server
export const INDUS_BOUNDS = [[60.5, 23.5], [82.5, 37.5]];
export const ALERT_COLORS = { Green: "#199e70", Orange: "#c98500", Red: "#e34948" };   // GDACS's own alert names
export const RIVER_COLOR = "#4f9df0";
const TERRAIN_EXAGGERATION = 1.5;

// Small per-map state (current style, terrain switch, whether the style has finished loading).
const state = new WeakMap();
export const mapTheme = (map) => state.get(map)?.basemap.theme || "dark";

// Adjust the loaded style: navy tint on the plain dark style (to match the portal), fainter
// province lines (the portal draws Pakistan's provinces itself from OCHA data), terrain if on.
function prepareBasemap(map) {
  const s = state.get(map);
  if (s.basemap.id === "dark") {
    if (map.getLayer("land")) map.setPaintProperty("land", "background-color", "#070d19");
    if (map.getLayer("water")) map.setPaintProperty("water", "fill-color", "#0b1a2e");
  }
  for (const layer of map.getStyle().layers || []) {
    if (layer.type === "line" && layer.id.startsWith("admin-1")) map.setPaintProperty(layer.id, "line-opacity", 0.35);
  }
  applyTerrain(map, s.terrain, false);
}

function applyTerrain(map, on, moveCamera) {
  if (on) {
    if (!map.getSource("mapbox-dem")) {
      map.addSource("mapbox-dem", { type: "raster-dem", url: "mapbox://mapbox.mapbox-terrain-dem-v1", tileSize: 512, maxzoom: 14 });
    }
    map.setTerrain({ source: "mapbox-dem", exaggeration: TERRAIN_EXAGGERATION });
    if (moveCamera && map.getPitch() < 30) map.easeTo({ pitch: 55, duration: 900 });
  } else {
    if (map.getTerrain()) map.setTerrain(null);
    if (moveCamera && map.getPitch() > 0) map.easeTo({ pitch: 0, bearing: 0, duration: 700 });
  }
}

// Create a map. `basemap` = id from BASEMAPS, `terrain` = 3D terrain on/off,
// `onStyle(map)` runs after every style load (first load and each style change).
export function createMap({ basemap = DEFAULT_BASEMAP, terrain = false, onStyle, ...options }) {
  if (!MAPBOX_TOKEN) {
    throw new Error("No Mapbox token. Put VITE_MAPBOX_TOKEN=pk.... in frontend/.env (and in .env for Docker), then restart.");
  }
  const bm = basemapById(basemap);
  const map = new mapboxgl.Map({
    style: bm.style, config: bm.config, language: "en", projection: "mercator",
    performanceMetricsCollection: false, maxPitch: 75, ...options,
  });
  state.set(map, { basemap: bm, terrain, styleReady: false });
  map.on("style.load", () => {
    prepareBasemap(map);
    state.get(map).styleReady = true;
    onStyle?.(map);
  });
  if (import.meta.env.DEV) window.__hydroMap = map;   // development only: inspect the map from the browser console
  return map;
}

export const styleReady = (map) => Boolean(state.get(map)?.styleReady);

// Switch the map style. Custom layers disappear; `onStyle` adds them back once the new style loads.
export function setBasemap(map, id) {
  const s = state.get(map);
  const bm = basemapById(id);
  if (!s || s.basemap.id === bm.id) return;
  s.basemap = bm;
  s.styleReady = false;
  map.setStyle(bm.style, { config: bm.config, diff: false });
}

// Turn 3D terrain on or off (tilts the camera so the relief is visible).
export function setTerrain(map, on) {
  const s = state.get(map);
  if (!s || s.terrain === on) return;
  s.terrain = on;
  if (s.styleReady) applyTerrain(map, on, true);
}

export const hasGlyphs = () => true;   // every Mapbox style can use the Mapbox font server

// Popup contents are built with DOM nodes (textContent), never HTML strings, so text
// from the data can never inject code into the page.
export function popupContent(title, rows, link) {
  const root = document.createElement("div");
  const h = document.createElement("p");
  h.style.cssText = "font-weight:600;margin:0 0 6px";
  h.textContent = title;
  root.appendChild(h);
  rows.filter(([, v]) => v !== null && v !== undefined && v !== "").forEach(([k, v]) => {
    const p = document.createElement("p");
    p.style.cssText = "margin:2px 0;color:var(--ink-2)";
    p.textContent = `${k}: ${v}`;
    root.appendChild(p);
  });
  if (link) {
    const a = document.createElement("a");
    a.href = link; a.target = "_blank"; a.rel = "noopener noreferrer";
    a.textContent = "Event report (GDACS) ↗";
    a.style.cssText = "display:inline-block;margin-top:6px;color:var(--accent)";
    root.appendChild(a);
  }
  return root;
}

export function pointerOn(map, layer) {
  map.on("mouseenter", layer, () => { map.getCanvas().style.cursor = "pointer"; });
  map.on("mouseleave", layer, () => { map.getCanvas().style.cursor = ""; });
}
