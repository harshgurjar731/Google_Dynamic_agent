"""The human-review inbox: workflow steps waiting for a person, and the decision that
lets the paused run continue. A decision wakes the step waiting on that review."""
import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.workflow_engine import reviews

router = APIRouter(prefix="/reviews", tags=["reviews"])


class DecisionBody(BaseModel):
    decision: str
    comment: str = ""
    edits: Dict[str, Any] = Field(default_factory=dict)
    decided_by: str = ""


@router.get("")
async def list_reviews(status: Optional[str] = "pending", execution_id: Optional[str] = None) -> Dict[str, Any]:
    rows = await asyncio.to_thread(reviews.list_reviews, status or None, execution_id)
    return {"reviews": rows, "count": len(rows)}


@router.get("/{review_id}")
async def get_review(review_id: int) -> Dict[str, Any]:
    row = await asyncio.to_thread(reviews.get, review_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    return row


@router.post("/{review_id}/decision")
async def decide(review_id: int, body: DecisionBody) -> Dict[str, Any]:
    try:
        return await reviews.decide(review_id, body.decision, body.comment, body.edits, body.decided_by or None)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc) or "Review not found.")
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
