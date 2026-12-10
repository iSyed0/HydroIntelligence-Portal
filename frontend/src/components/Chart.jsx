// A Plotly chart that follows the app's colour tokens (dark control-room theme).
// Pages pass plain Plotly `data` and `layout`; this component adds the shared style:
// transparent background, recessive grid, readable hover labels, legend on top.
import { useEffect, useRef, useState } from "react";
import Plotly from "plotly.js-basic-dist-min";   // line, scatter and bar charts only - much smaller

export function readColors() {
  const css = getComputedStyle(document.documentElement);
  const get = (name) => css.getPropertyValue(name).trim();
  return {
    surface: get("--surface-1"), surface2: get("--surface-2"), border: get("--border"), grid: get("--grid"),
    ink1: get("--ink-1"), ink2: get("--ink-2"), ink3: get("--ink-3"),
    series1: get("--series-1"), series2: get("--series-2"),
    modelled: get("--modelled"), observed: get("--observed"), flood: get("--flood"),
    satellite: get("--satellite"), accent: get("--accent"), bad: get("--bad"), borderStrong: get("--border-strong"),
  };
}

// Re-read the colours when the operating system switches between light and dark.
export function useColors() {
  const [colors, setColors] = useState(readColors);
  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const update = () => setColors(readColors());
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return colors;
}

function styleAxis(axis, c) {
  return {
    gridcolor: c.grid, linecolor: c.border, zeroline: false, ticks: "", automargin: true,
    tickfont: { color: c.ink3, size: 11.5 }, title: { font: { color: c.ink2, size: 12 } },
    ...axis,
    ...(axis?.title ? { title: { font: { color: c.ink2, size: 12 }, ...(typeof axis.title === "string" ? { text: axis.title } : axis.title) } } : {}),
  };
}

export default function Chart({ data, layout = {}, height = 320, label }) {
  const ref = useRef(null);
  const colors = useColors();

  useEffect(() => {
    const c = colors;
    const axes = Object.fromEntries(
      Object.keys({ xaxis: 1, yaxis: 1, ...layout })
        .filter((key) => /^[xy]axis\d*$/.test(key))
        .map((key) => [key, styleAxis(layout[key], c)]),
    );
    const fullLayout = {
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { family: "Inter, Segoe UI, system-ui, sans-serif", color: c.ink2, size: 12 },
      margin: { l: 8, r: 8, t: 8, b: 8 },
      hovermode: "x unified",
      hoverlabel: { bgcolor: c.surface2, bordercolor: c.borderStrong, font: { color: c.ink1, size: 12 } },
      legend: { orientation: "h", x: 0, y: 1.02, yanchor: "bottom", font: { color: c.ink2, size: 12 } },
      showlegend: data.length > 1,
      ...layout,
      ...axes,
    };
    Plotly.react(ref.current, data, fullLayout, {
      responsive: true, displaylogo: false,
      modeBarButtonsToRemove: ["select2d", "lasso2d", "autoScale2d"],
    });
  }, [data, layout, colors]);

  useEffect(() => {
    const node = ref.current;
    return () => Plotly.purge(node);
  }, []);

  return <div ref={ref} style={{ height }} role="img" aria-label={label} className="w-full" />;
}
