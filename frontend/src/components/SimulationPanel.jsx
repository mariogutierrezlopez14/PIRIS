// Panel de simulación (§9.1, F5): escenario → activo (filtrado por tipo) → sensor → rampa,
// Inyectar / Reparar / Reset, fallos activos con su severidad y tabla de ejecuciones con KPIs (§8.10).
import { useEffect, useState } from "react";
import { useStore } from "../store.jsx";
import { apiFetch } from "../api.js";
import { Bar, Card, Message, btn, hhmmss, isMechanicalScenario } from "./ui.jsx";

const CATEGORY = { MECHANICAL: "Fallo mecánico", SENSOR: "Fallo de sensor", COMMUNICATION: "Comunicación" };

export default function SimulationPanel() {
  const { state } = useStore();
  const [catalog, setCatalog] = useState(null);
  const [scenario, setScenario] = useState("PUMP_IMPELLER_WEAR");
  const [assetId, setAssetId] = useState("P-01");
  const [sensorId, setSensorId] = useState("");
  const [rampS, setRampS] = useState(240);
  const [msg, setMsg] = useState(null);

  useEffect(() => {
    fetch("/api/v1/simulation/scenarios").then((r) => r.json()).then((c) => {
      setCatalog(c);
      setRampS(c.ramp_s.default);
    }).catch(() => setMsg({ ok: false, text: "No se pudo cargar el catálogo de escenarios" }));
  }, []);

  const sc = catalog?.scenarios.find((s) => s.code === scenario);
  const assets = (state.layout?.assets ?? []).filter((a) => sc?.assets.includes(a.id));
  const asset = state.layout?.assets.find((a) => a.id === assetId);
  const isManager = state.role === "MANAGER";

  // Mantener el activo y el sensor coherentes con el escenario elegido
  useEffect(() => {
    if (sc && !sc.assets.includes(assetId)) setAssetId(sc.assets[0]);
  }, [scenario, catalog]);
  useEffect(() => {
    setSensorId(sc?.target === "sensor" ? (asset?.sensors[0]?.id ?? "") : "");
  }, [scenario, assetId, catalog]);

  const run = async (path, body, okText) => {
    try {
      await apiFetch(path, { method: "POST", body: body && JSON.stringify(body) }, state);
      setMsg({ ok: true, text: okText });
    } catch (e) { setMsg({ ok: false, text: e.message }); }
  };
  const inject = () => run("/simulation/inject",
    { scenario, asset_id: assetId, sensor_id: sensorId || null, ramp_s: Number(rampS) },
    `Inyectado ${scenario} en ${sensorId || assetId}.`);

  const runs = Object.values(state.runs).sort((a, b) => b.id - a.id);
  const faults = state.simStatus?.active_faults ?? [];
  const label = { display: "block", fontSize: 13, fontWeight: 600, marginBottom: 10 };
  const field = { width: "100%", padding: 8, marginTop: 4, boxSizing: "border-box" };

  return (
    <div style={{ display: "grid", gridTemplateColumns: "420px 1fr", gap: 24, alignItems: "start" }}>
      <Card title="Inyección de fallos">
        {!isManager && <Message msg={{ ok: false, text: "Solo el jefe de mantenimiento puede inyectar o reparar." }} />}
        <label style={label}>Escenario
          <select aria-label="Escenario" value={scenario} onChange={(e) => setScenario(e.target.value)} style={field}>
            {Object.entries(CATEGORY).map(([cat, name]) => (
              <optgroup key={cat} label={name}>
                {catalog?.scenarios.filter((s) => s.category === cat).map((s) => (
                  <option key={s.code} value={s.code}>{s.name} ({s.code})</option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
        <label style={label}>Activo
          <select aria-label="Activo" value={assetId} onChange={(e) => setAssetId(e.target.value)} style={field}>
            {assets.map((a) => <option key={a.id} value={a.id}>{a.name} ({a.id})</option>)}
          </select>
        </label>
        {sc && sc.target !== "asset" && (
          <label style={label}>Sensor
            <select aria-label="Sensor" value={sensorId} onChange={(e) => setSensorId(e.target.value)} style={field}>
              {sc.target === "asset_or_sensor" && <option value="">Todo el activo</option>}
              {asset?.sensors.map((s) => <option key={s.id} value={s.id}>{s.variable} ({s.id})</option>)}
            </select>
          </label>
        )}
        {sc?.category === "MECHANICAL" && (
          <label style={label}>Rampa de degradación: {rampS} s
            <input type="range" min={catalog.ramp_s.min} max={catalog.ramp_s.max} step={30} value={rampS}
                   onChange={(e) => setRampS(e.target.value)} style={{ width: "100%" }} />
          </label>
        )}
        <div style={{ display: "flex", gap: 8 }}>
          <button disabled={!isManager || !sc} onClick={inject} style={btn("#c62828", { flex: 1 })}>Inyectar</button>
          <button disabled={!isManager} onClick={() => run(`/simulation/repair/${assetId}`, null, `${assetId} reparado.`)}
                  style={btn("#2e7d32", { flex: 1 })}>Reparar activo</button>
          <button disabled={!isManager} onClick={() => run("/simulation/reset", null, "Simulación reiniciada.")}
                  style={btn("#616161")}>Reset</button>
        </div>
        <Message msg={msg} />
      </Card>

      <div style={{ display: "grid", gap: 16 }}>
        <Card title={`Fallos activos (${faults.length})`}>
          {faults.length === 0 ? <p style={{ fontSize: 13, color: "#666", margin: 0 }}>La planta funciona sin fallos simulados.</p> : faults.map((f, i) => (
            <div key={i} style={{ display: "grid", gridTemplateColumns: "1fr 160px 90px", gap: 12, alignItems: "center", fontSize: 13, padding: "4px 0" }}>
              <span><strong>{f.scenario}</strong> en {f.sensor_id ?? f.asset_id}</span>
              {isMechanicalScenario(f.scenario) ? <Bar value={f.severity} color="#c62828" height={8} /> : <span style={{ fontSize: 12, color: "#6a1b9a" }}>instantáneo</span>}
              <button disabled={!isManager} onClick={() => run(`/simulation/repair/${f.asset_id}`, null, `${f.asset_id} reparado.`)}
                      style={btn("#2e7d32", { padding: "4px 8px", fontSize: 12 })}>Reparar</button>
            </div>
          ))}
        </Card>

        <Card title="Ejecuciones y KPIs">
          {runs.length === 0 ? <p style={{ fontSize: 13, color: "#666", margin: 0 }}>Todavía no hay inyecciones.</p> : (
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
              <thead><tr style={{ textAlign: "left", borderBottom: "2px solid #ccc" }}>
                <th>#</th><th>Escenario</th><th>Objetivo</th><th>Inyectado</th><th>Detección</th><th>Diagnóstico</th><th>Antelación</th>
              </tr></thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id} style={{ borderBottom: "1px solid #eee" }}>
                    <td style={{ padding: "6px 0" }}>{r.id}</td>
                    <td>{r.scenario}</td>
                    <td>{r.sensor_id ?? r.asset_id}</td>
                    <td>{hhmmss(r.injected_at)}</td>
                    <td>{r.detection_latency_s != null ? `${r.detection_latency_s} s` : "pendiente"}</td>
                    <td>{r.diagnosis_correct == null ? "—" : r.diagnosis_correct
                      ? <span style={{ color: "#2e7d32" }}>✓ correcto</span>
                      : <span style={{ color: "#c62828" }} title={r.diagnosed_mode}>✗ {r.diagnosed_mode}</span>}</td>
                    <td>{r.lead_time_s != null ? `${r.lead_time_s} s antes del límite` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p style={{ fontSize: 12, color: "#666", marginBottom: 0 }}>
            Detección = primera alerta − inyección · Antelación = límite de alarma alcanzado − primera alerta.
          </p>
        </Card>
      </div>
    </div>
  );
}
