// Models & MLOps: the model leaderboard per site, live performance monitoring, the forecast
// log, how the automated pipeline runs, and links to MLflow / Airflow / the API docs.
import { api } from "../api";
import { useApi } from "../useApi";
import { PageTitle, TOOL_LINKS } from "../components/Layout.jsx";
import { Card, DataTypeBadge, ErrorBox, Loading, SectionHeading, StatTile, StatusPill, Table } from "../components/ui.jsx";
import { ALGORITHM_NAMES, fmtDate, fmtDateTime, fmtNumber, fmtPercent, titleCase } from "../format";

const PIPELINE = [
  { step: "Ingest", detail: "GloFAS, ERA5, NASA POWER downloads → Bronze tables" },
  { step: "Silver", detail: "Clean, flag, gap-fill ≤ 3 days, quality report" },
  { step: "Gold", detail: "Features per site: flow history, rain, snow, season" },
  { step: "Data quality", detail: "Freshness, completeness, ranges, season check" },
  { step: "Train", detail: "Weekly only: LR, RF, XGBoost → MLflow registry", retrain: true },
  { step: "Anomalies", detail: "Weekly only: Isolation Forest vs GDACS events", retrain: true },
  { step: "Monitor models", detail: "Log live forecasts, score when actuals arrive" },
];

export default function ModelsOps() {
  const models = useApi(() => api.models(), []);
  const monitoring = useApi(api.monitoring, []);
  const status = useApi(api.pipelineStatus, []);
  const all = models.data || [];
  const sites = [...new Set(all.map((m) => m.site_id))];
  const production = all.filter((m) => m.selected);

  return (
    <>
      <PageTitle eyebrow="Intelligence" title="Models & MLOps"
                 description="Every trained model with its scores on years it never saw, live monitoring of the production models, and how retraining is kept separate from the daily refresh." />
      <div className="space-y-6">
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatTile label="Production models" loading={models.loading} error={models.error} value={production.length}
                    detail={`of ${all.length} trained · registry hydroai-next-day-<site>`} />
          <StatTile label="Model version" loading={status.loading} error={status.error}
                    value={<span className="font-mono text-[20px]">{status.data?.latest_model_version}</span>}
                    detail={status.data && `trained ${fmtDateTime(status.data.latest_model_trained_at)}`} />
          <StatTile label="Model performance" loading={monitoring.loading} error={monitoring.error}
                    value={monitoring.data && <StatusPill status={monitoring.data.model_performance.overall} />}
                    detail="live forecasts scored against actual values" />
          <StatTile label="Data quality" loading={monitoring.loading} error={monitoring.error}
                    value={monitoring.data && <StatusPill status={monitoring.data.data_quality.overall} />}
                    detail={monitoring.data && `checked ${fmtDateTime(monitoring.data.data_quality.checked_at)}`} />
        </div>

        <SectionHeading eyebrow="Leaderboard" title="Skill against the persistence baseline (test years)">
          <p className="max-w-xl text-[12px] text-ink-3">The production model is chosen on the validation years, before the test
            years are looked at - so it is not always the one with the highest test score.</p>
        </SectionHeading>
        <ErrorBox error={models.error} />
        {models.loading ? <Loading /> : (
          <div className="grid gap-6 lg:grid-cols-3">
            {sites.map((site) => <SiteBoard key={site} site={site} models={all.filter((m) => m.site_id === site)} />)}
          </div>
        )}

        <div className="grid gap-6 xl:grid-cols-2">
          <PerformanceCard monitoring={monitoring} />
          <ForecastLog monitoring={monitoring} />
        </div>

        <SectionHeading eyebrow="Automation" title="How the pipeline runs" />
        <Card glow>
          <ol className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 2xl:grid-cols-7">
            {PIPELINE.map((p, i) => (
              <li key={p.step} className={`relative rounded-xl border px-3.5 py-3 ${p.retrain ? "border-dashed border-line-strong bg-surface-2/40" : "border-line bg-surface-2/70"}`}>
                <p className="label-caps"><span className="text-accent">{String(i + 1).padStart(2, "0")}</span> · {p.retrain ? "weekly" : "daily"}</p>
                <p className="mt-1 text-[14px] font-semibold text-ink-1">{p.step}</p>
                <p className="mt-0.5 text-[12px] text-ink-3">{p.detail}</p>
              </li>
            ))}
          </ol>
          <div className="mt-4 grid gap-3 text-[12.5px] text-ink-2 md:grid-cols-3">
            <p><span className="font-medium text-ink-1">Windows Task Scheduler</span> · daily 10:00 · routine refresh (steps without dashed border)</p>
            <p><span className="font-medium text-ink-1">Airflow hydroai_daily</span> · daily 10:30 PKT · same steps, in Docker</p>
            <p><span className="font-medium text-ink-1">Airflow hydroai_retrain</span> · Sundays 11:30 PKT · all steps incl. training (dashed)</p>
          </div>
        </Card>

        <div className="grid gap-4 md:grid-cols-3">
          {TOOL_LINKS.map((t) => (
            <a key={t.label} href={t.href} target="_blank" rel="noopener noreferrer"
               className="panel panel-glow group rounded-2xl p-5 transition-colors hover:border-accent/50">
              <p className="label-caps">Open tool</p>
              <p className="mt-1 text-[17px] font-semibold text-ink-1">{t.label} <span className="text-accent transition-transform group-hover:translate-x-0.5">↗</span></p>
              <p className="mt-0.5 text-[12.5px] text-ink-3">{t.note}</p>
            </a>
          ))}
        </div>
      </div>
    </>
  );
}

function SiteBoard({ site, models }) {
  const sorted = models.slice().sort((a, b) => (b.metrics_test?.rmse_skill_vs_persistence ?? 0) - (a.metrics_test?.rmse_skill_vs_persistence ?? 0));
  const max = Math.max(0.01, ...sorted.map((m) => m.metrics_test?.rmse_skill_vs_persistence || 0));
  const prod = models.find((m) => m.selected);
  return (
    <Card glow title={titleCase(site)} subtitle={prod && `Test ${fmtDate(prod.test_start)} - ${fmtDate(prod.test_end)}`}
          action={prod && <DataTypeBadge type={prod.target_data_type} />}>
      <ul className="space-y-3.5">
        {sorted.map((m) => {
          const skill = m.metrics_test?.rmse_skill_vs_persistence ?? 0;
          return (
            <li key={m.model_id}>
              <div className="flex items-baseline justify-between gap-2 text-[12.5px]">
                <span className={m.selected ? "font-semibold text-ink-1" : "text-ink-2"}>
                  {ALGORITHM_NAMES[m.algorithm]}
                  {m.selected && <span className="ml-2 rounded-full border border-accent/50 bg-accent-soft px-1.5 py-px text-[10px] font-semibold uppercase tracking-wider text-accent">production</span>}
                </span>
                <span className="tabular font-semibold text-ink-1">{fmtPercent(skill)}</span>
              </div>
              <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-surface-3">
                <div className="h-full rounded-full" style={{ width: `${Math.max(2, (Math.max(0, skill) / max) * 100)}%`,
                     background: m.selected ? "var(--series-1)" : "var(--ink-3)" }} />
              </div>
            </li>
          );
        })}
      </ul>
      {prod && (
        <dl className="mt-5 grid grid-cols-3 gap-2 border-t border-line pt-4 text-[12px]">
          {[["MAE", `${fmtNumber(prod.metrics_test.mae)}`], ["RMSE", `${fmtNumber(prod.metrics_test.rmse)}`], ["NSE", prod.metrics_test.nse?.toFixed(3)],
            ["High-flow MAE", fmtNumber(prod.metrics_test.high_flow_mae)], ["Monsoon RMSE", fmtNumber(prod.metrics_test.monsoon_rmse)], ["Features", prod.n_features]]
            .map(([k, v]) => (
              <div key={k}><dt className="text-ink-3">{k}</dt><dd className="tabular font-medium text-ink-1">{v}</dd></div>
            ))}
        </dl>
      )}
      <p className="mt-3 text-[11px] text-ink-3">Errors in m³/s. Trained {fmtDate(prod?.train_start)} - {fmtDate(prod?.train_end)}.</p>
    </Card>
  );
}

function PerformanceCard({ monitoring }) {
  const checks = monitoring.data?.model_performance.checks || [];
  return (
    <Card title="Live performance" subtitle="Production forecasts scored once the actual value arrives"
          action={monitoring.data && <StatusPill status={monitoring.data.model_performance.overall} />}>
      <ErrorBox error={monitoring.error} />
      {monitoring.loading ? <Loading /> : (
        <Table columns={[
          { key: "status", label: "Status", render: (r) => <StatusPill status={r.status} /> },
          { key: "site", label: "Site", render: (r) => titleCase(r.site_id) },
          { key: "window", label: "Window", render: (r) => `${r.window_days} days` },
          { key: "scored", label: "Scored", align: "right" },
          { key: "skill", label: "Skill", align: "right", render: (r) => r.skill_vs_persistence !== null ? fmtPercent(r.skill_vs_persistence) : "-" },
          { key: "types", label: "Actuals", render: (r) => <span className="text-ink-3">{(r.actual_data_types || "-").replace(/modelled_/g, "").replace(/_gauge/g, "")}</span> },
        ]} rows={checks.map((c) => ({ ...c, key: `${c.site_id}-${c.window_days}` }))} />
      )}
    </Card>
  );
}

function ForecastLog({ monitoring }) {
  const rows = monitoring.data?.recent_forecasts || [];
  return (
    <Card title="Forecast log" subtitle="Latest live forecasts made by the pipeline">
      <ErrorBox error={monitoring.error} />
      {monitoring.loading ? <Loading /> : (
        <Table columns={[
          { key: "site", label: "Site", render: (r) => titleCase(r.site_id) },
          { key: "for", label: "For", render: (r) => <span className="whitespace-nowrap">{fmtDate(r.issued_for_date)}</span> },
          { key: "pred", label: "Predicted", align: "right", render: (r) => <span className="whitespace-nowrap">{fmtNumber(r.predicted_m3s)} m³/s</span> },
          { key: "pers", label: "Today", align: "right", render: (r) => <span className="whitespace-nowrap">{fmtNumber(r.persistence_m3s)} m³/s</span> },
          { key: "type", label: "Input", render: (r) => <DataTypeBadge type={r.input_data_type} /> },
          { key: "at", label: "Issued", render: (r) => <span className="whitespace-nowrap text-ink-3">{fmtDateTime(r.issued_at)}</span> },
        ]} rows={rows.slice(0, 8).map((r) => ({ ...r, key: `${r.site_id}-${r.based_on_date}-${r.model_id}` }))} />
      )}
    </Card>
  );
}
