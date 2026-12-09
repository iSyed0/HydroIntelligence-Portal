// Page routes. Each page is loaded only when first opened ("lazy"), so the large
// chart and map libraries do not slow down the first screen.
import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router-dom";
import Layout from "./components/Layout.jsx";
import { Loading } from "./components/ui.jsx";

const Overview = lazy(() => import("./pages/Overview.jsx"));
const RiverMonitoring = lazy(() => import("./pages/RiverMonitoring.jsx"));
const Forecasting = lazy(() => import("./pages/Forecasting.jsx"));
const FloodMapping = lazy(() => import("./pages/FloodMapping.jsx"));
const DataManagement = lazy(() => import("./pages/DataManagement.jsx"));

function NotFound() {
  return <p className="text-ink-2">Page not found.</p>;
}

export default function App() {
  return (
    <Suspense fallback={<Loading label="Loading page..." />}>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<Overview />} />
          <Route path="rivers" element={<RiverMonitoring />} />
          <Route path="forecasting" element={<Forecasting />} />
          <Route path="flood-map" element={<FloodMapping />} />
          <Route path="data" element={<DataManagement />} />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </Suspense>
  );
}
