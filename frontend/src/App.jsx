//import { useState } from "react";
//import { useStore } from "./store.jsx";
//import PlantLayout from "./components/PlantLayout.jsx";
//import TrendChart from "./components/TrendChart.jsx";

//export default function App() {
//  const { state } = useStore();
//  const [selected, setSelected] = useState(null);
//  const asset = state.layout?.assets.find((a) => a.id === selected);
//  return (
//    <main style={{ fontFamily: "system-ui", padding: 16 }}>
//      <header>PIRIS · {state.connected ? "conectado" : "desconectado"} · DATOS SIMULADOS</header>
//      <PlantLayout onSelect={setSelected} selected={selected} />
//      {asset && asset.sensors.map((s) => <TrendChart key={s.id} sensor={{ ...s, asset_id: asset.id }} />)}
//    </main>
//  );
//}

// frontend/src/App.jsx
import { useState, useEffect } from "react";
import { useStore } from "./store.jsx";
import { MOCK_ALERTS, MOCK_WORK_ORDERS } from "./mock.js";
import Header from "./components/Header.jsx";
import PlantLayout from "./components/PlantLayout.jsx";
import AssetPanel from "./components/AssetPanel.jsx";
import SimulationPanel from "./components/SimulationPanel.jsx";
import AlertsView from "./components/AlertsView.jsx";
import WorkOrdersView from "./components/WorkOrdersView.jsx";

// IMPORTANTE: Deberás crear AlertsView.jsx y WorkOrdersView.jsx basándote en MOCK_ALERTS y MOCK_WORK_ORDERS
// import AlertsView from "./components/AlertsView.jsx";
// import WorkOrdersView from "./components/WorkOrdersView.jsx";

export default function App() {
  const { state, dispatch } = useStore();
  const [view, setView] = useState("planta");
  const [selectedAsset, setSelectedAsset] = useState(null);

  // Carga de mocks temporal para H1/H2 hasta que Alejandro y Carlos integren el backend REST
  useEffect(() => {
    if (Object.keys(state.alerts).length === 0) {
      dispatch({ type: "alerts", alerts: MOCK_ALERTS });
    }
    if (Object.keys(state.workOrders).length === 0) {
      dispatch({ type: "work_orders", work_orders: MOCK_WORK_ORDERS });
    }
  }, []);

  return (
    <div style={{ fontFamily: "system-ui", maxWidth: 1200, margin: "0 auto" }}>
      <Header view={view} setView={setView} />
      
      <main style={{ padding: "0 16px" }}>
        {view === "planta" && (
          <div style={{ display: "flex", gap: 24, alignItems: "flex-start" }}>
            <div style={{ flex: "0 0 600px" }}>
              <PlantLayout onSelect={setSelectedAsset} selected={selectedAsset} />
            </div>
            <div style={{ flex: 1 }}>
              {selectedAsset ? (
                <AssetPanel assetId={selectedAsset} />
              ) : (
                <div style={{ padding: 32, textAlign: "center", color: "#666", background: "#f9f9f9", borderRadius: 8 }}>
                  Selecciona un activo en el plano para ver su estado y variables en tiempo real.
                </div>
              )}
            </div>
          </div>
        )}

        {view === "alertas" && (
          <AlertsView />
        )}

        {view === "ots" && (
          <WorkOrdersView />
        )}

        {view === "simulacion" && <SimulationPanel />}
      </main>
    </div>
  );
}
