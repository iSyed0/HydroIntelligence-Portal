// Small formatting helpers used across pages.

export const fmtNumber = (value, digits = 0) =>
  value === null || value === undefined || Number.isNaN(value)
    ? "-"
    : Number(value).toLocaleString("en-GB", { minimumFractionDigits: digits, maximumFractionDigits: digits });

export const fmtDate = (value) =>
  value ? new Date(`${String(value).slice(0, 10)}T00:00:00`).toLocaleDateString("en-GB", {
    day: "numeric", month: "short", year: "numeric",
  }) : "-";

export const fmtDateTime = (value) =>
  value ? new Date(value).toLocaleString("en-GB", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  }) : "-";

export const fmtPercent = (value, digits = 1) =>
  value === null || value === undefined ? "-" : `${value > 0 ? "+" : ""}${(value * 100).toFixed(digits)}%`;

export const addDays = (isoDate, days) => {
  const d = new Date(`${isoDate}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
};

export const titleCase = (text) =>
  String(text || "").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

export const ALGORITHM_NAMES = {
  persistence: "Persistence (tomorrow = today)",
  linear_regression: "Linear Regression",
  random_forest: "Random Forest",
  xgboost: "XGBoost",
};
