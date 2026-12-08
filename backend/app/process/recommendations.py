"""Imports transformation-recommendation files as template-v2 process documents.

Accepts a flat export (one row per recommendation, "L0 Process" … "L3 Process" columns)
or a structured shape (``{"engagement": …, "recommendations": […]}``). Each becomes a
subprocess document filed on its L3 node in the catalog, with a per-recommendation
report of what was inferred and what is still missing. Whatever the flat shape cannot
say is reported as missing, never guessed beyond safe inferences.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

REQUIRED_FOR_MAPPING: List[Tuple[str, str]] = [
    ("intervention.implementation_type", "Decides whether an agent, a workflow or something else is built."),
    ("execution_profile.workflow_determinism", "Decides between fixed workflow steps and an agent that plans."),
    ("execution_profile.interaction_mode", "Decides whether the build talks to a user or runs on its own."),
    ("execution_profile.trigger.type", "Decides how a run starts (request, event, schedule, API, document)."),
    ("execution_profile.input_variability", "Decides how much parsing and extraction the build needs."),
    ("integrations.systems", "Decides which connectors and tools the build needs."),
    ("governance.action_authority", "Decides whether the build may only read, recommend or also write."),
    ("governance.reversibility", "Decides how much approval a write needs."),
    ("validation.criteria", "Decides how the build is tested before it is trusted."),
]

_CATEGORY = {
    "ai": "ai", "artificial intelligence": "ai", "genai": "ai", "generative ai": "ai", "agentic ai": "ai",
    "idp": "idp", "intelligent document processing": "idp", "document ai": "idp",
    "workflow": "workflow_automation", "workflow automation": "workflow_automation", "bpm": "workflow_automation",
    "process mining": "process_mining", "rpa": "rpa", "robotic process automation": "rpa",
    "integration": "integration", "api integration": "integration", "analytics": "analytics", "bi": "analytics",
    "reporting": "analytics", "policy change": "policy_change", "process change": "policy_change",
    "policy": "policy_change",
}
_IMPLEMENTATION_FOR_CATEGORY = {
    "ai": "agent", "idp": "agent", "workflow_automation": "workflow_config", "process_mining": "analytics",
    "rpa": "integration", "integration": "integration", "analytics": "analytics",
    "policy_change": "manual_process_change",
}
_DATA_CLASS_V1 = {"public": "public", "internal": "internal", "confidential": "internal", "restricted": "pii",
                  "financial": "financial", "pci": "financial", "pii": "pii", "personal": "pii", "sensitive": "pii"}
_AGENTIC = ("agent", "agentic_workflow")


class ImportError_(ValueError):
    """A recommendation file that cannot be read."""


def slug(text: Any, limit: int = 60) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return (s[:limit].strip("_") or "item")


def _get(doc: Any, path: str) -> Any:
    cur = doc
    for part in path.split("."):
        if isinstance(cur, list):
            cur = [x.get(part) for x in cur if isinstance(x, dict) and x.get(part) not in (None, "")]
            cur = cur or None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
        if cur in (None, "", [], {}):
            return None
    return cur


def missing_attributes(doc: Dict[str, Any]) -> List[Dict[str, str]]:
    return [{"path": p, "reason": why} for p, why in REQUIRED_FOR_MAPPING if _get(doc, p) is None]


def _list(v: Any) -> List[str]:
    if v in (None, ""):
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [p.strip() for p in re.split(r"[;\n|]|,(?=\s*[A-Z])", str(v)) if p.strip()]


# --------------------------------------------------------------------------- parse
def parse(raw: Any) -> Dict[str, Any]:
    data = raw
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw).decode("utf-8-sig", errors="replace")
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise ImportError_(f"The file is not valid JSON: {exc}") from exc
    if isinstance(data, dict) and isinstance(data.get("recommendations"), list):
        recs = [_structured(r, i) for i, r in enumerate(data["recommendations"]) if isinstance(r, dict)]
        return {"engagement": data.get("engagement") or {}, "recommendations": recs, "shape": "structured"}
    if isinstance(data, list) and data and all(isinstance(r, dict) for r in data):
        if all("process" in r for r in data):
            return {"engagement": {}, "recommendations": [_structured(r, i) for i, r in enumerate(data)],
                    "shape": "structured"}
        if any("L3 Process" in r for r in data):
            return {"engagement": {}, "recommendations": [from_flat(r, i) for i, r in enumerate(data)
                                                          if r.get("L3 Process")], "shape": "flat"}
    raise ImportError_('Expected a list of recommendations (with "L3 Process") or '
                       '{"engagement": …, "recommendations": […]}.')


def _category(text: Any) -> Optional[str]:
    t = str(text or "").strip().lower()
    if not t:
        return None
    if t in _CATEGORY:
        return _CATEGORY[t]
    for k, v in _CATEGORY.items():
        if k in t:
            return v
    return None


def _confidence(v: Any) -> str:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        n = float(v)
        n = n / 100 if n > 1 else n
        return "high" if n >= 0.75 else "medium" if n >= 0.4 else "low"
    t = str(v or "").strip().lower()
    try:
        return _confidence(float(t.rstrip("%")) / (100 if t.endswith("%") else 1))
    except ValueError:
        pass
    return t if t in ("low", "medium", "high") else "medium"


def _rating(v: Any) -> Optional[str]:
    t = str(v or "").strip().lower()
    for r in ("high", "medium", "low"):
        if r in t:
            return r
    return None


def _oversight(text: Any) -> Tuple[Optional[str], Optional[str]]:
    t = str(text or "").lower()
    if not t:
        return None, None
    if "in the loop" in t or "in-the-loop" in t or t in ("yes", "required", "true"):
        return "high", "human_in_the_loop"
    if "on the loop" in t or "on-the-loop" in t or "monitor" in t:
        return "medium", "human_on_the_loop"
    if "automation allowed" in t or "out of the loop" in t or t in ("no", "none", "false"):
        return "low", "human_out_of_the_loop"
    return None, None


def from_flat(row: Dict[str, Any], index: int = 0) -> Dict[str, Any]:
    inferred: List[str] = []
    category = _category(row.get("Transformation Intervention Category"))
    impl_text = str(row.get("Intervention Type") or "").strip().lower().replace(" ", "_")
    implementation = impl_text if impl_text in ("agent", "workflow", "agentic_workflow", "workflow_config", "tool",
                                                 "integration", "analytics", "rpa", "manual_process_change",
                                                 "not_ai") else None
    if implementation is None and category in _IMPLEMENTATION_FOR_CATEGORY:
        implementation = _IMPLEMENTATION_FOR_CATEGORY[category]
        inferred.append("intervention.implementation_type")
    risk, model = _oversight(row.get("Human Oversight Required"))
    if model:
        inferred.append("governance.human_oversight.model")
    rec = {
        "id": f"REC-{index + 1:03d}", "industry": row.get("Industry") or "",
        "l0": row.get("L0 Process") or "", "l1": row.get("L1 Process") or "", "l2": row.get("L2 Process") or "",
        "l3": row.get("L3 Process") or "", "pain_point": row.get("Business Pain Point") or "",
        "category": category or str(row.get("Transformation Intervention Category") or ""),
        "implementation_type": implementation, "description": row.get("Intervention Description") or "",
        "mode": row.get("Intervention Mode") or "",
        "evidence": {"source": row.get("Evidence Source") or "", "type": row.get("Evidence Type") or "",
                     "confidence": _confidence(row.get("Confidence Score"))},
        "metrics_impacted": _list(row.get("Metrics Impacted")),
        "expected_benefits": _list(row.get("Expected Benefits")),
        "feasibility": {"rating": _rating(row.get("Feasibility")), "notes": str(row.get("Feasibility") or "")},
        "assumptions": _list(row.get("Assumptions")),
        "governance": {"human_oversight": {"model": model} if model else {}, "risk": {"rating": risk} if risk else {},
                       "responsible_ai_controls": _list(row.get("Responsible AI Controls"))},
        "_inferred": inferred,
    }
    return rec


def _structured(r: Dict[str, Any], index: int) -> Dict[str, Any]:
    proc = r.get("process") if isinstance(r.get("process"), dict) else {"l3": r.get("process")}
    iv = r.get("intervention") if isinstance(r.get("intervention"), dict) else {}
    category = _category(iv.get("category") or r.get("category"))
    implementation = iv.get("implementation_type") or (_IMPLEMENTATION_FOR_CATEGORY.get(category) if category else None)
    inferred = [] if iv.get("implementation_type") else (["intervention.implementation_type"] if implementation else [])
    gov = dict(r.get("governance") or {})
    if isinstance(gov.get("human_oversight"), str):
        risk, model = _oversight(gov["human_oversight"])
        gov["human_oversight"] = {"model": model} if model else {}
        if risk and not gov.get("risk"):
            gov["risk"] = {"rating": risk}
    ev = r.get("evidence") if isinstance(r.get("evidence"), dict) else {}
    value = r.get("value") if isinstance(r.get("value"), dict) else {}
    feas = r.get("feasibility")
    rec = {"id": r.get("id") or f"REC-{index + 1:03d}", "industry": proc.get("industry") or r.get("industry") or "",
           "l0": proc.get("l0") or "", "l1": proc.get("l1") or "", "l2": proc.get("l2") or "",
           "l3": proc.get("l3") or proc.get("name") or "", "pain_point": r.get("pain_point") or "",
           "category": category or str(iv.get("category") or ""), "implementation_type": implementation,
           "description": iv.get("description") or r.get("description") or "", "mode": iv.get("mode") or "",
           "evidence": {"source": ev.get("source") or "", "type": ev.get("type") or "",
                        "confidence": _confidence(ev.get("confidence"))},
           "metrics_impacted": _list(value.get("metrics_impacted") or r.get("metrics_impacted")),
           "expected_benefits": _list(value.get("expected_benefits") or r.get("expected_benefits")),
           "estimate": value.get("estimate") or "",
           "feasibility": feas if isinstance(feas, dict) else {"rating": _rating(feas), "notes": str(feas or "")},
           "assumptions": _list(r.get("assumptions")), "governance": gov, "_inferred": inferred}
    for key in ("execution_profile", "integrations", "data", "knowledge", "agent_design", "operations",
                "regulations", "data_entities", "exceptions", "risks", "validation"):
        if r.get(key) not in (None, "", [], {}):
            rec[key] = r[key]
    return rec


# --------------------------------------------------------------------------- build the document
def _default_stages(rec: Dict[str, Any], implementation: Optional[str], oversight: Optional[str]) -> List[Dict[str, Any]]:
    agentic = implementation in _AGENTIC
    execute = {"id": "execute", "name": rec.get("l3") or "Execute", "purpose": rec.get("description")
               or f"Carry out {rec.get('l3') or 'the process'}.", "actor_type": "agent" if agentic else "system",
               "execution": "agent" if agentic else "activity", "outputs": [f"{slug(rec.get('l3'), 40)}_result"]}
    stages = [execute]
    if oversight in ("human_in_the_loop", "human_on_the_loop"):
        stages.append({"id": "review", "name": "Human review", "purpose": "A person reviews the result "
                       + ("before it takes effect." if oversight == "human_in_the_loop" else "and can intervene."),
                       "actor_type": "human", "execution": "human", "is_oversight_point": True,
                       "inputs": execute["outputs"], "depends_on": ["execute"]})
    return stages


def to_process_document(rec: Dict[str, Any], engagement: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    engagement = engagement or {}
    gov = dict(rec.get("governance") or {})
    oversight = (gov.get("human_oversight") or {}).get("model")
    implementation = rec.get("implementation_type")
    doc: Dict[str, Any] = {
        "template_version": "2.0",
        "process": {"id": slug(rec.get("l3")), "name": rec.get("l3") or rec["id"], "level": "subprocess",
                    "parent_process": slug(rec.get("l2") or rec.get("l1") or rec.get("l0"))},
        "classification": {k: v for k, v in {"industry": rec.get("industry") or engagement.get("industry") or "",
                                             "domain": rec.get("l0") or "", "subdomain": rec.get("l1") or "",
                                             "process": rec.get("l2") or "", "subprocess": rec.get("l3") or ""}.items()
                           if v or k in ("industry", "domain")},
        "objective": rec.get("pain_point") and f"Address: {rec['pain_point']}" or rec.get("description")
        or f"Improve {rec.get('l3')}.",
        "recommendation": {"id": rec["id"], "pain_point": rec.get("pain_point") or "",
                           "description": rec.get("description") or "", "benefits": rec.get("expected_benefits") or [],
                           "assumptions": rec.get("assumptions") or []},
        "intervention": {k: v for k, v in {"implementation_type": implementation, "category": rec.get("category"),
                                           "mode": rec.get("mode"), "description": rec.get("description")}.items()
                         if v},
    }
    if len(doc["objective"]) < 10:
        doc["objective"] = f"Improve the {rec.get('l3') or 'process'} process."
    ev = {k: v for k, v in (rec.get("evidence") or {}).items() if v}
    if ev:
        doc["evidence"] = ev
    for key in ("execution_profile", "integrations", "data", "knowledge", "agent_design", "operations", "validation"):
        if isinstance(rec.get(key), dict):
            doc[key] = rec[key]
    if isinstance(doc.get("data"), dict) and doc["data"].get("classification"):
        doc["data"]["classification"] = _DATA_CLASS_V1.get(str(doc["data"]["classification"]).lower(), "internal")
    value = {k: v for k, v in {"metrics_impacted": rec.get("metrics_impacted"),
                               "expected_benefits": rec.get("expected_benefits"),
                               "estimate": rec.get("estimate")}.items() if v}
    if value:
        doc["value"] = value
    feas = {k: v for k, v in (rec.get("feasibility") or {}).items() if v}
    if feas:
        doc["feasibility"] = feas
    if rec.get("metrics_impacted"):
        doc["kpis"] = [{"name": m} for m in rec["metrics_impacted"]]
    rai = gov.pop("responsible_ai_controls", None) or []
    governance = {k: v for k, v in gov.items() if v not in (None, "", {}, [])}
    if rai:
        governance["responsible_ai_controls"] = rai
    if governance:
        doc["governance"] = governance
    stages = _default_stages(rec, implementation, oversight)
    controls = [{"id": slug(c, 50), "description": c, "mandatory": True, "applies_to": ["execute"]} for c in rai]
    seen: set = set()
    controls = [c for c in controls if not (c["id"] in seen or seen.add(c["id"]))]
    if controls:
        doc["controls"] = controls
        stages[0]["controls"] = [c["id"] for c in controls]
    if isinstance(rec.get("regulations"), list):
        doc["regulations"] = [r if isinstance(r, dict) else {"id": slug(r, 50), "name": str(r)}
                              for r in rec["regulations"]]
    if isinstance(rec.get("exceptions"), list):
        doc["exceptions"] = [e if isinstance(e, dict) else {"id": slug(e, 50), "description": str(e)}
                             for e in rec["exceptions"]]
    elif oversight in ("human_in_the_loop", "human_on_the_loop") and len(stages) > 1:
        doc["exceptions"] = [{"id": "needs_review", "description": "The result is uncertain or outside policy.",
                              "applies_to": ["execute"], "handling": "Route to human review."}]
    if isinstance(rec.get("risks"), list):
        doc["risks"] = [r for r in rec["risks"] if isinstance(r, dict)]
    if isinstance(rec.get("data_entities"), list):
        doc["data_entities"] = [d for d in rec["data_entities"] if isinstance(d, dict)]
    elif isinstance(doc.get("data"), dict) and doc["data"].get("classification"):
        doc["data_entities"] = [{"name": stages[0]["outputs"][0], "classification": doc["data"]["classification"],
                                 "produced_by": ["execute"]}]
    doc["stages"] = stages
    return doc


def _match_domain(text: str) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    from app.catalog.match import score_concepts

    try:
        scored = score_concepts(text, "domain")
    except Exception:  # noqa: BLE001
        return None, []
    top = [{"id": c["id"], "label": c.get("label"), "score": c["score"]} for c in scored[:5]]
    best = scored[0] if scored and scored[0]["score"] >= 1.0 else None
    return (best["id"] if best else None), top


def import_recommendations(raw: Any, domain_id: Optional[str] = None, filename: Optional[str] = None,
                           save: bool = True) -> Dict[str, Any]:
    from app.catalog import store as catalog_store
    from app.process import store as process_store
    from app.process import templates, validation

    parsed = parse(raw)
    imported: List[Dict[str, Any]] = []
    needs_domain: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    for rec in parsed["recommendations"]:
        try:
            doc = to_process_document(rec, parsed["engagement"])
            missing = missing_attributes(doc)
            domain = domain_id
            candidates: List[Dict[str, Any]] = []
            if not domain:
                domain, candidates = _match_domain(" ".join(filter(None, [rec.get("l0"), rec.get("industry")
                                                                          or parsed["engagement"].get("industry")])))
            entry = {"id": rec["id"], "title": rec.get("l3"), "inferred": rec.get("_inferred") or [],
                     "missing": missing}
            if not domain:
                needs_domain.append({**entry, "candidates": candidates, "document": doc})
                continue
            if not save:
                report = validation.validate(doc, templates.default_template())
                imported.append({**entry, "domain_id": domain, "path": [rec.get("l1"), rec.get("l2"), rec.get("l3")],
                                 "report": validation.public_report(report), "document": doc})
                continue
            concept = catalog_store.ensure_tree_path(domain, [rec.get("l1"), rec.get("l2"), rec.get("l3")])
            saved = process_store.save_document(doc, concept_id=concept, filename=filename, source="import")
            imported.append({**entry, "domain_id": domain, "concept_id": concept,
                             "document_id": saved["document"]["id"], "status": saved["document"]["status"],
                             "report": saved["report"]})
        except Exception as exc:  # noqa: BLE001 - per-recommendation errors are collected
            logger.warning("Recommendation %s not imported: %s", rec.get("id"), exc)
            errors.append({"id": rec.get("id"), "title": rec.get("l3"), "error": str(exc)})
    return {"shape": parsed["shape"], "imported": imported, "needs_domain": needs_domain, "errors": errors,
            "summary": f"{len(imported)} imported, {len(needs_domain)} need a domain, {len(errors)} failed."}
