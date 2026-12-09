// Page 5 - Data Management: where the data comes from, how fresh each layer is,
// what the cleaning found, and when each pipeline step last ran.
import { useMemo } from "react";
import { api } from "../api";
import { useApi } from "../useApi";
import Chart, { useColors } from "../components/Chart.jsx";
import { PageTitle } from "../components/Layout.jsx";
import { Card, DataTypeBadge, ErrorBox, Loading, Note, Table } from "../components/ui.jsx";
import { SOURCES } from "../sources";
import { fmtDate, fmtDateTime, fmtNumber, titleCase } from "../format";

const SOURCE_NAMES = { era5: "ERA5", glofas: "GloFAS", nasa: "NASA POWER", wapda: "WAPDA" };
const CHECK_NAMES = { completeness: "Completeness", freshness: "Freshness", range: "Range",
  unusual_for_season: "Unusual for season" };

const DATASET_NAMES = { glofas_discharge: "GloFAS discharge", era5_weather: "ERA5 weather",
                        nasa_weather: "NASA POWER weather", wapda_observed: "WAPDA observed" };
const LAYER_NAMES ={ bronze: "Raw (Bronze)", silver: "Cleaned (Silver)", gold: "Features (Gold)", ml: "Models" };

export default function DataManagement() {
  return (
    <>
      <PageTitle title="Data Management"
                 description="Sources, freshness of each data layer, results of the data-quality checks, and pipeline history." />
      <div className="space-y-6">
        <MonitoringPanel />
        <Sources />
        <div className="grid gap-6 2xl:grid-cols-[3fr_2fr]">
          <Layers />
          <History />
        </div>
        <Quality />
        <AnomalyResults />
      </div>
    </>
  );
}

// Status shown with a symbol AND a word, never colour alone.
const STATUS = {
  ok: ["✓", "var(--observed)", "OK"], info: ["i", "var(--ink-3)", "Info"], no_data: ["–", "var(--ink-3)", "No data yet"],
  warning: ["!", "var(--modelled)", "Warning"], fail: ["✕", "var(--danger-ink)", "Fail"],
};
function StatusPill({ status }) {
  const [icon, color, label] = STATUS[status] || STATUS.info;
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-[12.5px] font-medium text-ink-1">
      <span className="flex h-4 w-4 items-center justify-center rounded-full text-[10px] font-bold text-white"
            style={{ background: color }} aria-hidden="true">{icon}</span>{label}
    </span>
  );
}

function MonitoringPanel() {
  const m = useApi(api.monitoring);
  if (m.loading) return <Card title="Monitoring"><Loading /></Card>;
  if (m.error) return <Card title="Monitoring"><ErrorBox error={m.error} /></Card>;
  const { data_quality: dq, model_performance: perf, recent_forecasts: live } = m.data;
  return (
    <div className="grid gap-6 2xl:grid-cols-2">
      <Card title="Data-quality monitoring" subtitle={`Last check ${fmtDateTime(dq.checked_at)} · runs with every pipeline refresh`}
            action={<StatusPill status={dq.overall} />}>
        <Table columns={[
          { key: "status", label: "Status", render: (r) => <StatusPill status={r.status} /> },
          { key: "source", label: "Source", render: (r) => SOURCE_NAMES[r.source]
              || (r.source.startsWith("flow:") ? `Flow, ${titleCase(r.source.slice(5))}` : titleCase(r.source)) },
          { key: "check", label: "Check", render: (r) => CHECK_NAMES[r.check_name] || titleCase(r.check_name) },
          { key: "message", label: "Result", render: (r) => <span className="text-ink-2">{r.message}</span> },
        ]} rows={dq.checks.map((c) => ({ ...c, key: `${c.source}-${c.check_name}` }))} />
      </Card>
      <div className="space-y-6">
        <Card title="Model-performance monitoring"
              subtitle={`Logged forecasts scored once the actual value arrives · last check ${fmtDateTime(perf.checked_at)}`}
              action={<StatusPill status={perf.overall} />}>
          <Table columns={[
            { key: "site", label: "Site", render: (r) => titleCase(r.site_id) },
            { key: "window", label: "Window", render: (r) => `last ${r.window_days} days` },
            { key: "period", label: "Forecast days", render: (r) => r.first_day ? `${fmtDate(r.first_day)} - ${fmtDate(r.last_day)}` : "-" },
            { key: "vs", label: "Compared with", render: (r) => (r.actual_data_types || "").split(",").filter(Boolean)
                .map((t) => <DataTypeBadge key={t} type={t} />) },
            { key: "rmse", label: "RMSE", align: "right", render: (r) => r.rmse === null ? "-" : `${fmtNumber(r.rmse)} m³/s` },
            { key: "skill", label: "vs persistence", align: "right",
              render: (r) => r.skill_vs_persistence === null ? "-" : `${r.skill_vs_persistence > 0 ? "+" : ""}${(r.skill_vs_persistence * 100).toFixed(1)}%` },
            { key: "status", label: "Status", render: (r) => <StatusPill status={r.status} /> },
          ]} rows={perf.checks.map((c) => ({ ...c, key: `${c.site_id}-${c.window_days}` }))} />
          <p className="mt-3 text-[12px] text-ink-3">A warning appears when a model is worse than "tomorrow = today" -
            the signal to retrain (scripts/run_pipeline.py --retrain).</p>
        </Card>
        <Card title="Latest live forecasts" subtitle="Made by the pipeline from the newest data (forecast log)">
          <Table columns={[
            { key: "site", label: "Site", render: (r) => titleCase(r.site_id) },
            { key: "for", label: "For", render: (r) => fmtDate(r.issued_for_date) },
            { key: "pred", label: "Predicted", align: "right", render: (r) => `${fmtNumber(r.predicted_m3s)} m³/s` },
            { key: "pers", label: "Today", align: "right", render: (r) => `${fmtNumber(r.persistence_m3s)} m³/s` },
            { key: "input", label: "Input", render: (r) => <DataTypeBadge type={r.input_data_type} /> },
            { key: "at", label: "Issued", render: (r) => fmtDateTime(r.issued_at) },
          ]} rows={live.map((f) => ({ ...f, key: `${f.site_id}-${f.based_on_date}-${f.model_id}` }))} empty="No live forecasts logged yet." />
        </Card>
      </div>
    </div>
  );
}

function Sources() {
  return (
    <Card title="Data sources" subtitle="All open data. Modelled and measured data are never mixed or relabelled.">
      <Table columns={[
        { key: "name", label: "Dataset", render: (r) => (
          <a href={r.link} target="_blank" rel="noopener noreferrer" className="font-medium text-ink-1 hover:underline">{r.name} ↗</a>) },
        { key: "type", label: "Type", render: (r) => <DataTypeBadge type={r.dataType} /> },
        { key: "used", label: "Used for", render: (r) => <span className="text-ink-2">{r.used}</span> },
        { key: "provider", label: "Provider", render: (r) => <span className="text-ink-2">{r.provider}</span> },
        { key: "licence", label: "Licence", render: (r) => r.licence
          ? <span className="text-ink-2">{r.licence}</span>
          : <span className="text-ink-3">Not recorded at download - check the provider's terms</span> },
      ]} rows={SOURCES.map((s) => ({ ...s, key: s.name }))} />
    </Card>
  );
}

function Layers() {
  const status = useApi(api.pipelineStatus);
  return (
    <Card title="Data layers and latest ingestion" subtitle={status.data && `Checked ${fmtDateTime(status.data.checked_at)}`}>
      <ErrorBox error={status.error} />
      {status.loading ? <Loading /> : status.data && (
        <Table columns={[
          { key: "layer", label: "Layer", render: (r) => <span className="text-ink-2">{LAYER_NAMES[r.layer]}</span> },
          { key: "table", label: "Table", render: (r) => <code className="text-[12.5px]">{r.table}</code> },
          { key: "rows", label: "Rows", align: "right", render: (r) => fmtNumber(r.rows) },
          { key: "range", label: "Dates covered", render: (r) => r.first_date ? `${fmtDate(r.first_date)} - ${fmtDate(r.last_date)}` : "-" },
          { key: "loaded", label: "Last loaded", render: (r) => fmtDateTime(r.last_loaded_at) },
        ]} rows={status.data.tables.map((t) => ({ ...t, key: t.table }))} />
      )}
    </Card>
  );
}

function History() {
  const history = useApi(api.pipelineHistory);
  return (
    <Card title="Pipeline history" subtitle="Newest first">
      <ErrorBox error={history.error} />
      {history.loading ? <Loading /> : history.data && (
        <ol className="relative space-y-4 border-l border-line pl-5">
          {history.data.map((e, i) => (
            <li key={i} className="relative">
              <span className="absolute -left-[25px] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-surface-1 bg-series-1" aria-hidden="true" />
              <p className="text-[13px] font-medium text-ink-1">{e.step}</p>
              <p className="text-[12px] text-ink-3">{fmtDateTime(e.time)} · {e.detail}</p>
            </li>
          ))}
        </ol>
      )}
      <p className="mt-4 text-[12px] text-ink-3">
        Steps are run by hand for now. Scheduled runs with a full log come with automation (Stage 9).
      </p>
    </Card>
  );
}

function AnomalyResults() {
  const result = useApi(() => api.anomalies({ method: "isolation_forest", limit: 1 }), []);
  const sites = Object.entries(result.data?.flood_comparison || {});
  return (
    <Card title="Anomaly detection vs recorded floods (research question 3)"
          subtitle="Isolation Forest marks the 1 % most unusual days per site; compared with GDACS flood events (± 3 days)">
      <ErrorBox error={result.error} />
      {result.loading ? <Loading /> : (
        <>
          <Table columns={[
            { key: "site", label: "Site", render: (r) => titleCase(r.site) },
            { key: "type", label: "Data", render: (r) => <DataTypeBadge type={r.data_type} /> },
            { key: "period", label: "Period", render: (r) => `${r.period[0].slice(0, 4)}-${r.period[1].slice(0, 4)}` },
            { key: "anomalies", label: "Unusual days", align: "right" },
            { key: "inside", label: "In a flood window", align: "right",
              render: (r) => `${r.anomalies_inside_gdacs_events} (${Math.round(r.share_of_anomalies_inside_events * 100)}%)` },
            { key: "chance", label: "Chance level", align: "right", render: (r) => `${Math.round(r.share_of_all_days_inside_events * 100)}%` },
            { key: "times", label: "vs chance", align: "right", render: (r) => `${r.times_more_than_chance}×` },
            { key: "events", label: "Floods with an unusual day", align: "right",
              render: (r) => `${r.gdacs_events_with_an_anomaly} of ${r.gdacs_events_in_period}` },
          ]} rows={sites.map(([site, r]) => ({ site, key: site, ...r }))} />
          <Note>Above 1× means unusual days fall in flood periods more often than chance. GDACS events cover all of
            Pakistan, so a site may not be affected by every event - a rough check, not a warning-system validation.</Note>
        </>
      )}
    </Card>
  );
}

function Quality() {
  const c = useColors();
  const q = useApi(api.quality);
  const rain = useMemo(() => {
    if (!q.data) return [];
    const points = Object.entries(q.data.precipitation_era5_vs_nasa);   // ordered by elevation
    const labels = points.map(([p, v]) => `${titleCase(p)} (${fmtNumber(v.grid_elevation_m)} m)`);
    return [
      { x: labels, y: points.map(([, v]) => v.era5_mm_per_year), type: "bar", name: "ERA5",
        marker: { color: c.series1 }, hovertemplate: "%{y:,.0f} mm/year<extra>ERA5</extra>" },
      { x: labels, y: points.map(([, v]) => v.nasa_mm_per_year), type: "bar", name: "NASA POWER",
        marker: { color: c.series2 }, hovertemplate: "%{y:,.0f} mm/year<extra>NASA POWER</extra>" },
    ];
  }, [q.data, c]);

  if (q.loading) return <Card title="Data quality"><Loading /></Card>;
  if (q.error) return <Card title="Data quality"><ErrorBox error={q.error} /></Card>;
  const d = q.data;

  return (
    <div className="space-y-6">
      <Card title="Data quality - cleaning results" subtitle={`Report ${d.report_file}, created ${fmtDate(d.created)}`}>
        <div className="grid gap-6 xl:grid-cols-2">
          <div>
            <h3 className="mb-2 text-[13px] font-semibold text-ink-2">Completeness per dataset</h3>
            <Table columns={[
              { key: "name", label: "Dataset", render: (r) => DATASET_NAMES[r.name] || titleCase(r.name) },
              { key: "locations", label: "Sites", align: "right" },
              { key: "missing_days", label: "Missing days", align: "right" },
              { key: "invalid_set_missing", label: "Impossible values", align: "right" },
              { key: "filled", label: "Gap-filled", align: "right" },
              { key: "still_missing", label: "Still missing", align: "right" },
            ]} rows={Object.entries(d.tables).map(([name, t]) => ({ name, key: name, ...t }))} />
          </div>
          <div>
            <h3 className="mb-2 text-[13px] font-semibold text-ink-2">GloFAS discharge flags (kept, not removed)</h3>
            <Table columns={[
              { key: "site", label: "Site", render: (r) => titleCase(r.site) },
              { key: "jump_days", label: "Jumps", align: "right" },
              { key: "flatline_days", label: "Flatlines", align: "right" },
              { key: "zero_flow_days", label: "Zero flow", align: "right" },
              { key: "low_flow_days", label: "Low flow", align: "right" },
              { key: "peak", label: "Peak", align: "right", render: (r) => `${fmtNumber(r.max_m3s)} m³/s (${fmtDate(r.max_date)})` },
            ]} rows={Object.entries(d.discharge_flags).map(([site, f]) => ({ site, key: site, ...f }))} />
          </div>
        </div>
      </Card>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card title="WAPDA typing errors corrected" subtitle="Original values are kept unchanged in the raw table"
              action={<DataTypeBadge type="observed_gauge" />}>
          <Table columns={[
            { key: "site", label: "Site", render: (r) => titleCase(r.site) },
            { key: "column", label: "Variable", render: (r) => titleCase(r.column.replace(/_m3s|_m$/, "")) },
            { key: "date", label: "Date", render: (r) => fmtDate(r.date) },
            { key: "value_removed", label: "Published value", align: "right", render: (r) => fmtNumber(r.value_removed, 2) },
            { key: "reason", label: "Why", render: (r) => <span className="text-ink-2">{r.reason}</span> },
          ]} rows={d.wapda_entry_errors.map((e) => ({ ...e, key: `${e.site}-${e.column}-${e.date}` }))} />
          <p className="mt-3 text-[12px] text-ink-3">
            Reservoir level is shown in metres (the published 1,150 ft = 350.52 m). Each value was replaced from the
            neighbouring days and flagged.
          </p>
        </Card>
        <Card title="Other findings">
          <ul className="space-y-3 text-[13px] text-ink-2">
            <li><span className="font-medium text-ink-1">NASA snow at lowland points flagged: </span>
              {Object.entries(d.nasa_lowland_snow_days).map(([p, n]) => `${titleCase(p)} ${fmtNumber(n)} days`).join(", ")}.
              NASA snow features use mountain points only.</li>
            <li><span className="font-medium text-ink-1">Large one-day inflow changes (WAPDA): </span>
              {Object.entries(d.wapda_jump_days).map(([s, n]) => `${titleCase(s)} ${n}`).join(", ")} days - flagged, kept.</li>
            <li><span className="font-medium text-ink-1">Temperature order checks (min ≤ mean ≤ max): </span>
              {Object.entries(d.temperature_order_violations).map(([s, n]) => `${s.toUpperCase()} ${n} violations`).join(", ")}.</li>
          </ul>
        </Card>
      </div>

      <Card title="Mean yearly rainfall: ERA5 vs NASA POWER" subtitle="Weather points ordered by grid elevation. Both are model estimates - neither is a rain-gauge measurement."
            action={<DataTypeBadge type="modelled_reanalysis" />}>
        <Chart data={rain} height={340} label="ERA5 versus NASA yearly rainfall per point"
               layout={{ barmode: "group", bargap: 0.3, bargroupgap: 0.08, hovermode: "x unified",
                         yaxis: { title: "mm per year", rangemode: "tozero" }, xaxis: { tickangle: -30 } }} />
        <Note>The two sources agree on the plains but differ up to about 4-5 times in the high mountains (e.g. Gilgit).
          Without rain gauges we cannot say which is right; the forecasting models use both.</Note>
      </Card>
    </div>
  );
}
