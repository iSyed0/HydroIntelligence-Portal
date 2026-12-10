// Page frame (control-room style): grouped sidebar navigation, live clock, API status,
// links to the MLOps tools, footer. On small screens the sidebar becomes a top bar.
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../api";
import ErrorBoundary from "./ErrorBoundary.jsx";

export const ICONS = {
  command: "M12 3a9 9 0 1 0 9 9M12 7a5 5 0 1 0 5 5M12 12l7-7M15 5h4v4",
  overview: "M3 12h7V3H3v9Zm0 9h7v-7H3v7Zm11 0h7v-9h-7v9Zm0-18v7h7V3h-7Z",
  rivers: "M2 17c3 0 3-2 6-2s3 2 6 2 3-2 6-2M2 11c3 0 3-2 6-2s3 2 6 2 3-2 6-2",
  forecast: "M3 17l6-6 4 4 8-8M15 7h6v6",
  map: "M9 4 3 6v14l6-2 6 2 6-2V4l-6 2-6-2Zm0 0v14m6-12v14",
  models: "M12 2 3 7l9 5 9-5-9-5Zm-9 10 9 5 9-5M3 17l9 5 9-5",
  data: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3Zm0 0v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  external: "M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5",
};

export const GROUPS = [
  { title: "Operations", pages: [
    { to: "/", label: "Command Center", icon: ICONS.command },
    { to: "/rivers", label: "River Monitoring", icon: ICONS.rivers },
    { to: "/flood-map", label: "Flood Mapping", icon: ICONS.map },
  ] },
  { title: "Intelligence", pages: [
    { to: "/forecasting", label: "AI Forecasting", icon: ICONS.forecast },
    { to: "/models", label: "Models & MLOps", icon: ICONS.models },
  ] },
  { title: "Data", pages: [
    { to: "/overview", label: "Basin Overview", icon: ICONS.overview },
    { to: "/data", label: "Data Management", icon: ICONS.data },
  ] },
];

export const TOOL_LINKS = [
  { label: "API docs", href: "/docs", note: "FastAPI · try every endpoint" },
  { label: "MLflow", href: import.meta.env.VITE_MLFLOW_URL || "http://localhost:5000", note: "Model registry (Docker)" },
  { label: "Airflow", href: import.meta.env.VITE_AIRFLOW_URL || "http://localhost:8081", note: "Schedules (Docker)" },
];

export function Icon({ path, className = "h-[18px] w-[18px]" }) {
  return (
    <svg viewBox="0 0 24 24" className={`${className} shrink-0`} fill="none" stroke="currentColor"
         strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={path} />
    </svg>
  );
}

export function Logo({ size = "h-9 w-9" }) {
  return (
    <svg viewBox="0 0 32 32" className={size} aria-hidden="true">
      <defs>
        <linearGradient id="logo-g" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#22d3ee" /><stop offset="1" stopColor="#3987e5" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="9" fill="url(#logo-g)" />
      <path d="M6 20c3 0 3-2.5 6.7-2.5S16 20 19.3 20s3.4-2.5 6.7-2.5M6 13c3 0 3-2.5 6.7-2.5S16 13 19.3 13s3.4-2.5 6.7-2.5"
            fill="none" stroke="#06101f" strokeWidth="2.4" strokeLinecap="round" />
    </svg>
  );
}

// Pakistan Standard Time clock (the basin's local time), updated every second.
export function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(t);
  }, []);
  const time = now.toLocaleTimeString("en-GB", { timeZone: "Asia/Karachi", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const day = now.toLocaleDateString("en-GB", { timeZone: "Asia/Karachi", weekday: "short", day: "numeric", month: "short" });
  return (
    <div className="hidden items-baseline gap-2 sm:flex" title="Pakistan Standard Time">
      <span className="tabular font-mono text-[15px] font-medium text-ink-1">{time}</span>
      <span className="text-[12px] text-ink-3">{day} · PKT</span>
    </div>
  );
}

// Checks /health now and every minute. Click it to see any problems in plain language.
export function ApiStatus() {
  const [state, setState] = useState({ loading: true });
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const check = () => api.health().then((data) => setState({ data }))
      .catch((error) => setState({ error }));
    check();
    const timer = setInterval(check, 60_000);
    return () => clearInterval(timer);
  }, []);
  const { data, error, loading } = state;
  const status = loading ? "checking" : error ? "unreachable" : data.status;
  const look = {
    checking: ["var(--ink-3)", "Checking systems..."],
    ok: ["var(--ok)", "All systems operational"],
    degraded: ["var(--warn)", `Operational, ${data?.problems?.length ?? 0} warning(s)`],
    down: ["var(--bad)", "Database unavailable"],
    unreachable: ["var(--bad)", "HydroAI API not reachable"],
  }[status];
  const problems = error ? [error.message] : data?.problems || [];
  return (
    <div className="relative">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} role="status"
              className="flex items-center gap-2.5 rounded-full border border-line-strong bg-surface-2/70 px-3 py-1.5 text-[12.5px] text-ink-1 hover:border-accent/50">
        <span className="pulse h-2 w-2 rounded-full" style={{ background: look[0], color: look[0] }} aria-hidden="true" />
        {look[1]}
        <span className="text-ink-3" aria-hidden="true">{status === "ok" ? "✓" : status === "checking" ? "" : "!"}</span>
      </button>
      {open && (
        <div className="panel absolute right-0 z-30 mt-2 w-80 rounded-xl p-4 text-[12.5px]">
          <p className="label-caps mb-2">System health</p>
          {problems.length === 0 ? <p className="text-ink-2">No problems found.</p> : (
            <ul className="list-disc space-y-1 pl-4 text-ink-1">{problems.map((p) => <li key={p}>{p}</li>)}</ul>
          )}
          {data?.data_last_date && (
            <dl className="mt-3 space-y-1 border-t border-line pt-3 text-ink-3">
              <p className="label-caps mb-1">Newest data</p>
              {Object.entries(data.data_last_date).map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3"><dt>{k.replace(/_/g, " ")}</dt><dd className="tabular text-ink-2">{v || "-"}</dd></div>
              ))}
            </dl>
          )}
          {data?.version && <p className="mt-3 text-ink-3">API version {data.version}</p>}
        </div>
      )}
    </div>
  );
}

export default function Layout() {
  const location = useLocation();
  return (
    <div className="min-h-screen lg:flex">
      <aside className="z-20 border-b border-line bg-surface-1/85 backdrop-blur lg:fixed lg:inset-y-0 lg:flex lg:w-64 lg:flex-col lg:border-b-0 lg:border-r">
        <div className="flex items-center gap-3 px-5 py-5">
          <Logo />
          <div>
            <p className="text-[16px] font-semibold leading-tight tracking-tight">Hydro<span className="text-accent">AI</span></p>
            <p className="text-[11px] text-ink-3">Indus Basin Intelligence</p>
          </div>
        </div>
        <nav className="flex gap-1 overflow-x-auto px-3 pb-3 lg:flex-1 lg:flex-col lg:gap-0 lg:overflow-y-auto" aria-label="Main">
          {GROUPS.map((group) => (
            <div key={group.title} className="flex gap-1 lg:mb-4 lg:flex-col">
              <p className="label-caps hidden px-3 pb-1.5 lg:block">{group.title}</p>
              {group.pages.map((page) => (
                <NavLink key={page.to} to={page.to} end={page.to === "/"}
                         className={({ isActive }) =>
                           `group relative flex shrink-0 items-center gap-2.5 rounded-lg px-3 py-2 text-[13.5px] font-medium transition-colors ${
                             isActive ? "bg-accent-soft text-ink-1" : "text-ink-2 hover:bg-surface-2 hover:text-ink-1"}`}>
                  {({ isActive }) => (
                    <>
                      {isActive && <span className="absolute inset-y-1.5 left-0 hidden w-[3px] rounded-r bg-accent shadow-[0_0_10px_var(--accent)] lg:block" />}
                      <span className={isActive ? "text-accent" : ""}><Icon path={page.icon} /></span>
                      {page.label}
                    </>
                  )}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
        <div className="hidden border-t border-line px-3 py-4 lg:block">
          <p className="label-caps px-3 pb-1.5">Tools</p>
          {TOOL_LINKS.map((t) => (
            <a key={t.label} href={t.href} target="_blank" rel="noopener noreferrer"
               className="flex items-center justify-between rounded-lg px-3 py-1.5 text-[13px] text-ink-2 hover:bg-surface-2 hover:text-ink-1"
               title={t.note}>
              {t.label}<Icon path={ICONS.external} className="h-3.5 w-3.5 text-ink-3" />
            </a>
          ))}
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col lg:pl-64">
        <header className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-3 border-b border-line bg-surface-0/75 px-4 py-3 backdrop-blur sm:px-8">
          <div className="flex items-center gap-5">
            <Clock />
            <span className="hidden text-[12px] text-ink-3 md:inline">Research prototype · not a flood-warning system</span>
          </div>
          <ApiStatus />
        </header>
        <main className="flex-1 px-4 py-6 sm:px-8">
          <ErrorBoundary resetKey={location.pathname}>
            <Outlet />
          </ErrorBoundary>
        </main>
        <footer className="border-t border-line px-4 py-4 text-[11.5px] text-ink-3 sm:px-8">
          Data: Copernicus GloFAS, ECMWF ERA5 (via Open-Meteo), NASA POWER, WAPDA, HydroSHEDS, NOAA VIIRS (via HDX), GDACS.
          Map © OpenStreetMap contributors. Not a validated flood-warning system.
        </footer>
      </div>
    </div>
  );
}

export function PageTitle({ title, description, eyebrow, children }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        {eyebrow && <p className="label-caps mb-1 text-accent">{eyebrow}</p>}
        <h1 className="text-[24px] font-semibold tracking-tight text-ink-1">{title}</h1>
        {description && <p className="mt-1 max-w-3xl text-[13.5px] text-ink-2">{description}</p>}
      </div>
      {children}
    </div>
  );
}
