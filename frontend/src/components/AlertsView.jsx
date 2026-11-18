// Vista de alertas (§9.1): lista por score con secundarias anidadas + detalle explicable + Crear OT (jefe).
import { useEffect, useState } from "react";
import { useStore } from "../store.jsx";
import { apiFetch } from "../api.js";
import {
  ALERT_STATUS_LABEL, Bar, CATEGORY_LABEL, Card, Chip, Message, PRIORITY_COLORS, btn, forecastText, hhmmss, mmss,
} from "./ui.jsx";

const OPEN = ["ACTIVE", "IN_PROGRESS"];
const EVENT_LABEL = {
  CREATED: "Creada", PRIORITY_CHANGED: "Cambio de prioridad", DIAGNOSIS_CHANGED: "Cambio de diagnóstico",
  STATUS_CHANGED: "Cambio de estado", SHELVED: "Archivada (mantenimiento)",
};

const title = (a) => (a.diagnosis?.identified ? a.diagnosis.name : "Causa no identificada");

function AlertRow({ a, selected, onSelect, children }) {
  return (
    <div onClick={() => onSelect(a.id)} style={{
      padding: 10, marginBottom: 6, cursor: "pointer", borderRadius: 6,
      border: `1px solid ${selected ? "#1565c0" : "#ddd"}`, background: selected ? "#e3f2fd" : "#fff",
      opacity: OPEN.includes(a.status) ? 1 : 0.6,
    }}>
      <div style={{ display: "flex", justifyContent: "space-between", gap: 6, marginBottom: 4 }}>
        <strong>{a.asset_id}{a.sensor_id ? ` · ${a.sensor_id.replace(`${a.asset_id}-`, "")}` : ""}</strong>
        <span style={{ display: "flex", gap: 4 }}>
          {a.status !== "ACTIVE" && <Chip color="#455a64" outline>{ALERT_STATUS_LABEL[a.status]}</Chip>}
          <Chip color={PRIORITY_COLORS[a.priority]}>{a.priority}</Chip>
        </span>
      </div>
      <div style={{ fontSize: 13, color: "#333" }}>{title(a)}</div>
      <div style={{ fontSize: 12, color: "#777", marginTop: 2 }}>
        {CATEGORY_LABEL[a.category]} · score {Number(a.score).toFixed(1)}
        {a.recurrent && " · recurrente"}{a.chattering && " · intermitente"}
      </div>
      {children}
    </div>
  );
}

function CreateWorkOrder({ alert, onDone }) {
  const { state } = useStore();
  const specialty = alert.diagnosis?.specialty;
  const suggested = state.technicians.find((t) => t.specialty === specialty) ?? state.technicians[0];
  const [tech, setTech] = useState(suggested?.id ?? "");
  const [instructions, setInstructions] = useState(alert.diagnosis?.action ?? "");
  const [msg, setMsg] = useState(null);
  useEffect(() => { if (!tech && suggested) setTech(suggested.id); }, [suggested?.id]);

  const submit = async () => {
    try {
      const wo = await apiFetch(`/alerts/${alert.id}/work-orders`, {
        method: "POST", body: JSON.stringify({ technician_id: tech, instructions }),
      }, state);
      setMsg({ ok: true, text: `OT #${wo.id} creada y asignada a ${wo.technician_name}.` });
      onDone?.();
    } catch (e) { setMsg({ ok: false, text: e.message }); }
  };

  return (
    <Card title="Crear orden de trabajo" style={{ background: "#f5f9ff" }}>
      <label style={{ fontSize: 13 }}>Técnico
        <select value={tech} onChange={(e) => setTech(e.target.value)} style={{ width: "100%", padding: 6, margin: "4px 0 8px" }}>
          {state.technicians.map((t) => (
            <option key={t.id} value={t.id}>{t.name} — {t.specialty_name ?? t.specialty}{t.specialty === specialty ? " (recomendado)" : ""}</option>
          ))}
        </select>
      </label>
      <label style={{ fontSize: 13 }}>Instrucciones
        <textarea value={instructions} onChange={(e) => setInstructions(e.target.value)} rows={3}
                  style={{ width: "100%", padding: 6, margin: "4px 0 8px", boxSizing: "border-box", fontFamily: "inherit" }} />
      </label>
      <button onClick={submit} disabled={!tech} style={btn("#1565c0", { width: "100%" })}>Crear OT</button>
      <Message msg={msg} />
    </Card>
  );
}

function AlertDetail({ alert }) {
  const { state } = useStore();
  const [full, setFull] = useState(null);
  const refreshKey = `${alert.id}:${alert.status}:${alert.priority}:${alert.failure_mode}:${alert.updated_at ?? ""}`;
  useEffect(() => {
    fetch(`/api/v1/alerts/${alert.id}`).then((r) => (r.ok ? r.json() : null)).then(setFull).catch(() => {});
  }, [refreshKey]);

  const a = { ...full, ...alert, events: full?.events ?? [] };
  const dg = a.diagnosis ?? {};
  const rpn = (a.s ?? 0) * (a.o ?? 0) * (a.d ?? 0);
  const sensors = state.layout?.assets.find((x) => x.id === a.asset_id)?.sensors;
  const forecast = forecastText(a, sensors);
  const children = Object.values(state.alerts).filter((c) => c.parent_alert_id === a.id);
  const openWo = Object.values(state.workOrders).find((w) => w.alert_id === a.id && w.status !== "CLOSED");
  const deviations = Object.entries(a.deviations ?? {}).filter(([, v]) => v.symptom && v.symptom !== "NORMAL");

  return (
    <div>
      <h2 style={{ margin: "0 0 4px" }}>Alerta #{a.id} — {a.asset_id}</h2>
      <div style={{ display: "flex", gap: 6, marginBottom: 12, flexWrap: "wrap" }}>
        <Chip color={PRIORITY_COLORS[a.priority]}>{a.priority}</Chip>
        <Chip color="#455a64" outline>{ALERT_STATUS_LABEL[a.status]}</Chip>
        <Chip color="#455a64" outline>{CATEGORY_LABEL[a.category]}</Chip>
        {a.parent_alert_id && <Chip color="#6a1b9a" outline>Derivada de #{a.parent_alert_id}</Chip>}
        {a.recurrent && <Chip color="#c62828" outline>Recurrente</Chip>}
        {a.chattering && <Chip color="#ef6c00" outline>Intermitente (chattering)</Chip>}
        <span style={{ fontSize: 12, color: "#666", alignSelf: "center" }}>creada {hhmmss(a.created_at)}</span>
      </div>

      <Card style={{ background: "#f5f5f5", marginBottom: 12 }}>
        <div style={{ fontSize: 12, color: "#666" }}>Causa más probable</div>
        <div style={{ fontSize: 20, fontWeight: 700, margin: "2px 0 6px" }}>{title(a)}</div>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ fontSize: 13, width: 120 }}>Confianza {((dg.confidence ?? 0) * 100).toFixed(0)} %</span>
          <div style={{ flex: 1 }}><Bar value={dg.confidence} color={dg.identified ? "#2e7d32" : "#9e9e9e"} height={10} /></div>
        </div>
        {dg.candidates?.length > 0 && (
          <div style={{ marginTop: 8 }}>
            {dg.candidates.slice(0, 3).map((c) => (
              <div key={c.code} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, marginTop: 3 }}>
                <span style={{ width: 260 }}>{c.name}</span>
                <div style={{ flex: 1 }}><Bar value={c.probability} color="#90a4ae" height={6} /></div>
                <span style={{ width: 44, textAlign: "right" }}>{(c.probability * 100).toFixed(1)} %</span>
              </div>
            ))}
          </div>
        )}
        {forecast && <div style={{ marginTop: 10, fontWeight: 700, color: "#c62828" }}>⏱ Previsión: {forecast}</div>}
      </Card>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
        <Card title="Prioridad explicada">
          <div style={{ fontFamily: "ui-monospace, monospace", fontSize: 13, lineHeight: 1.7 }}>
            RPN (S·O·D) = {a.s}·{a.o}·{a.d} = <strong>{rpn}</strong><br />
            × C/5 = × {a.criticality}/5<br />
            × impacto = × {Number(a.impact_factor ?? 1).toFixed(2)}<br />
            × (2 − HI) = × {(2 - (a.hi ?? 1)).toFixed(2)}<br />
            = <strong>score {Number(a.score).toFixed(1)}</strong>
          </div>
          {a.affected_assets?.length > 0 && (
            <p style={{ fontSize: 13, margin: "8px 0 0" }}>Activos afectados aguas abajo: <strong>{a.affected_assets.join(", ")}</strong></p>
          )}
        </Card>

        <Card title={`Acción recomendada${dg.specialty ? ` (${dg.specialty})` : ""}`}>
          <p style={{ fontSize: 13, marginTop: 0 }}>{dg.action ?? "—"}</p>
          {dg.sensors?.length > 0 && <p style={{ fontSize: 13 }}>Sensores sin datos: {dg.sensors.join(", ")}</p>}
          {openWo && <p style={{ fontSize: 13, color: "#1565c0" }}>OT #{openWo.id} abierta ({openWo.technician_name}).</p>}
        </Card>
      </div>

      {state.role === "MANAGER" && OPEN.includes(a.status) && !openWo && !a.parent_alert_id && (
        <div style={{ marginTop: 12 }}><CreateWorkOrder key={a.id} alert={a} /></div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginTop: 12 }}>
        <Card title="Variables desviadas">
          {deviations.length === 0 ? <p style={{ fontSize: 13, color: "#666", margin: 0 }}>—</p> : (
            <table style={{ width: "100%", fontSize: 13 }}><tbody>
              {deviations.map(([v, x]) => (
                <tr key={v}><td>{v}</td><td>{x.value?.toFixed?.(2)}</td><td>d = {x.d?.toFixed?.(2)}</td>
                  <td style={{ color: x.symptom === "HIGH" ? "#c62828" : "#1565c0", fontWeight: 700 }}>{x.symptom}</td></tr>
              ))}
            </tbody></table>
          )}
          {children.length > 0 && (
            <p style={{ fontSize: 13, marginBottom: 0 }}>Alertas derivadas: {children.map((c) => `#${c.id} ${c.asset_id}`).join(", ")}</p>
          )}
        </Card>
        <Card title="Historial de cambios">
          <div style={{ maxHeight: 200, overflowY: "auto", fontSize: 12 }}>
            {a.events.length === 0 ? <span style={{ color: "#666" }}>—</span> : a.events.map((e) => (
              <div key={e.id} style={{ padding: "3px 0", borderBottom: "1px solid #f0f0f0" }}>
                <span style={{ color: "#666" }}>{hhmmss(e.ts)}</span> · {EVENT_LABEL[e.kind] ?? e.kind}
                {e.detail?.from !== undefined && `: ${e.detail.from} → ${e.detail.to}`}
                {e.detail?.status && `: ${ALERT_STATUS_LABEL[e.detail.status] ?? e.detail.status}`}
                {e.detail?.work_order_id && ` (OT #${e.detail.work_order_id})`}
              </div>
            ))}
          </div>
        </Card>
      </div>
      {a.eta_s != null && !forecast && <p style={{ fontSize: 12 }}>ETA {mmss(a.eta_s)}</p>}
    </div>
  );
}

export default function AlertsView() {
  const { state } = useStore();
  const [selectedId, setSelectedId] = useState(null);
  const [showAll, setShowAll] = useState(false);
  const [category, setCategory] = useState("ALL");
  const [expanded, setExpanded] = useState({});

  const all = Object.values(state.alerts)
    .filter((a) => showAll || OPEN.includes(a.status))
    .filter((a) => category === "ALL" || a.category === category);
  const byParent = {};
  for (const a of all) if (a.parent_alert_id) (byParent[a.parent_alert_id] ??= []).push(a);
  const primaries = all.filter((a) => !a.parent_alert_id || !all.some((p) => p.id === a.parent_alert_id))
    .sort((a, b) => b.score - a.score);
  const selected = state.alerts[selectedId];

  return (
    <div style={{ display: "flex", gap: 24, alignItems: "flex-start" }}>
      <div style={{ flex: "0 0 360px", maxHeight: "80vh", overflowY: "auto", paddingRight: 8 }}>
        <h2 style={{ marginTop: 0 }}>Alertas</h2>
        <div style={{ display: "flex", gap: 8, marginBottom: 10, fontSize: 13 }}>
          <select value={showAll ? "all" : "open"} onChange={(e) => setShowAll(e.target.value === "all")} style={{ padding: 4 }}>
            <option value="open">Abiertas</option>
            <option value="all">Todas (sesión)</option>
          </select>
          <select value={category} onChange={(e) => setCategory(e.target.value)} style={{ padding: 4 }}>
            <option value="ALL">Todas las categorías</option>
            {Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
        {primaries.length === 0 ? <p>No hay alertas.</p> : primaries.map((a) => {
          const kids = (byParent[a.id] ?? []).sort((x, y) => y.score - x.score);
          return (
            <AlertRow key={a.id} a={a} selected={selectedId === a.id} onSelect={setSelectedId}>
              {kids.length > 0 && (
                <div style={{ marginTop: 6 }}>
                  <button onClick={(e) => { e.stopPropagation(); setExpanded({ ...expanded, [a.id]: !expanded[a.id] }); }}
                          style={{ fontSize: 12, color: "#6a1b9a", background: "none", border: "none", padding: 0, cursor: "pointer" }}>
                    {expanded[a.id] ? "▾" : "▸"} {kids.length} alerta{kids.length > 1 ? "s" : ""} derivada{kids.length > 1 ? "s" : ""} (sin notificar)
                  </button>
                  {expanded[a.id] && (
                    <div style={{ marginTop: 6, paddingLeft: 10, borderLeft: "3px solid #ce93d8" }}>
                      {kids.map((k) => <AlertRow key={k.id} a={k} selected={selectedId === k.id} onSelect={setSelectedId} />)}
                    </div>
                  )}
                </div>
              )}
            </AlertRow>
          );
        })}
      </div>

      <div style={{ flex: 1, minWidth: 0 }}>
        {selected ? <AlertDetail alert={selected} /> : (
          <div style={{ color: "#888", marginTop: 40, textAlign: "center" }}>Selecciona una alerta para ver el detalle.</div>
        )}
      </div>
    </div>
  );
}
