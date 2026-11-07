import { useState } from "react";
import { useStore } from "./store.jsx";
import PlantLayout from "./components/PlantLayout.jsx";
import TrendChart from "./components/TrendChart.jsx";

export default function App() {
  const { state } = useStore();
  const [selected, setSelected] = useState(null);
  const asset = state.layout?.assets.find((a) => a.id === selected);
  return (
    <main style={{ fontFamily: "system-ui", padding: 16 }}>
      <header>PIRIS · {state.connected ? "conectado" : "desconectado"} · DATOS SIMULADOS</header>
      <PlantLayout onSelect={setSelected} selected={selected} />
      {asset && asset.sensors.map((s) => <TrendChart key={s.id} sensor={{ ...s, asset_id: asset.id }} />)}
    </main>
  );
}
