// Page 1 - Overview: headline numbers, the latest year of river flow, recent
// anomalies and pipeline status. "Latest" always means latest AVAILABLE data,
// and the date is shown, because the data is historical (not a live feed).
import { useMemo } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApi } from "../useApi";
import Chart, { useColors } from "../components/Chart.jsx";
import { PageTitle } from "../components/Layout.jsx";
import { Card, DataTypeBadge, Disclaimer, ErrorBox, Loading, StatTile, Table } from "../components/ui.jsx";
import { addDays, fmtDate, fmtDateTime, fmtNumber, titleCase } from "../format";
import { TYPE_LABELS, dashFor, splitByType } from "../series";

function useLatestFlow({ station, variable }) {
  const start = addDays(station.last_date, -364);
  const { data, error, loading } = useApi(
    () => api.observations({ site_id: station.site_id, variable, start }), [station.site_id]);
  const last = data?.values.at(-1);
  return { data, error, loading, last };
}

function FlowChart({ series, label }) {
  const c = useColors();
  // One line per data type (GloFAS reanalysis solid, operational dotted).
  const traces = useMemo(() => series ? splitByType(series.values).map((seg) => ({
    x: seg.x, y: seg.y, type: "scatter", mode: "lines", line: { color: c.series1, width: 2, dash: dashFor(seg.type) },
    name: TYPE_LABELS[seg.type] || label, hovertemplate: "%{y:,.0f} m³/s<extra></extra>",
  })) : [], [series, c, label]);
  return <Chart data={traces} height={240} label={label}
                layout={{ yaxis: { title: "m³/s", rangemode: "tozero" }, xaxis: { type: "date" } }} />;
}

export default function Overview() {
  const stations = useApi(api.stations);
  const list = stations.data || [];
  const kalabagh = list.find((s) => s.site_id === "kalabagh");
  const tarbela = list.find((s) => s.site_id === "tarbela");

  return (
    <>
      <PageTitle eyebrow="Data" title="Basin Overview"
                 description="Indus River Basin at a glance. Values are the latest AVAILABLE in the database - the data is historical, not a live feed." />
      <ErrorBox error={stations.error} />
      {stations.loading && <Loading />}
      {kalabagh && tarbela && <Dashboard stations={list} kalabagh={kalabagh} tarbela={tarbela} />}
    </>
  );
}

function Dashboard({ stations, kalabagh, tarbela }) {
  const kalabaghFlow = useLatestFlow({ station: kalabagh, variable: "discharge" });
  const tarbelaFlow = useLatestFlow({ station: tarbela, variable: "inflow" });
  const forecast = useApi(() => api.forecast("kalabagh"), []);
  // Rain may end a few days before the river data (ERA5 is published ~5 days late), so take
  // the last 30 days that actually have rain data.
  const rain = useApi(() => api.rainfall({ site_id: "kalabagh", start: addDays(kalabagh.last_date, -60) })
    .then((r) => {
      const last30 = r.values.slice(-30);
      return { ...r, last30_mm: last30.reduce((n, v) => n + (v.precipitation_mm || 0), 0),
               from: last30[0]?.date, to: last30.at(-1)?.date };
    }), []);
  const anomalies = useApi(() => api.anomalies({ limit: 5000 }), []);
  const status = useApi(api.pipelineStatus, []);

  const modelled = stations.filter((s) => s.data_type === "modelled_reanalysis").length;
  const f = forecast.data;

  return (
    <div className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6">
        <StatTile label="River sites" value={stations.length}
                  detail={`${stations.length - modelled} measured (WAPDA) · ${modelled} modelled (GloFAS)`} />
        <StatTile label="Kalabagh discharge" badge={<DataTypeBadge type={kalabaghFlow.last?.data_type || "modelled_reanalysis"} />}
                  loading={kalabaghFlow.loading} error={kalabaghFlow.error}
                  value={fmtNumber(kalabaghFlow.last?.value)} unit="m³/s"
                  detail={`on ${fmtDate(kalabaghFlow.last?.date)} (${TYPE_LABELS[kalabaghFlow.last?.data_type] || "GloFAS"})`} />
        <StatTile label="Tarbela inflow" badge={<DataTypeBadge type="observed_gauge" />}
                  loading={tarbelaFlow.loading} error={tarbelaFlow.error}
                  value={fmtNumber(tarbelaFlow.last?.value)} unit="m³/s"
                  detail={`on ${fmtDate(tarbelaFlow.last?.date)} (WAPDA)`} />
        <StatTile label="Next-day forecast, Kalabagh" badge={<DataTypeBadge type={f?.input_data_type || "modelled_reanalysis"} />}
                  loading={forecast.loading} error={forecast.error}
                  value={fmtNumber(f?.predicted_m3s)} unit="m³/s"
                  detail={f && `for ${fmtDate(f.issued_for_date)} · today ${fmtNumber(f.persistence_m3s)} m³/s`} />
        <StatTile label="Rain, Kalabagh catchment" badge={<DataTypeBadge type="modelled_reanalysis" />}
                  loading={rain.loading} error={rain.error}
                  value={fmtNumber(rain.data?.last30_mm, 1)} unit="mm"
                  detail={rain.data && `${fmtDate(rain.data.from)} - ${fmtDate(rain.data.to)} · ERA5 mean of ${rain.data.points_used.length} points`} />
        <StatTile label="Unusual days (all sites)" loading={anomalies.loading} error={anomalies.error}
                  value={anomalies.data && fmtNumber(anomalies.data.count)}
                  detail={anomalies.data && `${anomalies.data.anomalies.filter((a) => a.method === "rules").length} by cleaning rules · ${
                    anomalies.data.anomalies.filter((a) => a.method === "isolation_forest").length} by Isolation Forest`} />
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card title="Kalabagh discharge - last 12 months of data"
              subtitle="GloFAS model output, Indus main stem. Dotted = operational values (recent days)"
              action={<DataTypeBadge type={kalabaghFlow.last?.data_type || "modelled_reanalysis"} />}>
          {kalabaghFlow.loading ? <Loading /> : <FlowChart series={kalabaghFlow.data} label="Kalabagh discharge" />}
        </Card>
        <Card title="Tarbela inflow - last 12 months of data" subtitle="Measured by WAPDA"
              action={<DataTypeBadge type="observed_gauge" />}>
          {tarbelaFlow.loading ? <Loading /> : <FlowChart series={tarbelaFlow.data} label="Tarbela inflow" />}
        </Card>
      </div>

      <div className="grid gap-6 xl:grid-cols-[3fr_2fr]">
        <Card title="Recent unusual days" subtitle="From the cleaning rules and the Isolation Forest model"
              action={<Link to="/data" className="text-[13px] font-medium text-series-1 hover:underline">Data quality →</Link>}>
          <ErrorBox error={anomalies.error} />
          {anomalies.loading ? <Loading /> : anomalies.data && (
            <Table columns={[
              { key: "date", label: "Date", render: (r) => fmtDate(r.date) },
              { key: "site_id", label: "Site", render: (r) => titleCase(r.site_id) },
              { key: "flag", label: "Found by", render: (r) => r.method === "isolation_forest"
                  ? <span title={r.description}>Isolation Forest{r.in_flood_event ? " · in flood event" : ""}</span>
                  : <span title={r.description}>Rule: {titleCase(r.flag)}</span> },
              { key: "why", label: "Why", render: (r) => <span className="text-ink-2">{r.description.split(" (")[0]}</span> },
              { key: "value", label: "Value (m³/s)", align: "right", render: (r) => fmtNumber(r.value) },
              { key: "type", label: "Data", render: (r) => <DataTypeBadge type={r.data_type} /> },
            ]} rows={anomalies.data.anomalies.slice(0, 6)} />
          )}
        </Card>
        <Card title="Pipeline status"
              action={<Link to="/data" className="text-[13px] font-medium text-series-1 hover:underline">Details →</Link>}>
          <ErrorBox error={status.error} />
          {status.loading ? <Loading /> : status.data && (
            <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2.5 text-[13px]">
              <dt className="text-ink-3">Database</dt>
              <dd className="text-ink-1">{status.data.database_ok ? "Connected" : "Unavailable"}</dd>
              <dt className="text-ink-3">Tables</dt>
              <dd className="tabular text-ink-1">
                {status.data.tables.length} tables · {fmtNumber(status.data.tables.reduce((n, t) => n + t.rows, 0))} rows
              </dd>
              <dt className="text-ink-3">Model version</dt>
              <dd className="tabular text-ink-1">{status.data.latest_model_version}</dd>
              <dt className="text-ink-3">Models trained</dt>
              <dd className="text-ink-1">{fmtDateTime(status.data.latest_model_trained_at)}</dd>
              <dt className="text-ink-3">Features built</dt>
              <dd className="text-ink-1">{fmtDateTime(status.data.gold_built_at)}</dd>
              <dt className="text-ink-3">Quality report</dt>
              <dd className="text-ink-1">{status.data.latest_quality_report}</dd>
            </dl>
          )}
        </Card>
      </div>

      <Disclaimer />
    </div>
  );
}
