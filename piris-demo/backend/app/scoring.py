"""Priorización de alertas (FR 3.1).

score = RPN * (C / 5) * impact_factor * (2 - HI)
  RPN           = S * O * D del modo de fallo diagnosticado (tabla FMEA)            [1..1000]
  C / 5         = criticidad del activo normalizada                                   (0.2..1]
  impact_factor = 1 + 0.25 * sum(C_j / 5) para los activos aguas abajo (NetworkX)    [1..]
  (2 - HI)      = urgencia por degradación actual (HI=1 -> x1, HI=0 -> x2)          [1..2]
"""
from __future__ import annotations

import networkx as nx


def build_graph(config: dict) -> nx.DiGraph:
    g = nx.DiGraph()
    for a in config["assets"]:
        g.add_node(a["id"], criticality=a["criticality"])
    for d in config["dependencies"]:
        g.add_edge(d["source"], d["target"], kind=d["kind"])
    return g


def downstream(g: nx.DiGraph, asset_id: str) -> list[str]:
    return sorted(nx.descendants(g, asset_id))


def upstream(g: nx.DiGraph, asset_id: str) -> list[str]:
    return sorted(nx.ancestors(g, asset_id))


def priority(S: int, O: int, D: int, asset_id: str, g: nx.DiGraph, hi: float, thresholds: dict) -> dict:
    rpn = S * O * D
    crit = g.nodes[asset_id]["criticality"]
    affected = downstream(g, asset_id)
    impact = 1 + 0.25 * sum(g.nodes[a]["criticality"] / 5 for a in affected)
    score = rpn * (crit / 5) * impact * (2 - hi)
    level = "CRITICAL" if score >= thresholds["CRITICAL"] else "WARNING" if score >= thresholds["WARNING"] else "INFO"
    return {"rpn": rpn, "S": S, "O": O, "D": D, "criticality": crit, "affected_assets": affected,
            "impact_factor": round(impact, 2), "hi": hi, "score": round(score, 1), "priority": level}
