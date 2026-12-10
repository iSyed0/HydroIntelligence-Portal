// Page 2 - River Monitoring: pick a site and period, see daily flow (or reservoir level)
// with catchment rainfall above it, quality flags marked, and - for sites with a model -
// the model's next-day predictions on its test years next to the actual values.
import { useMemo, useState } from "react";
import { api } from "../api";
import { useApi } from "../useApi";
import Chart, { useColors } from "../components/Chart.jsx";
import { PageTitle } from "../components/Layout.jsx";
import { Card, DataTypeBadge, ErrorBox, Loading, Note, Select } from "../components/ui.jsx";
import { ALGORITHM_NAMES, addDays, fmtDate, fmtNumber, fmtPercent, titleCase } from "../format";
import { TYPE_LABELS, dashFor, splitByType } from "../series";

const VARIABLE_LABELS = { discharge: "Discharge", inflow: "Inflow", outflow: "Outflow", reservoir_level: "Reservoir level" };

function periodRange(period, station) {
  const last = station.last_date;
  if (period === "1y") return { start: addDays(last, -364), end: last };
  if (period === "5y") return { start: addDays(last, -5 * 365), end: last };
  if (period === "all") return { start: station.first_date, end: last };
  return { start: `${period}-01-01`, end: `${period}-12-31` };   // a single year
}

export default function RiverMonitoring() {
  const stations = useApi(api.stations);
  // ?site=<id> in the address (e.g. from the Command Center) opens that site.
  const [siteId, setSiteId] = useState(() => new URLSearchParams(window.location.search).get("site") || "kalabagh");
  const station = stations.data?.find((s) => s.site_id === siteId);

  return (
    <>
      <PageTitle title="River Monitoring"
                 description="Daily river flow and reservoir levels. GloFAS sites are model output; WAPDA sites are measurements. Rainfall is the ERA5 average over the site's catchment." />
      <ErrorBox error={stations.error} />
      {stations.loading && <Loading />}
      {station && <Monitor key={siteId} stations={stations.data} station={station} onSite={setSiteId} />}
    </>
  );
}

function Monitor({ stations, station, onSite }) {
  const c = useColors();
  const [variable, setVariable] = useState(station.variables[0]);
  const [period, setPeriod] = useState("1y");
  const [showModel, setShowModel] = useState(station.has_forecast_model);
  const { start, end } = periodRange(period, station);
  const isFlow = variable !== "reservoir_level";
  const unit = isFlow ? "m³/s" : "m";

  const series = useApi(() => api.observations({ site_id: station.site_id, variable, start, end }),
                        [station.site_id, variable, start, end]);
  const rain = useApi(() => station.catchment_area_km2
    ? api.rainfall({ site_id: station.site_id, start, end }) : Promise.resolve(null), [station.site_id, start, end]);
  const modelOn = showModel && station.has_forecast_model && variable === station.variables[0];
  const predictions = useApi(() => modelOn
    ? api.predictions({ site_id: station.site_id, start: addDays(start, 1), end: addDays(end, 1) }) : Promise.resolve(null),
    [station.site_id, start, end, modelOn]);

  const years = [];
  for (let y = Number(station.last_date.slice(0, 4)); y >= Number(station.first_date.slice(0, 4)); y--) years.push(y);

  const { traces, layout } = useMemo(() => {
    const t = [];
    const hasRain = rain.data && rain.data.values.length > 0;
    const flowAxis = hasRain ? "y2" : "y";
    if (hasRain) {
      t.push({ x: rain.data.values.map((v) => v.date), y: rain.data.values.map((v) => v.precipitation_mm),
               type: "bar", name: "Catchment rain (ERA5, mm/day)", marker: { color: c.ink3 }, yaxis: "y",
               hovertemplate: "%{y:.1f} mm<extra>Rain</extra>" });
    }
    if (series.data) {
      const values = series.data.values;
      // One line per data type: GloFAS reanalysis solid, later operational values dotted.
      splitByType(values).forEach((seg) => {
        t.push({ x: seg.x, y: seg.y, type: "scatter", mode: "lines", yaxis: flowAxis,
                 name: `${VARIABLE_LABELS[variable]} - ${TYPE_LABELS[seg.type] || seg.type}`,
                 line: { color: c.ink1, width: 2, dash: dashFor(seg.type) },
                 hovertemplate: `%{y:,.${isFlow ? 0 : 1}f} ${unit}<extra>${TYPE_LABELS[seg.type] || ""}</extra>` });
      });
      const flagged = values.filter((v) => v.flags.length || v.was_filled);
      if (flagged.length) {
        t.push({ x: flagged.map((v) => v.date), y: flagged.map((v) => v.value), type: "scatter", mode: "markers",
                 name: "Quality flag", yaxis: flowAxis,
                 marker: { color: c.series2, size: 9, symbol: "circle-open", line: { width: 2 } },
                 text: flagged.map((v) => [...v.flags, ...(v.was_filled ? ["gap-filled"] : [])].map(titleCase).join(", ")),
                 hovertemplate: "%{text}<extra>Flag</extra>" });
      }
    }
    if (predictions.data && predictions.data.values.length) {
      const p = predictions.data.values;
      t.push({ x: p.map((v) => v.issued_for_date), y: p.map((v) => v.predicted_m3s), type: "scatter", mode: "lines",
               name: `${ALGORITHM_NAMES[predictions.data.model.algorithm]} prediction`, yaxis: flowAxis,
               line: { color: c.series1, width: 2 },
               hovertemplate: "%{y:,.0f} m³/s<extra>Predicted</extra>" });
    }
    const l = {
      xaxis: { type: "date", anchor: hasRain ? "y2" : "y" },   // dates under the flow panel
      [hasRain ? "yaxis2" : "yaxis"]: { title: `${VARIABLE_LABELS[variable]} (${unit})`, domain: hasRain ? [0, 0.7] : [0, 1],
                                         rangemode: isFlow ? "tozero" : "normal" },
    };
    if (hasRain) l.yaxis = { title: "Rain (mm)", domain: [0.78, 1], rangemode: "tozero" };
    return { traces: t, layout: l };
  }, [series.data, rain.data, predictions.data, c, variable, isFlow, unit]);

  const m = predictions.data?.model.metrics_test;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end gap-4">
        <Select label="Site" value={station.site_id} onChange={onSite} className="min-w-64">
          <optgroup label="Measured (WAPDA)">
            {stations.filter((s) => s.data_type === "observed_gauge").map((s) => <option key={s.site_id} value={s.site_id}>{s.name}</option>)}
          </optgroup>
          <optgroup label="Modelled (GloFAS)">
            {stations.filter((s) => s.data_type !== "observed_gauge").map((s) => <option key={s.site_id} value={s.site_id}>{s.name}</option>)}
          </optgroup>
        </Select>
        <Select label="Variable" value={variable} onChange={setVariable}>
          {station.variables.map((v) => <option key={v} value={v}>{VARIABLE_LABELS[v]}</option>)}
        </Select>
        <Select label="Period" value={period} onChange={setPeriod}>
          <option value="1y">Last 12 months of data</option>
          <option value="5y">Last 5 years</option>
          <option value="all">All ({station.first_date.slice(0, 4)}-{station.last_date.slice(0, 4)})</option>
          {years.map((y) => <option key={y} value={String(y)}>{y}</option>)}
        </Select>
        {station.has_forecast_model && (
          <label className="flex items-center gap-2 pb-2 text-[13px] text-ink-2">
            <input type="checkbox" checked={showModel} onChange={(e) => setShowModel(e.target.checked)}
                   className="h-4 w-4 accent-series-1" />
            Show model predictions
          </label>
        )}
      </div>

      <div className="grid gap-6 xl:grid-cols-[1fr_300px]">
        <Card title={`${station.name} - ${VARIABLE_LABELS[variable].toLowerCase()}`}
              subtitle={`${fmtDate(start)} to ${fmtDate(end)}`}
              action={<DataTypeBadge type={station.data_type} />}>
          <ErrorBox error={series.error} />
          {series.loading ? <Loading /> : <Chart data={traces} layout={layout} height={440}
                                                 label={`${station.name} ${variable} chart`} />}
          {series.data?.data_types?.modelled_operational && (
            <Note>Dotted line: GloFAS <strong>operational</strong> values ({fmtDate(series.data.data_types.modelled_operational.first_date)} onward).
              They come from the operational forecast system, not the consolidated reanalysis that ends on
              {" "}{fmtDate(series.data.data_types.modelled_reanalysis?.last_date || "2025-05-31")}, and may change when the reanalysis is extended.
              Models are trained and scored on the reanalysis only.</Note>
          )}
          {modelOn && predictions.data && predictions.data.values.length === 0 && (
            <Note>Model predictions exist only for the test years
              ({fmtDate(predictions.data.model.trained_until)} onward). Choose a later period to compare.</Note>
          )}
        </Card>

        <div className="space-y-6">
          <Card title="Site information">
            <dl className="space-y-2.5 text-[13px]">
              {[
                ["River", station.river],
                ["Data", station.data_type === "observed_gauge" ? "Measured" : "Model output (GloFAS)"],
                ["Operator", station.operator || "-"],
                ["Catchment", station.catchment_area_km2 ? `${fmtNumber(station.catchment_area_km2)} km²` : "-"],
                ["Record", `${fmtDate(station.first_date)} - ${fmtDate(station.last_date)}`],
                ["Location", station.latitude ? `${station.latitude.toFixed(2)}°N, ${station.longitude.toFixed(2)}°E` : "-"],
              ].map(([k, v]) => (
                <div key={k} className="flex justify-between gap-4">
                  <dt className="text-ink-3">{k}</dt><dd className="text-right text-ink-1">{v}</dd>
                </div>
              ))}
            </dl>
            {station.location_note && <p className="mt-3 text-[12px] text-ink-3">{station.location_note}</p>}
            <p className="mt-2 text-[12px] text-ink-3">Source: {station.source}</p>
          </Card>

          {modelOn && m && (
            <Card title="Observed vs predicted" subtitle="Model scores on its test years">
              <dl className="space-y-2.5 text-[13px]">
                {[
                  ["Model", ALGORITHM_NAMES[predictions.data.model.algorithm]],
                  ["Average error (MAE)", `${fmtNumber(m.mae)} m³/s`],
                  ["RMSE", `${fmtNumber(m.rmse)} m³/s`],
                  ["NSE", m.nse.toFixed(4)],
                  ["Better than persistence", fmtPercent(m.rmse_skill_vs_persistence)],
                ].map(([k, v]) => (
                  <div key={k} className="flex justify-between gap-4">
                    <dt className="text-ink-3">{k}</dt><dd className="tabular text-right text-ink-1">{v}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-3 text-[12px] text-ink-3">
                Compared with {predictions.data.model.target_data_type === "observed_gauge" ? "WAPDA measurements" : "GloFAS model output"}.
                Version {predictions.data.model.model_version}.
              </p>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
