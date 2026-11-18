// frontend/src/mock.js
export const MOCK_ALERTS = [
  {
    id: 12, asset_id: "P-01", sensor_id: null, category: "MECHANICAL",
    status: "ACTIVE", priority: "CRITICAL", score: 238.8,
    failure_mode: "PUMP_IMPELLER_WEAR", s: 8, o: 4, d: 4, rpn: 128,
    criticality: 5, impact_factor: 1.6, hi: 0.62, eta_s: 95.0, eta_variable: "flow",
    diagnosis: {
      identified: true, failure_mode: "PUMP_IMPELLER_WEAR", name: "Desgaste del rodete / cavitación",
      confidence: 0.971,
      candidates: [
        { code: "PUMP_IMPELLER_WEAR", name: "Desgaste del rodete", probability: 0.971 },
        { code: "PUMP_FILTER_CLOGGING", name: "Obstrucción de filtro", probability: 0.023 },
        { code: "PUMP_UNKNOWN", name: "Causa no identificada", probability: 0.006 }
      ],
      action: "Comprobar NPSH disponible (nivel del depósito, válvula de aspiración abierta). Inspeccionar el rodete por erosión/cavitación y sustituirlo si procede.",
      specialty: "MECH",
      evidence: { flow: "LOW", pressure: "LOW", vibration: "HIGH", bearing_temp: "NORMAL", current: "NORMAL" }
    },
    deviations: { flow: { value: 96.1, d: -0.6, symptom: "LOW" } },
    affected_assets: ["CNC-01", "CNC-02", "CNC-03"],
    parent_alert_id: null, children: [13, 14, 15],
    chattering: false, recurrent: false, is_simulated: true,
    created_at: new Date().toISOString()
  }
];

export const MOCK_WORK_ORDERS = [
  {
    id: 3, alert_id: 12, asset_id: "P-01", technician_id: "T-01", technician_name: "Laura Martín",
    status: "IN_VERIFICATION", instructions: "Prioridad máxima",
    diagnosis_snapshot: { name: "Desgaste del rodete / cavitación" },
    actions: "Sustitución del rodete", components: "Rodete 160 mm", observations: "",
    reopen_count: 1,
    verification: { started_at: new Date().toISOString(), evaluations: 7, result: null, reason: null },
    created_at: new Date().toISOString(), started_at: new Date().toISOString()
  }
];