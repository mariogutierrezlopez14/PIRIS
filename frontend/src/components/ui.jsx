// Piezas de interfaz compartidas: colores (§9.2), chips, barras y formato de tiempos.
export const STATE_COLORS = {
  HEALTHY: "#2e7d32", WARNING: "#f9a825", CRITICAL: "#c62828", OFFLINE: "#9e9e9e", MAINTENANCE: "#1565c0",
};
export const STATE_LABEL = {
  HEALTHY: "Normal", WARNING: "Aviso", CRITICAL: "Crítico", OFFLINE: "Sin datos", MAINTENANCE: "Mantenimiento",
};
export const PRIORITY_COLORS = { CRITICAL: "#c62828", WARNING: "#f9a825", INFO: "#546e7a" };
export const WO_COLORS = {
  ASSIGNED: "#546e7a", IN_PROGRESS: "#1565c0", IN_VERIFICATION: "#f9a825", REOPENED: "#c62828", CLOSED: "#2e7d32",
};
export const WO_LABEL = {
  ASSIGNED: "Asignada", IN_PROGRESS: "En curso", IN_VERIFICATION: "Verificando", REOPENED: "Reabierta", CLOSED: "Cerrada",
};
export const ALERT_STATUS_LABEL = {
  ACTIVE: "Activa", IN_PROGRESS: "En curso (OT)", CLEARED: "Despejada", CLOSED: "Cerrada",
};
export const CATEGORY_LABEL = { MECHANICAL: "Mecánica", SENSOR: "Instrumentación", COMMUNICATION: "Comunicación" };

export function Chip({ color, children, title, outline }) {
  return (
    <span title={title} style={{
      display: "inline-block", fontSize: 11, fontWeight: 700, padding: "2px 8px", borderRadius: 12, whiteSpace: "nowrap",
      color: outline ? color : "#fff", background: outline ? "transparent" : color, border: `1px solid ${color}`,
    }}>{children}</span>
  );
}

export function Bar({ value, color = "#2e7d32", height = 8, max = 1 }) {
  const pct = Math.max(0, Math.min(1, (value ?? 0) / max)) * 100;
  return (
    <div style={{ background: "#e0e0e0", height, borderRadius: height / 2, overflow: "hidden" }}>
      <div style={{ background: color, height: "100%", width: `${pct}%`, transition: "width .4s" }} />
    </div>
  );
}

export function Card({ title, children, style }) {
  return (
    <div style={{ border: "1px solid #ddd", borderRadius: 8, padding: 12, background: "#fff", ...style }}>
      {title && <h4 style={{ margin: "0 0 8px 0" }}>{title}</h4>}
      {children}
    </div>
  );
}

export const btn = (bg = "#1565c0", extra = {}) => ({
  padding: "8px 12px", background: bg, color: "#fff", border: "none", borderRadius: 4,
  cursor: "pointer", fontWeight: 600, ...extra,
});

/** 95 -> "1:35" */
export function mmss(s) {
  if (s == null || !isFinite(s)) return "—";
  const v = Math.max(0, Math.round(s));
  return `${Math.floor(v / 60)}:${String(v % 60).padStart(2, "0")}`;
}

export function hhmmss(ts) {
  return ts ? new Date(ts).toLocaleTimeString("es-ES") : "—";
}

/** Texto de previsión (§9.1): «flow alcanzará 80 l/min en ~1:50» */
export function forecastText(ev, sensors) {
  if (ev?.eta_s == null || !ev?.eta_variable) return null;
  const s = sensors?.find((x) => x.variable === ev.eta_variable);
  const symptom = ev.deviations?.[ev.eta_variable]?.symptom;
  const limit = s && (symptom === "LOW" ? s.alarm_low : s.alarm_high ?? s.alarm_low);
  const target = `${limit ?? "el límite"}${s ? " " + s.unit : ""}`;
  return ev.eta_s < 1 ? `${ev.eta_variable} ha alcanzado ${target}` : `${ev.eta_variable} alcanzará ${target} en ~${mmss(ev.eta_s)}`;
}

export function Message({ msg }) {
  if (!msg) return null;
  const ok = msg.ok;
  return (
    <div role="status" style={{
      padding: "8px 12px", borderRadius: 4, margin: "8px 0", fontSize: 13,
      background: ok ? "#e8f5e9" : "#ffebee", color: ok ? "#1b5e20" : "#b71c1c",
    }}>{msg.text}</div>
  );
}

/** Los fallos de sensor y comunicación son instantáneos: la severidad (rampa) solo tiene sentido en los mecánicos. */
export const isMechanicalScenario = (code) => !/^(SENSOR_|COMM_)/.test(code ?? "");
