// Small building blocks shared by every page (control-room style).

export function Card({ title, subtitle, action, children, className = "", glow = false }) {
  return (
    <section className={`panel rounded-2xl p-5 ${glow ? "panel-glow" : ""} ${className}`}>
      {(title || action) && (
        <header className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div>
            {title && <h2 className="text-[15px] font-semibold tracking-tight text-ink-1">{title}</h2>}
            {subtitle && <p className="mt-0.5 text-[12.5px] text-ink-3">{subtitle}</p>}
          </div>
          {action}
        </header>
      )}
      {children}
    </section>
  );
}

// A headline number. `badge` usually shows whether the value is modelled or observed.
export function StatTile({ label, value, unit, detail, badge, loading, error, icon, spark }) {
  return (
    <div className="panel panel-glow rounded-2xl p-4">
      <div className="flex items-start justify-between gap-2">
        <p className="label-caps flex items-center gap-2">{icon}{label}</p>
        {badge}
      </div>
      {loading ? (
        <div className="mt-3 h-8 w-24 animate-pulse rounded bg-surface-3" />
      ) : error ? (
        <p className="mt-3 text-[13px] text-danger-ink">{error.message}</p>
      ) : (
        <>
          <div className="mt-2 flex items-end justify-between gap-3">
            <p className="tabular text-[28px] font-semibold leading-tight text-ink-1">
              {value}
              {unit && <span className="ml-1 text-[14px] font-normal text-ink-3">{unit}</span>}
            </p>
            {spark}
          </div>
          {detail && <p className="mt-1 text-[12px] text-ink-3">{detail}</p>}
        </>
      )}
    </div>
  );
}

const DATA_TYPES = {
  modelled_reanalysis: { label: "Modelled", color: "var(--modelled)", help: "Model or reanalysis output - not a measurement" },
  modelled_operational: { label: "Operational", color: "var(--modelled)", hollow: true,
                          help: "GloFAS operational values for recent days - model output, not the reanalysis and not a measurement" },
  observed_gauge: { label: "Observed", color: "var(--observed)", help: "Measured at a gauge or reservoir" },
  satellite_derived: { label: "Satellite", color: "var(--satellite)", help: "Derived from satellite images" },
  recorded_event_catalogue: { label: "Event record", color: "var(--ink-3)", help: "Catalogue of recorded events" },
  derived_geospatial: { label: "Map data", color: "var(--ink-3)", help: "Derived geographic outlines" },
};

// Never colour alone: a coloured dot AND a word, plus a tooltip explaining it.
export function DataTypeBadge({ type }) {
  const t = DATA_TYPES[type] || { label: type, color: "var(--ink-3)", help: "" };
  return (
    <span title={t.help}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-line-strong bg-surface-2/80 px-2 py-0.5 text-[11px] font-medium text-ink-2">
      <span className="h-2 w-2 rounded-full" aria-hidden="true"
            style={t.hollow ? { border: `2px solid ${t.color}` } : { background: t.color }} />
      {t.label}
    </span>
  );
}

// Status with icon + word (never colour alone). ok / warning / fail / info / no_data.
const STATUS = {
  ok: { color: "var(--ok)", icon: "✓", label: "OK" },
  warning: { color: "var(--warn)", icon: "!", label: "Warning" },
  fail: { color: "var(--bad)", icon: "✕", label: "Fail" },
  info: { color: "var(--ink-3)", icon: "i", label: "Info" },
  no_data: { color: "var(--ink-3)", icon: "–", label: "No data" },
};
export function StatusPill({ status, label }) {
  const s = STATUS[status] || STATUS.no_data;
  return (
    <span className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-ink-1">
      <span className="flex h-4 w-4 items-center justify-center rounded-full text-[10px] font-bold text-surface-0"
            style={{ background: s.color }} aria-hidden="true">{s.icon}</span>
      {label || s.label}
    </span>
  );
}

// Tiny inline trend line (pure SVG, no chart library). The last point is marked.
export function Sparkline({ values, color = "var(--series-1)", width = 96, height = 28, dashed = false }) {
  const v = (values || []).filter((x) => x !== null && x !== undefined);
  if (v.length < 2) return <span style={{ width, height }} className="inline-block" />;
  const min = Math.min(...v), max = Math.max(...v), span = max - min || 1;
  const pts = v.map((y, i) => [(i / (v.length - 1)) * (width - 4) + 2, height - 3 - ((y - min) / span) * (height - 6)]);
  const d = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join("");
  const [lx, ly] = pts.at(-1);
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true" className="shrink-0">
      <path d={`${d}L${lx},${height}L2,${height}Z`} fill={color} opacity="0.12" />
      <path d={d} fill="none" stroke={color} strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round"
            strokeDasharray={dashed ? "2 2.5" : undefined} />
      <circle cx={lx} cy={ly} r="2.6" fill={color} stroke="var(--surface-1)" strokeWidth="1.5" />
    </svg>
  );
}

export function SectionHeading({ eyebrow, title, children }) {
  return (
    <div className="mb-3 mt-2 flex flex-wrap items-end justify-between gap-2">
      <div>
        {eyebrow && <p className="label-caps text-accent">{eyebrow}</p>}
        <h2 className="text-[17px] font-semibold tracking-tight text-ink-1">{title}</h2>
      </div>
      {children}
    </div>
  );
}

export function Loading({ label = "Loading..." }) {
  return (
    <div className="flex items-center gap-2 py-6 text-[13px] text-ink-3" role="status">
      <span className="h-3 w-3 animate-spin rounded-full border-2 border-line-strong border-t-accent" aria-hidden="true" />
      {label}
    </div>
  );
}

// Explains WHAT failed and what to do. status 0 = API not reachable, 503 = database or model
// file missing, 404 = nothing for that choice, 400/422 = the request itself was wrong.
const HINTS = {
  0: "Start the API: from the HydroAI folder run scripts\\start_dev.ps1 (or see README). If another program uses port 8000, start_dev.ps1 picks a free port.",
  404: "If this happens on every page, another program may be using the API port - see the status at the top right.",
  503: "The API is running but a resource is missing - check PostgreSQL is running and see the API terminal.",
  500: "Unexpected server error - the API terminal shows the details.",
};

export function ErrorBox({ error }) {
  if (!error) return null;
  const hint = HINTS[error.status];
  return (
    <div role="alert" className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-bad/40 bg-danger-bg px-4 py-3 text-[13px] text-danger-ink">
      <div>
        <p><strong className="font-semibold">Could not load data.</strong> {error.message}</p>
        {hint && <p className="mt-1 opacity-90">{hint}</p>}
      </div>
      <button type="button" onClick={() => window.location.reload()}
              className="rounded-md border border-current px-3 py-1 text-[12.5px] font-medium hover:opacity-80">
        Try again
      </button>
    </div>
  );
}

export function Note({ children, tone = "neutral" }) {
  const styles = tone === "warning"
    ? "border-warn/30 bg-warning-bg text-warning-ink"
    : "border-line bg-surface-2/70 text-ink-2";
  return <div className={`rounded-xl border px-4 py-3 text-[13px] leading-relaxed ${styles}`}>{children}</div>;
}

export function Disclaimer() {
  return (
    <Note tone="warning">
      <strong className="font-semibold">Research prototype.</strong> Next-day flow values are machine-learning
      estimates, not a validated flood-warning system. Do not use them for safety decisions.
    </Note>
  );
}

export function Select({ label, value, onChange, children, className = "" }) {
  return (
    <label className={`flex flex-col gap-1 text-[12px] font-medium text-ink-3 ${className}`}>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}
              className="rounded-lg border border-line-strong bg-surface-2 px-3 py-2 text-[14px] text-ink-1 focus:outline-2 focus:outline-accent">
        {children}
      </select>
    </label>
  );
}

export function Table({ columns, rows, empty = "No rows." }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-[13px]">
        <thead>
          <tr className="border-b border-line-strong text-left">
            {columns.map((c) => (
              <th key={c.key} className={`label-caps px-3 py-2 ${c.align === "right" ? "text-right" : ""}`}>{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr><td colSpan={columns.length} className="px-3 py-4 text-ink-3">{empty}</td></tr>
          )}
          {rows.map((row, i) => (
            <tr key={row.key ?? i} className="border-b border-line last:border-0 hover:bg-surface-2/50">
              {columns.map((c) => (
                <td key={c.key} className={`px-3 py-2 text-ink-1 ${c.align === "right" ? "tabular text-right" : ""}`}>
                  {c.render ? c.render(row) : row[c.key]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
