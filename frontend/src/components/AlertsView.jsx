import { useState } from "react";
import { useStore } from "../store.jsx";

export default function AlertsView() {
  const { state } = useStore();
  const [selectedId, setSelectedId] = useState(null);

  const alerts = Object.values(state.alerts).sort((a, b) => b.score - a.score);
  const selected = state.alerts[selectedId];

  const getPriorityColor = (priority) => {
    return priority === "CRITICAL" ? "#c62828" : priority === "WARNING" ? "#f9a825" : "#546e7a";
  };

  return (
    <div style={{ display: "flex", gap: 24, alignItems: "flex-start", height: "80vh" }}>
      {/* Lista de alertas */}
      <div style={{ flex: "0 0 350px", overflowY: "auto", borderRight: "1px solid #eee", paddingRight: 16 }}>
        <h2 style={{ marginTop: 0 }}>Alertas Activas</h2>
        {alerts.length === 0 ? <p>No hay alertas.</p> : alerts.map(a => (
          <div 
            key={a.id} 
            onClick={() => setSelectedId(a.id)}
            style={{ 
              padding: 12, marginBottom: 8, cursor: "pointer", borderRadius: 6,
              border: `1px solid ${selectedId === a.id ? "#1565c0" : "#ddd"}`,
              background: selectedId === a.id ? "#e3f2fd" : "#fff"
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
              <strong>{a.asset_id}</strong>
              <span style={{ fontSize: 11, padding: "2px 6px", borderRadius: 12, color: "#fff", background: getPriorityColor(a.priority) }}>
                {a.priority}
              </span>
            </div>
            <div style={{ fontSize: 13, color: "#555" }}>{a.diagnosis?.name || "No identificada"}</div>
            <div style={{ fontSize: 12, color: "#888", marginTop: 4 }}>Score: {a.score.toFixed(1)}</div>
            {a.children?.length > 0 && (
              <div style={{ fontSize: 11, color: "#1565c0", marginTop: 4 }}>↳ {a.children.length} derivadas</div>
            )}
          </div>
        ))}
      </div>

      {/* Detalle de alerta */}
      <div style={{ flex: 1, padding: "0 16px" }}>
        {selected ? (
          <div>
            <h2>Detalle de Alerta #{selected.id} — {selected.asset_id}</h2>
            <div style={{ background: "#f5f5f5", padding: 16, borderRadius: 8, marginBottom: 16 }}>
              <h3 style={{ margin: "0 0 8px 0", color: "#c62828" }}>Causa más probable</h3>
              <p style={{ margin: 0, fontSize: 18, fontWeight: "bold" }}>{selected.diagnosis?.name}</p>
              <div style={{ marginTop: 8 }}>
                <strong>Confianza:</strong> {(selected.diagnosis?.confidence * 100).toFixed(1)}%
                <div style={{ background: "#ddd", height: 8, borderRadius: 4, width: "100%", marginTop: 4 }}>
                  <div style={{ background: "#2e7d32", height: "100%", borderRadius: 4, width: `${selected.diagnosis?.confidence * 100}%` }} />
                </div>
              </div>
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
              <div style={{ border: "1px solid #ddd", padding: 12, borderRadius: 8 }}>
                <h4>Desglose de Score</h4>
                <ul style={{ fontSize: 13, paddingLeft: 20 }}>
                  <li>RPN (S×O×D): <strong>{selected.rpn}</strong></li>
                  <li>Criticidad normalizada: <strong>{selected.criticality}/5</strong></li>
                  <li>Factor de impacto (cascada): <strong>×{selected.impact_factor}</strong></li>
                  <li>Urgencia de degradación (2-HI): <strong>×{(2 - selected.hi).toFixed(2)}</strong></li>
                </ul>
                <div style={{ fontWeight: "bold", textAlign: "right" }}>Total: {selected.score.toFixed(1)}</div>
              </div>

              <div style={{ border: "1px solid #ddd", padding: 12, borderRadius: 8 }}>
                <h4>Acción Recomendada ({selected.diagnosis?.specialty})</h4>
                <p style={{ fontSize: 13 }}>{selected.diagnosis?.action}</p>
                {state.role === "MANAGER" && (
                  <button style={{ width: "100%", padding: 8, background: "#1565c0", color: "#fff", border: "none", borderRadius: 4, cursor: "pointer" }}>
                    Crear Orden de Trabajo
                  </button>
                )}
              </div>
            </div>
          </div>
        ) : (
          <div style={{ color: "#888", marginTop: 40, textAlign: "center" }}>Selecciona una alerta para ver el detalle.</div>
        )}
      </div>
    </div>
  );
}