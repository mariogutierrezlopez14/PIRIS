// frontend/src/App.jsx — navegación por pestañas (§9.2) y vista Planta (§9.1).
import { Suspense, lazy, useState } from "react";
import { useStore } from "./store.jsx";
import Header from "./components/Header.jsx";
import PlantLayout from "./components/PlantLayout.jsx";
import { hasWebGL } from "./components/webgl.js";
const Plant3D = lazy(() => import("./components/Plant3D.jsx"));   // three.js solo se carga si se usa el 3D
import AssetPanel from "./components/AssetPanel.jsx";
import SimulationPanel from "./components/SimulationPanel.jsx";
import AlertsView from "./components/AlertsView.jsx";
import WorkOrdersView from "./components/WorkOrdersView.jsx";
import { Chip, PRIORITY_COLORS } from "./components/ui.jsx";

function AlertCounters({ onOpen }) {
  const { state } = useStore();
  const open = Object.values(state.alerts).filter((a) => ["ACTIVE", "IN_PROGRESS"].includes(a.status));
  const count = (p) => open.filter((a) => a.priority === p && !a.parent_alert_id).length;
  const derived = open.filter((a) => a.parent_alert_id).length;
  return (
    <div onClick={onOpen} title="Ver alertas" style={{ display: "flex", gap: 8, alignItems: "center", cursor: "pointer", margin: "4px 0 8px" }}>
      <strong style={{ fontSize: 13 }}>Alertas abiertas:</strong>
      {["CRITICAL", "WARNING", "INFO"].map((p) => (
        <Chip key={p} color={PRIORITY_COLORS[p]} outline={count(p) === 0}>{p} {count(p)}</Chip>
      ))}
      {derived > 0 && <span style={{ fontSize: 12, color: "#555" }}>+ {derived} derivadas</span>}
    </div>
  );
}

const WEBGL = hasWebGL();   // CU-1.1 A2: sin aceleración 3D se usa el plano 2D

export default function App() {
  const [view, setView] = useState("planta");
  const [selectedAsset, setSelectedAsset] = useState(null);
  const [mode, setMode] = useState(WEBGL ? "3d" : "2d");

  return (
    <div style={{ fontFamily: "system-ui", maxWidth: 1480, margin: "0 auto" }}>
      <Header view={view} setView={setView} />

      <main style={{ padding: "0 16px 32px" }}>
        {view === "planta" && (
          <div style={{ display: "flex", gap: 24, alignItems: "flex-start" }}>
            <div style={{ flex: mode === "3d" ? "0 0 720px" : "0 0 520px", position: "sticky", top: 8 }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                <AlertCounters onOpen={() => setView("alertas")} />
                <div role="group" aria-label="Vista del plano" style={{ display: "flex", border: "1px solid #ccc", borderRadius: 4, overflow: "hidden" }}>
                  {[["3d", "Gemelo 3D"], ["2d", "Plano 2D"]].map(([m, label]) => (
                    <button key={m} disabled={m === "3d" && !WEBGL} onClick={() => setMode(m)} style={{
                      border: "none", padding: "4px 10px", cursor: "pointer", fontSize: 12, fontWeight: 600,
                      background: mode === m ? "#1565c0" : "#fff", color: mode === m ? "#fff" : "#333",
                    }}>{label}</button>
                  ))}
                </div>
              </div>
              {!WEBGL && <p style={{ fontSize: 12, color: "#c62828" }}>Este navegador no admite 3D (WebGL): se muestra el plano 2D.</p>}
              {mode === "3d"
                ? <Suspense fallback={<p>Cargando el gemelo 3D…</p>}><Plant3D onSelect={setSelectedAsset} selected={selectedAsset} /></Suspense>
                : <PlantLayout onSelect={setSelectedAsset} selected={selectedAsset} />}
            </div>
            <div style={{ flex: 1, minWidth: 0 }}>
              {selectedAsset ? (
                <AssetPanel assetId={selectedAsset} onOpenAlerts={() => setView("alertas")} />
              ) : (
                <div style={{ padding: 32, textAlign: "center", color: "#666", background: "#f9f9f9", borderRadius: 8 }}>
                  Selecciona un activo en el plano para ver su estado y variables en tiempo real.
                </div>
              )}
            </div>
          </div>
        )}
        {view === "alertas" && <AlertsView />}
        {view === "ots" && <WorkOrdersView />}
        {view === "simulacion" && <SimulationPanel />}
      </main>
    </div>
  );
}
