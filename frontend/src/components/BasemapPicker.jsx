// Map style picker (dark, streets, terrain, satellite, 3D ...) plus the 3D-terrain switch.
// The choice is remembered in this browser and shared by every map page.
import { useEffect, useState } from "react";
import { BASEMAPS, DEFAULT_BASEMAP, basemapById } from "./mapStyle.js";

const KEY = "hydroai.basemap";

function load() {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || "{}");
    return { basemap: basemapById(saved.basemap || DEFAULT_BASEMAP).id, terrain: Boolean(saved.terrain) };
  } catch {
    return { basemap: DEFAULT_BASEMAP, terrain: false };
  }
}

export function useBasemap() {
  const [choice, setChoice] = useState(load);
  useEffect(() => {
    try { localStorage.setItem(KEY, JSON.stringify(choice)); } catch { /* storage blocked: keep it for this visit only */ }
  }, [choice]);
  return {
    basemap: choice.basemap, terrain: choice.terrain,
    setBasemap: (basemap) => setChoice((c) => ({ ...c, basemap })),
    setTerrain: (terrain) => setChoice((c) => ({ ...c, terrain })),
  };
}

export default function BasemapPicker({ basemap, terrain, setBasemap, setTerrain, columns = 2 }) {
  return (
    <div>
      <div className="grid gap-1.5" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }} role="radiogroup" aria-label="Map style">
        {BASEMAPS.map((b) => {
          const on = b.id === basemap;
          return (
            <button key={b.id} type="button" role="radio" aria-checked={on} onClick={() => setBasemap(b.id)}
                    className={`flex items-center gap-2 rounded-lg border px-2 py-1.5 text-left text-[12px] ${
                      on ? "border-accent/70 bg-accent-soft text-ink-1" : "border-line text-ink-2 hover:border-line-strong hover:text-ink-1"}`}>
              <span className="h-5 w-5 shrink-0 rounded-md border border-white/10"
                    style={{ background: `linear-gradient(135deg, ${b.swatch[0]} 0 55%, ${b.swatch[1]} 55% 100%)` }} aria-hidden="true" />
              <span className="truncate">{b.label}</span>
            </button>
          );
        })}
      </div>
      <label className="mt-2.5 flex cursor-pointer items-center gap-2.5 rounded-lg px-1 py-1 text-[12.5px] text-ink-1">
        <input type="checkbox" checked={terrain} onChange={(e) => setTerrain(e.target.checked)} className="h-3.5 w-3.5 accent-cyan-400" />
        3D terrain <span className="text-[11px] text-ink-3">(tilts the map; right-drag to rotate)</span>
      </label>
    </div>
  );
}
