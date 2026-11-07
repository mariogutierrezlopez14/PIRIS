// Layout 2D de la planta en SVG: activos coloreados por estado, tuberías de refrigeración y avisos de sensor.
import { useStore } from "../store.jsx";

export const STATE_COLORS = {
  HEALTHY: "#2e7d32",
  WARNING: "#f9a825",
  CRITICAL: "#c62828",
  OFFLINE: "#9e9e9e",
  MAINTENANCE: "#1565c0",
};
const STATE_LABEL = {
  HEALTHY: "Normal", WARNING: "Aviso", CRITICAL: "Crítico", OFFLINE: "Sin datos", MAINTENANCE: "Mantenimiento",
};

export default function PlantLayout({ onSelect, selected }) {
  const { state } = useStore();
  if (!state.layout) return <p>Cargando planta…</p>;
  const pos = Object.fromEntries(state.layout.assets.map((a) => [a.id, a.layout]));

  return (
    <svg viewBox="0 0 560 400" role="img" aria-label="Plano de la planta" style={{ width: "100%", maxWidth: 820 }}>
      {state.layout.dependencies.map((d) => (
        <line key={`${d.source}-${d.target}`} x1={pos[d.source].x} y1={pos[d.source].y}
              x2={pos[d.target].x} y2={pos[d.target].y} stroke="#4f83cc" strokeWidth="6" strokeLinecap="round" />
      ))}
      {state.layout.assets.map((a) => {
        const st = state.assets[a.id]?.state ?? "HEALTHY";
        const badSensors = a.sensors.filter((s) => (state.sensors[s.id]?.status ?? "OK") !== "OK").length;
        const { x, y } = a.layout;
        const isSel = selected === a.id;
        return (
          <g key={a.id} onClick={() => onSelect(a.id)} style={{ cursor: "pointer" }}>
            {a.type === "PUMP"
              ? <circle cx={x} cy={y} r="42" fill={STATE_COLORS[st]} stroke={isSel ? "#000" : "#fff"} strokeWidth="4" />
              : <rect x={x - 60} y={y - 34} width="120" height="68" rx="10" fill={STATE_COLORS[st]}
                      stroke={isSel ? "#000" : "#fff"} strokeWidth="4" />}
            <text x={x} y={y - 4} textAnchor="middle" fill="#fff" fontWeight="700" fontSize="15">{a.id}</text>
            <text x={x} y={y + 16} textAnchor="middle" fill="#fff" fontSize="12">{STATE_LABEL[st]}</text>
            {badSensors > 0 && (
              <g>
                <circle cx={x + 40} cy={y - 34} r="12" fill="#6a1b9a" />
                <text x={x + 40} y={y - 29} textAnchor="middle" fill="#fff" fontSize="13" fontWeight="700">!</text>
                <title>{badSensors} sensor(es) no fiables</title>
              </g>
            )}
          </g>
        );
      })}
    </svg>
  );
}
