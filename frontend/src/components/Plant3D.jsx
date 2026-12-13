// Gemelo digital 3D de la planta (FR 1.1 / FR 1.2 / CU-1.1). Three.js vía @react-three/fiber.
//
// - La escena (escala, cámara, zonas, capas) y la posición X/Y/Z de cada activo vienen de plant_config.yaml
//   a través de GET /api/v1/plant/layout.
// - Todo se dibuja con geometrías básicas (sin modelos ni fuentes externas): funciona sin red.
// - La animación lee los valores en vivo del store en cada fotograma (refs), sin re-renderizar React:
//     · bomba: el rodete gira según el caudal; vibra según la vibración medida
//     · tuberías: el refrigerante circula a una velocidad proporcional al caudal de P-01
//     · CNC: el husillo gira según su corriente, vibra según spindle_vib y se pone rojo con spindle_temp
//     · torre de luces y anillo del suelo con el color de los 5 estados (parpadeo en CRITICAL)
// - Clic en un activo -> onSelect(id) (abre el panel del activo). Rueda = zoom, arrastrar = rotar,
//   botón derecho / Mayús = desplazar.
import { useEffect, useMemo, useRef, useState } from "react";
import { Canvas, useFrame } from "@react-three/fiber";
import { Html, OrbitControls } from "@react-three/drei";
import * as THREE from "three";
import { useStore } from "../store.jsx";
import { STATE_COLORS, STATE_LABEL } from "./ui.jsx";

const SENSOR_OK = "#66bb6a", SENSOR_FAULT = "#ab47bc", SENSOR_OFF = "#9e9e9e";
const AREA_COLORS = { cooling: "#e3f2fd", machining: "#f1f8e9" };


// ---------------------------------------------------------------- utilidades de datos en vivo
const sensorCfg = (asset, variable) => asset.sensors.find((s) => s.variable === variable);
function ratio(live, asset, variable) {          // valor actual / nominal (1 = normal)
  const s = sensorCfg(asset, variable);
  const v = live.current.sensors[`${asset.id}-${variable}`]?.value;
  return s && v != null && s.nominal ? v / s.nominal : 1;
}
const stateOf = (live, id) => live.current.assets[id]?.state ?? "HEALTHY";
const running = (live, id) => !["OFFLINE", "MAINTENANCE"].includes(stateOf(live, id));
const shake = (amp, t, seed) => amp * Math.sin(t * 61 + seed) * Math.cos(t * 47 + seed * 2);

// ---------------------------------------------------------------- piezas comunes
function StatusRing({ id, live, selected, radius = 1.45 }) {
  const ring = useRef(), mat = useRef();
  useFrame(({ clock }) => {
    const st = stateOf(live, id);
    mat.current.color.set(STATE_COLORS[st] ?? "#9e9e9e");
    const pulse = st === "CRITICAL" ? 1 + 0.06 * Math.sin(clock.elapsedTime * 8)
      : st === "WARNING" ? 1 + 0.03 * Math.sin(clock.elapsedTime * 4) : 1;
    ring.current.scale.setScalar(pulse);
  });
  return (
    <group>
      <mesh ref={ring} rotation-x={-Math.PI / 2} position-y={0.02}>
        <ringGeometry args={[radius, radius + 0.14, 64]} />
        <meshBasicMaterial ref={mat} transparent opacity={0.9} />
      </mesh>
      {selected && (
        <mesh rotation-x={-Math.PI / 2} position-y={0.021}>
          <ringGeometry args={[radius + 0.22, radius + 0.3, 64]} />
          <meshBasicMaterial color="#1565c0" />
        </mesh>
      )}
    </group>
  );
}

/** Torre de luces (andon): rojo / amarillo / verde / azul (mantenimiento). OFFLINE = todo apagado. */
function Andon({ id, live, position }) {
  const lights = { CRITICAL: useRef(), WARNING: useRef(), HEALTHY: useRef(), MAINTENANCE: useRef() };
  const order = [["CRITICAL", "#e53935"], ["WARNING", "#fdd835"], ["HEALTHY", "#43a047"], ["MAINTENANCE", "#1e88e5"]];
  useFrame(({ clock }) => {
    const st = stateOf(live, id);
    const blink = st !== "CRITICAL" || Math.sin(clock.elapsedTime * 9) > -0.2;
    for (const [k, c] of order) {                // encendida: su color; apagada: gris oscuro
      const lit = k === st && blink;
      lights[k].current.color.set(lit ? c : "#3a3a3a");
      lights[k].current.emissiveIntensity = lit ? 2.2 : 0.0;
    }
  });
  return (
    <group position={position}>
      <mesh position-y={-0.25}><cylinderGeometry args={[0.025, 0.025, 0.5]} /><meshStandardMaterial color="#616161" /></mesh>
      {order.map(([k, c], i) => (
        <mesh key={k} position-y={0.36 - i * 0.13}>
          <cylinderGeometry args={[0.075, 0.075, 0.12, 20]} />
          <meshStandardMaterial ref={lights[k]} color={c} emissive={c} emissiveIntensity={0} transparent opacity={0.85} />
        </mesh>
      ))}
    </group>
  );
}

function SensorDot({ sid, live, position }) {
  const mat = useRef();
  useFrame(() => {
    const s = live.current.sensors[sid];
    mat.current.color.set(!s || s.value == null ? SENSOR_OFF : s.status === "OK" ? SENSOR_OK : SENSOR_FAULT);
  });
  return (
    <mesh position={position}>
      <sphereGeometry args={[0.07, 16, 16]} />
      <meshStandardMaterial ref={mat} emissive="#000" />
    </mesh>
  );
}

function Label({ asset, position, onSelect }) {
  const { state } = useStore();
  const ev = state.assets[asset.id];
  const st = ev?.state ?? "HEALTHY";
  const key = asset.type === "PUMP" ? ["flow", "pressure"] : ["spindle_vib", "coolant_temp"];
  const faults = asset.sensors.filter((s) => state.sensors[s.id] && state.sensors[s.id].status !== "OK");
  return (
    <Html position={position} center zIndexRange={[10, 0]}>
      <div onClick={() => onSelect(asset.id)} style={{
        background: "rgba(255,255,255,.94)", borderLeft: `6px solid ${STATE_COLORS[st]}`, borderRadius: 6,
        padding: "3px 8px", font: "11px system-ui", whiteSpace: "nowrap", cursor: "pointer",
        boxShadow: "0 2px 6px rgba(0,0,0,.25)",
      }}>
        <div style={{ fontWeight: 700, fontSize: 13 }}>{asset.id}</div>
        <div style={{ color: STATE_COLORS[st], fontWeight: 700 }}>
          {STATE_LABEL[st]}{ev?.status === "OK" && ` · HI ${ev.hi.toFixed(2)}`}
        </div>
        {key.map((v) => {
          const s = sensorCfg(asset, v);
          const val = state.sensors[`${asset.id}-${v}`]?.value;
          return <div key={v} style={{ color: "#333" }}>{v}: <b>{val != null ? val.toFixed(1) : "—"}</b> {s?.unit}</div>;
        })}
        {faults.length > 0 && (
          <div style={{ color: SENSOR_FAULT, fontWeight: 700 }}>! {faults.map((s) => s.variable).join(", ")} no fiable</div>
        )}
      </div>
    </Html>
  );
}

// ---------------------------------------------------------------- bomba
const PUMP_SENSORS = {
  flow: [1.0, 1.55, 0.18], pressure: [0.62, 1.55, 0.18], vibration: [-0.35, 0.95, 0.36],
  bearing_temp: [0.12, 0.62, 0.36], current: [-0.75, 0.95, 0.36],
};

function Pump({ asset, live, selected, onSelect, layers }) {
  const body = useRef(), impeller = useRef();
  useFrame(({ clock }, dt) => {
    const t = clock.elapsedTime;
    const on = running(live, asset.id);
    impeller.current.rotation.x += on ? dt * 14 * Math.max(0.1, ratio(live, asset, "flow")) : 0;
    const amp = on ? 0.03 * Math.max(0, ratio(live, asset, "vibration") - 1.15) : 0;
    body.current.position.set(shake(amp, t, 1), Math.abs(shake(amp * 0.5, t, 2)), shake(amp, t, 3));
  });
  const select = (e) => { e.stopPropagation(); onSelect(asset.id); };
  return (
    <group onClick={select} onPointerOver={() => (document.body.style.cursor = "pointer")}
           onPointerOut={() => (document.body.style.cursor = "")}>
      <StatusRing id={asset.id} live={live} selected={selected} />
      <mesh position-y={0.08} castShadow receiveShadow>
        <boxGeometry args={[2.1, 0.16, 1.0]} /><meshStandardMaterial color="#455a64" />
      </mesh>
      <group ref={body}>
        {/* motor */}
        <mesh position={[-0.45, 0.55, 0]} rotation-z={Math.PI / 2} castShadow>
          <cylinderGeometry args={[0.33, 0.33, 0.95, 32]} /><meshStandardMaterial color="#1e88e5" metalness={0.3} roughness={0.5} />
        </mesh>
        <mesh position={[-0.75, 0.95, 0]} castShadow>
          <boxGeometry args={[0.3, 0.16, 0.3]} /><meshStandardMaterial color="#1565c0" />
        </mesh>
        {/* carcasa (voluta) */}
        <mesh position={[0.42, 0.6, 0]} rotation-z={Math.PI / 2} castShadow>
          <cylinderGeometry args={[0.48, 0.48, 0.36, 40]} /><meshStandardMaterial color="#78909c" metalness={0.5} roughness={0.4} />
        </mesh>
        {/* rodete visible tras la tapa transparente */}
        <group ref={impeller} position={[0.62, 0.6, 0]}>
          {[0, 1, 2, 3, 4, 5].map((i) => (
            <mesh key={i} rotation-x={(i * Math.PI) / 3}>
              <boxGeometry args={[0.05, 0.78, 0.12]} /><meshStandardMaterial color="#ffb300" metalness={0.6} roughness={0.3} />
            </mesh>
          ))}
          <mesh rotation-z={Math.PI / 2}><cylinderGeometry args={[0.1, 0.1, 0.08, 20]} /><meshStandardMaterial color="#37474f" /></mesh>
        </group>
        <mesh position={[0.66, 0.6, 0]} rotation-z={Math.PI / 2}>
          <cylinderGeometry args={[0.47, 0.47, 0.04, 40]} />
          <meshStandardMaterial color="#b3e5fc" transparent opacity={0.25} />
        </mesh>
        {/* salida vertical */}
        <mesh position={[0.42, 1.25, 0]} castShadow>
          <cylinderGeometry args={[0.1, 0.1, 0.9, 20]} /><meshStandardMaterial color="#90a4ae" metalness={0.4} />
        </mesh>
      </group>
      {layers.sensors && asset.sensors.map((s) => PUMP_SENSORS[s.variable] &&
        <SensorDot key={s.id} sid={s.id} live={live} position={PUMP_SENSORS[s.variable]} />)}
    </group>
  );
}

// ---------------------------------------------------------------- fresadora CNC
const CNC_SENSORS = {
  coolant_temp: [0, 0.85, -0.86], spindle_temp: [0.25, 2.12, 0.0], spindle_vib: [-0.25, 2.12, 0.0],
  spindle_current: [1.05, 1.35, 0.5],
};

function Cnc({ asset, live, selected, onSelect, layers }) {
  const head = useRef(), tool = useRef(), spindleMat = useRef(), screen = useRef(), frame = useRef();
  useFrame(({ clock }, dt) => {
    const t = clock.elapsedTime;
    const st = stateOf(live, asset.id);
    const on = running(live, asset.id);
    tool.current.rotation.y += on ? dt * 22 * Math.max(0.2, ratio(live, asset, "spindle_current")) : 0;
    head.current.position.y = 1.45 + (on ? 0.12 * Math.sin(t * 0.9 + asset.layout.y) : 0.2);
    const amp = on ? 0.035 * Math.max(0, ratio(live, asset, "spindle_vib") - 1.15) : 0;
    frame.current.position.set(shake(amp, t, asset.layout.y), 0, shake(amp, t, asset.layout.y + 5));
    const heat = Math.min(1, Math.max(0, (ratio(live, asset, "spindle_temp") - 1.05) * 3));
    spindleMat.current.emissive.setRGB(heat, heat * 0.15, 0);
    spindleMat.current.emissiveIntensity = heat * 1.5;
    screen.current.color.set(STATE_COLORS[st] ?? "#9e9e9e");
  });
  const select = (e) => { e.stopPropagation(); onSelect(asset.id); };
  return (
    <group onClick={select} onPointerOver={() => (document.body.style.cursor = "pointer")}
           onPointerOut={() => (document.body.style.cursor = "")}>
      <StatusRing id={asset.id} live={live} selected={selected} radius={1.55} />
      <mesh position-y={0.17} castShadow receiveShadow>
        <boxGeometry args={[2.1, 0.34, 1.6]} /><meshStandardMaterial color="#546e7a" />
      </mesh>
      <group ref={frame}>
        {/* cerramiento: fondo, laterales y techo opacos; frontal de cristal */}
        <mesh position={[0, 1.2, -0.75]} castShadow><boxGeometry args={[2.1, 1.75, 0.08]} /><meshStandardMaterial color="#eceff1" /></mesh>
        <mesh position={[-1.02, 1.2, 0]} castShadow><boxGeometry args={[0.06, 1.75, 1.6]} /><meshStandardMaterial color="#eceff1" /></mesh>
        <mesh position={[1.02, 1.2, 0]} castShadow><boxGeometry args={[0.06, 1.75, 1.6]} /><meshStandardMaterial color="#eceff1" /></mesh>
        <mesh position={[0, 2.1, 0]} castShadow><boxGeometry args={[2.1, 0.08, 1.6]} /><meshStandardMaterial color="#cfd8dc" /></mesh>
        <mesh position={[0, 1.2, 0.79]}>
          <boxGeometry args={[2.0, 1.7, 0.02]} /><meshStandardMaterial color="#b3e5fc" transparent opacity={0.18} />
        </mesh>
        {/* mesa y pieza */}
        <mesh position={[0, 0.55, 0]} castShadow><boxGeometry args={[1.3, 0.1, 0.9]} /><meshStandardMaterial color="#78909c" /></mesh>
        <mesh position={[0, 0.7, 0]} castShadow><boxGeometry args={[0.45, 0.2, 0.35]} /><meshStandardMaterial color="#bdbdbd" metalness={0.7} roughness={0.3} /></mesh>
        {/* cabezal + husillo */}
        <group ref={head} position={[0, 1.45, 0]}>
          <mesh castShadow><boxGeometry args={[0.42, 0.55, 0.42]} /><meshStandardMaterial color="#ff7043" /></mesh>
          <mesh position-y={-0.38}>
            <cylinderGeometry args={[0.1, 0.12, 0.22, 24]} />
            <meshStandardMaterial ref={spindleMat} color="#9e9e9e" metalness={0.8} roughness={0.25} emissive="#000" />
          </mesh>
          <group ref={tool} position-y={-0.55}>
            <mesh><cylinderGeometry args={[0.035, 0.035, 0.18, 12]} /><meshStandardMaterial color="#424242" metalness={0.9} /></mesh>
            <mesh position-x={0.04}><boxGeometry args={[0.02, 0.16, 0.07]} /><meshStandardMaterial color="#212121" /></mesh>
          </group>
        </group>
        {/* panel de control con pantalla del color del estado */}
        <mesh position={[1.25, 1.2, 0.45]} castShadow><boxGeometry args={[0.3, 0.55, 0.12]} /><meshStandardMaterial color="#37474f" /></mesh>
        <mesh position={[1.25, 1.27, 0.515]}><planeGeometry args={[0.22, 0.24]} /><meshBasicMaterial ref={screen} /></mesh>
        <Andon id={asset.id} live={live} position={[0.8, 2.62, 0.55]} />
      </group>
      {layers.sensors && asset.sensors.map((s) => CNC_SENSORS[s.variable] &&
        <SensorDot key={s.id} sid={s.id} live={live} position={CNC_SENSORS[s.variable]} />)}
    </group>
  );
}

// ---------------------------------------------------------------- tuberías con flujo
function Pipe({ from, to, live, pump }) {
  const curve = useMemo(() => {
    const [sx, , sz] = from, [tx, , tz] = to;
    // salida de la bomba -> colector común (x fija) -> ramal a la altura de cada CNC -> bajada -> entrada lateral
    const raw = [
      [sx + 0.42, 1.7, sz], [sx + 0.42, 1.95, sz], [sx + 1.6, 1.95, sz], [sx + 1.6, 1.95, tz],
      [tx - 1.5, 1.95, tz], [tx - 1.5, 0.85, tz], [tx - 0.8, 0.85, tz],
    ];
    const pts = raw.filter((p, i) => i === 0 || p.some((v, k) => Math.abs(v - raw[i - 1][k]) > 1e-6))
      .map((p) => new THREE.Vector3(...p));
    // polilínea con esquinas suavizadas (sin bucles en los codos)
    const path = new THREE.CurvePath();
    for (let i = 0; i < pts.length - 1; i++) path.add(new THREE.LineCurve3(pts[i], pts[i + 1]));
    return path;
  }, [from, to]);
  const N = 26;
  const dots = useRef(), tmp = useMemo(() => new THREE.Object3D(), []), offset = useRef(0);
  useFrame((_, dt) => {
    const on = running(live, pump.id);
    offset.current = (offset.current + (on ? dt * 0.16 * Math.max(0.05, ratio(live, pump, "flow")) : 0)) % 1;
    for (let i = 0; i < N; i++) {
      curve.getPointAt((i / N + offset.current) % 1, tmp.position);
      tmp.updateMatrix();
      dots.current.setMatrixAt(i, tmp.matrix);
    }
    dots.current.instanceMatrix.needsUpdate = true;
  });
  return (
    <group>
      <mesh>
        <tubeGeometry args={[curve, 160, 0.085, 12, false]} />
        <meshStandardMaterial color="#90a4ae" transparent opacity={0.35} metalness={0.3} />
      </mesh>
      <instancedMesh ref={dots} args={[null, null, N]}>
        <sphereGeometry args={[0.055, 10, 10]} />
        <meshStandardMaterial color="#00acc1" emissive="#00acc1" emissiveIntensity={0.6} />
      </instancedMesh>
    </group>
  );
}

// ---------------------------------------------------------------- escena
function Floor({ scene, scale }) {
  return (
    <group>
      <mesh rotation-x={-Math.PI / 2} position={[6.5, 0, 5]} receiveShadow>
        <planeGeometry args={[30, 22]} /><meshStandardMaterial color="#f5f5f5" />
      </mesh>
      <gridHelper args={[30, 30, "#cfd8dc", "#e0e0e0"]} position={[6.5, 0.003, 5]} />
      {(scene.areas ?? []).map((a) => (
        <group key={a.id} position={[a.x * scale, 0.006, a.y * scale]}>
          <mesh rotation-x={-Math.PI / 2}>
            <planeGeometry args={[a.w * scale, a.h * scale]} />
            <meshStandardMaterial color={AREA_COLORS[a.id] ?? "#eeeeee"} />
          </mesh>
          <Html position={[-(a.w * scale) / 2 + 0.3, 0.01, (a.h * scale) / 2 - 0.3]}
                style={{ pointerEvents: "none" }}>
            <div style={{ font: "600 11px system-ui", color: "#607d8b", whiteSpace: "nowrap", textTransform: "uppercase", letterSpacing: ".06em" }}>
              {a.name}
            </div>
          </Html>
        </group>
      ))}
    </group>
  );
}

export default function Plant3D({ onSelect, selected }) {
  const { state } = useStore();
  const live = useRef({ sensors: {}, assets: {} });
  live.current = { sensors: state.sensors, assets: state.assets };
  const controls = useRef();
  const layout = state.layout;
  const scene = layout?.scene ?? {};
  const scale = scene.scale ?? 0.025;
  const [layers, setLayers] = useState(() => Object.fromEntries((scene.layers ?? []).map((l) => [l.id, true])));
  useEffect(() => {
    if (scene.layers) setLayers((old) => Object.fromEntries(scene.layers.map((l) => [l.id, old[l.id] ?? true])));
  }, [layout]);

  if (!layout) return <p>Cargando la escena…</p>;
  const pos = (a) => [a.layout.x * scale, a.layout.z ?? 0, a.layout.y * scale];
  const byId = Object.fromEntries(layout.assets.map((a) => [a.id, a]));
  const visible = (a) => (a.category === "AUXILIARY" ? layers.auxiliary : layers.production) !== false;
  const cam = scene.camera ?? { position: [18.5, 11, 9.8], target: [5.7, 0.4, 5], fov: 42 };
  const on = (id) => layers[id] !== false;

  return (
    <div>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center", marginBottom: 6, fontSize: 12 }}>
        <strong style={{ marginRight: 4 }}>Capas:</strong>
        {(scene.layers ?? []).map((l) => (
          <label key={l.id} style={{
            border: "1px solid #ccc", borderRadius: 12, padding: "2px 8px", cursor: "pointer",
            background: on(l.id) ? "#e3f2fd" : "#fff",
          }}>
            <input type="checkbox" checked={on(l.id)} onChange={() => setLayers({ ...layers, [l.id]: !on(l.id) })}
                   style={{ margin: "0 4px 0 0", verticalAlign: "middle" }} />{l.name}
          </label>
        ))}
        <button onClick={() => controls.current?.reset()} style={{
          marginLeft: "auto", border: "1px solid #ccc", borderRadius: 4, background: "#fff", padding: "3px 8px", cursor: "pointer",
        }}>Centrar vista</button>
      </div>

      <div style={{ height: 560, borderRadius: 8, overflow: "hidden", border: "1px solid #ddd", background: "#fafafa" }}>
        <Canvas shadows camera={{ position: cam.position, fov: cam.fov ?? 45 }} dpr={[1, 2]}>
          <color attach="background" args={["#eef2f5"]} />
          <hemisphereLight args={["#ffffff", "#b0bec5", 0.9]} />
          <directionalLight position={[10, 14, 8]} intensity={1.6} castShadow
                            shadow-mapSize={[2048, 2048]} shadow-camera-left={-12} shadow-camera-right={12}
                            shadow-camera-top={12} shadow-camera-bottom={-12} />
          <Floor scene={scene} scale={scale} />

          {layout.assets.filter(visible).map((a) => (
            <group key={a.id} position={pos(a)}>
              {a.type === "PUMP"
                ? <Pump asset={a} live={live} selected={selected === a.id} onSelect={onSelect} layers={layers} />
                : <group rotation-y={Math.PI / 2}>
                    <Cnc asset={a} live={live} selected={selected === a.id} onSelect={onSelect} layers={layers} />
                  </group>}
              {on("labels") && <Label asset={a} position={[0, a.type === "PUMP" ? 2.4 : 3.9, 0]} onSelect={onSelect} />}
            </group>
          ))}

          {on("piping") && layout.dependencies.filter((d) => d.kind === "coolant_supply").map((d) => (
            <Pipe key={`${d.source}-${d.target}`} from={pos(byId[d.source])} to={pos(byId[d.target])}
                  live={live} pump={byId[d.source]} />
          ))}

          <OrbitControls ref={controls} target={cam.target} makeDefault enableDamping maxPolarAngle={Math.PI / 2.1}
                         minDistance={4} maxDistance={32} />
        </Canvas>
      </div>

      <div style={{ display: "flex", gap: 14, flexWrap: "wrap", fontSize: 12, color: "#555", marginTop: 6 }}>
        {Object.entries(STATE_COLORS).map(([k, c]) => (
          <span key={k}><span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 5, background: c, marginRight: 4 }} />{STATE_LABEL[k]}</span>
        ))}
        <span><span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 5, background: SENSOR_FAULT, marginRight: 4 }} />Sensor no fiable</span>
        <span style={{ marginLeft: "auto" }}>Arrastrar: rotar · Rueda: zoom · Botón derecho: desplazar · Clic: ver activo</span>
      </div>
    </div>
  );
}
