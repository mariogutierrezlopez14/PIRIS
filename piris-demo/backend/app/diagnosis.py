"""Diagnóstico prescriptivo (FR 3.2) con una red bayesiana por tipo de activo (pgmpy).

Estructura: FailureMode -> {variable_1, ..., variable_n}   (cada variable con estados LOW/NORMAL/HIGH)
- P(FailureMode) proporcional a la Ocurrencia (O) de la tabla FMEA.
- P(variable | modo) = p_expected si el estado es el esperado, p_other en otro caso; uniforme si el modo
  no define síntoma para esa variable (p.ej. *_UNKNOWN).
"""
from __future__ import annotations

from pgmpy.factors.discrete import TabularCPD
from pgmpy.inference import VariableElimination
from pgmpy.models import DiscreteBayesianNetwork

STATES = ["LOW", "NORMAL", "HIGH"]


class Diagnoser:
    def __init__(self, asset_type: str, variables: list[str], kb: dict):
        self.modes = [m for m in kb["failure_modes"]
                      if m["asset_type"] == asset_type and m["category"] == "MECHANICAL"]
        self.by_code = {m["code"]: m for m in self.modes}
        self.variables = variables
        self.min_conf = kb["symptom_model"]["min_confidence"]
        p_exp, p_oth = kb["symptom_model"]["p_expected"], kb["symptom_model"]["p_other"]
        codes = [m["code"] for m in self.modes]

        net = DiscreteBayesianNetwork([("FailureMode", v) for v in variables])
        total_o = sum(m["O"] for m in self.modes)
        prior = TabularCPD("FailureMode", len(codes), [[m["O"] / total_o] for m in self.modes],
                           state_names={"FailureMode": codes})
        cpds = [prior]
        for v in variables:
            cols = []
            for m in self.modes:
                expected = m.get("symptoms", {}).get(v)
                cols.append([1 / 3] * 3 if expected is None else
                            [p_exp if s == expected else p_oth for s in STATES])
            values = [[cols[j][i] for j in range(len(codes))] for i in range(3)]   # filas = estados
            cpds.append(TabularCPD(v, 3, values, evidence=["FailureMode"], evidence_card=[len(codes)],
                                   state_names={v: STATES, "FailureMode": codes}))
        net.add_cpds(*cpds)
        net.check_model()
        self.infer = VariableElimination(net)

    def diagnose(self, symptoms: dict[str, str]) -> dict:
        """symptoms: variable -> LOW/NORMAL/HIGH (solo variables de sensores válidos)."""
        evidence = {v: s for v, s in symptoms.items() if v in self.variables}
        post = self.infer.query(["FailureMode"], evidence=evidence, show_progress=False)
        ranked = sorted(zip(post.state_names["FailureMode"], post.values), key=lambda x: -x[1])
        candidates = [{"code": c, "name": self.by_code[c]["name"], "probability": round(float(p), 3)}
                      for c, p in ranked[:3]]
        top_code, top_p = ranked[0]
        identified = bool(top_p >= self.min_conf and not top_code.endswith("_UNKNOWN"))
        mode = self.by_code[top_code] if identified else next(m for m in self.modes if m["code"].endswith("_UNKNOWN"))
        return {
            "identified": identified,
            "failure_mode": mode["code"],
            "name": mode["name"],
            "confidence": round(float(top_p), 3),
            "candidates": candidates,
            "action": mode["action"],
            "specialty": mode["specialty"],
            "S": mode["S"], "O": mode["O"], "D": mode["D"],
            "evidence": evidence,
        }
