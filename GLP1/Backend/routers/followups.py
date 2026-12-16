"""
Follow-up requests - see core/followups.py.
"""

from typing import Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from core import followups
from core.access import actor, scope_of

router = APIRouter()


class FollowUpRequest(BaseModel):
    urgency: Literal["urgent", "routine"]
    note: Optional[str] = None
    reason: Optional[str] = None


class NoteRequest(BaseModel):
    text: str


class TryRequest(BaseModel):
    result: Literal["no_answer", "voicemail", "busy", "call_back", "wrong_number", "text_sent", "letter_sent"]
    note: Optional[str] = None


class MoveRequest(BaseModel):
    from_id: str
    to_id: str
    mode: Literal["cover", "permanent"]


class DoneRequest(BaseModel):
    outcome: Literal["booked", "resolved", "referred", "declined", "unreachable", "not_needed"]
    note: Optional[str] = None


@router.get("/patients/{patient_idx}/followup")
async def get_patient_followup(patient_idx: int, user: dict = Depends(actor),
                               scope: Optional[list] = Depends(scope_of)):
    """This patient's open request, and the last finished one if recent."""
    return await followups.for_patient(user, scope, patient_idx)


@router.post("/patients/{patient_idx}/followup", status_code=201)
async def request_followup(patient_idx: int, body: FollowUpRequest, user: dict = Depends(actor),
                           scope: Optional[list] = Depends(scope_of)):
    """A doctor or hospital nurse asks for a follow-up. 409 if one is open."""
    return await followups.request(user, scope, patient_idx, body.urgency, body.note, body.reason)


@router.get("/followups")
async def list_followups(status: Literal["active", "done"] = "active", user: dict = Depends(actor)):
    """The hospital's follow-up requests - case managers, hospital admins."""
    return await followups.listing(user, status)


@router.post("/followups/{followup_id}/note")
async def add_followup_note(followup_id: str, body: NoteRequest, user: dict = Depends(actor),
                            scope: Optional[list] = Depends(scope_of)):
    return await followups.add_note(user, scope, followup_id, body.text)


@router.post("/followups/{followup_id}/take")
async def take_followup(followup_id: str, user: dict = Depends(actor),
                        scope: Optional[list] = Depends(scope_of)):
    """"I'll take it" - only one person can."""
    return await followups.take(user, scope, followup_id)


@router.post("/followups/{followup_id}/try")
async def log_followup_try(followup_id: str, body: TryRequest, user: dict = Depends(actor),
                           scope: Optional[list] = Depends(scope_of)):
    """A call that didn't reach the patient; the next try is due tomorrow."""
    return await followups.log_try(user, scope, followup_id, body.result, body.note)


@router.post("/followups/move")
async def move_case_manager_work(body: MoveRequest, user: dict = Depends(actor)):
    """Hospital admin: move one case manager's work to another (cover or permanent)."""
    return await followups.move_work(user, body.from_id, body.to_id, body.mode)


@router.post("/followups/{followup_id}/done")
async def finish_followup(followup_id: str, body: DoneRequest, user: dict = Depends(actor),
                          scope: Optional[list] = Depends(scope_of)):
    return await followups.complete(user, scope, followup_id, body.outcome, body.note)

class HandOverRequest(BaseModel):
    to_user_id: str


@router.get("/followups/handlers")
async def followup_handlers(user: dict = Depends(actor)):
    """The hospital's case managers, to hand a request to."""
    return {"handlers": await followups.handlers(user)}


@router.post("/followups/handed-seen")
async def followups_handed_seen(user: dict = Depends(actor)):
    """The Follow-ups page is open: requests handed to the caller leave their bell."""
    return {"seen": await followups.seen_handed(user)}


@router.post("/followups/{followup_id}/release")
async def release_followup(followup_id: str, user: dict = Depends(actor),
                           scope: Optional[list] = Depends(scope_of)):
    """Put a taken request back in the queue."""
    return await followups.release(user, scope, followup_id)


@router.post("/followups/{followup_id}/hand-over")
async def hand_over_followup(followup_id: str, body: HandOverRequest, user: dict = Depends(actor),
                             scope: Optional[list] = Depends(scope_of)):
    """Give a request to another case manager of the hospital."""
    return await followups.hand_over(user, scope, followup_id, body.to_user_id)