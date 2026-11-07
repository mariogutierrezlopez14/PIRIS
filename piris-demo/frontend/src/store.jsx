// Estado global de la app alimentado por REST (carga inicial) + WebSocket (actualizaciones).
import { createContext, useContext, useEffect, useReducer } from "react";

const HISTORY_POINTS = 900; // 15 min a 1 Hz por sensor para las gráficas en vivo

const initial = {
  connected: false,
  layout: null,          // GET /api/v1/plant/layout
  assets: {},            // asset_id -> {state, hi, eta_s, eta_variable, deviations, ...}
  sensors: {},           // sensor_id -> {value, ts, status, fault_code}
  history: {},           // sensor_id -> [[ts, value], ...]
  alerts: {},            // alert_id -> alert
  workOrders: {},        // wo_id -> work order
  simStatus: { online: false, active_faults: [] },
  role: "MANAGER",       // OPERATOR | MANAGER | TECHNICIAN
  technicianId: "T-01",
  toasts: [],
};

function reducer(s, a) {
  switch (a.type) {
    case "connected": return { ...s, connected: a.value };
    case "layout": return { ...s, layout: a.layout };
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
    case "alert":
      return { ...s, alerts: { ...s.alerts, [a.alert.id]: a.alert } };
    case "alerts":
      return { ...s, alerts: Object.fromEntries(a.alerts.map((x) => [x.id, x])) };
    case "work_order":
      return { ...s, workOrders: { ...s.workOrders, [a.work_order.id]: a.work_order } };
    case "work_orders":
      return { ...s, workOrders: Object.fromEntries(a.work_orders.map((x) => [x.id, x])) };
    case "sim_status":
      return { ...s, simStatus: a };
    case "toast":
      return { ...s, toasts: [...s.toasts.slice(-4), { id: Date.now(), text: a.text, level: a.level }] };
    default:
      return s;
  }
}

const StoreContext = createContext(null);

export function StoreProvider({ children }) {
  const [state, dispatch] = useReducer(reducer, initial);

  useEffect(() => {
    // Carga inicial por REST
    fetch("/api/v1/plant/layout").then((r) => r.json()).then((layout) => dispatch({ type: "layout", layout }));
    fetch("/api/v1/alerts?status=open").then((r) => (r.ok ? r.json() : [])).then((alerts) => dispatch({ type: "alerts", alerts }));
    fetch("/api/v1/work-orders").then((r) => (r.ok ? r.json() : [])).then((wos) => dispatch({ type: "work_orders", work_orders: wos }));

    // WebSocket con reconexión automática
    let ws;
    let retry;
    let closed = false;
    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      ws.onopen = () => dispatch({ type: "connected", value: true });
      ws.onclose = () => {
        dispatch({ type: "connected", value: false });
        if (!closed) retry = setTimeout(connect, 2000);
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        dispatch(msg); // los eventos del backend usan el mismo "type" que el reducer
        if (msg.type === "alert" && msg.action === "created" && !msg.alert.parent_alert_id && msg.alert.priority !== "INFO") {
          dispatch({ type: "toast", level: msg.alert.priority, text: `${msg.alert.asset_id}: ${msg.alert.diagnosis?.name ?? "anomalía"}` });
        }
      };
    };
    connect();
    return () => { closed = true; clearTimeout(retry); ws?.close(); };
  }, []);

  return <StoreContext.Provider value={{ state, dispatch }}>{children}</StoreContext.Provider>;
}

export const useStore = () => useContext(StoreContext);
