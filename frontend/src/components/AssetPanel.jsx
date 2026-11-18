// frontend/src/components/AssetPanel.jsx
import { useStore } from "../store.jsx";
import TrendChart from "./TrendChart.jsx";
import { STATE_COLORS } from "./PlantLayout.jsx";

export default function AssetPanel({ assetId }) {
  const { state } = useStore();
  
  const assetConfig = state.layout?.assets.find(a => a.id === assetId);
  const assetState = state.assets[assetId];
  
  if (!assetConfig || !assetState) return <p>Cargando datos del activo...</p>;

  // Formateador de predicción
  const etaText = assetState.eta_s != null && assetState.eta_variable
    ? `Previsión: ${assetState.eta_variable} alcanzará el límite en ~${Math.floor(assetState.eta_s / 60)} min ${Math.floor(assetState.eta_s % 60)} s`
    : "Sin previsiones críticas";

  return (
    <div style={{ border: "1px solid #ddd", borderRadius: 8, padding: 16, marginTop: 16 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h2 style={{ margin: 0 }}>{assetConfig.name} ({assetId})</h2>
        <span style={{ background: STATE_COLORS[assetState.state] || "#9e9e9e", color: "#fff", padding: "4px 8px", borderRadius: 4, fontWeight: "bold" }}>
          {assetState.state}
        </span>
      </div>

      <div style={{ margin: "16px 0", padding: 12, background: "#f9f9f9", borderRadius: 4 }}>
        <strong>Health Indicator (HI):</strong> {((assetState.hi || 1) * 100).toFixed(1)}%
        <div style={{ background: "#ddd", height: 8, borderRadius: 4, marginTop: 4 }}>
          <div style={{ background: STATE_COLORS[assetState.state], height: "100%", width: `${(assetState.hi || 1) * 100}%`, borderRadius: 4 }} />
        </div>
        <p style={{ margin: "8px 0 0 0", fontSize: 13, color: assetState.eta_s <= 120 ? "#c62828" : "#333", fontWeight: "bold" }}>
          ⏱ {etaText}
        </p>
      </div>

      <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13, textAlign: "left" }}>
        <thead>
          <tr style={{ borderBottom: "2px solid #ccc" }}>
            <th>Variable</th><th>Valor Actual</th><th>Nominal</th><th>Alarma (B-A)</th><th>Sensor</th>
          </tr>
        </thead>
        <tbody>
          {assetConfig.sensors.map(s => {
            const live = state.sensors[s.id];
            const dev = assetState.deviations?.[s.variable];
            const sympColor = dev?.symptom === "HIGH" ? "#c62828" : dev?.symptom === "LOW" ? "#1565c0" : "#2e7d32";
            
            return (
              <tr key={s.id} style={{ borderBottom: "1px solid #eee" }}>
                <td style={{ padding: "8px 0" }}>{s.variable} ({s.unit})</td>
                <td style={{ fontWeight: "bold", color: sympColor }}>
                  {live?.value != null ? live.value.toFixed(2) : "N/A"}
                </td>
                <td>{s.nominal}</td>
                <td>{s.alarm_low || "-"} / {s.alarm_high || "-"}</td>
                <td>
                  <span style={{ fontSize: 11, background: live?.status === "OK" ? "#e8f5e9" : "#ffebee", padding: "2px 6px", borderRadius: 12 }}>
                    {live?.status || "DESCONOCIDO"}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16, marginTop: 16 }}>
        {assetConfig.sensors.map(s => (
          <TrendChart key={s.id} sensor={{ ...s, asset_id: assetId }} />
        ))}
      </div>
    </div>
  );
}