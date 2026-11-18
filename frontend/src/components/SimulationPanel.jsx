// frontend/src/components/SimulationPanel.jsx
import { useState } from "react";
import { useStore } from "../store.jsx";
import { apiFetch } from "../api.js";

const SCENARIOS = [
  { id: "PUMP_IMPELLER_WEAR", label: "Desgaste del rodete (Bomba)", type: "PUMP" },
  { id: "PUMP_BEARING_WEAR", label: "Desgaste rodamiento (Bomba)", type: "PUMP" },
  { id: "CNC_TOOL_WEAR", label: "Desgaste de herramienta (CNC)", type: "CNC" },
  { id: "SENSOR_STUCK", label: "Sensor Congelado", type: "ANY", needsSensor: true },
  { id: "COMM_LOSS", label: "Pérdida de Comunicación", type: "ANY" }
];

export default function SimulationPanel() {
  const { state } = useStore();
  const [scenario, setScenario] = useState("PUMP_IMPELLER_WEAR");
  const [assetId, setAssetId] = useState("P-01");
  const [sensorId, setSensorId] = useState("");
  const [rampS, setRampS] = useState(120);

  const selectedScenario = SCENARIOS.find(s => s.id === scenario);
  const assets = state.layout?.assets || [];
  
  // Filtra activos según el tipo de escenario
  const validAssets = assets.filter(a => selectedScenario?.type === "ANY" || a.type === selectedScenario?.type);
  const selectedAssetConfig = assets.find(a => a.id === assetId);

  const handleInject = async () => {
    try {
      await apiFetch("/simulation/inject", {
        method: "POST",
        body: JSON.stringify({
          scenario,
          asset_id: assetId,
          sensor_id: selectedScenario.needsSensor ? sensorId : null,
          ramp_s: Number(rampS)
        })
      }, state);
      alert("Fallo inyectado con éxito.");
    } catch (e) {
      alert("Error al inyectar: " + e.message);
    }
  };

  const handleRepair = async (targetAsset) => {
    try {
      await apiFetch(`/simulation/repair/${targetAsset}`, { method: "POST" }, state);
      alert(`Activo ${targetAsset} reparado.`);
    } catch (e) {
      alert("Error al reparar: " + e.message);
    }
  };

  return (
    <div style={{ maxWidth: 600, margin: "0 auto", padding: 24, border: "1px solid #ddd", borderRadius: 8 }}>
      <h2>Inyección de Anomalías</h2>
      
      <div style={{ display: "flex", flexDirection: "column", gap: 12, marginBottom: 24 }}>
        <label>
          <strong>Escenario:</strong>
          <select value={scenario} onChange={(e) => setScenario(e.target.value)} style={{ width: "100%", padding: 8, marginTop: 4 }}>
            {SCENARIOS.map(s => <option key={s.id} value={s.id}>{s.label}</option>)}
          </select>
        </label>

        <label>
          <strong>Activo:</strong>
          <select value={assetId} onChange={(e) => setAssetId(e.target.value)} style={{ width: "100%", padding: 8, marginTop: 4 }}>
            {validAssets.map(a => <option key={a.id} value={a.id}>{a.name} ({a.id})</option>)}
          </select>
        </label>

        {selectedScenario?.needsSensor && (
          <label>
            <strong>Sensor:</strong>
            <select value={sensorId} onChange={(e) => setSensorId(e.target.value)} style={{ width: "100%", padding: 8, marginTop: 4 }}>
              <option value="">Selecciona un sensor...</option>
              {selectedAssetConfig?.sensors.map(s => (
                <option key={s.id} value={s.id}>{s.variable}</option>
              ))}
            </select>
          </label>
        )}

        <label>
          <strong>Rampa (segundos):</strong>
          <input type="number" value={rampS} onChange={(e) => setRampS(e.target.value)} min={0} step={10} style={{ width: "100%", padding: 8, marginTop: 4 }} />
        </label>
      </div>

      <div style={{ display: "flex", gap: 12 }}>
        <button onClick={handleInject} style={{ flex: 1, padding: 12, background: "#c62828", color: "#fff", border: "none", borderRadius: 4, cursor: "pointer", fontWeight: "bold" }}>
          Inyectar Fallo
        </button>
        <button onClick={() => handleRepair(assetId)} style={{ flex: 1, padding: 12, background: "#2e7d32", color: "#fff", border: "none", borderRadius: 4, cursor: "pointer", fontWeight: "bold" }}>
          Reparar Activo
        </button>
      </div>
    </div>
  );
}