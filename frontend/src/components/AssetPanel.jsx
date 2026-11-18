// Panel del activo (§9.1): estado, HI, previsión, tabla de variables, gráficas, alertas abiertas e historial de OT.
import { useEffect, useState } from "react";
import { useStore } from "../store.jsx";
import TrendChart from "./TrendChart.jsx";
import {
  Bar, Chip, PRIORITY_COLORS, STATE_COLORS, STATE_LABEL, WO_COLORS, WO_LABEL, forecastText, hhmmss,
} from "./ui.jsx";

const SYMPTOM_COLOR = { HIGH: "#c62828", LOW: "#1565c0", NORMAL: "#2e7d32" };

export default function AssetPanel({ assetId, onOpenAlerts }) {
  const { state } = useStore();
  const [detail, setDetail] = useState(null);

  const assetConfig = state.layout?.assets.find((a) => a.id === assetId);
  const ev = state.assets[assetId];

  // Alertas y OT del activo (GET /assets/{id}); se recarga cuando cambian las alertas u OT de este activo
  const changeKey = [
    ...Object.values(state.alerts).filter((a) => a.asset_id === assetId).map((a) => `${a.id}:${a.status}:${a.priority}`),
    ...Object.values(state.workOrders).filter((w) => w.asset_id === assetId).map((w) => `${w.id}:${w.status}`),
  ].join("|");
  useEffect(() => {
    fetch(`/api/v1/assets/${assetId}`).then((r) => (r.ok ? r.json() : null)).then(setDetail).catch(() => {});
  }, [assetId, changeKey]);

  if (!assetConfig || !ev) return <p>Cargando datos del activo…</p>;

  const hi = ev.status === "OK" ? ev.hi : null;
  const forecast = forecastText(ev, assetConfig.sensors);
  const color = STATE_COLORS[ev.state] ?? "#9e9e9e";

  return (
    <div style={{ border: "1px solid #ddd", borderRadius: 8, padding: 16 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h2 style={{ margin: 0 }}>{assetConfig.name} ({assetId})</h2>
        <span style={{ background: color, color: "#fff", padding: "4px 10px", borderRadius: 4, fontWeight: 700 }}>
          {STATE_LABEL[ev.state] ?? ev.state}
        </span>
      </div>
      <div style={{ fontSize: 12, color: "#666", marginTop: 4 }}>
        Criticidad {assetConfig.criticality}/5 · área {assetConfig.area}
        {ev.status === "SUSPENDED" && " · detección en pausa (ventana llenándose o sensor no fiable)"}
      </div>

      <div style={{ margin: "12px 0", padding: 12, background: "#f9f9f9", borderRadius: 4 }}>
        <div style={{ display: "flex", justifyContent: "space-between" }}>
          <strong>Indicador de salud (HI)</strong>
          <span>{hi == null ? "—" : hi.toFixed(2)}</span>
        </div>
        <div style={{ marginTop: 4 }}><Bar value={hi ?? 0} color={color} height={10} /></div>
        <p style={{ margin: "8px 0 0 0", fontSize: 13, fontWeight: 700, color: forecast ? "#c62828" : "#555" }}>
          ⏱ {forecast ? `Previsión: ${forecast}` : "Sin previsión de alcanzar un límite"}
        </p>
      </div>

      <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13, textAlign: "left" }}>
        <thead>
          <tr style={{ borderBottom: "2px solid #ccc" }}>
            <th>Variable</th><th>Valor</th><th>Nominal</th><th>Límites (B / A)</th><th style={{ width: 110 }}>Desviación d</th>
            <th>Síntoma</th><th>Sensor</th>
          </tr>
        </thead>
        <tbody>
          {assetConfig.sensors.map((s) => {
            const live = state.sensors[s.id];
            const dev = ev.deviations?.[s.variable];
            const sym = dev?.symptom ?? "—";
            const d = dev?.d ?? 0;
            return (
              <tr key={s.id} style={{ borderBottom: "1px solid #eee" }}>
                <td style={{ padding: "6px 0" }}>{s.variable} ({s.unit})</td>
                <td style={{ fontWeight: 700, color: SYMPTOM_COLOR[sym] ?? "#333" }}>{live?.value != null ? live.value.toFixed(2) : "—"}</td>
                <td>{s.nominal}</td>
                <td>{s.alarm_low ?? "–"} / {s.alarm_high ?? "–"}</td>
                <td title={`d = ${d.toFixed(2)}`}>
                  <div style={{ display: "flex", height: 8 }}>
                    <div style={{ flex: 1, display: "flex", justifyContent: "flex-end", background: "#eee" }}>
                      {d < 0 && <div style={{ width: `${Math.min(1, -d) * 100}%`, background: "#1565c0" }} />}
                    </div>
                    <div style={{ width: 2, background: "#555" }} />
                    <div style={{ flex: 1, background: "#eee" }}>
                      {d > 0 && <div style={{ width: `${Math.min(1, d) * 100}%`, height: "100%", background: "#c62828" }} />}
                    </div>
                  </div>
                </td>
                <td style={{ color: SYMPTOM_COLOR[sym], fontWeight: 600 }}>{sym}</td>
                <td>
                  <Chip color={live?.status === "OK" ? "#2e7d32" : "#6a1b9a"} outline={live?.status === "OK"}
                        title={live?.fault_code ?? ""}>
                    {live?.status === "OK" ? "OK" : (live?.fault_code ?? live?.status ?? "—")}
                  </Chip>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16, marginTop: 16 }}>
        <div>
          <h4 style={{ margin: "0 0 6px" }}>Alertas abiertas</h4>
          {!detail?.alerts?.length ? <p style={{ fontSize: 13, color: "#666" }}>Ninguna.</p> : detail.alerts.map((a) => (
            <div key={a.id} onClick={onOpenAlerts} style={{ fontSize: 13, padding: 6, borderBottom: "1px solid #eee", cursor: "pointer" }}>
              <Chip color={PRIORITY_COLORS[a.priority]}>{a.priority}</Chip>{" "}
              #{a.id} {a.diagnosis?.identified ? a.diagnosis.name : "No identificada"}
              {a.parent_alert_id && <span style={{ color: "#666" }}> (derivada de #{a.parent_alert_id})</span>}
            </div>
          ))}
        </div>
        <div>
          <h4 style={{ margin: "0 0 6px" }}>Historial de órdenes de trabajo</h4>
          {!detail?.work_orders?.length ? <p style={{ fontSize: 13, color: "#666" }}>Ninguna.</p> : detail.work_orders.map((w) => (
            <div key={w.id} style={{ fontSize: 13, padding: 6, borderBottom: "1px solid #eee" }}>
              <Chip color={WO_COLORS[w.status]}>{WO_LABEL[w.status]}</Chip>{" "}
              OT #{w.id} · {w.technician_name} · {hhmmss(w.created_at)}
            </div>
          ))}
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16, marginTop: 16 }}>
        {assetConfig.sensors.map((s) => (
          <TrendChart key={s.id} sensor={{ ...s, asset_id: assetId }} />
        ))}
      </div>
    </div>
  );
}
