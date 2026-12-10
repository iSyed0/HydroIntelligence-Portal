// Shared MapLibre setup: dark basemap with ENGLISH labels, Indus bounds, worker location, safe popups.
import * as maplibregl from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import "maplibre-gl/dist/maplibre-gl.css";

// MapLibre draws data in a background "worker" script it looks for next to its own file.
// Vite moves that file while bundling, so tell MapLibre exactly where the worker is.
maplibregl.setWorkerUrl(workerUrl);

export { maplibregl };

// ---------------------------------------------------------------- basemap
// Default: OpenFreeMap "dark" vector style (free, no API key, OpenStreetMap data via OpenMapTiles).
// Vector tiles carry each place's name in several languages, so every label is switched to
// English (name:en), falling back to the Latin transliteration and then the local name.
// Attribution comes from the tiles themselves; VITE_BASEMAP_ATTRIBUTION adds your own.
//
// Options in frontend/.env:
//   VITE_BASEMAP_STYLE=https://.../style.json        another vector style (labels also switched to English)
//   VITE_BASEMAP_TILES=https://.../{z}/{x}/{y}.png   a raster tile server instead (labels as the server draws them)
//   VITE_BASEMAP_ATTRIBUTION=...                     attribution for either option
const STYLE_URL = import.meta.env.VITE_BASEMAP_STYLE || "https://tiles.openfreemap.org/styles/dark";
const RASTER_TILES = import.meta.env.VITE_BASEMAP_TILES;
// The OpenFreeMap tiles carry their own attribution (OpenFreeMap, OpenMapTiles, OpenStreetMap contributors).
const ATTRIBUTION = import.meta.env.VITE_BASEMAP_ATTRIBUTION || (RASTER_TILES ? "© OpenStreetMap contributors" : undefined);

export const BASEMAP = RASTER_TILES
  ? { version: 8,
      sources: { osm: { type: "raster", tileSize: 256, maxzoom: 19, tiles: [RASTER_TILES], attribution: ATTRIBUTION } },
      layers: [{ id: "bg", type: "background", paint: { "background-color": "#060b16" } },
               { id: "osm", type: "raster", source: "osm", paint: { "raster-opacity": 0.9 } }] }
  : STYLE_URL;

export const LABEL_FONT = ["Noto Sans Regular"];   // served by the OpenFreeMap font server
export const INDUS_BOUNDS = [[60.5, 23.5], [82.5, 37.5]];
export const ALERT_COLORS = { Green: "#199e70", Orange: "#c98500", Red: "#e34948" };   // GDACS's own alert names
export const RIVER_COLOR = "#4f9df0";

const ENGLISH = ["coalesce", ["get", "name:en"], ["get", "name_en"], ["get", "name:latin"], ["get", "name"]];

// Options every HydroAI map shares.
export function mapOptions(extra) {
  return { style: BASEMAP, attributionControl: { compact: true, customAttribution: RASTER_TILES ? undefined : ATTRIBUTION },
           ...extra };
}

// Call once the style has loaded: English labels, navy tint matching the portal, softer basemap borders
// (the portal draws Pakistan's administrative boundaries itself from the OCHA dataset).
export function prepareBasemap(map) {
  if (RASTER_TILES) return;
  for (const layer of map.getStyle().layers) {
    const field = layer.layout?.["text-field"];
    if (field && JSON.stringify(field).includes("name")) map.setLayoutProperty(layer.id, "text-field", ENGLISH);
    if (layer.type === "background") map.setPaintProperty(layer.id, "background-color", "#070d19");
    if (layer.id === "water") map.setPaintProperty(layer.id, "fill-color", "#0b1a2e");
    if (layer.id.startsWith("boundary")) map.setPaintProperty(layer.id, "line-opacity", 0.35);
    if (layer.type === "symbol" && layer.id.startsWith("place")) {
      map.setPaintProperty(layer.id, "text-color", "#8fa0bd");
      map.setPaintProperty(layer.id, "text-halo-color", "#060b16");
    }
  }
}

export const hasGlyphs = (map) => Boolean(map.getStyle().glyphs);

// Create a map with the shared options; labels switch to English as soon as the style arrives
// (before any tile is drawn), so local-script labels never flash up.
export function createMap(options) {
  const map = new maplibregl.Map(mapOptions(options));
  map.once("style.load", () => prepareBasemap(map));
  if (import.meta.env.DEV) window.__hydroMap = map;   // development only: inspect the map from the browser console
  return map;
}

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
