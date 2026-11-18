// Estado global de la app alimentado por REST (carga inicial) + WebSocket (actualizaciones).
import { createContext, useContext, useEffect, useReducer, useRef } from "react";

const HISTORY_POINTS = 900; // 15 min a 1 Hz por sensor para las gráficas en vivo

const initial = {
  connected: false,
  layout: null,          // GET /api/v1/plant/layout
  assets: {},            // asset_id -> {state, hi, eta_s, eta_variable, deviations, ...}
  sensors: {},           // sensor_id -> {value, ts, status, fault_code}
  history: {},           // sensor_id -> [[ts, value], ...]
  alerts: {},            // alert_id -> alert (abiertas y las que se cierran durante la sesión)
  workOrders: {},        // wo_id -> work order
  runs: {},              // run_id -> fila de simulation_runs con KPIs
  technicians: [],       // GET /api/v1/technicians
  simStatus: { online: false, active_faults: [] },
  role: "MANAGER",       // OPERATOR | MANAGER | TECHNICIAN
  technicianId: "T-01",
  toasts: [],
};

function reducer(s, a) {
  switch (a.type) {
    case "connected": return { ...s, connected: a.value };
    case "layout": return { ...s, layout: a.layout };
    case "technicians": return { ...s, technicians: a.technicians };
    case "role": return { ...s, role: a.role, technicianId: a.technicianId ?? s.technicianId };
    case "snapshot":
    case "telemetry": {
      const history = { ...s.history };
      for (const [sid, v] of Object.entries(a.sensors)) {
        if (v.value == null) continue;
        const h = history[sid] ? history[sid].slice(-HISTORY_POINTS + 1) : [];
        h.push([v.ts, v.value]);
        history[sid] = h;
      }
      const next = { ...s, sensors: a.sensors, history };
      if (a.type === "snapshot") {
        next.assets = Object.fromEntries(a.assets.map((x) => [x.asset_id, { state: x.state, ...(x.evaluation ?? {}) }]));
      }
      return next;
    }
    case "asset_state":
      return { ...s, assets: { ...s.assets, ...Object.fromEntries(a.assets.map((x) => [x.asset_id, x])) } };
    case "alert": // merge: las actualizaciones por WS pueden traer menos campos que la carga REST
      return { ...s, alerts: { ...s.alerts, [a.alert.id]: { ...s.alerts[a.alert.id], ...a.alert } } };
    case "alerts":
      return { ...s, alerts: Object.fromEntries(a.alerts.map((x) => [x.id, x])) };
    case "work_order":
      return { ...s, workOrders: { ...s.workOrders, [a.work_order.id]: { ...s.workOrders[a.work_order.id], ...a.work_order } } };
    case "work_orders":
      return { ...s, workOrders: Object.fromEntries(a.work_orders.map((x) => [x.id, x])) };
    case "sim_run":
      return { ...s, runs: { ...s.runs, [a.run.id]: a.run } };
    case "runs":
      return { ...s, runs: Object.fromEntries(a.runs.map((x) => [x.id, x])) };
    case "sim_status":
      return { ...s, simStatus: a };
    case "toast":
      return { ...s, toasts: [...s.toasts.slice(-3), { id: a.id, text: a.text, level: a.level }] };
    case "toast_done":
      return { ...s, toasts: s.toasts.filter((t) => t.id !== a.id) };
    default:
      return s;
  }
}

const StoreContext = createContext(null);

const getJson = (url) => fetch(url).then((r) => (r.ok ? r.json() : [])).catch(() => []);

export function StoreProvider({ children }) {
  const [state, dispatch] = useReducer(reducer, initial);
  const who = useRef(state);           // rol y técnico actuales para decidir los avisos dentro del WebSocket
  who.current = state;

  useEffect(() => {
    let toastSeq = 0;
    const toast = (text, level) => {
      const id = ++toastSeq + Date.now();
      dispatch({ type: "toast", id, text, level });
      setTimeout(() => dispatch({ type: "toast_done", id }), 7000);
    };

    const loadAll = () => {
      fetch("/api/v1/plant/layout").then((r) => r.json()).then((layout) => dispatch({ type: "layout", layout })).catch(() => {});
      getJson("/api/v1/alerts?status=open").then((alerts) => dispatch({ type: "alerts", alerts }));
      getJson("/api/v1/work-orders").then((wos) => dispatch({ type: "work_orders", work_orders: wos }));
      getJson("/api/v1/simulation/runs").then((runs) => dispatch({ type: "runs", runs }));
      getJson("/api/v1/technicians").then((technicians) => dispatch({ type: "technicians", technicians }));
    };
    loadAll();

    // WebSocket con reconexión automática (al reconectar se recarga el estado por REST)
    let ws;
    let retry;
    let closed = false;
    let first = true;
    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      ws.onopen = () => {
        dispatch({ type: "connected", value: true });
        if (!first) loadAll();
        first = false;
      };
      ws.onclose = () => {
        dispatch({ type: "connected", value: false });
        if (!closed) retry = setTimeout(connect, 2000);
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        dispatch(msg); // los eventos del backend usan el mismo "type" que el reducer
        // Avisos (§9.2): solo alertas primarias CRITICAL/WARNING recién creadas, OT asignada al técnico
        // seleccionado y resultado de la verificación.
        if (msg.type === "alert" && msg.action === "created" && !msg.alert.parent_alert_id && msg.alert.priority !== "INFO") {
          const name = msg.alert.diagnosis?.identified ? msg.alert.diagnosis.name : "anomalía no identificada";
          toast(`${msg.alert.asset_id}: ${name}`, msg.alert.priority);
        }
        if (msg.type === "work_order") {
          const wo = msg.work_order;
          const me = who.current;
          if (msg.action === "created" && me.role === "TECHNICIAN" && wo.technician_id === me.technicianId) {
            toast(`Nueva OT #${wo.id} asignada (${wo.asset_id})`, "INFO");
          }
          if (msg.action === "reopened") toast(`OT #${wo.id} reabierta: reparación insuficiente`, "CRITICAL");
          if (msg.action === "closed") toast(`OT #${wo.id} cerrada: verificación correcta`, "OK");
        }
      };
    };
    connect();
    return () => { closed = true; clearTimeout(retry); ws?.close(); };
  }, []);

  return <StoreContext.Provider value={{ state, dispatch }}>{children}</StoreContext.Provider>;
}

export const useStore = () => useContext(StoreContext);
