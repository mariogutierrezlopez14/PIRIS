// Gráfica de tendencia de un sensor: histórico (REST) + valores en vivo (WebSocket) + líneas de límites.
import { useEffect, useState } from "react";
import ReactECharts from "echarts-for-react";
import { useStore } from "../store.jsx";

export default function TrendChart({ sensor }) {
  const { state } = useStore();
  const [past, setPast] = useState([]);

  useEffect(() => {
    fetch(`/api/v1/assets/${sensor.asset_id}/telemetry?variable=${sensor.variable}&minutes=15&bucket_s=5`)
      .then((r) => (r.ok ? r.json() : []))
      .then((rows) => setPast(rows.map((r) => [r.bucket, r.avg])));
  }, [sensor.id]);

  const live = state.history[sensor.id] ?? [];
  const limits = [
    sensor.alarm_low != null && { yAxis: sensor.alarm_low, name: "Alarma baja" },
    sensor.alarm_high != null && { yAxis: sensor.alarm_high, name: "Alarma alta" },
    { yAxis: sensor.nominal, name: "Nominal", lineStyle: { type: "dotted", color: "#888" } },
  ].filter(Boolean);

  const option = {
    animation: false,
    grid: { left: 48, right: 16, top: 24, bottom: 28 },
    title: { text: `${sensor.variable} (${sensor.unit})`, textStyle: { fontSize: 12 } },
    tooltip: { trigger: "axis" },
    xAxis: { type: "time" },
    yAxis: { type: "value", scale: true },
    series: [{
      type: "line", showSymbol: false, data: [...past, ...live],
      markLine: { symbol: "none", lineStyle: { color: "#c62828" }, label: { formatter: "{b}", position: "insideEndTop" }, data: limits },
    }],
  };
  return <ReactECharts option={option} style={{ height: 180 }} notMerge />;
}
