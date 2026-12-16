"""
GLP-1's half of the audit trail: what staff do in this app, written to
`shared_identity.activity_log` - the one trail both apps share. The shape must
stay identical to Readmissions/api/activity_log.py, which owns the collection's
indexes, reads the trail back for User Management and works out what to review.

Recorded from main.py's middleware (`from_request`): the requests listed in
ROUTES below, once they worked, by a staff member (not patients or carers). A
page viewed counts once per person per page per VIEW_MINUTES. Opening a
patient's details is in the access log already (core/access_log.py), so it is
not repeated here. Never the text of a note, a message or a search.
"""

import asyncio
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from core.mongo import get_shared_identity_db

COLLECTION = "activity_log"
APP = "glp1"
NOT_STAFF = ("patient", "caretaker")
VIEW_MINUTES = 10

# (method, path pattern) -> (category, words). Same categories as Readmissions'.
_P = r"(?P<pid>\d+)"
ROUTES = [
    # pages
    ("GET", r"/api/overview", "pages", "Viewed the hospital overview"),
    ("GET", r"/api/patients", "pages", "Viewed the patient list"),
    ("GET", r"/api/staff", "pages", "Viewed the staff page"),
    ("GET", r"/api/followups", "pages", "Viewed follow-ups"),
    ("GET", r"/api/case-manager/today", "pages", "Viewed their Today page"),
    ("GET", r"/api/summary", "pages", "Viewed the executive summary"),
    ("GET", r"/api/segments", "pages", "Viewed Segment Explorer"),
    ("GET", r"/api/survival", "pages", "Viewed Survival Analysis"),
    ("GET", r"/api/payer-roi", "pages", "Viewed payer ROI"),
    ("GET", r"/api/insurer/home", "pages", "Viewed the insurer home page"),
    ("GET", r"/api/pharmacy/home", "pages", "Viewed the pharmacy home page"),
    ("GET", r"/api/member-lookup", "patients", "Looked up a member ID"),
    # patients
    ("POST", rf"/api/patients/{_P}/medications", "patients", "Changed a patient's medications"),
    ("POST", rf"/api/patients/{_P}/insurance", "patients", "Changed a patient's insurance"),
    ("POST", rf"/api/patients/{_P}/insurer-flags", "patients", "Sent a billing flag to the insurer"),
    ("POST", r"/api/insurer/flags/[^/]+/reply", "patients", "Replied to a billing flag"),
    ("POST", rf"/api/patients/{_P}/pharmacy-report", "patients", "Reported a refill problem"),
    ("POST", r"/api/message", "patients", "Asked the assistant a question"),
    ("POST", r"/api/budget-impact", "pages", "Ran a budget simulation"),
    # care team
    ("POST", r"/api/care-team", "care_team", "Changed care teams"),
    # follow-ups
    ("POST", rf"/api/patients/{_P}/followup", "followups", "Requested a follow-up"),
    ("POST", r"/api/followups/[^/]+/note", "followups", "Added a note to a follow-up"),
    ("POST", r"/api/followups/[^/]+/take", "followups", "Took a follow-up"),
    ("POST", r"/api/followups/[^/]+/try", "followups", "Logged an attempt to reach the patient"),
    ("POST", r"/api/followups/[^/]+/done", "followups", "Closed a follow-up"),
    ("POST", r"/api/followups/[^/]+/hand-over", "followups", "Handed a follow-up to a colleague"),
    ("POST", r"/api/followups/[^/]+/release", "followups", "Put a follow-up back"),
    ("POST", r"/api/followups/move", "followups", "Moved a case manager's work"),
    # emergency
    ("POST", r"/api/emergency-access/lookup", "emergency", "Looked up a patient for emergency access"),
    ("POST", r"/api/emergency-access", "emergency", "Used emergency access"),
]
_COMPILED = [(m, re.compile(f"^{p}$"), c, l) for m, p, c, l in ROUTES]
_recent_views: dict = {}
_pending: set = set()          # writes in flight, so they are not collected early


def describe(method: str, path: str) -> Optional[tuple]:
    """(category, label, patient_id) for a request worth recording, else None."""
    for m, pattern, category, label in _COMPILED:
        if m == method:
            match = pattern.match(path)
            if match:
                return category, label, match.groupdict().get("pid")
    return None


def _first_view(user_id: str, key: str) -> bool:
    now = datetime.now(timezone.utc)
    last = _recent_views.get((user_id, key))
    if last and now - last < timedelta(minutes=VIEW_MINUTES):
        return False
    _recent_views[(user_id, key)] = now
    if len(_recent_views) > 20000:
        _recent_views.clear()
    return True


async def _write(doc: dict) -> None:
    try:
        await get_shared_identity_db()[COLLECTION].insert_one(doc)
    except Exception as exc:                                  # never break what the person was doing
        print(f"WARNING: activity not recorded ({type(exc).__name__})")


async def from_request(user: Optional[dict], method: str, path: str, status: int,
                       acting_hospital: Optional[str] = None) -> None:
    """Record a finished request, if the trail keeps it (ROUTES) and it worked.
    `user`: the account the request was checked against (core/security.py).
    Written in the background; at once in tests (ACTIVITY_LOG_SYNC=1)."""
    if not user or status >= 400 or user.get("role") in NOT_STAFF:
        return
    found = describe(method, path)
    if not found:
        return
    category, label, pid = found
    uid = str(user.get("id") or "")
    if method == "GET" and not _first_view(uid, label + (pid or "")):
        return
    hospital = user.get("hospital_id")
    if user.get("role") == "superadmin" and acting_hospital:
        hospital = acting_hospital
    doc = {"at": datetime.now(timezone.utc), "app": APP, "user_id": uid, "email": user.get("email", ""),
           "role": user.get("role", ""), "user_hospital_id": user.get("hospital_id"),
           "hospital_id": hospital, "action": re.sub(r"[^a-z]+", "_", label.lower()).strip("_"),
           "category": category, "label": label, "patient_id": pid}
    if os.getenv("ACTIVITY_LOG_SYNC") == "1":
        await _write(doc)
        return
    task = asyncio.create_task(_write(doc))
    _pending.add(task)
    task.add_done_callback(_pending.discard)
