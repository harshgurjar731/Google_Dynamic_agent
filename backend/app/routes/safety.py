"""Settings → Tool safety: create, read, update and delete the tool safety rules —
optional screening rules applied at named points of the code pipeline and prompts. New
rules start switched off; only your own rules can be deleted (the store enforces it)."""
import asyncio
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.safety import store

router = APIRouter(prefix="/safety-rules", tags=["safety"])


class RuleCreate(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    rule: str = Field(min_length=10, max_length=1000)
    strictness: str = "standard"
    applies_to: List[str] = Field(default_factory=list)
    enabled: bool = False


class RuleUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=3, max_length=120)
    rule: Optional[str] = Field(default=None, min_length=10, max_length=1000)
    strictness: Optional[str] = None
    applies_to: Optional[List[str]] = None
    enabled: Optional[bool] = None


async def _guard(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc) or "Safety rule not found.")
    except store.SafetyRuleError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


def _payload() -> Dict[str, Any]:
    rules = store.list_rules()
    active = [r for r in rules if r.get("enabled")]
    points = sorted({p for r in active for p in (r.get("applies_to") or [])})
    return {"rules": rules,
            "points": [{"id": k, **v} for k, v in store.POINTS.items()],
            "strictness": [{"id": k, **v} for k, v in store.STRICTNESS.items()],
            "summary": {"active_rules": len(active), "points_in_use": len(points)}}


@router.get("")
async def list_rules() -> Dict[str, Any]:
    return await _guard(_payload)


@router.post("", status_code=201)
async def create_rule(body: RuleCreate) -> Dict[str, Any]:
    return await _guard(store.create_rule, body.title, body.rule, body.strictness, body.applies_to, body.enabled)


@router.patch("/{rule_id}")
async def update_rule(rule_id: str, body: RuleUpdate) -> Dict[str, Any]:
    return await _guard(store.update_rule, rule_id, **body.model_dump(exclude_unset=True))


@router.delete("/{rule_id}")
async def delete_rule(rule_id: str) -> Dict[str, Any]:
    deleted = await _guard(store.delete_rule, rule_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Safety rule not found.")
    return {"deleted": rule_id}


@router.post("/turn-off")
async def turn_off() -> Dict[str, Any]:
    n = await _guard(store.turn_all_off)
    return {"turned_off": n, **(await _guard(_payload))}
