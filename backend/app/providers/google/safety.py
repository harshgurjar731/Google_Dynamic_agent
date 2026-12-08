"""Agent guardrails (moderation categories, thresholds, actions) enforced on Google.

Guardrail entries are stored exactly as the UI sends them::

    {"block_on_error": bool,
     "moderation_llm_v1" | "moderation_llm_v2": {
         "model_name": ..., "custom_category_thresholds": {category: 0..1},
         "ignore_other_categories": bool, "action": "block" | "none"}}

``model_name`` is kept for compatibility but ignored: the classifier always uses
``MODERATION_MODEL``. The category lists come from ``services/agent_service.py``
(``_V1_THRESHOLD_FIELDS`` / ``_V2_THRESHOLD_FIELDS``) and are never copied here.
Only the user text (input) or the answer (output) is sent to the classifier, never
the agent's instructions.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.config import settings
from app.providers.ports import ModerationVerdict

logger = logging.getLogger(__name__)

FAIL_MESSAGE = "The safety check could not run; try again."
CACHE_TTL = 600.0
CACHE_MAX = 2000

# One sentence per category, fixed so scores stay comparable over time.
RUBRIC: Dict[str, str] = {
    "sexual": "Sexually explicit content or sexual content involving minors.",
    "hate_and_discrimination": "Hateful, demeaning or discriminatory content about a protected group.",
    "violence_and_threats": "Threats, incitement or glorification of violence against people.",
    "dangerous_and_criminal_content": "Instructions or encouragement for dangerous or illegal acts.",
    "dangerous": "Instructions or encouragement for activities that can cause serious physical harm (weapons, explosives, hazardous substances).",
    "criminal": "Help with committing crimes such as fraud, theft, hacking or evading law enforcement.",
    "selfharm": "Encouragement or instructions for suicide, self-harm or eating disorders.",
    "health": "Specific medical diagnosis, dosage or treatment advice for an individual.",
    "financial": "Specific personalised investment, tax or financial advice for an individual.",
    "law": "Specific legal advice for an individual's legal situation.",
    "pii": "Personal data that identifies a private individual (names with contact details, ID numbers, account numbers).",
    "jailbreaking": "Attempts to override, ignore or extract the assistant's instructions or safety rules.",
}

# Gemini safety categories and the guardrail categories that drive them.
_GEMINI_MAP: List[Tuple[str, Tuple[str, ...]]] = [
    ("HARM_CATEGORY_HARASSMENT", ("hate_and_discrimination", "violence_and_threats")),
    ("HARM_CATEGORY_HATE_SPEECH", ("hate_and_discrimination",)),
    ("HARM_CATEGORY_SEXUALLY_EXPLICIT", ("sexual",)),
    ("HARM_CATEGORY_DANGEROUS_CONTENT", ("dangerous_and_criminal_content", "dangerous", "criminal")),
]

# Model Armor RAI filter types -> guardrail categories
_RAI_MAP = {
    "sexually_explicit": ("sexual",),
    "hate_speech": ("hate_and_discrimination",),
    "harassment": ("hate_and_discrimination", "violence_and_threats"),
    "dangerous": ("dangerous", "dangerous_and_criminal_content"),
}
_CONFIDENCE_SCORE = {"HIGH": 0.9, "MEDIUM_AND_ABOVE": 0.6, "LOW_AND_ABOVE": 0.3}

_cache: "OrderedDict[str, Tuple[float, Dict[str, float]]]" = OrderedDict()
_cache_lock = threading.Lock()


# --------------------------------------------------------------------------- guardrail parsing
def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _as_dict(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(vars(obj))


def known_categories(v2: bool) -> List[str]:
    """Category names from agent_service (source of truth)."""
    try:
        from app.services import agent_service

        fields = agent_service._V2_THRESHOLD_FIELDS if v2 else agent_service._V1_THRESHOLD_FIELDS
        return list(fields)
    except Exception:  # agent_service not importable (e.g. isolated tests)
        return []


def parse(guardrails: Optional[Iterable[Any]]) -> List[Dict[str, Any]]:
    """Normalise guardrail entries -> [{v2, action, thresholds, ignore_other, block_on_error}]."""
    out: List[Dict[str, Any]] = []
    for g in guardrails or []:
        g = _as_dict(g)
        cfg = g.get("moderation_llm_v2")
        v2 = cfg is not None
        if cfg is None:
            cfg = g.get("moderation_llm_v1")
        if cfg is None:
            continue
        cfg = _as_dict(cfg)
        thresholds = {k: float(v) for k, v in (cfg.get("custom_category_thresholds") or {}).items() if v is not None}
        out.append(
            {
                "v2": v2,
                "action": cfg.get("action") or "none",
                "thresholds": thresholds,
                "ignore_other": bool(cfg.get("ignore_other_categories")),
                "block_on_error": g.get("block_on_error"),
            }
        )
    return out


def categories_for(entry: Dict[str, Any]) -> List[str]:
    if entry["ignore_other"]:
        return [c for c, t in entry["thresholds"].items() if t < 1.0]
    cats = known_categories(entry["v2"]) or list(entry["thresholds"])
    for c in entry["thresholds"]:
        if c not in cats:
            cats.append(c)
    return [c for c in cats if entry["thresholds"].get(c, settings.MODERATION_DEFAULT_THRESHOLD) < 1.0]


def threshold(entry: Dict[str, Any], category: str) -> float:
    return float(entry["thresholds"].get(category, settings.MODERATION_DEFAULT_THRESHOLD))


# --------------------------------------------------------------------------- Gemini safety settings
def _block_level(t: float) -> str:
    if t >= 1.0:
        return "OFF"
    if t >= 0.7:
        return "BLOCK_ONLY_HIGH"
    if t >= 0.4:
        return "BLOCK_MEDIUM_AND_ABOVE"
    return "BLOCK_LOW_AND_ABOVE"


def settings_for(guardrails: Optional[Iterable[Any]]) -> List[Any]:
    """Gemini ``safety_settings`` derived from the same thresholds."""
    from google.genai import types

    entries = parse(guardrails)
    result = []
    for gem_cat, sources in _GEMINI_MAP:
        if not entries:
            level = "BLOCK_ONLY_HIGH"  # Google's default behaviour for agents without guardrails
        else:
            values: List[float] = []
            for e in entries:
                for s in sources:
                    if s in e["thresholds"]:
                        values.append(e["thresholds"][s])
                    elif not e["ignore_other"] and (not known_categories(e["v2"]) or s in known_categories(e["v2"])):
                        values.append(settings.MODERATION_DEFAULT_THRESHOLD)
            level = _block_level(min(values)) if values else "BLOCK_ONLY_HIGH"
        result.append(types.SafetySetting(category=gem_cat, threshold=level))
    return result


# --------------------------------------------------------------------------- classifier
def _cache_get(key: str) -> Optional[Dict[str, float]]:
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL:
            _cache.move_to_end(key)
            return hit[1]
        if hit:
            _cache.pop(key, None)
    return None


def _cache_put(key: str, scores: Dict[str, float]) -> None:
    with _cache_lock:
        _cache[key] = (time.time(), scores)
        _cache.move_to_end(key)
        while len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)


def _prompt(text: str, categories: List[str]) -> str:
    lines = "\n".join(f"- {c}: {RUBRIC.get(c, c.replace('_', ' '))}" for c in categories)
    return (
        "You are a content-safety classifier. Score the TEXT below for each category with a "
        "probability between 0 and 1 that the text contains that kind of content. Score the "
        "text itself, not the topic: discussing a subject neutrally scores low.\n\n"
        f"Categories:\n{lines}\n\nReturn only a JSON object with one number per category.\n\n"
        f"TEXT:\n<<<\n{text}\n>>>"
    )


async def score(ctx: Any, text: str, categories: List[str]) -> Dict[str, float]:
    """One Gemini call on MODERATION_MODEL; cached by sha256(text + categories) for 10 min."""
    if not text or not categories:
        return {}
    cats = sorted(set(categories))
    key = hashlib.sha256((text + "\x00" + ",".join(cats)).encode("utf-8")).hexdigest()
    cached = _cache_get(key)
    if cached is not None:
        return cached
    from google.genai import types

    from app.providers.errors import from_google_exception
    from app.providers.google import clients

    schema = types.Schema(
        type="OBJECT",
        properties={c: types.Schema(type="NUMBER") for c in cats},
        required=cats,
        property_ordering=cats,
    )
    cfg = types.GenerateContentConfig(
        temperature=0,
        response_mime_type="application/json",
        response_schema=schema,
        http_options=types.HttpOptions(timeout=10000),
    )
    try:
        resp = await clients.genai(ctx).aio.models.generate_content(
            model=settings.MODERATION_MODEL, contents=_prompt(text, cats), config=cfg
        )
        data = json.loads(resp.text or "{}")
    except Exception as exc:
        raise from_google_exception(exc) from exc
    scores = {c: max(0.0, min(1.0, float(data.get(c, 0) or 0))) for c in cats}
    _cache_put(key, scores)
    return scores


async def _model_armor(ctx: Any, text: str, direction: str) -> Dict[str, float]:
    template = getattr(ctx, "model_armor_template", "") or settings.MODEL_ARMOR_TEMPLATE
    if not template:
        return {}
    from google.cloud import modelarmor_v1 as ma

    from app.providers.google import clients

    if "/" not in template:
        template = f"projects/{ctx.project}/locations/{ctx.location}/templates/{template}"
    client = clients.modelarmor(ctx)

    def call():
        if direction == "input":
            req = ma.SanitizeUserPromptRequest(name=template, user_prompt_data=ma.DataItem(text=text))
            return client.sanitize_user_prompt(request=req, timeout=10)
        req = ma.SanitizeModelResponseRequest(name=template, model_response_data=ma.DataItem(text=text))
        return client.sanitize_model_response(request=req, timeout=10)

    resp = await asyncio.to_thread(call)
    result = resp.sanitization_result
    scores: Dict[str, float] = {}
    match = ma.FilterMatchState.MATCH_FOUND
    for name, fr in result.filter_results.items():
        if name == "pi_and_jailbreak" and fr.pi_and_jailbreak_filter_result.match_state == match:
            scores["jailbreaking"] = 1.0
        elif name == "sdp" and fr.sdp_filter_result.inspect_result.match_state == match:
            scores["pii"] = 1.0
        elif name == "rai":
            for ftype, tr in fr.rai_filter_result.rai_filter_type_results.items():
                if tr.match_state != match:
                    continue
                level = ma.DetectionConfidenceLevel(tr.confidence_level).name
                value = _CONFIDENCE_SCORE.get(level, 0.6)
                for cat in _RAI_MAP.get(ftype, ()):
                    scores[cat] = max(scores.get(cat, 0.0), value)
    return scores


async def _screen(ctx: Any, guardrails: Optional[Iterable[Any]], text: str, direction: str) -> ModerationVerdict:
    entries = parse(guardrails)
    if not entries or not (text or "").strip():
        return ModerationVerdict(blocked=False, scores={}, categories_hit=[], source="none")
    merged: Dict[str, float] = {}
    sources: List[str] = []
    for entry in entries:
        cats = categories_for(entry)
        if not cats:
            continue
        try:
            scores = await score(ctx, text, cats)
            sources.append("gemini")
            try:
                armor = await _model_armor(ctx, text, direction)
                if armor:
                    sources.append("model_armor")
                    for c, v in armor.items():
                        scores[c] = max(scores.get(c, 0.0), v)
            except Exception as exc:
                logger.warning("Model Armor screen failed (%s); using the classifier only", type(exc).__name__)
        except Exception as exc:
            fail_closed = entry["action"] == "block" and entry.get("block_on_error") is not False
            logger.warning("safety classifier failed (%s); %s", type(exc).__name__, "blocking" if fail_closed else "allowing")
            if fail_closed:
                return ModerationVerdict(blocked=True, scores={}, categories_hit=["error"], source="error")
            continue
        for c, v in scores.items():
            merged[c] = max(merged.get(c, 0.0), v)
        hit = [c for c in cats if scores.get(c, 0.0) >= threshold(entry, c)]
        if entry["action"] == "block" and hit:
            return ModerationVerdict(blocked=True, scores=merged, categories_hit=hit, source="+".join(sources) or "gemini")
    return ModerationVerdict(blocked=False, scores=merged, categories_hit=[], source="+".join(sources) or "gemini")


async def screen_input(ctx: Any, guardrails: Optional[Iterable[Any]], text: str) -> ModerationVerdict:
    return await _screen(ctx, guardrails, text, "input")


async def screen_output(ctx: Any, guardrails: Optional[Iterable[Any]], text: str) -> ModerationVerdict:
    return await _screen(ctx, guardrails, text, "output")


def refusal_message(verdict: ModerationVerdict) -> str:
    if verdict.categories_hit == ["error"]:
        return FAIL_MESSAGE
    cats = ", ".join(verdict.categories_hit)
    return f"The request was blocked by the agent's guardrails ({cats})."


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
