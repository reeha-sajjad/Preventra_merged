"""
Follow-up requests: a doctor or nurse asks the hospital to follow a patient up,
and a case manager makes it happen. The Readmissions twin of GLP-1's
GLP1/Backend/core/followups.py - same states, same rules, same words - so a
case manager works the same way in both apps.

Preventra passes the request along and records that it was dealt with; the
booking itself happens in the hospital's own system. So there are no dates,
slots or rooms here, only:

    open          asked for, nobody has taken it yet
    in_progress   one case manager has taken it ("I'll take it"), so no two
                  of them phone the same patient
    done          dealt with, with a note: booked | resolved | referred |
                  declined | unreachable | not_needed (OUTCOMES)

Reaching the patient (December 2026, as GLP-1): each call that doesn't reach
them is logged as an attempt ("No answer", "Left a voicemail", "Sent a text"...),
and the next attempt is due the following day - it shows in the bell of whoever
holds the request. "Unable to reach patient" can only close a request after
attempts on TRIES_NEEDED different days; a hospital admin or the superadmin may
close it sooner, with a note saying why. Every step (asked, taken, each attempt,
notes, handed over, moved to a colleague covering, closed) is kept in `history`
and shown as the request's activity.

Who sees which requests: a case manager's list has their own patients' (the
patient's assigned case manager - the lead), the ones they hold or were handed,
and those of patients with no case manager (or whose case manager has left);
the hospital admin sees all of the hospital's. Any case manager can still open
any patient of the hospital and see that patient's request on the patient page.
The admin can move one case manager's work to another (move_work): as cover
(the open requests only) or for good (the patients too).

A request starts one of two ways:
  * from the patient's page ("Request follow-up"), by a doctor or nurse;
  * from a doctor's reply to a clinical alert (doctor_service.respond), when
    the reply asks for something a case manager arranges - phoning the
    patient, bringing the review forward, bloods, a home visit. The alert reply
    itself is untouched; this only adds the case manager's side
    (from_alert below, called by the route after the reply is saved).

Who does what (api/access.py has the role lists):

    doctor, nurse          request one for their own patients, add a note,
                           see its status and the outcome
    case_manager           sees their own patients' requests, the ones they hold,
                           and unowned patients' (visible), takes them, logs
                           attempts, hands them over, closes them
    hospital_admin         sees the same list and can step in (take, mark done)
    superadmin             every hospital's, or the one picked
    pharmacy               reports a refill problem for a patient who fills
                           there (report); it becomes a request - or a note on
                           the open one - for the hospital's case managers.
                           Sees only the status of its own reports, never notes.
                           A report on a request someone already holds rings
                           that person's bell; when the request is done, the
                           pharmacy's bell says so (bell() below).
    patient                asks the hospital's case managers to get in touch,
                           with a reason (patient_request) - a new request, or
                           added to the open one. Sees whether someone is on it
                           and how it ended, never the notes. GLP-1's twin.

Rules:
  * One request at a time per patient, enforced by a unique index on
    `active_patient`, which only an unfinished request carries.
  * After OVERDUE_DAYS an unfinished request (open or in progress) is flagged
    overdue (is_overdue) - on the Follow-ups page and, as "Overdue now", on the
    Outcomes page (overdue_now). A finished one leaves the list, and its
    outcome shows on the patient's page for SHOW_DONE_DAYS. Nothing is deleted:
    every change is in the request's `history`.
  * A doctor or nurse may also give a REASON (FOLLOWUP_REASONS: a behavioural health
    referral), on the request form or by choosing it as an alert-reply action. It
    is for the care team (api/access.py `view_mood`): other roles get the request
    without it (_without_reason). GLP-1's twin has the same reason
    (GLP1/Backend/core/followups.py FOLLOWUP_REASONS).
  * The list shows what booking needs - patient number, risk, care team, who
    asked, how soon and their note - and none of the clinical layer
    (45 CFR 164.514(d), minimum necessary).

Stored in neuroshield.followups.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException
from pymongo import DESCENDING
from pymongo.errors import DuplicateKeyError

from api import access, auth

COLLECTION = "followups"
URGENCY = {"urgent": "Urgent - within days", "routine": "Routine - within weeks"}
# How a request ended. Not every request is about an appointment: a pharmacy's
# refill problem or a patient's question is often settled on the call itself, or
# passed to the doctor or pharmacist. Same list as GLP1/Backend/core/followups.py.
OUTCOMES = {
    "booked":      "Appointment booked",
    "resolved":    "Resolved with the patient",
    "referred":    "Referred to the care team",
    "declined":    "Patient declined",
    "unreachable": "Unable to reach patient",
    "not_needed":  "No longer needed",
}
REQUEST_ROLES = ("doctor", "nurse")
# Why a doctor or nurse asks, optional. Same list as GLP1/Backend/core/followups.py FOLLOWUP_REASONS.
FOLLOWUP_REASONS = {"behavioural_health": "Behavioural health referral"}
# What a pharmacy can report about a patient who fills there. Same list as GLP-1's.
PHARMACY_PROBLEMS = {
    "missed_pickup":  "Missed a refill pickup",
    "prior_auth":     "Prior authorisation needed",
    "out_of_stock":   "Out of stock / supply problem",
    "side_effects":   "Mentioned side effects at the counter",
    "cost":           "Said they can't afford it",
    "other":          "Something else",
}
# Why a patient asks a case manager to get in touch (patient_request). The
# same idea as GLP-1's list, worded for someone home from hospital.
PATIENT_REASONS = {
    "symptoms":     "I'm not feeling well since I got home",
    "medicines":    "Questions about my medicines",
    "refill":       "Trouble getting my prescriptions",
    "appointment":  "Help with a follow-up appointment",
    "support":      "Help at home or with getting around",
    "cost":         "Paying for my care or medicines",
    "other":        "Something else",
}
PATIENT_NAME = "The patient"        # how a patient's own request is signed on staff screens
CARETAKER_NAME = "The caretaker"    # ... and their caretaker's
HANDLE_ROLES = ("superadmin", "hospital_admin", "case_manager")
ADMIN_ROLES = ("superadmin", "hospital_admin")
# An attempt to reach the patient that didn't (log_try). Same list as GLP-1's.
TRY_RESULTS = {
    "no_answer":    "No answer",
    "voicemail":    "Left a voicemail",
    "busy":         "Line busy / call dropped",
    "call_back":    "Asked to call back later",
    "wrong_number": "Wrong or disconnected number",
    "text_sent":    "Sent a text message",
    "letter_sent":  "Sent a letter",
}
TRIES_NEEDED = 3            # attempts, on different days, before "Unable to reach patient"
NEXT_TRY_HOURS = 24         # the next attempt is due a day after the last
OVERDUE_DAYS = 7
SHOW_DONE_DAYS = 30
MAX_NOTE = 500
# A booked follow-up can say when and where (clean_appointment). The booking
# itself still happens in the hospital's own system; this is what the patient,
# their caretaker and the care team are told.
MAX_APPOINTMENT_TEXT = 120
APPOINTMENT_DAYS_AHEAD = 366

# The alert-reply actions (doctor_service.RECOMMENDED_ACTIONS) that a case
# manager arranges. "Send to the emergency department" is not one: that is
# now, not a booking. "Medication change" and "refer" are the doctor's own.
# "Increase monitoring frequency" is: more frequent check-ins have to be
# arranged by someone, and that is coordination work.
BOOKING_ACTIONS = ("contact_patient", "schedule_review", "arrange_labs", "home_visit",
                   "increase_monitoring", "behavioural_health")
# Who can hand a request over by replying to an alert: the care team, and the
# superadmin answering in a doctor's inbox, as that doctor. Never a case
# manager - they would be asking themselves.
ALERT_REPLY_ROLES = REQUEST_ROLES + ("superadmin",)

_indexed = set()


def _col(db):
    return db[COLLECTION]


def ensure_indexes(db) -> None:
    key = id(db)
    if key not in _indexed:
        _col(db).create_index("active_patient", unique=True, sparse=True)
        _col(db).create_index([("hospital_id", 1), ("status", 1)])
        _col(db).create_index("next_try_at")
        _indexed.add(key)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(at: Optional[datetime]) -> Optional[datetime]:
    if at is None:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def is_overdue(doc: dict, now: Optional[datetime] = None) -> bool:
    """Not finished (open or in progress) and asked for more than OVERDUE_DAYS
    ago, whenever that was. The one rule for the Follow-ups page's Overdue box
    (public) and the Outcomes page's "Overdue now" (overdue_now)."""
    now = now or _now()
    return doc["status"] != "done" and now - _aware(doc["requested_at"]) > timedelta(days=OVERDUE_DAYS)


def _hospital_query(user: dict) -> Optional[dict]:
    """The requests a handler's lists are drawn from: the hospital they work in,
    or every hospital for the superadmin with none picked. None for anyone else
    with no hospital."""
    hospital = access.hospital_of(user)
    if hospital:
        return {"hospital_id": hospital}
    return {} if user["role"] == "superadmin" else None


def overdue_now(db, user: dict) -> int:
    """How many of the hospital's requests are overdue now (is_overdue): the
    same requests and the same rule as the Follow-ups page's Overdue box for an
    admin. The whole hospital's, also for a case manager - not narrowed by
    visible(). Used by the Outcomes page (api/outcomes.py)."""
    query = _hospital_query(user)
    if user["role"] not in HANDLE_ROLES or query is None:
        return 0
    now = _now()
    return sum(1 for d in _col(db).find({**query, "status": {"$in": ["open", "in_progress"]}},
                                        {"_id": 0, "status": 1, "requested_at": 1})
               if is_overdue(d, now))


def clean_appointment(raw: Optional[dict]) -> Optional[dict]:
    """{date, time, place, with} as typed, checked: a date from today to a year
    ahead (YYYY-MM-DD), an optional 24-hour time (HH:MM), and short free text
    for where and with whom. None when nothing was given."""
    if not raw or not any(str(v or "").strip() for v in raw.values()):
        return None
    from ingestion.scheduler import today as hospital_today
    text = {k: " ".join(str(raw.get(k) or "").split())[:MAX_APPOINTMENT_TEXT] for k in ("date", "time", "place", "with")}
    try:
        day = datetime.strptime(text["date"], "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail="Give the appointment date (YYYY-MM-DD)")
    today = hospital_today()
    if day < today or day > today + timedelta(days=APPOINTMENT_DAYS_AHEAD):
        raise HTTPException(status_code=422, detail="The appointment date must be from today to a year ahead")
    if text["time"]:
        try:
            text["time"] = datetime.strptime(text["time"], "%H:%M").strftime("%H:%M")
        except ValueError:
            raise HTTPException(status_code=422, detail="Give the time as HH:MM, e.g. 10:30")
    return {"date": day.isoformat(), "time": text["time"] or None, "place": text["place"] or None,
            "with": text["with"] or None}


def next_appointment(db, patient_id: str, include_private: bool = False) -> Optional[dict]:
    """The patient's next booked appointment (today or later), or None. A
    behavioural health referral's is left out unless include_private: patients,
    caretakers and insurers never see why such a booking was made, and its
    date and place would say it."""
    from ingestion.scheduler import today as hospital_today
    query = {"patient_id": {"$in": access.id_variants([patient_id])}, "status": "done", "outcome": "booked",
             "appointment.date": {"$gte": hospital_today().isoformat()}}
    if not include_private:
        query["reason"] = {"$ne": "behavioural_health"}
    doc = _col(db).find_one(query, sort=[("appointment.date", 1), ("appointment.time", 1)])
    if not doc:
        return None
    return {**doc["appointment"], "booked_by": (doc.get("done_by") or {}).get("name")}


def _clean_note(text: Optional[str]) -> str:
    text = (text or "").strip()
    if len(text) > MAX_NOTE:
        raise HTTPException(status_code=422, detail=f"Keep the note under {MAX_NOTE} characters")
    return text


def _who(user: dict) -> dict:
    return {"id": str(user["_id"]), "name": user.get("name") or user.get("email", ""),
            "email": user.get("email", ""), "role": user["role"]}


def _object_id(followup_id: str) -> ObjectId:
    try:
        return ObjectId(followup_id)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail="Follow-up request not found")


def _hospital_of_patient(db, patient_id: str) -> Optional[str]:
    doc = db["care_actions"].find_one({"patient_id": {"$in": access.id_variants([patient_id])}},
                                      {"hospital_id": 1})
    return (doc or {}).get("hospital_id")


def _risk(db, patient_ids) -> dict:
    """patient_id -> {score, band} from the latest batch each patient is in."""
    out: dict = {}
    for row in db["patient_worklist"].find(
            {"patient_id": {"$in": access.id_variants(patient_ids)}},
            {"_id": 0, "patient_id": 1, "batch_date": 1, "current_score": 1, "risk_score": 1,
             "current_band": 1, "risk_band": 1}).sort("batch_date", DESCENDING):
        pid = str(row["patient_id"])
        if pid in out:
            continue
        try:
            score = float(row.get("current_score", row.get("risk_score", 0)) or 0)
        except (TypeError, ValueError):
            score = 0.0
        out[pid] = {"score": score, "band": row.get("current_band") or row.get("risk_band") or "Low"}
    return out


def public(doc: dict, risk: Optional[dict] = None) -> dict:
    """A request as the screens show it."""
    now = _now()
    asked = _aware(doc["requested_at"])
    out = {
        "id": str(doc["_id"]), "patient_id": doc["patient_id"], "hospital_id": doc.get("hospital_id"),
        "status": doc["status"], "urgency": doc["urgency"], "urgency_label": URGENCY[doc["urgency"]],
        "note": doc.get("note", ""), "requested_by": doc["requested_by"], "requested_at": asked.isoformat(),
        "source": doc.get("source", "patient_page"), "alert_id": doc.get("alert_id"),
        "notes": [{**n, "at": _aware(n["at"]).isoformat()} for n in doc.get("notes", [])],
        "reason": doc.get("reason"), "reason_label": FOLLOWUP_REASONS.get(doc.get("reason")),
        "taken_by": doc.get("taken_by"),
        "outcome": doc.get("outcome"), "outcome_label": OUTCOMES.get(doc.get("outcome")),
        "outcome_note": doc.get("outcome_note", ""), "done_by": doc.get("done_by"),
        "appointment": doc.get("appointment"),
        "done_at": _aware(doc["done_at"]).isoformat() if doc.get("done_at") else None,
        "risk_at_request": doc.get("risk_at_request"),
        # Reported by a pharmacy: which problems, so the case manager sees why.
        "pharmacy_reports": [{**{k: v for k, v in p.items() if k != "by"}, "at": _aware(p["at"]).isoformat(),
                              "problem_label": PHARMACY_PROBLEMS.get(p["problem"], p["problem"])}
                             for p in doc.get("pharmacy_reports", [])],
        # Asked for by the patient: why.
        "patient_requests": [{"reason": p["reason"], "note": p.get("note", ""), "at": _aware(p["at"]).isoformat(),
                              "reason_label": PATIENT_REASONS.get(p["reason"], p["reason"]),
                              "by": CARETAKER_NAME if p.get("by") == "caretaker" else PATIENT_NAME}
                             for p in doc.get("patient_requests", [])],
        "overdue": is_overdue(doc, now),
        "days_open": (now - asked).days,
        # Trying to reach the patient.
        "tries": [{"result": t["result"], "result_label": TRY_RESULTS.get(t["result"], t["result"]),
                   "note": t.get("note", ""), "by": t["by"], "at": _aware(t["at"]).isoformat()}
                  for t in doc.get("tries", [])],
        "try_days": _try_days(doc),
        "tries_needed": TRIES_NEEDED,
        "next_try_at": _aware(doc["next_try_at"]).isoformat() if doc.get("next_try_at") and doc["status"] != "done" else None,
        "call_due": bool(doc.get("next_try_at")) and doc["status"] == "in_progress" and _aware(doc["next_try_at"]) <= now,
        # Who did what, and when - never the text of notes or the reason.
        "activity": [_activity(h) for h in doc.get("history", [])],
    }
    if risk is not None:
        out["risk_score"], out["risk_band"] = risk["score"], risk["band"]
    return out


def _try_days(doc: dict) -> int:
    """On how many different days someone tried to reach the patient."""
    return len({_aware(t["at"]).date() for t in doc.get("tries", [])})


def _person(p: Optional[dict]) -> Optional[dict]:
    return {"name": p.get("pharmacy") or p.get("name", ""), "role": p.get("role", "")} if p else None


def _activity(h: dict) -> dict:
    """One line of a request's history, as the activity list shows it."""
    out = {"action": h["action"], "at": _aware(h["at"]).isoformat(), "by": _person(h.get("by"))}
    if h.get("to"):
        out["to"] = _person(h["to"])
    if h.get("from"):
        out["from"] = _person(h["from"])
    if h.get("outcome"):
        out["outcome_label"] = OUTCOMES.get(h["outcome"], h["outcome"])
    if h.get("result"):
        out["result_label"] = TRY_RESULTS.get(h["result"], h["result"])
        out["try_number"] = h.get("try_number")
    if h.get("problem"):
        out["problem_label"] = PHARMACY_PROBLEMS.get(h["problem"], h["problem"])
    if h.get("urgency"):
        out["urgency_label"] = URGENCY.get(h["urgency"], h["urgency"])
    if h.get("mode"):
        out["mode"] = h["mode"]
    return out


# ------------------------------------------------------------ care team side
def _insert(db, user: dict, patient_id: str, urgency: str, note: str,
            source: str = "patient_page", alert_id: Optional[str] = None,
            reason: Optional[str] = None) -> dict:
    ensure_indexes(db)
    who, now = _who(user), _now()
    risk = _risk(db, [patient_id]).get(patient_id)
    doc = {"patient_id": patient_id, "active_patient": patient_id,
           "hospital_id": _hospital_of_patient(db, patient_id), "status": "open", "urgency": urgency,
           "note": note, "requested_by": who, "requested_at": now, "notes": [],
           "source": source, "alert_id": alert_id,
           **({"reason": reason} if reason else {}),
           "risk_at_request": risk["score"] if risk else None,
           "history": [{"action": "requested", "by": who, "at": now, "urgency": urgency,
                        "source": source, **({"reason": reason} if reason else {})}]}
    doc["_id"] = _col(db).insert_one(doc).inserted_id
    return doc


def request(db, user: dict, scope: Optional[list], patient_id: str,
            urgency: str, note: Optional[str], reason: Optional[str] = None) -> dict:
    if user["role"] not in REQUEST_ROLES:
        raise HTTPException(status_code=403, detail="Doctors and nurses request follow-ups")
    patient_id = str(patient_id)
    access.require_patient(scope, patient_id)
    if urgency not in URGENCY:
        raise HTTPException(status_code=422, detail="Choose urgent or routine")
    if reason is not None and reason not in FOLLOWUP_REASONS:
        raise HTTPException(status_code=422, detail="Not a follow-up reason")
    note = _clean_note(note)
    try:
        return public(_insert(db, user, patient_id, urgency, note, reason=reason))
    except DuplicateKeyError:
        existing = _col(db).find_one({"active_patient": patient_id})
        raise HTTPException(status_code=409, detail={
            "code": "already_requested",
            "message": f"{existing['requested_by']['name']} already requested a follow-up for this patient",
            "followup": public(existing)})


def from_alert(db, user: dict, alert: dict) -> Optional[dict]:
    """After a doctor or nurse replies to a clinical alert: if the reply asks for
    something a case manager arranges, put it in their list. If a request is
    already open for the patient, the reply is added to it as a note instead.
    Returns the request, or None when the reply needs no follow-up."""
    response = alert.get("response") or {}
    if user["role"] not in ALERT_REPLY_ROLES:
        return None
    wanted = [a for a in response.get("actions") or [] if a in BOOKING_ACTIONS]
    if not wanted:
        return None
    patient_id = str(alert["patient_id"])
    # "immediate" is the emergency department, not a booking; anything sooner
    # than routine is urgent here.
    urgency = "routine" if response.get("urgency", "routine") == "routine" else "urgent"
    labels = [l for a, l in zip(response.get("actions") or [], response.get("action_labels") or [])
              if a in BOOKING_ACTIONS]
    note = _clean_note(("; ".join(labels) + ". " + (response.get("recommendation") or ""))[:MAX_NOTE])
    reason = "behavioural_health" if "behavioural_health" in wanted else None
    try:
        return _for(user, public(_insert(db, user, patient_id, urgency, note,
                                         source="clinical_alert", alert_id=alert.get("alert_id"), reason=reason)))
    except DuplicateKeyError:
        existing = _col(db).find_one({"active_patient": patient_id})
        who, now = _who(user), _now()
        # A reply that is more urgent than the open request makes it urgent, and a
        # behavioural health referral gives it that reason.
        changes = {**({"urgency": "urgent"} if urgency == "urgent" else {}),
                   **({"reason": reason} if reason else {})}
        _col(db).update_one({"_id": existing["_id"]}, {
            "$push": {"notes": {"by": who, "at": now, "text": f"Alert reply: {note}"},
                      "history": {"action": "note", "by": who, "at": now, "alert_id": alert.get("alert_id"),
                                  **({"reason": reason} if reason else {})}},
            **({"$set": changes} if changes else {})})
        return _for(user, public(_col(db).find_one({"_id": existing["_id"]})))


def for_patient(db, user: dict, scope: Optional[list], patient_id: str) -> dict:
    """The patient's open request, and the last finished one if recent."""
    patient_id = str(patient_id)
    access.require_patient(scope, patient_id)
    active = _col(db).find_one({"active_patient": patient_id})
    since = _now() - timedelta(days=SHOW_DONE_DAYS)
    recent = list(_col(db).find({"patient_id": patient_id, "status": "done", "done_at": {"$gte": since}})
                  .sort("done_at", DESCENDING).limit(1))
    if user["role"] in ("patient", "caretaker"):
        # The patient or their caretaker: whether someone is on it, never what
        # the care team wrote.
        return {"active": patient_view(active) if active else None,
                "recent": patient_view(recent[0]) if recent else None,
                "can_request": False, "can_handle": False, "can_ask": True,
                "reasons": [{"key": k, "label": v} for k, v in PATIENT_REASONS.items()]}
    if access.overview_only(user):
        # A pharmacy: whether someone is on it, never what the care team wrote.
        return {"active": pharmacy_view(active, user) if active else None,
                "recent": pharmacy_view(recent[0], user) if recent else None,
                "can_request": False, "can_handle": False, "can_report": True,
                "problems": [{"key": k, "label": v} for k, v in PHARMACY_PROBLEMS.items()]}
    out = {"active": public(active) if active else None,
           "recent": public(recent[0]) if recent else None,
           "can_request": user["role"] in REQUEST_ROLES and active is None,
           "can_handle": user["role"] in HANDLE_ROLES,
           "followup_reasons": [{"key": k, "label": v} for k, v in FOLLOWUP_REASONS.items()]}
    if not access.sees_mood(user):
        # An insurer: the request, but not why a behavioural health referral was made.
        out.update({"active": _without_reason(out["active"]), "recent": _without_reason(out["recent"]),
                    "followup_reasons": []})
    return out


def _without_reason(item: Optional[dict]) -> Optional[dict]:
    """A request without its reason. A behavioural health referral's note, notes
    and outcome note can say why, and a request that came from an alert reply points
    at an alert this role may not be shown, so they go too."""
    if not item:
        return item
    out = dict(item)
    if out.get("reason") == "behavioural_health":
        out.update({"note": "", "notes": [], "outcome_note": "", "alert_id": None, "source": None,
                    "appointment": None})
    out["reason"] = out["reason_label"] = None
    return out


def _for(user: dict, item: Optional[dict]) -> Optional[dict]:
    """A request as `user` may be shown it: a role that may not read mood gets it
    without its reason, whoever acted on it."""
    return item if not item or access.sees_mood(user) else _without_reason(item)


def add_note(db, user: dict, scope: Optional[list], followup_id: str, text: str) -> dict:
    if user["role"] == "pharmacy":
        raise HTTPException(status_code=403, detail="Pharmacies report a problem instead")
    if user["role"] in ("patient", "caretaker"):
        raise HTTPException(status_code=403, detail="Ask your case manager from your home page instead")
    doc = _load(db, user, scope, followup_id)
    if doc["status"] == "done":
        raise HTTPException(status_code=409, detail="This request is already done")
    text = _clean_note(text)
    if not text:
        raise HTTPException(status_code=422, detail="Write a note")
    who, now = _who(user), _now()
    _col(db).update_one({"_id": doc["_id"]}, {
        "$push": {"notes": {"by": who, "at": now, "text": text},
                  "history": {"action": "note", "by": who, "at": now}}})
    return _for(user, public(_col(db).find_one({"_id": doc["_id"]})))


# --------------------------------------------------------------- pharmacy side
def pharmacy_name(db, user: dict) -> Optional[str]:
    if not user.get("pharmacy_id"):
        return None
    org = db.client[auth.IDENTITY_DB]["pharmacies"].find_one({"_id": user["pharmacy_id"]}, {"name": 1})
    return (org or {}).get("name") or user["pharmacy_id"]


def pharmacy_view(doc: dict, user: dict) -> dict:
    """A request as a pharmacy may see it: who is on it and how it ended, and
    its own reports - not the care team's notes or the doctor's request."""
    mine = [p for p in doc.get("pharmacy_reports", []) if p.get("pharmacy_id") == user.get("pharmacy_id")]
    return {"id": str(doc["_id"]), "patient_id": doc["patient_id"], "status": doc["status"],
            "urgency": doc["urgency"], "requested_at": _aware(doc["requested_at"]).isoformat(),
            "by_us": bool(mine),
            "reports": [{"problem": p["problem"], "problem_label": PHARMACY_PROBLEMS.get(p["problem"], p["problem"]),
                         "at": _aware(p["at"]).isoformat(), "note": p.get("note", "")} for p in mine],
            "handled_by": (doc.get("taken_by") or {}).get("name"),
            "outcome_label": OUTCOMES.get(doc.get("outcome")),
            "done_at": _aware(doc["done_at"]).isoformat() if doc.get("done_at") else None}


def report(db, user: dict, scope: Optional[list], patient_id: str, problem: str,
           urgency: str, note: Optional[str]) -> dict:
    """A pharmacy reports a refill problem. A new request for the hospital's case
    managers - or, if one is already open, added to it, so there is still only
    one request per patient and nobody phones them twice."""
    if user["role"] != "pharmacy":
        raise HTTPException(status_code=403, detail="Pharmacies report refill problems")
    patient_id = str(patient_id)
    access.require_patient(scope, patient_id)
    if problem not in PHARMACY_PROBLEMS:
        raise HTTPException(status_code=422, detail="Choose what the problem is")
    if urgency not in URGENCY:
        raise HTTPException(status_code=422, detail="Choose urgent or routine")
    note = _clean_note(note)
    if problem == "other" and len(note) < 5:
        raise HTTPException(status_code=422, detail="Say briefly what the problem is")
    ensure_indexes(db)
    who, now = {**_who(user), "pharmacy": pharmacy_name(db, user)}, _now()
    entry = {"pharmacy_id": user.get("pharmacy_id"), "pharmacy": who["pharmacy"], "by": who,
             "problem": problem, "note": note, "at": now}
    label = PHARMACY_PROBLEMS[problem] + (f" - {note}" if note else "")
    existing = _col(db).find_one({"active_patient": patient_id})
    if existing:
        updates = {"urgency": "urgent"} if urgency == "urgent" else {}  # never urgent -> routine
        holder = (existing.get("taken_by") or {}).get("id")
        if existing["status"] == "in_progress" and holder:
            # Someone is already on it: tell them (bell below), since the
            # waiting count only shows untaken requests.
            updates["report_alert"] = {"for": holder, "by": who["pharmacy"] or who["name"],
                                       "problem": problem, "label": PHARMACY_PROBLEMS[problem], "at": now}
        _col(db).update_one({"_id": existing["_id"]}, {
            "$push": {"pharmacy_reports": entry,
                      "notes": {"by": who, "at": now, "text": f"{who['pharmacy'] or who['name']}: {label}"},
                      "history": {"action": "pharmacy_report", "by": who, "at": now, "problem": problem}},
            **({"$set": updates} if updates else {})})
        return {"added_to_open": True, "followup": pharmacy_view(_col(db).find_one({"_id": existing["_id"]}), user)}
    try:
        doc = _insert(db, user, patient_id, urgency, label, source="pharmacy")
    except DuplicateKeyError:                            # opened at the same moment: add to it
        return report(db, user, scope, patient_id, problem, urgency, note)
    _col(db).update_one({"_id": doc["_id"]}, {"$set": {"requested_by": who, "pharmacy_reports": [entry]}})
    return {"added_to_open": False, "followup": pharmacy_view(_col(db).find_one({"_id": doc["_id"]}), user)}


# ---------------------------------------------------------------- patient side
def patient_view(doc: dict) -> dict:
    """A request as the patient sees it: whether someone is on it, who, and how
    it ended, and what they themselves asked - not the care team's notes, a
    doctor's request or a pharmacy's report."""
    return {"id": str(doc["_id"]), "patient_id": doc["patient_id"], "status": doc["status"],
            "requested_at": _aware(doc["requested_at"]).isoformat(),
            "by_you": bool(doc.get("patient_requests")),
            "asked": [{"reason": p["reason"], "reason_label": PATIENT_REASONS.get(p["reason"], p["reason"]),
                       "at": _aware(p["at"]).isoformat()} for p in doc.get("patient_requests", [])],
            "handled_by": (doc.get("taken_by") or {}).get("name"),
            "outcome_label": OUTCOMES.get(doc.get("outcome")),
            "appointment": doc.get("appointment") if doc.get("reason") != "behavioural_health" else None,
            "done_at": _aware(doc["done_at"]).isoformat() if doc.get("done_at") else None}


def own_patient(user: dict, scope: Optional[list], patient_id: Optional[str] = None) -> str:
    """The patient a patient or caretaker account is acting for: a patient's
    only record, or the one a caretaker picked from those who linked them."""
    if user["role"] not in ("patient", "caretaker"):
        raise HTTPException(status_code=403, detail="For patients and their caretakers")
    if not scope:
        raise HTTPException(status_code=404, detail="No record is linked to your account yet")
    if user["role"] == "patient" or patient_id is None:
        if user["role"] == "caretaker" and len(scope) > 1:
            raise HTTPException(status_code=422, detail="Choose which person you're asking about")
        return str(scope[0])
    access.require_patient(scope, str(patient_id))
    return str(patient_id)


def patient_request(db, user: dict, scope: Optional[list], reason: str, note: Optional[str],
                    patient_id: Optional[str] = None) -> dict:
    """A patient - or their caretaker - asks the case managers to get in touch.
    One request per patient: a new one, or added to the one already open (and
    the case manager holding it hears of it in their bell)."""
    patient_id = own_patient(user, scope, patient_id)
    signed = CARETAKER_NAME if user["role"] == "caretaker" else PATIENT_NAME
    if reason not in PATIENT_REASONS:
        raise HTTPException(status_code=422, detail="Choose what it's about")
    note = _clean_note(note)
    if reason == "other" and len(note) < 5:
        raise HTTPException(status_code=422, detail="Say briefly what it's about")
    ensure_indexes(db)
    who, now = {**_who(user), "name": signed}, _now()
    who.pop("email", None)                         # staff screens never need the patient's login
    entry = {"reason": reason, "note": note, "at": now, "by": user["role"]}
    label = PATIENT_REASONS[reason] + (f" - {note}" if note else "")
    existing = _col(db).find_one({"active_patient": patient_id})
    if existing:
        updates = {}
        holder = (existing.get("taken_by") or {}).get("id")
        if existing["status"] == "in_progress" and holder:
            updates["report_alert"] = {"for": holder, "by": signed, "problem": reason,
                                       "label": PATIENT_REASONS[reason], "at": now}
        _col(db).update_one({"_id": existing["_id"]}, {
            "$push": {"patient_requests": entry, "notes": {"by": who, "at": now, "text": f"{signed}: {label}"},
                      "history": {"action": "patient_request", "by": who, "at": now, "reason": reason}},
            **({"$set": updates} if updates else {})})
        return {"added_to_open": True, "followup": patient_view(_col(db).find_one({"_id": existing["_id"]}))}
    if not _hospital_of_patient(db, patient_id):
        raise HTTPException(status_code=409, detail="Your record isn't with a hospital yet, so there is no case manager to ask")
    try:
        doc = _insert(db, user, patient_id, "routine", label, source=user["role"])
    except DuplicateKeyError:                            # opened at the same moment: add to it
        return patient_request(db, user, scope, reason, note, patient_id)
    history = doc["history"]
    history[0]["by"] = who
    _col(db).update_one({"_id": doc["_id"]}, {"$set": {"requested_by": who, "patient_requests": [entry],
                                                       "history": history}})
    return {"added_to_open": False, "followup": patient_view(_col(db).find_one({"_id": doc["_id"]}))}


def pharmacy_reports(db, user: dict) -> list:
    """This pharmacy's reports: still open, or finished in the last SHOW_DONE_DAYS."""
    since = _now() - timedelta(days=SHOW_DONE_DAYS)
    docs = _col(db).find({"pharmacy_reports.pharmacy_id": user.get("pharmacy_id") or "__none__",
                          "$or": [{"status": {"$ne": "done"}}, {"done_at": {"$gte": since}}]}) \
        .sort("requested_at", DESCENDING).limit(200)
    return [pharmacy_view(d, user) for d in docs]


# ------------------------------------------------------- case manager side
def _load(db, user: dict, scope: Optional[list], followup_id: str) -> dict:
    """A request the caller may see: their own patient's (care team), or their
    hospital's (case manager, admin). 404 otherwise, as for patients."""
    doc = _col(db).find_one({"_id": _object_id(followup_id)})
    if not doc:
        raise HTTPException(status_code=404, detail="Follow-up request not found")
    if user["role"] in HANDLE_ROLES:
        hospital = access.hospital_of(user)
        if hospital and doc.get("hospital_id") != hospital:
            raise HTTPException(status_code=404, detail="Follow-up request not found")
        if not hospital and user["role"] != "superadmin":
            raise HTTPException(status_code=404, detail="Follow-up request not found")
        if user["role"] == "case_manager" and not visible(db, user, [doc]):
            raise HTTPException(status_code=404, detail="Follow-up request not found")
    else:
        access.require_patient(scope, doc["patient_id"])
    return doc


def _team(db, hospital: Optional[str]) -> set:
    """The account ids of the hospital's active case managers."""
    return {str(u["_id"]) for u in auth.users(db).find(
        {"role": "case_manager", "status": "active", "hospital_id": hospital}, {"_id": 1})}


def case_managers_of(db, patient_ids) -> dict:
    """patient_id -> the account id of their assigned case manager (or None)."""
    from api.hospital import owners                          # avoid an import cycle
    own = owners(db, [str(p) for p in patient_ids])
    return {pid: (str(o["assigned_case_manager_id"]) if o.get("assigned_case_manager_id") else None)
            for pid, o in own.items()}


def visible(db, user: dict, docs: list) -> list:
    """The requests this person works on. A case manager: their own patients'
    (they are the lead), the ones they hold, and those of patients with no case
    manager (or one who has left). Everyone else who handles requests sees the
    whole hospital's. Same rule as GLP1/Backend/core/followups.visible."""
    if user["role"] != "case_manager" or not docs:
        return docs
    me = str(user["_id"])
    owner = case_managers_of(db, {str(d["patient_id"]) for d in docs})
    team = _team(db, user.get("hospital_id"))
    return [d for d in docs
            if (d.get("taken_by") or {}).get("id") == me
            or owner.get(str(d["patient_id"])) == me
            or owner.get(str(d["patient_id"])) not in team]


def _require_handler(user: dict) -> None:
    if user["role"] not in HANDLE_ROLES:
        raise HTTPException(status_code=403, detail="Case managers handle follow-up requests")


def take(db, user: dict, scope: Optional[list], followup_id: str) -> dict:
    _require_handler(user)
    doc = _load(db, user, scope, followup_id)
    who, now = _who(user), _now()
    # Only an open request can be taken - atomically, so two people can't both.
    result = _col(db).update_one({"_id": doc["_id"], "status": "open"}, {
        "$set": {"status": "in_progress", "taken_by": who, "taken_at": now},
        "$push": {"history": {"action": "taken", "by": who, "at": now}}})
    if result.modified_count == 0:
        current = _col(db).find_one({"_id": doc["_id"]})
        holder = (current.get("taken_by") or {}).get("name", "someone")
        raise HTTPException(status_code=409, detail={
            "code": "already_taken" if current["status"] == "in_progress" else "already_done",
            "message": f"{holder} is already handling this" if current["status"] == "in_progress"
                       else "This request is already done",
            "followup": _for(user, public(current))})
    return _for(user, public(_col(db).find_one({"_id": doc["_id"]})))


def complete(db, user: dict, scope: Optional[list], followup_id: str,
             outcome: str, note: Optional[str], appointment: Optional[dict] = None) -> dict:
    """Done. A case manager may finish one they took, or an untaken one (which
    takes it on the way); one another case manager took is theirs to finish -
    unless the caller is the hospital admin or superadmin, stepping in. A
    booked one may say when and where (clean_appointment)."""
    _require_handler(user)
    if outcome not in OUTCOMES:
        raise HTTPException(status_code=422, detail="Choose how the request ended")
    booking = clean_appointment(appointment)
    if booking and outcome != "booked":
        raise HTTPException(status_code=422, detail="Only a booked follow-up has an appointment")
    doc = _load(db, user, scope, followup_id)
    if doc["status"] == "done":
        raise HTTPException(status_code=409, detail={"code": "already_done",
                                                     "message": "This request is already done",
                                                     "followup": _for(user, public(doc))})
    holder = (doc.get("taken_by") or {}).get("id")
    if doc["status"] == "in_progress" and holder != str(user["_id"]) and user["role"] == "case_manager":
        raise HTTPException(status_code=409, detail={
            "code": "already_taken", "message": f"{doc['taken_by']['name']} is handling this",
            "followup": _for(user, public(doc))})
    note = _clean_note(note)
    if outcome == "unreachable" and _try_days(doc) < TRIES_NEEDED:
        if user["role"] not in ADMIN_ROLES:
            raise HTTPException(status_code=409, detail={
                "code": "more_tries", "message": f"Try to reach the patient on {TRIES_NEEDED} different days before "
                                                 f"closing this as unable to reach - {_try_days(doc)} so far.",
                "followup": _for(user, public(doc))})
        if len(note) < 5:
            raise HTTPException(status_code=422, detail="Say why it is closed before "
                                                        f"{TRIES_NEEDED} attempts were made")
    who, now = _who(user), _now()
    taken = {} if doc.get("taken_by") else {"taken_by": who, "taken_at": now}
    # The pharmacies that reported on it hear it is done (bell below).
    told = sorted({p["pharmacy_id"] for p in doc.get("pharmacy_reports", []) if p.get("pharmacy_id")})
    result = _col(db).update_one({"_id": doc["_id"], "status": doc["status"]}, {
        "$set": {"status": "done", "outcome": outcome, "outcome_note": note,
                 "done_by": who, "done_at": now, **taken, **({"pharmacy_alert": told} if told else {}),
                 **({"appointment": booking} if booking else {})},
        "$unset": {"active_patient": "", "report_alert": "", "handover_alert": "", "next_try_at": ""},
        "$push": {"history": {"action": "done", "by": who, "at": now, "outcome": outcome}}})
    if result.modified_count == 0:
        raise HTTPException(status_code=409, detail="Someone else changed this request; reload and try again")
    return _for(user, public(_col(db).find_one({"_id": doc["_id"]})))


def log_try(db, user: dict, scope: Optional[list], followup_id: str,
            result: str, note: Optional[str]) -> dict:
    """An attempt that didn't reach the patient. Takes an untaken request on the
    way, as closing it does; the next attempt is due a day later."""
    _require_handler(user)
    if result not in TRY_RESULTS:
        raise HTTPException(status_code=422, detail="Choose what happened")
    doc = _load(db, user, scope, followup_id)
    if doc["status"] == "done":
        raise HTTPException(status_code=409, detail="This request is already done")
    holder = (doc.get("taken_by") or {}).get("id")
    if doc["status"] == "in_progress" and holder != str(user["_id"]) and user["role"] == "case_manager":
        raise HTTPException(status_code=409, detail={
            "code": "already_taken", "message": f"{doc['taken_by']['name']} is handling this",
            "followup": _for(user, public(doc))})
    who, now = _who(user), _now()
    entry = {"result": result, "note": _clean_note(note), "by": who, "at": now}
    number = len(doc.get("tries", [])) + 1
    attempt = {"action": "try", "by": who, "at": now, "result": result, "try_number": number}
    if doc.get("taken_by"):
        taken, history = {}, attempt
    else:
        taken = {"taken_by": who, "taken_at": now}
        history = {"$each": [{"action": "taken", "by": who, "at": now}, attempt]}
    res = _col(db).update_one({"_id": doc["_id"], "status": doc["status"]}, {
        "$set": {"status": "in_progress", "next_try_at": now + timedelta(hours=NEXT_TRY_HOURS), **taken},
        "$push": {"tries": entry, "history": history}})
    if res.modified_count == 0:
        raise HTTPException(status_code=409, detail="Someone else changed this request; reload and try again")
    return _for(user, public(_col(db).find_one({"_id": doc["_id"]})))


def handlers(db, user: dict) -> list:
    """The active case managers of the caller's hospital - who a request can be
    handed to."""
    _require_handler(user)
    hospital = access.hospital_of(user)
    if not hospital:
        return []
    docs = auth.users(db).find({"role": "case_manager", "status": "active", "hospital_id": hospital},
                               {"name": 1, "email": 1})
    return sorted(({"id": str(d["_id"]), "name": d.get("name") or d.get("email", ""),
                    "email": d.get("email", "")} for d in docs), key=lambda p: p["name"].lower())


def _may_reassign(user: dict, doc: dict) -> None:
    """A taken request can be handed over or put back by whoever holds it, or by
    the hospital admin or superadmin (someone is off sick, on leave)."""
    holder = (doc.get("taken_by") or {}).get("id")
    if user["role"] == "case_manager" and holder != str(user["_id"]):
        raise HTTPException(status_code=409, detail={
            "code": "not_yours", "message": f"{(doc.get('taken_by') or {}).get('name', 'Someone')} is handling this",
            "followup": _for(user, public(doc))})


def release(db, user: dict, scope: Optional[list], followup_id: str) -> dict:
    """Put a taken request back, for its patient's case manager (or anyone, if
    the patient has none) to take."""
    _require_handler(user)
    doc = _load(db, user, scope, followup_id)
    if doc["status"] != "in_progress":
        raise HTTPException(status_code=409, detail="Only a request someone has taken can be put back")
    _may_reassign(user, doc)
    who, now = _who(user), _now()
    res = _col(db).update_one({"_id": doc["_id"], "status": "in_progress"}, {
        "$set": {"status": "open"},
        "$unset": {"taken_by": "", "taken_at": "", "handover_alert": "", "report_alert": "", "next_try_at": ""},
        "$push": {"history": {"action": "released", "by": who, "at": now, "from": doc.get("taken_by")}}})
    if res.modified_count == 0:
        raise HTTPException(status_code=409, detail="Someone else changed this request; reload and try again")
    return _for(user, public(_col(db).find_one({"_id": doc["_id"]})))


def hand_over(db, user: dict, scope: Optional[list], followup_id: str, to_user_id: str) -> dict:
    """Give a request to another case manager of the same hospital - for
    example the case manager of the department the patient has moved to. Works
    on an open request too (an admin sharing out the work)."""
    _require_handler(user)
    doc = _load(db, user, scope, followup_id)
    if doc["status"] == "done":
        raise HTTPException(status_code=409, detail="This request is already done")
    if doc["status"] == "in_progress":
        _may_reassign(user, doc)
    elif user["role"] == "case_manager" and case_managers_of(db, [doc["patient_id"]]).get(
            str(doc["patient_id"])) != str(user["_id"]):
        # A new request on their own patient is theirs to pass on; one on an
        # unowned patient is taken first.
        raise HTTPException(status_code=409, detail="Take the request first")
    target = next((h for h in handlers(db, user) if h["id"] == to_user_id), None)
    if target is None or doc.get("hospital_id") != access.hospital_of(user):
        raise HTTPException(status_code=422, detail="Choose a case manager of this hospital")
    if (doc.get("taken_by") or {}).get("id") == to_user_id:
        raise HTTPException(status_code=409, detail=f"{target['name']} already has this request")
    who, now = _who(user), _now()
    to = {"id": target["id"], "name": target["name"], "email": target["email"], "role": "case_manager"}
    res = _col(db).update_one({"_id": doc["_id"], "status": doc["status"]}, {
        "$set": {"status": "in_progress", "taken_by": to, "taken_at": now,
                 # The bell of the person it was given to, until they open Follow-ups.
                 "handover_alert": {"for": to["id"], "by": who["name"], "at": now}},
        "$unset": {"report_alert": ""},
        "$push": {"history": {"action": "handed_over", "by": who, "at": now,
                              "from": doc.get("taken_by"), "to": to}}})
    if res.modified_count == 0:
        raise HTTPException(status_code=409, detail="Someone else changed this request; reload and try again")
    return _for(user, public(_col(db).find_one({"_id": doc["_id"]})))


def move_work(db, user: dict, from_id: str, to_id: str, mode: str) -> dict:
    """A hospital admin (or the superadmin, acting for a hospital) moves one case
    manager's work to another:

        cover      their unfinished requests - held, or waiting on their own
                   patients - go to the colleague; the patients stay theirs
        permanent  the same, and their patients get the colleague as their
                   case manager (care_actions.assigned_case_manager_id)

    Each moved request records it in its history; the colleague's bell rings.
    GLP-1's twin is GLP1/Backend/core/followups.move_work."""
    if user["role"] not in ADMIN_ROLES:
        raise HTTPException(status_code=403, detail="Only the hospital admin can move a case manager's work")
    if mode not in ("cover", "permanent"):
        raise HTTPException(status_code=422, detail="Choose cover or permanent")
    hospital = access.hospital_of(user)
    if not hospital:
        raise HTTPException(status_code=422, detail="Choose a hospital first")
    people = {h["id"]: h for h in handlers(db, user)}
    if from_id == to_id or to_id not in people:
        raise HTTPException(status_code=422, detail="Choose two different case managers of this hospital")
    try:
        account = auth.users(db).find_one({"_id": ObjectId(from_id), "role": "case_manager",
                                           "hospital_id": hospital}, {"name": 1, "email": 1})
    except (InvalidId, TypeError):
        account = None
    if not account:
        raise HTTPException(status_code=422, detail="Choose a case manager of this hospital to move work from")
    source = {"id": from_id, "name": account.get("name") or account.get("email", ""),
              "email": account.get("email", ""), "role": "case_manager"}
    target = people[to_id]
    to = {"id": target["id"], "name": target["name"], "email": target["email"], "role": "case_manager"}
    who, now = _who(user), _now()
    theirs = [str(r["patient_id"]) for r in db["care_actions"].find(
        {"hospital_id": hospital, "assigned_case_manager_id": from_id}, {"_id": 0, "patient_id": 1})]
    docs = list(_col(db).find({"hospital_id": hospital, "status": {"$in": ["open", "in_progress"]},
                               "$or": [{"taken_by.id": from_id},
                                       {"status": "open", "patient_id": {"$in": access.id_variants(theirs)}}]}))
    moved = 0
    for d in docs:
        res = _col(db).update_one({"_id": d["_id"], "status": d["status"]}, {
            "$set": {"status": "in_progress", "taken_by": to, "taken_at": now,
                     "handover_alert": {"for": to["id"], "by": who["name"], "at": now}},
            "$push": {"history": {"action": "moved", "by": who, "at": now, "mode": mode,
                                  "from": d.get("taken_by") or source, "to": to}}})
        moved += res.modified_count
    patients = 0
    if mode == "permanent" and theirs:
        res = db["care_actions"].update_many(
            {"hospital_id": hospital, "assigned_case_manager_id": from_id},
            {"$set": {"assigned_case_manager_id": to_id,
                      "care_team_updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                      "care_team_updated_by": user.get("email", "")}})
        patients = res.modified_count
    return {"moved_requests": moved, "moved_patients": patients, "mode": mode,
            "from": source["name"], "to": to["name"]}


def _done_count(db, user: dict, base: dict) -> int:
    """Every finished request on the caller's list, all time - the Completed
    box. Not capped: only the list of rows stops at 500."""
    query = {**base, "status": "done"}
    if user["role"] != "case_manager":
        return _col(db).count_documents(query)
    return len(visible(db, user, list(_col(db).find(query, {"patient_id": 1, "taken_by": 1}))))


def listing(db, user: dict, status: str = "active") -> dict:
    """The requests on the caller's list (visible): the active ones - an attempt
    that is due first, then urgent, then the longest waiting - or the completed
    ones, newest first (the newest 500). counts.done is every finished request,
    all time; counts.overdue is the active ones that are overdue (is_overdue)."""
    _require_handler(user)
    base = _hospital_query(user)
    if base is None:
        return {"items": [], "counts": {"open": 0, "in_progress": 0, "overdue": 0, "calls_due": 0, "done": 0}}
    query = dict(base)
    if status == "done":
        query["status"] = "done"
        docs = list(_col(db).find(query).sort("done_at", DESCENDING).limit(500))
    else:
        query["status"] = {"$in": ["open", "in_progress"]}
        docs = list(_col(db).find(query))
        now = _now()
        docs.sort(key=lambda d: (not (d.get("next_try_at") and _aware(d["next_try_at"]) <= now),
                                 d["urgency"] != "urgent", _aware(d["requested_at"])))
    docs = visible(db, user, docs)
    ids = [d["patient_id"] for d in docs]
    risk = _risk(db, ids)
    from api.hospital import care_teams                       # avoid an import cycle
    teams = care_teams(db, ids)
    me = str(user["_id"])
    items = []
    for d in docs:
        item = _for(user, public(d, risk.get(d["patient_id"])))
        team = teams.get(d["patient_id"], {})
        item["doctors"] = [team["doctor"]["name"]] if team.get("doctor") else []
        item["nurses"] = [n["name"] for n in team.get("nurses", [])]
        item["mine"] = (d.get("taken_by") or {}).get("id") == me
        # Completed: the ones this person closed ("Only ones I closed").
        item["closed_by_me"] = (d.get("done_by") or {}).get("id") == me
        # The patient's own case manager (the lead), so the row says whose patient it is.
        case_manager = team.get("case_manager") or {}
        item["case_manager"] = case_manager.get("name")
        item["for_me"] = case_manager.get("id") == me
        items.append(item)
    if status == "done":
        return {"items": items, "counts": {"done": _done_count(db, user, base)}}
    return {"items": items, "counts": {
        "open": sum(i["status"] == "open" for i in items),
        "in_progress": sum(i["status"] == "in_progress" for i in items),
        "overdue": sum(i["overdue"] for i in items),
        "calls_due": sum(i["call_due"] and i["mine"] for i in items),
        "done": _done_count(db, user, base)}}


def waiting(db, user: dict) -> int:
    """How many requests nobody has taken yet, for the menu badge."""
    if user["role"] not in HANDLE_ROLES:
        return 0
    hospital = access.hospital_of(user)
    if not hospital and user["role"] != "superadmin":
        return 0
    query = {**({"hospital_id": hospital} if hospital else {}), "status": "open"}
    if user["role"] == "case_manager":
        return len(visible(db, user, list(_col(db).find(query, {"patient_id": 1, "taken_by": 1}))))
    return _col(db).count_documents(query)


# ------------------------------------------------------------- for the bell
def bell(db, user: dict) -> list:
    """Follow-up news for the top-bar bell (GLP-1 has the same two kinds in
    GLP1/Backend/core/notifications.py):

        followup_due      a case manager: the next attempt to reach the patient
                          is due on a request they hold. Leaves when they log
                          the attempt or close the request.
        followup_handed   a case manager: a colleague or the admin gave them a
                          request. Cleared by opening Follow-ups.
        followup_report   a case manager: a pharmacy reported a problem on a
                          request they hold. Cleared by opening Follow-ups.
        report_done       a pharmacy: a request it reported on is done, with
                          the outcome only. Cleared by opening its home page.
    """
    if user["role"] == "pharmacy" and user.get("pharmacy_id"):
        docs = list(_col(db).find({"status": "done", "pharmacy_alert": user["pharmacy_id"]})
                    .sort("done_at", DESCENDING).limit(200))
        return [{"kind": "report_done", "followup_id": str(d["_id"]), "patient_id": d["patient_id"],
                 "outcome_label": OUTCOMES.get(d.get("outcome")),
                 "problem_label": (pharmacy_view(d, user)["reports"] or [{}])[-1].get("problem_label"),
                 "at": _aware(d["done_at"]).isoformat()} for d in docs]
    if user["role"] in HANDLE_ROLES:
        me = str(user["_id"])
        due = [{"kind": "followup_due", "followup_id": str(d["_id"]), "patient_id": d["patient_id"],
                "urgency": d["urgency"], "try_days": _try_days(d), "tries_needed": TRIES_NEEDED,
                "at": _aware(d["next_try_at"]).isoformat()}
               for d in _col(db).find({"status": "in_progress", "taken_by.id": me,
                                       "next_try_at": {"$lte": _now()}}).sort("next_try_at", 1)]
        handed = [{"kind": "followup_handed", "followup_id": str(d["_id"]), "patient_id": d["patient_id"],
                   "urgency": d["urgency"], "by": d["handover_alert"]["by"],
                   "at": _aware(d["handover_alert"]["at"]).isoformat()}
                  for d in _col(db).find({"status": "in_progress", "handover_alert.for": me})
                  .sort("handover_alert.at", DESCENDING)]
        docs = list(_col(db).find({"status": "in_progress", "report_alert.for": str(user["_id"])})
                    .sort("report_alert.at", DESCENDING))
        return due + handed + [{"kind": "followup_report", "followup_id": str(d["_id"]), "patient_id": d["patient_id"],
                 "urgency": d["urgency"], "by": d["report_alert"]["by"],
                 "problem_label": d["report_alert"].get("label")
                                  or PHARMACY_PROBLEMS.get(d["report_alert"]["problem"], d["report_alert"]["problem"]),
                 "at": _aware(d["report_alert"]["at"]).isoformat()} for d in docs]
    return []


def seen_reports(db, user: dict) -> int:
    """A case manager opened Follow-ups: pharmacy reports on what they hold
    leave their bell."""
    _require_handler(user)
    me = str(user["_id"])
    return (_col(db).update_many({"report_alert.for": me}, {"$unset": {"report_alert": ""}}).modified_count
            + _col(db).update_many({"handover_alert.for": me}, {"$unset": {"handover_alert": ""}}).modified_count)


def seen_pharmacy(db, user: dict) -> int:
    """A pharmacy opened its home page: finished reports leave its bell."""
    if user["role"] != "pharmacy" or not user.get("pharmacy_id"):
        raise HTTPException(status_code=403, detail="For pharmacies")
    return _col(db).update_many({"pharmacy_alert": user["pharmacy_id"]},
                                {"$pull": {"pharmacy_alert": user["pharmacy_id"]}}).modified_count