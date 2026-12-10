// Page 3 - AI Forecasting: run a site's model for a chosen day, see the forecast next
// to the last 30 days, compare all models' scores, and browse test-year predictions.
import { useMemo, useState } from "react";
import { api } from "../api";
import { useApi } from "../useApi";
import Chart, { useColors } from "../components/Chart.jsx";
import { PageTitle } from "../components/Layout.jsx";
import { Card, DataTypeBadge, Disclaimer, ErrorBox, Loading, Note, Select, Table } from "../components/ui.jsx";
import { ALGORITHM_NAMES, addDays, fmtDate, fmtDateTime, fmtNumber, fmtPercent, titleCase } from "../format";
import { TYPE_LABELS, dashFor, splitByType } from "../series";

export default function Forecasting() {
  const stations = useApi(api.stations);
  // ?site=<id> in the address (e.g. from the Command Center) opens that site.
  const [siteId, setSiteId] = useState(() => new URLSearchParams(window.location.search).get("site") || "kalabagh");
  const withModels = (stations.data || []).filter((s) => s.has_forecast_model);
  const station = withModels.find((s) => s.site_id === siteId);

  return (
    <>
      <PageTitle title="AI Forecasting"
                 description="Next-day river flow from the model chosen on validation years. Every forecast names its model version and says whether the model saw that date while training." />
      <ErrorBox error={stations.error} />
      {stations.loading && <Loading />}
      {station && (
        <div className="space-y-6">
          <Select label="Site" value={siteId} onChange={setSiteId} className="max-w-sm">
            {withModels.map((s) => (
              <option key={s.site_id} value={s.site_id}>
                {s.name} - {s.data_type === "observed_gauge" ? "measured target" : "GloFAS target"}
              </option>
            ))}
          </Select>
          <ForecastPanel key={`f-${siteId}`} station={station} />
          <ModelScores key={`m-${siteId}`} station={station} />
          <TestPeriod key={`t-${siteId}`} station={station} />
          <Disclaimer />
        </div>
      )}
    </>
  );
}

function ForecastPanel({ station }) {
  const c = useColors();
  const [date, setDate] = useState("");
  const [request, setRequest] = useState({ date: null, n: 0 });   // latest day by default
  const forecast = useApi(() => api.forecast(station.site_id, request.date), [request]);
  const f = forecast.data;
  const variable = station.data_type === "observed_gauge" ? "inflow" : "discharge";
  const history = useApi(() => f
    ? api.observations({ site_id: station.site_id, variable, start: addDays(f.based_on_date, -29), end: f.issued_for_date })
    : Promise.resolve(null), [f]);

  const traces = useMemo(() => {
    if (!f || !history.data) return [];
    const past = history.data.values.filter((v) => v.date <= f.based_on_date);
    const t = [
      ...splitByType(past).map((seg) => ({
        x: seg.x, y: seg.y, type: "scatter", mode: "lines", name: TYPE_LABELS[seg.type] || seg.type,
        line: { color: c.ink1, width: 2, dash: dashFor(seg.type) }, hovertemplate: "%{y:,.0f} m³/s<extra></extra>" })),
      { x: [f.issued_for_date], y: [f.persistence_m3s], type: "scatter", mode: "markers", name: "Persistence (tomorrow = today)",
        marker: { color: c.ink3, size: 10, symbol: "diamond", line: { color: c.surface, width: 2 } },
        hovertemplate: "%{y:,.0f} m³/s<extra>Persistence</extra>" },
      { x: [f.based_on_date, f.issued_for_date], y: [f.persistence_m3s, f.predicted_m3s], type: "scatter",
        mode: "lines+markers", name: `Forecast (${ALGORITHM_NAMES[f.model.algorithm]})`,
        line: { color: c.series1, width: 2, dash: "dot" },
        marker: { color: c.series1, size: [0, 12], line: { color: c.surface, width: 2 } },
        hovertemplate: "%{y:,.0f} m³/s<extra>Forecast</extra>" },
    ];
    if (f.actual_m3s !== null) {
      t.push({ x: [f.issued_for_date], y: [f.actual_m3s], type: "scatter", mode: "markers", name: "Actual next day",
               marker: { color: c.ink1, size: 11, symbol: "circle-open", line: { width: 2.5 } },
               hovertemplate: "%{y:,.0f} m³/s<extra>Actual</extra>" });
    }
    return t;
  }, [f, history.data, c, station.data_type]);

  const error = f && f.actual_m3s !== null ? f.predicted_m3s - f.actual_m3s : null;

  return (
    <div className="grid gap-6 xl:grid-cols-[340px_1fr]">
      <Card title="Next-day forecast">
        <form className="mb-5 flex items-end gap-2"
              onSubmit={(e) => { e.preventDefault(); setRequest({ date: date || null, n: request.n + 1 }); }}>
          <label className="flex flex-1 flex-col gap-1 text-[12.5px] font-medium text-ink-2">
            Based on data up to
            <input type="date" value={date} onChange={(e) => setDate(e.target.value)}
                   min={addDays(station.first_date, 30)} max={station.last_date}
                   className="rounded-lg border border-line bg-surface-1 px-3 py-2 text-[14px] text-ink-1" />
          </label>
          <button type="submit"
                  className="rounded-lg bg-series-1 px-4 py-2 text-[14px] font-medium text-white hover:opacity-90">
            Generate
          </button>
        </form>
        <p className="-mt-3 mb-4 text-[12px] text-ink-3">Leave the date empty for the latest available day.</p>

        <ErrorBox error={forecast.error} />
        {forecast.loading ? <Loading label="Running model..." /> : f && (
          <div className="space-y-4">
            <div>
              <p className="text-[13px] text-ink-2">Predicted flow on {fmtDate(f.issued_for_date)}</p>
              <p className="tabular text-[34px] font-semibold leading-tight text-ink-1">
                {fmtNumber(f.predicted_m3s)} <span className="text-[16px] font-normal text-ink-2">m³/s</span>
              </p>
            </div>
            <dl className="space-y-2 text-[13px]">
              <div className="flex justify-between"><dt className="text-ink-3">Today ({fmtDate(f.based_on_date)})</dt>
                <dd className="tabular text-ink-1">{fmtNumber(f.persistence_m3s)} m³/s</dd></div>
              <div className="flex justify-between"><dt className="text-ink-3">Actual next day</dt>
                <dd className="tabular text-ink-1">{f.actual_m3s === null ? "not known yet" : `${fmtNumber(f.actual_m3s)} m³/s`}</dd></div>
              {error !== null && (
                <div className="flex justify-between"><dt className="text-ink-3">Forecast error</dt>
                  <dd className="tabular text-ink-1">{error > 0 ? "+" : ""}{fmtNumber(error)} m³/s</dd></div>
              )}
              <div className="flex justify-between"><dt className="text-ink-3">Starts from</dt>
                <dd><DataTypeBadge type={f.input_data_type} /></dd></div>
              <div className="flex justify-between"><dt className="text-ink-3">Compared with</dt>
                <dd><DataTypeBadge type={f.actual_data_type} /></dd></div>
            </dl>
            {!request.date && f.based_on_date < station.last_date && (
              <Note>The latest forecast starts from {fmtDate(f.based_on_date)}: the model needs that day's ERA5
                weather, which is published about 5 days late. River data runs to {fmtDate(station.last_date)}.</Note>
            )}
            {f.input_data_type === "modelled_operational" && (
              <Note>Today's flow is a GloFAS <strong>operational</strong> value. The model was trained on the
                consolidated reanalysis. Its accuracy on operational input is measured by the monitoring on
                the Data Management page, and is lower than on the reanalysis test years.</Note>
            )}
            {f.within_training_period && (
              <Note tone="warning">The model saw this date while training (up to {fmtDate(f.model.trained_until)}),
                so this is not a fair test of its accuracy.</Note>
            )}
            <div className="border-t border-line pt-3 text-[12px] leading-relaxed text-ink-3">
              <p>Model: <span className="text-ink-2">{f.model.model_id}</span></p>
              <p>Generated: <span className="text-ink-2">{fmtDateTime(f.generated_at)}</span></p>
            </div>
          </div>
        )}
      </Card>
      <Card title="Last 30 days and forecast" subtitle={f && `${station.name}, up to ${fmtDate(f.issued_for_date)}`}>
        {history.loading || forecast.loading ? <Loading /> : <Chart data={traces} height={380} label="Forecast chart"
          layout={{ yaxis: { title: "m³/s" }, xaxis: { type: "date" }, hovermode: "closest" }} />}
      </Card>
    </div>
  );
}

function ModelScores({ station }) {
  const models = useApi(() => api.models({ site_id: station.site_id }), [station.site_id]);
  const first = models.data?.[0];
  return (
    <Card title="Model performance on test years"
          subtitle={first && `Tested ${fmtDate(first.test_start)} - ${fmtDate(first.test_end)}, never used for training or for choosing the model`}
          action={first && <DataTypeBadge type={first.target_data_type} />}>
      <ErrorBox error={models.error} />
      {models.loading ? <Loading /> : models.data && (
        <>
          <Table columns={[
            { key: "algorithm", label: "Model", render: (r) => (
              <span className="font-medium">{ALGORITHM_NAMES[r.algorithm]}{r.selected &&
                <span className="ml-2 rounded-full bg-surface-2 px-2 py-0.5 text-[11px] font-medium text-ink-2">used for forecasts</span>}</span>) },
            { key: "mae", label: "MAE (m³/s)", align: "right", render: (r) => fmtNumber(r.metrics_test.mae, 1) },
            { key: "rmse", label: "RMSE (m³/s)", align: "right", render: (r) => fmtNumber(r.metrics_test.rmse, 1) },
            { key: "nse", label: "NSE", align: "right", render: (r) => r.metrics_test.nse.toFixed(4) },
            { key: "high", label: "High-flow MAE", align: "right", render: (r) => fmtNumber(r.metrics_test.high_flow_mae, 1) },
            { key: "monsoon", label: "Monsoon RMSE", align: "right", render: (r) => fmtNumber(r.metrics_test.monsoon_rmse, 1) },
            { key: "skill", label: "vs persistence", align: "right", render: (r) => fmtPercent(r.metrics_test.rmse_skill_vs_persistence) },
          ]} rows={models.data.map((m) => ({ ...m, key: m.model_id }))} />
          <p className="mt-3 text-[12px] leading-relaxed text-ink-3">
            "vs persistence" = how much lower the RMSE is than simply predicting tomorrow = today. NSE is close to 1 for
            every model because river flow changes slowly; the comparison with persistence is the honest measure.
            Version {first?.model_version}, trained {fmtDateTime(first?.created_at)}.
          </p>
        </>
      )}
    </Card>
  );
}

function TestPeriod({ station }) {
  const c = useColors();
  const models = useApi(() => api.models({ site_id: station.site_id }), [station.site_id]);
  const selected = models.data?.find((m) => m.selected);
  const years = [];
  if (selected) for (let y = Number(selected.test_end.slice(0, 4)); y >= Number(selected.test_start.slice(0, 4)); y--) years.push(y);
  const [year, setYear] = useState("2022");
  const predictions = useApi(() => selected
    ? api.predictions({ site_id: station.site_id, start: `${year}-01-01`, end: `${year}-12-31` }) : Promise.resolve(null),
    [selected?.model_id, year]);

  const traces = useMemo(() => {
    const v = predictions.data?.values || [];
    return [
      { x: v.map((p) => p.issued_for_date), y: v.map((p) => p.actual_m3s), type: "scatter", mode: "lines",
        name: selected?.target_data_type === "observed_gauge" ? "Actual (WAPDA measured)" : "Actual (GloFAS)",
        line: { color: c.ink1, width: 2 }, hovertemplate: "%{y:,.0f} m³/s" },
      { x: v.map((p) => p.issued_for_date), y: v.map((p) => p.persistence_m3s), type: "scatter", mode: "lines",
        name: "Persistence", line: { color: c.ink3, width: 1.5, dash: "dash" }, hovertemplate: "%{y:,.0f} m³/s" },
      { x: v.map((p) => p.issued_for_date), y: v.map((p) => p.predicted_m3s), type: "scatter", mode: "lines",
        name: selected ? ALGORITHM_NAMES[selected.algorithm] : "Model", line: { color: c.series1, width: 2 },
        hovertemplate: "%{y:,.0f} m³/s" },
    ];
  }, [predictions.data, c, selected]);

  return (
    <Card title="Test-year predictions" subtitle="Each point is a next-day prediction made from the day before"
          action={years.length > 0 && (
            <Select label="" value={year} onChange={setYear}>
              {years.map((y) => <option key={y} value={y}>{y}</option>)}
            </Select>)}>
      <ErrorBox error={predictions.error || models.error} />
      {predictions.loading || models.loading ? <Loading /> :
        <Chart data={traces} height={360} label={`Test predictions ${titleCase(station.site_id)} ${year}`}
               layout={{ yaxis: { title: "m³/s", rangemode: "tozero" }, xaxis: { type: "date" } }} />}
    </Card>
  );
}
