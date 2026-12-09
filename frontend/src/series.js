// Split a daily series into one segment per data type, so a chart can draw e.g. the GloFAS
// reanalysis as a solid line and the later operational values as a dashed line.
// Each new segment starts with the last point of the previous one, so the line stays connected.
export const TYPE_LABELS = {
  modelled_reanalysis: "GloFAS reanalysis",
  modelled_operational: "GloFAS operational (recent)",
  observed_gauge: "WAPDA measured",
};

export function splitByType(values, x = (v) => v.date, y = (v) => v.value, type = (v) => v.data_type) {
  const segments = [];
  let current = null;
  values.forEach((v, i) => {
    if (!current || current.type !== type(v)) {
      current = { type: type(v), x: [], y: [] };
      if (i > 0) { current.x.push(x(values[i - 1])); current.y.push(y(values[i - 1])); }
      segments.push(current);
    }
    current.x.push(x(v));
    current.y.push(y(v));
  });
  return segments;
}

export const dashFor = (type) => (type === "modelled_operational" ? "dot" : "solid");
