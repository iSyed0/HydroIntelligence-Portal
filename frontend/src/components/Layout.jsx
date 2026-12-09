// Page frame: sidebar navigation (top bar on small screens), API status, footer.
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../api";
import ErrorBoundary from "./ErrorBoundary.jsx";

const PAGES = [
  { to: "/", label: "Overview", icon: "M3 12h7V3H3v9Zm0 9h7v-7H3v7Zm11 0h7v-9h-7v9Zm0-18v7h7V3h-7Z" },
  { to: "/rivers", label: "River Monitoring", icon: "M2 17c3 0 3-2 6-2s3 2 6 2 3-2 6-2M2 11c3 0 3-2 6-2s3 2 6 2 3-2 6-2" },
  { to: "/forecasting", label: "AI Forecasting", icon: "M3 17l6-6 4 4 8-8M15 7h6v6" },
  { to: "/flood-map", label: "Flood Mapping", icon: "M9 4 3 6v14l6-2 6 2 6-2V4l-6 2-6-2Zm0 0v14m6-12v14" },
  { to: "/data", label: "Data Management", icon: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3Zm0 0v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" },
];

function Icon({ path }) {
  return (
    <svg viewBox="0 0 24 24" className="h-[18px] w-[18px] shrink-0" fill="none" stroke="currentColor"
         strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={path} />
    </svg>
  );
}

// Checks /health now and every minute. Click it to see any problems in plain language.
function ApiStatus() {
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
    checking: ["bg-ink-3", "", "Checking API..."],
    ok: ["bg-observed", "✓", "API, database and models OK"],
    degraded: ["bg-modelled", "!", `Working, with ${data?.problems?.length ?? 0} warning(s)`],
    down: ["bg-danger-ink", "!", "Database unavailable"],
    unreachable: ["bg-danger-ink", "!", "HydroAI API not reachable"],
  }[status];
  const problems = error ? [error.message] : data?.problems || [];
  return (
    <div className="relative">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
              className="flex items-center gap-2 rounded-md px-2 py-1 text-[12.5px] text-ink-2 hover:bg-surface-2" role="status">
        <span className={`flex h-4 w-4 items-center justify-center rounded-full text-[10px] font-bold text-white ${look[0]}`}
              aria-hidden="true">{look[1]}</span>
        {look[2]}
      </button>
      {open && (
        <div className="absolute right-0 z-10 mt-2 w-80 rounded-lg border border-line bg-surface-1 p-4 text-[12.5px] shadow-lg">
          {problems.length === 0 ? <p className="text-ink-2">No problems found.</p> : (
            <ul className="list-disc space-y-1 pl-4 text-ink-1">{problems.map((p) => <li key={p}>{p}</li>)}</ul>
          )}
          {data?.data_last_date && (
            <dl className="mt-3 space-y-1 border-t border-line pt-3 text-ink-3">
              {Object.entries(data.data_last_date).map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3"><dt>{k.replace(/_/g, " ")}</dt><dd className="tabular">{v || "-"}</dd></div>
              ))}
            </dl>
          )}
        </div>
      )}
    </div>
  );
}

export default function Layout() {
  const location = useLocation();
  return (
    <div className="min-h-screen lg:flex">
      <aside className="border-b border-line bg-surface-1 lg:fixed lg:inset-y-0 lg:w-60 lg:border-b-0 lg:border-r">
        <div className="flex items-center gap-2.5 px-5 py-4">
          <svg viewBox="0 0 32 32" className="h-8 w-8" aria-hidden="true">
            <rect width="32" height="32" rx="8" fill="var(--series-1)" />
            <path d="M6 20c3 0 3-2.5 6.7-2.5S16 20 19.3 20s3.4-2.5 6.7-2.5M6 13c3 0 3-2.5 6.7-2.5S16 13 19.3 13s3.4-2.5 6.7-2.5"
                  fill="none" stroke="white" strokeWidth="2.2" strokeLinecap="round" />
          </svg>
          <div>
            <p className="text-[15px] font-semibold leading-tight">HydroAI</p>
            <p className="text-[11.5px] text-ink-3">Indus River Basin</p>
          </div>
        </div>
        <nav className="flex gap-1 overflow-x-auto px-3 pb-3 lg:flex-col lg:overflow-visible" aria-label="Main">
          {PAGES.map((page) => (
            <NavLink key={page.to} to={page.to} end={page.to === "/"}
                     className={({ isActive }) =>
                       `flex shrink-0 items-center gap-2.5 rounded-lg px-3 py-2 text-[13.5px] font-medium ${
                         isActive ? "bg-surface-2 text-ink-1" : "text-ink-2 hover:bg-surface-2 hover:text-ink-1"}`}>
              <Icon path={page.icon} />
              {page.label}
            </NavLink>
          ))}
        </nav>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col lg:pl-60">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-surface-1 px-4 py-3 sm:px-8">
          <p className="text-[12.5px] text-ink-3">
            Hydrological data and next-day river flow estimates · research prototype
          </p>
          <ApiStatus />
        </header>
        <main className="flex-1 px-4 py-6 sm:px-8">
          <ErrorBoundary resetKey={location.pathname}>
            <Outlet />
          </ErrorBoundary>
        </main>
        <footer className="border-t border-line px-4 py-4 text-[12px] text-ink-3 sm:px-8">
          Data: Copernicus GloFAS, ECMWF ERA5 (via Open-Meteo), NASA POWER, WAPDA, HydroSHEDS, NOAA VIIRS (via HDX), GDACS.
          Map © OpenStreetMap contributors. Not a validated flood-warning system.
        </footer>
      </div>
    </div>
  );
}

export function PageTitle({ title, description }) {
  return (
    <div className="mb-6">
      <h1 className="text-[22px] font-semibold tracking-tight text-ink-1">{title}</h1>
      {description && <p className="mt-1 max-w-3xl text-[14px] text-ink-2">{description}</p>}
    </div>
  );
}
