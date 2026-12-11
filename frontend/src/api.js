// All calls to the HydroAI API go through here.
// - Builds the URL with query parameters (empty values are left out).
// - Turns API errors into JavaScript errors carrying the API's own message ("detail"),
//   so pages can show e.g. "Unknown site 'x'" instead of a generic failure.

const BASE = import.meta.env.VITE_API_URL || ""; // "" = same address, forwarded by Vite to port 8000

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function request(path, { params, body, method = "GET" } = {}) {
  const url = new URL(BASE + path, window.location.origin);
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") url.searchParams.set(key, value);
  });
  let response;
  try {
    response = await fetch(url, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("Cannot reach the HydroAI API. Is the backend running on port 8000?", 0);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = Array.isArray(data?.detail)
      ? data.detail.map((d) => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join("; ") // validation errors (422)
      : data?.detail;
    throw new ApiError(detail || `Request failed (HTTP ${response.status})`, response.status);
  }
  return data;
}

export const api = {
  // Check it really is the HydroAI API: another program on the same port could also answer /health.
  health: () => request("/health").then((data) => {
    if (data?.service !== "hydroai-api") {
      throw new ApiError("Another program is answering on the API port, not the HydroAI API. Start HydroAI with "
                         + "scripts\\start_dev.ps1 - it picks a free port automatically.", 0);
    }
    return data;
  }),
  stations: () => request("/api/v1/stations"),
  observations: (params) => request("/api/v1/observations", { params }),
  rainfall: (params) => request("/api/v1/rainfall", { params }),
  predictions: (params) => request("/api/v1/predictions", { params }),
  forecast: (siteId, basedOnDate) =>
    request("/api/v1/predictions/discharge", {
      method: "POST",
      body: { site_id: siteId, based_on_date: basedOnDate || null },
    }),
  models: (params) => request("/api/v1/models", { params }),
  anomalies: (params) => request("/api/v1/anomalies", { params }),
  floodMaps: (params) => request("/api/v1/flood-maps", { params }),
  catchments: (params) => request("/api/v1/catchments", { params }),
  rivers: (params) => request("/api/v1/rivers", { params }),
  boundaries: (params) => request("/api/v1/boundaries", { params }),
  pipelineStatus: () => request("/api/v1/pipeline/status"),
  pipelineHistory: () => request("/api/v1/pipeline/history"),
  quality: () => request("/api/v1/quality/summary"),
  monitoring: () => request("/api/v1/monitoring"),
  tomorrow: () => request("/api/v1/forecasts/tomorrow"),
};
