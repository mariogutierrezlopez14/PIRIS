// Cabecera (§9.1): rol + técnico, conexión, banda «DATOS SIMULADOS» con los fallos activos, pestañas y avisos.
import { useStore } from "../store.jsx";
import { isMechanicalScenario } from "./ui.jsx";

const TABS = [
  ["planta", "Planta"], ["alertas", "Alertas"], ["ots", "Órdenes de trabajo"], ["simulacion", "Simulación"],
];
const TOAST_BG = { CRITICAL: "#c62828", WARNING: "#f9a825", INFO: "#1565c0", OK: "#2e7d32" };

export default function Header({ view, setView }) {
  const { state, dispatch } = useStore();
  const openPrimaries = Object.values(state.alerts)
    .filter((a) => ["ACTIVE", "IN_PROGRESS"].includes(a.status) && !a.parent_alert_id).length;
  const myOpenWos = Object.values(state.workOrders)
    .filter((w) => w.status !== "CLOSED" && (state.role !== "TECHNICIAN" || w.technician_id === state.technicianId)).length;
  const faults = state.simStatus?.active_faults ?? [];

  return (
    <header style={{ borderBottom: "1px solid #ddd", marginBottom: 16 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 16px" }}>
        <h1 style={{ margin: 0, fontSize: 20 }}>PIRIS <span style={{ fontWeight: 400, color: "#666" }}>· gemelo digital</span></h1>

        <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
          <label style={{ fontSize: 13 }}>Rol{" "}
            <select aria-label="Rol" value={state.role} onChange={(e) => dispatch({ type: "role", role: e.target.value })} style={{ padding: 4 }}>
              <option value="OPERATOR">Operador</option>
              <option value="MANAGER">Jefe de mantenimiento</option>
              <option value="TECHNICIAN">Técnico</option>
            </select>
          </label>
          {state.role === "TECHNICIAN" && (
            <select aria-label="Técnico" value={state.technicianId}
                    onChange={(e) => dispatch({ type: "role", role: "TECHNICIAN", technicianId: e.target.value })} style={{ padding: 4 }}>
              {state.technicians.map((t) => <option key={t.id} value={t.id}>{t.name} ({t.specialty_name ?? t.specialty})</option>)}
            </select>
          )}
          <span style={{ fontSize: 12, color: state.connected ? "#2e7d32" : "#c62828" }}>
            ● {state.connected ? "Conectado" : "Desconectado"}
          </span>
        </div>
      </div>

      <div style={{ background: "#ffeb3b", color: "#000", textAlign: "center", padding: 4, fontWeight: "bold", fontSize: 12 }}>
        DATOS SIMULADOS
        {faults.length > 0 && ` — Fallos activos: ${faults.map((f) =>
          `${f.scenario} en ${f.sensor_id ?? f.asset_id}${isMechanicalScenario(f.scenario) ? ` (${Math.round(f.severity * 100)} %)` : ""}`).join(" · ")}`}
        {state.simStatus?.online === false && " — simulador desconectado"}
      </div>

      <nav style={{ display: "flex", gap: 8, padding: "8px 16px", background: "#f5f5f5" }}>
        {TABS.map(([v, label]) => (
          <button key={v} onClick={() => setView(v)} style={{
            fontWeight: view === v ? 700 : 400, border: "none", cursor: "pointer", padding: "6px 10px", borderRadius: 4,
            background: view === v ? "#e3f2fd" : "none",
          }}>
            {label}
            {v === "alertas" && openPrimaries > 0 && <span style={{ marginLeft: 6, color: "#c62828" }}>({openPrimaries})</span>}
            {v === "ots" && myOpenWos > 0 && <span style={{ marginLeft: 6, color: "#1565c0" }}>({myOpenWos})</span>}
          </button>
        ))}
      </nav>

      <div style={{ position: "fixed", top: 16, right: 16, zIndex: 999, width: 340 }}>
        {state.toasts.map((t) => (
          <div key={t.id} role="alert" style={{
            background: TOAST_BG[t.level] ?? "#455a64", color: t.level === "WARNING" ? "#000" : "#fff",
            padding: "12px 16px", marginBottom: 8, borderRadius: 4, boxShadow: "0 2px 6px rgba(0,0,0,.25)", fontWeight: 600,
          }}>{t.text}</div>
        ))}
      </div>
    </header>
  );
}
