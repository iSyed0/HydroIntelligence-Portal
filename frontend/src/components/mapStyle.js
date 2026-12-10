// Shared MapLibre setup: dark basemap, Indus bounds, worker location, safe popups.
import * as maplibregl from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import "maplibre-gl/dist/maplibre-gl.css";

// MapLibre draws data in a background "worker" script it looks for next to its own file.
// Vite moves that file while bundling, so tell MapLibre exactly where the worker is.
maplibregl.setWorkerUrl(workerUrl);

export { maplibregl };

// Background map tiles. Default: OpenStreetMap's free tile server - fine for local use,
// but its usage policy does not allow heavy or public-site use. For a public deployment
// set your own provider in frontend/.env:
//   VITE_BASEMAP_TILES=https://your-provider/{z}/{x}/{y}.png
//   VITE_BASEMAP_ATTRIBUTION=© Your provider, © OpenStreetMap contributors
// The light OSM tiles are turned into a dark "control-room" map by inverting their brightness
// (brightness-min > brightness-max) and shifting the hue so land is navy and water stays blue.
// Set VITE_BASEMAP_DARK=false if your provider already serves dark tiles.
const invert = import.meta.env.VITE_BASEMAP_DARK !== "false";
export const BASEMAP = {
  version: 8,
  sources: {
    osm: { type: "raster", tileSize: 256, maxzoom: 19,
           tiles: [import.meta.env.VITE_BASEMAP_TILES || "https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
           attribution: import.meta.env.VITE_BASEMAP_ATTRIBUTION || "© OpenStreetMap contributors" },
  },
  layers: [
    { id: "bg", type: "background", paint: { "background-color": "#060b16" } },
    { id: "osm", type: "raster", source: "osm",
      paint: invert
        ? { "raster-brightness-min": 0.82, "raster-brightness-max": 0.04, "raster-saturation": -0.75,
            "raster-hue-rotate": 200, "raster-contrast": 0.15, "raster-opacity": 0.9 }
        : { "raster-opacity": 0.9 } },
  ],
};

export const INDUS_BOUNDS = [[60.5, 23.5], [82.5, 37.5]];
export const ALERT_COLORS = { Green: "#199e70", Orange: "#c98500", Red: "#e34948" };   // GDACS's own alert names
export const RIVER_COLOR = "#4f9df0";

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
