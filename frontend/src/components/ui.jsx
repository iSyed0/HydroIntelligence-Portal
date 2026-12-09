// Small building blocks shared by every page.

export function Card({ title, subtitle, action, children, className = "" }) {
  return (
    <section className={`rounded-xl border border-line bg-surface-1 p-5 ${className}`}>
      {(title || action) && (
        <header className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div>
            {title && <h2 className="text-[15px] font-semibold text-ink-1">{title}</h2>}
            {subtitle && <p className="mt-0.5 text-[13px] text-ink-3">{subtitle}</p>}
          </div>
          {action}
        </header>
      )}
      {children}
    </section>
  );
}

// A headline number. `badge` usually shows whether the value is modelled or observed.
export function StatTile({ label, value, unit, detail, badge, loading, error }) {
  return (
    <div className="rounded-xl border border-line bg-surface-1 p-4">
      <div className="flex items-start justify-between gap-2">
        <p className="text-[13px] font-medium text-ink-2">{label}</p>
        {badge}
      </div>
      {loading ? (
        <div className="mt-3 h-8 w-24 animate-pulse rounded bg-surface-2" />
      ) : error ? (
        <p className="mt-3 text-[13px] text-danger-ink">{error.message}</p>
      ) : (
        <>
          <p className="tabular mt-2 text-[28px] font-semibold leading-tight text-ink-1">
            {value}
            {unit && <span className="ml-1 text-[15px] font-normal text-ink-2">{unit}</span>}
          </p>
          {detail && <p className="mt-1 text-[12.5px] text-ink-3">{detail}</p>}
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
          className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-line bg-surface-2 px-2 py-0.5 text-[11.5px] font-medium text-ink-2">
      <span className="h-2 w-2 rounded-full" aria-hidden="true"
            style={t.hollow ? { border: `2px solid ${t.color}` } : { background: t.color }} />
      {t.label}
    </span>
  );
}

export function Loading({ label = "Loading..." }) {
  return (
    <div className="flex items-center gap-2 py-6 text-[13px] text-ink-3" role="status">
      <span className="h-3 w-3 animate-spin rounded-full border-2 border-line border-t-series-1" aria-hidden="true" />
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
    <div role="alert" className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-line bg-danger-bg px-4 py-3 text-[13px] text-danger-ink">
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
    ? "bg-warning-bg text-warning-ink"
    : "bg-surface-2 text-ink-2";
  return <div className={`rounded-lg px-4 py-3 text-[13px] leading-relaxed ${styles}`}>{children}</div>;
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
    <label className={`flex flex-col gap-1 text-[12.5px] font-medium text-ink-2 ${className}`}>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}
              className="rounded-lg border border-line bg-surface-1 px-3 py-2 text-[14px] text-ink-1 focus:outline-2 focus:outline-series-1">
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
          <tr className="border-b border-line text-left text-ink-3">
            {columns.map((c) => (
              <th key={c.key} className={`px-3 py-2 font-medium ${c.align === "right" ? "text-right" : ""}`}>{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr><td colSpan={columns.length} className="px-3 py-4 text-ink-3">{empty}</td></tr>
          )}
          {rows.map((row, i) => (
            <tr key={row.key ?? i} className="border-b border-line last:border-0">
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
