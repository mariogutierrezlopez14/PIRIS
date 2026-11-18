import { useStore } from "../store.jsx";

export default function WorkOrdersView() {
  const { state } = useStore();
  const wos = Object.values(state.workOrders);
  
  const isTech = state.role === "TECHNICIAN";
  const displayedWos = isTech ? wos.filter(w => w.technician_id === state.technicianId) : wos;

  const getStatusColor = (status) => {
    switch (status) {
      case "ASSIGNED": return "#546e7a";
      case "IN_PROGRESS": return "#1565c0";
      case "IN_VERIFICATION": return "#f9a825";
      case "REOPENED": return "#c62828";
      case "CLOSED": return "#2e7d32";
      default: return "#999";
    }
  };

  return (
    <div>
      <h2>{isTech ? "Mis Órdenes de Trabajo" : "Panel de Control de Órdenes (Jefe)"}</h2>
      
      {displayedWos.length === 0 ? <p>No hay órdenes de trabajo activas.</p> : (
        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          {displayedWos.map(wo => (
            <div key={wo.id} style={{ border: `1px solid ${wo.status === "REOPENED" ? "#c62828" : "#ddd"}`, borderRadius: 8, padding: 16, background: wo.status === "REOPENED" ? "#ffebee" : "#fff" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid #eee", paddingBottom: 8, marginBottom: 8 }}>
                <h3 style={{ margin: 0 }}>OT #{wo.id} — {wo.asset_id}</h3>
                <span style={{ fontSize: 12, fontWeight: "bold", padding: "4px 8px", borderRadius: 4, color: "#fff", background: getStatusColor(wo.status) }}>
                  {wo.status}
                </span>
              </div>
              
              {wo.status === "REOPENED" && (
                <div style={{ background: "#c62828", color: "#fff", padding: 8, borderRadius: 4, marginBottom: 12, fontWeight: "bold" }}>
                  ⚠️ Reparación insuficiente: La anomalía persiste.
                </div>
              )}

              <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr", gap: 16 }}>
                <div>
                  <p style={{ margin: "0 0 4px 0", fontSize: 13 }}><strong>Diagnóstico original:</strong> {wo.diagnosis_snapshot?.name}</p>
                  <p style={{ margin: "0 0 4px 0", fontSize: 13 }}><strong>Instrucciones:</strong> {wo.instructions}</p>
                  {!isTech && <p style={{ margin: "0 0 4px 0", fontSize: 13 }}><strong>Técnico asignado:</strong> {wo.technician_name}</p>}
                </div>
                
                {isTech && wo.status !== "CLOSED" && wo.status !== "IN_VERIFICATION" && (
                  <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    <button style={{ padding: 8, background: "#1565c0", color: "#fff", border: "none", borderRadius: 4, cursor: "pointer" }}>
                      {wo.status === "ASSIGNED" || wo.status === "REOPENED" ? "Iniciar Trabajo" : "Completar Reparación"}
                    </button>
                    {wo.status === "IN_PROGRESS" && (
                      <button style={{ padding: 8, background: "#eee", color: "#333", border: "1px solid #ccc", borderRadius: 4, cursor: "pointer" }}>
                        Guardar Borrador
                      </button>
                    )}
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}