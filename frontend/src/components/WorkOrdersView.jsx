// Órdenes de trabajo (§9.1). Jefe/operador: tabla de todas. Técnico: «Mis órdenes» con
// Iniciar / Guardar borrador / Completar, aviso «Reparación insuficiente» y cuenta atrás de la verificación.
import { useEffect, useState } from "react";
import { useStore } from "../store.jsx";
import { apiFetch } from "../api.js";
import { Bar, Card, Chip, Message, WO_COLORS, WO_LABEL, btn, hhmmss, mmss } from "./ui.jsx";

function useNow(ms = 1000) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), ms); return () => clearInterval(t); }, [ms]);
  return now;
}

function Verification({ wo }) {
  const now = useNow();
  const v = wo.verification;
  if (!v?.started_at) return null;
  const window = v.window_s ?? 120;
  const elapsed = (now - new Date(v.started_at).getTime()) / 1000;
  if (wo.status === "IN_VERIFICATION") {
    return (
      <div style={{ fontSize: 13 }}>
        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
          <span>Verificando con datos nuevos… <strong>{mmss(window - elapsed)}</strong> restantes</span>
          <span>{v.evaluations ?? 0}/{v.min_evaluations ?? 10} evaluaciones válidas</span>
        </div>
        <Bar value={Math.min(elapsed, window)} max={window} color="#f9a825" height={10} />
      </div>
    );
  }
  if (v.result) {
    return (
      <div style={{ fontSize: 13, color: v.result === "PASSED" ? "#2e7d32" : "#c62828" }}>
        Última verificación: <strong>{v.result === "PASSED" ? "correcta" : "fallida"}</strong>{v.reason ? ` — ${v.reason}` : ""}
      </div>
    );
  }
  return null;
}

function TechnicianCard({ wo }) {
  const { state } = useStore();
  const [form, setForm] = useState({ actions: wo.actions ?? "", components: wo.components ?? "", observations: wo.observations ?? "" });
  const [msg, setMsg] = useState(null);
  useEffect(() => setMsg(null), [wo.status]);       // el mensaje de la acción anterior deja de aplicar
  const post = async (path, body, okText) => {
    try {
      await apiFetch(`/work-orders/${wo.id}/${path}`, { method: "POST", body: body && JSON.stringify(body) }, state);
      setMsg({ ok: true, text: okText });
    } catch (e) { setMsg({ ok: false, text: e.message }); }
  };
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });
  const input = { width: "100%", padding: 6, margin: "2px 0 8px", boxSizing: "border-box", fontFamily: "inherit" };

  return (
    <div style={{
      border: `1px solid ${wo.status === "REOPENED" ? "#c62828" : "#ddd"}`, borderRadius: 8, padding: 16,
      background: wo.status === "REOPENED" ? "#ffebee" : "#fff",
    }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid #eee", paddingBottom: 8, marginBottom: 8 }}>
        <h3 style={{ margin: 0 }}>OT #{wo.id} — {wo.asset_id}</h3>
        <Chip color={WO_COLORS[wo.status]}>{WO_LABEL[wo.status]}</Chip>
      </div>

      {wo.status === "REOPENED" && (
        <div style={{ background: "#c62828", color: "#fff", padding: 10, borderRadius: 4, marginBottom: 12, fontWeight: 700 }}>
          ⚠️ Reparación insuficiente: la anomalía persiste. Reanuda la intervención.
          {wo.reopen_count > 1 && ` (reabierta ${wo.reopen_count} veces)`}
        </div>
      )}

      <p style={{ margin: "0 0 4px", fontSize: 13 }}><strong>Diagnóstico:</strong> {wo.diagnosis_snapshot?.name ?? "—"}
        {wo.diagnosis_snapshot?.confidence != null && ` (${Math.round(wo.diagnosis_snapshot.confidence * 100)} %)`}</p>
      <p style={{ margin: "0 0 12px", fontSize: 13 }}><strong>Instrucciones:</strong> {wo.instructions}</p>

      {(wo.status === "ASSIGNED" || wo.status === "REOPENED") && (
        <button onClick={() => post("start", null, "Intervención iniciada: el activo está en mantenimiento.")} style={btn()}>
          {wo.status === "REOPENED" ? "Reanudar trabajo" : "Iniciar trabajo"}
        </button>
      )}

      {wo.status === "IN_PROGRESS" && (
        <div>
          <label style={{ fontSize: 13 }}>Acciones realizadas *<textarea rows={2} value={form.actions} onChange={set("actions")} style={input} /></label>
          <label style={{ fontSize: 13 }}>Componentes sustituidos<input value={form.components} onChange={set("components")} style={input} /></label>
          <label style={{ fontSize: 13 }}>Observaciones<input value={form.observations} onChange={set("observations")} style={input} /></label>
          <div style={{ display: "flex", gap: 8 }}>
            <button onClick={() => post("save", form, "Borrador guardado.")} style={btn("#757575")}>Guardar borrador</button>
            <button disabled={!form.actions.trim()} onClick={() => post("complete", form, "Parte registrado: empieza la verificación automática.")}
                    style={btn("#2e7d32", { opacity: form.actions.trim() ? 1 : 0.5 })}>Completar reparación</button>
          </div>
        </div>
      )}

      {wo.status !== "IN_PROGRESS" && <div style={{ marginTop: 8 }}><Verification wo={wo} /></div>}
      <Message msg={msg} />
    </div>
  );
}

export default function WorkOrdersView() {
  const { state } = useStore();
  const isTech = state.role === "TECHNICIAN";
  const wos = Object.values(state.workOrders).sort((a, b) => b.id - a.id);

  if (isTech) {
    const mine = wos.filter((w) => w.technician_id === state.technicianId);
    const active = mine.filter((w) => w.status !== "CLOSED");
    const me = state.technicians.find((t) => t.id === state.technicianId);
    return (
      <div>
        <h2>Mis órdenes de trabajo {me && <span style={{ fontWeight: 400, color: "#666" }}>· {me.name}</span>}</h2>
        {active.length === 0 ? <p>No tienes órdenes abiertas.</p> : (
          <div style={{ display: "grid", gap: 16 }}>{active.map((wo) => <TechnicianCard key={wo.id} wo={wo} />)}</div>
        )}
        {mine.length > active.length && (
          <p style={{ fontSize: 13, color: "#666" }}>{mine.length - active.length} orden(es) cerrada(s).</p>
        )}
      </div>
    );
  }

  return (
    <div>
      <h2>Órdenes de trabajo</h2>
      {wos.length === 0 ? <p>No hay órdenes de trabajo. Se crean desde el detalle de una alerta (rol jefe).</p> : (
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
          <thead><tr style={{ textAlign: "left", borderBottom: "2px solid #ccc" }}>
            <th>OT</th><th>Activo</th><th>Diagnóstico</th><th>Técnico</th><th>Estado</th><th>Creada</th><th style={{ width: 320 }}>Verificación</th>
          </tr></thead>
          <tbody>
            {wos.map((w) => (
              <tr key={w.id} style={{ borderBottom: "1px solid #eee", background: w.status === "REOPENED" ? "#ffebee" : undefined }}>
                <td style={{ padding: "8px 0" }}>#{w.id}</td>
                <td>{w.asset_id}</td>
                <td>{w.diagnosis_snapshot?.name ?? "—"}</td>
                <td>{w.technician_name}</td>
                <td><Chip color={WO_COLORS[w.status]}>{WO_LABEL[w.status]}</Chip>{w.reopen_count > 0 && <span title="reaperturas"> ↺{w.reopen_count}</span>}</td>
                <td>{hhmmss(w.created_at)}</td>
                <td><Verification wo={w} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {state.role === "MANAGER" && <Card style={{ marginTop: 16, fontSize: 13, background: "#fafafa" }}>
        Para ver el flujo del técnico, cambia el rol a «Técnico» en la cabecera.
      </Card>}
    </div>
  );
}
