// frontend/src/components/Header.jsx
import { useStore } from "../store.jsx";

export default function Header({ view, setView }) {
  const { state, dispatch } = useStore();

  const handleRoleChange = (e) => {
    dispatch({ type: "role", role: e.target.value });
  };

  return (
    <header style={{ borderBottom: "1px solid #ddd", marginBottom: 16 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 16px" }}>
        <h1 style={{ margin: 0, fontSize: 20 }}>PIRIS Digital Twin</h1>
        
        <div style={{ display: "flex", gap: 16, alignItems: "center" }}>
          <select value={state.role} onChange={handleRoleChange} style={{ padding: 4 }}>
            <option value="OPERATOR">Operador</option>
            <option value="MANAGER">Jefe de mantenimiento</option>
            <option value="TECHNICIAN">Técnico (T-01)</option>
          </select>
          
          <span style={{ fontSize: 12, color: state.connected ? "#2e7d32" : "#c62828" }}>
            ● {state.connected ? "Conectado WS" : "Desconectado"}
          </span>
        </div>
      </div>

      <div style={{ background: "#ffeb3b", color: "#000", textAlign: "center", padding: 4, fontWeight: "bold", fontSize: 12 }}>
        DATOS SIMULADOS 
        {state.simStatus?.active_faults?.length > 0 && ` — Fallos activos: ${state.simStatus.active_faults.map(f => f.scenario).join(", ")}`}
      </div>

      <nav style={{ display: "flex", gap: 16, padding: "8px 16px", background: "#f5f5f5" }}>
        {["planta", "alertas", "ots", "simulacion"].map(v => (
          <button 
            key={v} 
            onClick={() => setView(v)}
            style={{ 
              fontWeight: view === v ? "bold" : "normal", 
              border: "none", background: "none", cursor: "pointer", textTransform: "capitalize" 
            }}
          >
            {v}
          </button>
        ))}
      </nav>

      {/* Toasts de alertas primarias */}
      <div style={{ position: "fixed", top: 16, right: 16, zIndex: 999 }}>
        {state.toasts.map(t => (
          <div key={t.id} style={{ background: t.level === "CRITICAL" ? "#c62828" : "#f9a825", color: "#fff", padding: "12px 24px", marginBottom: 8, borderRadius: 4, boxShadow: "0 2px 5px rgba(0,0,0,0.2)" }}>
            {t.text}
          </div>
        ))}
      </div>
    </header>
  );
}