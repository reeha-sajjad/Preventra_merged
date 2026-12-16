"""
The audit trail: what staff do in both apps, in one place, for the people who
must review it (45 CFR 164.312(b) audit controls - record activity; and
164.308(a)(1)(ii)(D) information system activity review - look at it regularly).

Three records make up the trail, read together here:

    shared_identity.activity_log   one entry per thing a staff member did - signed
                                   in (or failed to), viewed a page, changed a
                                   patient, worked a follow-up, changed an account,
                                   downloaded a list. Both apps write it: this one
                                   from `middleware` below, GLP-1 from
                                   GLP1/Backend/core/activity_log.py (same shape).
    shared_identity.access_log     who opened which patient's clinical details,
                                   and why (api/access_log.py) - "Opened patient".
    shared_identity.emergency_*    emergency ("break the glass") access, reviewed
                                   on its own panel (api/emergency.py).

What an entry holds - never the text of a note, a message or a search:

    at, app                       when (UTC), "readmissions" or "glp1"
    user_id, email, role          who
    user_hospital_id, hospital_id where they work, and the hospital the action
                                  was for (the superadmin's picked hospital)
    action, category, label       what, in words ("Logged an attempt to reach the patient")
    patient_id                    which patient, when the action was about one
    count                         how many rows, for a download

Who may read it (`trail`): a hospital admin, their own hospital - their staff's
actions, and anyone's opening of their patients; the superadmin, everything or
one hospital. Nobody can change or delete an entry; reading it as a CSV is
itself recorded.

"To review" (`flags`) are what a reviewer starts with:

    emergency   emergency access not yet reviewed (the panel below the trail)
    others      a case manager opening OTHERS_THRESHOLD or more patients in a day
                who belong to another case manager
    export      a download of EXPORT_THRESHOLD or more patients
    sign_in     FAILED_SIGN_INS or more failed sign-ins for one address in a day

Each flag but emergency access is marked here ("Checked - fine" / "Needs
follow-up", with a note), and the mark is kept (audit_reviews).
"""
from __future__ import annotations

import csv
import io
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException

from api import auth

COLLECTION = "activity_log"
REVIEWS = "audit_reviews"
APP = "readmissions"
MAX_EVENTS = 1000
OTHERS_THRESHOLD = 10        # another case manager's patients opened in one day
EXPORT_THRESHOLD = 100       # patients in one download
FAILED_SIGN_INS = 5          # failed sign-ins for one address in one day
# Patients and their carers use the apps too, but the trail is about staff.
NOT_STAFF = ("patient", "caretaker")
REVIEW_OUTCOMES = {"ok": "Checked - fine", "follow_up": "Needs follow-up"}

CATEGORIES = {
    "sign_in":   "Signing in",
    "patients":  "Patients",
    "followups": "Follow-ups",
    "care_team": "Care team",
    "accounts":  "Accounts",
    "exports":   "Downloads",
    "pages":     "Pages viewed",
    "emergency": "Emergency access",
    "other":     "Other",
}

# What a request means, for the trail: (method, path pattern) -> (category, words).
# Requests not listed are not recorded (the bell checking itself every minute,
# "mark as seen", token refreshes). A page viewed is recorded once per person per
# page per VIEW_MINUTES. GLP-1's twin is GLP1/Backend/core/activity_log.py ROUTES.
_P = r"(?P<pid>[^/]+)"
ROUTES = [
    # pages
    ("GET", r"/api/overview", "pages", "Viewed the hospital overview"),
    ("GET", r"/api/patients", "pages", "Viewed the patient list"),
    ("GET", r"/api/staff", "pages", "Viewed the staff page"),
    ("GET", r"/api/followups", "pages", "Viewed follow-ups"),
    ("GET", r"/api/outcomes", "pages", "Viewed outcomes"),
    ("GET", r"/api/my-patients", "pages", "Viewed their patients"),
    ("GET", r"/api/insurer/home", "pages", "Viewed the insurer home page"),
    ("GET", r"/api/pharmacy/home", "pages", "Viewed the pharmacy home page"),
    ("GET", r"/api/analytics/top-drivers", "pages", "Viewed analytics"),
    ("GET", r"/api/studio/overview", "pages", "Viewed Model Studio"),
    ("GET", r"/api/member-lookup", "patients", "Looked up a member ID"),
    ("GET", r"/auth/admin/users", "pages", "Viewed user management"),
    # patients
    ("POST", rf"/api/patients/{_P}/update", "patients", "Updated a patient's record"),
    ("POST", rf"/api/patients/{_P}/rescore", "patients", "Re-scored a patient"),
    ("POST", rf"/api/patients/{_P}/predict-update", "patients", "Re-scored a patient"),
    ("POST", rf"/api/patients/{_P}/notes", "patients", "Added a note to a patient"),
    ("POST", rf"/api/patients/{_P}/outcome", "patients", "Recorded a patient's outcome"),
    ("DELETE", rf"/api/patients/{_P}/outcome", "patients", "Removed a patient's outcome"),
    ("POST", rf"/api/patients/{_P}/discharge-plan/.*", "patients", "Changed a discharge plan"),
    ("DELETE", rf"/api/patients/{_P}/discharge-plan/.*", "patients", "Changed a discharge plan"),
    ("POST", rf"/api/patients/{_P}/medicines.*", "patients", "Changed a patient's medicines"),
    ("PUT", rf"/api/patients/{_P}/medicines/.*", "patients", "Changed a patient's medicines"),
    ("POST", rf"/api/patients/{_P}/insurance", "patients", "Changed a patient's insurance"),
    ("PUT", rf"/api/patients/{_P}/insurer", "patients", "Changed a patient's insurer"),
    ("PUT", rf"/api/patients/{_P}/pharmacy", "patients", "Changed a patient's pharmacy"),
    ("POST", rf"/api/patients/{_P}/insurer-flags", "patients", "Sent a billing flag to the insurer"),
    ("POST", r"/api/insurer/flags/[^/]+/reply", "patients", "Replied to a billing flag"),
    ("POST", rf"/api/patients/{_P}/pharmacy-report", "patients", "Reported a refill problem"),
    ("POST", r"/api/manual-entry/add", "patients", "Added a patient by hand"),
    ("POST", r"/api/patients/worklist-add", "patients", "Added a patient to the worklist"),
    ("POST", r"/api/alerts/[^/]+/acknowledge", "patients", "Acknowledged an alert"),
    ("POST", r"/api/clinical-alerts/[^/]+/acknowledge", "patients", "Acknowledged a clinical alert"),
    ("POST", r"/api/clinical-alerts/[^/]+/respond", "patients", "Replied to a clinical alert"),
    ("POST", r"/api/clinical-alerts/[^/]+/dismiss", "patients", "Dismissed a clinical alert"),
    ("POST", r"/api/chatbot/query", "patients", "Asked the assistant a question"),
    ("POST", r"/api/pipeline/upload", "patients", "Uploaded patient data"),
    # care team
    ("POST", r"/api/care-team", "care_team", "Changed care teams"),
    ("POST", rf"/api/patients/{_P}/assign", "care_team", "Changed a patient's care team"),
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
    ("POST", r"/auth/admin/emergency-access/[^/]+/review", "emergency", "Reviewed emergency access"),
    # accounts
    ("POST", r"/auth/admin/users", "accounts", "Created an account"),
    ("PATCH", r"/auth/admin/users/[^/]+", "accounts", "Changed an account"),
    ("POST", r"/auth/admin/users/[^/]+/decline", "accounts", "Declined a sign-up"),
    ("POST", r"/auth/admin/users/[^/]+/patient-record", "accounts", "Linked an account to a patient record"),
    ("POST", r"/auth/admin/users/import", "accounts", "Imported accounts"),
    ("POST", r"/auth/admin/(hospitals|insurers|pharmacies)", "accounts", "Added an organisation"),
    ("POST", r"/auth/change-password", "accounts", "Changed their password"),
    # Model Studio
    ("POST", r"/api/studio/models/[^/]+/deploy", "other", "Deployed a model"),
    ("DELETE", r"/api/studio/models/[^/]+", "other", "Deleted a model"),
    ("POST", r"/api/studio/jobs", "other", "Started a model training run"),
]
_COMPILED = [(m, re.compile(f"^{p}$"), c, l) for m, p, c, l in ROUTES]
VIEW_MINUTES = 10
_recent_views: dict = {}
_lock = threading.Lock()


def collection(db):
    return db.client[auth.IDENTITY_DB][COLLECTION]


def _reviews(db):
    return db.client[auth.IDENTITY_DB][REVIEWS]


def ensure_indexes(db) -> None:
    try:
        collection(db).create_index([("hospital_id", 1), ("at", -1)])
        collection(db).create_index([("user_hospital_id", 1), ("at", -1)])
        collection(db).create_index([("user_id", 1), ("at", -1)])
        collection(db).create_index([("action", 1), ("at", -1)])
    except Exception as exc:                              # noqa: BLE001
        print(f"WARNING: could not create the activity_log indexes ({type(exc).__name__}: {exc})")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(at):
    return at if not isinstance(at, datetime) or at.tzinfo else at.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ writing
def entry(who: dict, app: str, action: str, category: str, label: str, *,
          hospital_id: Optional[str] = None, patient_id=None, count: Optional[int] = None) -> dict:
    """One line of the trail. `who`: {id, email, role, hospital_id} - a user
    account or the claims of their sign-in token."""
    return {"at": _now(), "app": app, "user_id": str(who.get("id") or who.get("_id") or who.get("sub") or ""),
            "email": who.get("email", ""), "role": who.get("role", ""),
            "user_hospital_id": who.get("hospital_id"),
            "hospital_id": hospital_id or who.get("acting_hospital_id") or who.get("hospital_id"),
            "action": action, "category": category, "label": label,
            "patient_id": str(patient_id) if patient_id is not None else None,
            **({"count": int(count)} if count is not None else {})}


def write(db, doc: dict) -> None:
    """Store an entry; a failure never breaks what the person was doing."""
    try:
        collection(db).insert_one(dict(doc))
    except Exception as exc:                              # noqa: BLE001
        print(f"WARNING: activity not recorded ({type(exc).__name__})")


def write_soon(db, doc: dict) -> None:
    """Store it without making the person wait (a thread); at once in tests
    (ACTIVITY_LOG_SYNC=1)."""
    if os.getenv("ACTIVITY_LOG_SYNC") == "1":
        write(db, doc)
    else:
        threading.Thread(target=write, args=(db, doc), daemon=True).start()


def describe(method: str, path: str) -> Optional[tuple]:
    """(category, label, patient_id) for a request worth recording, else None."""
    for m, pattern, category, label in _COMPILED:
        if m == method:
            match = pattern.match(path)
            if match:
                return category, label, match.groupdict().get("pid")
    return None


def _first_view(user_id: str, label: str) -> bool:
    """A page viewed counts once per person per page per VIEW_MINUTES."""
    key, now = (user_id, label), _now()
    with _lock:
        last = _recent_views.get(key)
        if last and now - last < timedelta(minutes=VIEW_MINUTES):
            return False
        _recent_views[key] = now
        if len(_recent_views) > 20000:
            _recent_views.clear()
    return True


def from_request(db, who: Optional[dict], method: str, path: str, status: int) -> None:
    """Record a finished request, if it is one the trail keeps (ROUTES) and it
    worked. `who`: {id, email, role, hospital_id, acting_hospital_id} of the
    account the request was checked against."""
    if not who or status >= 400 or who.get("role") in NOT_STAFF:
        return
    found = describe(method, path)
    if not found:
        return
    category, label, pid = found
    if method == "GET" and not _first_view(str(who["id"]), label + (pid or "")):
        return
    action = re.sub(r"[^a-z]+", "_", label.lower()).strip("_")
    write_soon(db, entry(who, APP, action, category, label, patient_id=pid))


def sign_in(db, email: str, ok: bool, account: Optional[dict] = None) -> None:
    """A sign-in, or a failed one - for any address typed, known or not."""
    who = {"id": str(account["_id"]) if account else "", "email": (email or "").strip().lower(),
           "role": (account or {}).get("role", ""), "hospital_id": (account or {}).get("hospital_id")}
    if account and account.get("role") in NOT_STAFF:
        return
    write_soon(db, entry(who, APP, "signed_in" if ok else "sign_in_failed", "sign_in",
                         "Signed in" if ok else "Sign-in failed (wrong email or password)"))


def download(db, user: dict, app: str, what: str, count: int) -> dict:
    """A list of patients was downloaded (the page builds the file; it tells us)."""
    if user.get("role") in NOT_STAFF:
        return {"recorded": False}
    label = f"Downloaded {what or 'a list'} ({int(count)} rows)"
    write(db, entry(user, app if app in ("readmissions", "glp1") else APP, "export", "exports", label,
                    count=max(0, int(count))))
    return {"recorded": True}


# ------------------------------------------------------------------ reading
def _scope(actor: dict, hospital_id: Optional[str], who_field: str, where_field: str) -> dict:
    """A hospital admin: their own hospital - things its staff did, and things
    done to its patients. The superadmin: everything, or one hospital."""
    if actor["role"] == "hospital_admin":
        hospital_id = actor.get("hospital_id") or "__none__"
    elif actor["role"] != "superadmin":
        raise HTTPException(status_code=403, detail="Only administrators can read the audit trail")
    if not hospital_id:
        return {}
    return {"$or": [{who_field: hospital_id}, {where_field: hospital_id}]}


def _people(db, actor: dict, hospital_id: Optional[str]) -> dict:
    query: dict = {"role": {"$nin": list(NOT_STAFF)}}
    hid = actor.get("hospital_id") if actor["role"] == "hospital_admin" else hospital_id
    if hid:
        query["hospital_id"] = hid
    return {str(u["_id"]): {"id": str(u["_id"]), "name": u.get("name") or u.get("email", ""),
                            "email": u.get("email", ""), "role": u.get("role", "")}
            for u in auth.users(db).find(query, {"name": 1, "email": 1, "role": 1}).limit(2000)}


def trail(db, actor: dict, person: Optional[str] = None, category: Optional[str] = None,
          app: Optional[str] = None, days: int = 7, hospital_id: Optional[str] = None,
          limit: int = 300) -> dict:
    """The newest events first, the flags to review, and the people to filter by."""
    since = _now() - timedelta(days=max(1, min(int(days), 365)))
    limit = max(1, min(int(limit), MAX_EVENTS))
    people = _people(db, actor, hospital_id)
    events = []
    query = {**_scope(actor, hospital_id, "user_hospital_id", "hospital_id"), "at": {"$gte": since},
             "role": {"$nin": list(NOT_STAFF)}}
    if person:
        query["user_id"] = person
    if category:
        query["category"] = category
    if app:
        query["app"] = app
    events += [_public(e, people) for e in collection(db).find(query, {"_id": 0}).sort("at", -1).limit(limit)]
    if category in (None, "", "patients"):
        from api import access_log                            # avoid an import cycle
        query = {**_scope(actor, hospital_id, "user_hospital_id", "hospital_id"), "at": {"$gte": since}}
        if person:
            query["user_id"] = person
        if app:
            query["app"] = app
        for e in access_log.collection(db).find(query, {"_id": 0, "session": 0}).sort("at", -1).limit(limit):
            events.append(_public({**e, "action": "opened_patient", "category": "patients",
                                   "label": "Opened a patient's details", "detail": e.get("reason_label")},
                                  people))
    events.sort(key=lambda e: e["at"], reverse=True)
    return {"events": events[:limit], "flags": flags(db, actor, hospital_id, days),
            "people": sorted(people.values(), key=lambda p: p["name"].lower()),
            "categories": [{"key": k, "label": v} for k, v in CATEGORIES.items()],
            "review_outcomes": [{"key": k, "label": v} for k, v in REVIEW_OUTCOMES.items()]}


def _public(e: dict, people: dict) -> dict:
    person = people.get(e.get("user_id") or "", {})
    return {"at": _aware(e["at"]).isoformat(), "app": e.get("app"), "user_id": e.get("user_id"),
            "name": person.get("name") or e.get("email") or "Unknown", "email": e.get("email", ""),
            "role": e.get("role", ""), "hospital_id": e.get("hospital_id"),
            "action": e.get("action"), "category": e.get("category"),
            "category_label": CATEGORIES.get(e.get("category"), ""), "label": e.get("label", ""),
            "patient_id": e.get("patient_id"), "detail": e.get("detail"), "count": e.get("count")}


# ------------------------------------------------------------------ to review
def flags(db, actor: dict, hospital_id: Optional[str] = None, days: int = 7) -> dict:
    """What to look at first. Emergency access is counted here and reviewed on
    its own panel; the rest are marked with review()."""
    from api import access_log, emergency                     # avoid an import cycle
    since = _now() - timedelta(days=max(1, min(int(days), 365)))
    reviews = {r["_id"]: r for r in _reviews(db).find({"at": {"$gte": since - timedelta(days=30)}})}
    out = []

    # Another case manager's patients, opened in bulk.
    seen: dict = {}
    for e in access_log.collection(db).find(
            {**_scope(actor, hospital_id, "user_hospital_id", "hospital_id"), "at": {"$gte": since},
             "others_patient": True}, {"user_id": 1, "email": 1, "at": 1}):
        key = (e["user_id"], _aware(e["at"]).date().isoformat())
        seen.setdefault(key, {"email": e.get("email", ""), "n": 0, "at": e["at"]})["n"] += 1
    for (uid, day), v in seen.items():
        if v["n"] >= OTHERS_THRESHOLD:
            out.append(_flag(f"others:{uid}:{day}", "others", v["at"], v["email"],
                             f"Opened {v['n']} patients who belong to another case manager on {day}", reviews))

    # Big downloads.
    for e in collection(db).find({**_scope(actor, hospital_id, "user_hospital_id", "hospital_id"),
                                  "at": {"$gte": since}, "action": "export",
                                  "count": {"$gte": EXPORT_THRESHOLD}}):
        out.append(_flag(f"export:{e['user_id']}:{_aware(e['at']).isoformat()}", "export", e["at"],
                         e.get("email", ""), e.get("label", "Downloaded a list"), reviews))

    # Repeated failed sign-ins for one address.
    fails: dict = {}
    for e in collection(db).find({**_scope(actor, hospital_id, "user_hospital_id", "hospital_id"),
                                  "at": {"$gte": since}, "action": "sign_in_failed"}, {"email": 1, "at": 1}):
        key = (e.get("email", ""), _aware(e["at"]).date().isoformat())
        fails.setdefault(key, {"n": 0, "at": e["at"]})["n"] += 1
    for (email, day), v in fails.items():
        if v["n"] >= FAILED_SIGN_INS:
            out.append(_flag(f"sign_in:{email}:{day}", "sign_in", v["at"], email,
                             f"{v['n']} failed sign-ins on {day}", reviews))

    out.sort(key=lambda f: f["at"], reverse=True)
    out.sort(key=lambda f: f["review"] is not None)          # the ones not yet checked first
    waiting = emergency.review_list(db, actor, "to_review", hospital_id, limit=1)["to_review"]
    return {"items": out, "to_review": sum(f["review"] is None for f in out) + waiting,
            "emergency_to_review": waiting}


KINDS = {"others": "Another case manager's patients", "export": "Large download",
         "sign_in": "Failed sign-ins"}


def _flag(fid: str, kind: str, at, email: str, text: str, reviews: dict) -> dict:
    r = reviews.get(fid)
    return {"id": fid, "kind": kind, "kind_label": KINDS[kind], "at": _aware(at).isoformat(),
            "email": email, "text": text,
            "review": None if not r else {"outcome": r["outcome"], "outcome_label": REVIEW_OUTCOMES[r["outcome"]],
                                          "note": r.get("note", ""), "by": r["by"],
                                          "at": _aware(r["at"]).isoformat()}}


def review(db, actor: dict, flag_id: str, outcome: str, note: Optional[str]) -> dict:
    """Mark a flag checked. Kept for good: a second review replaces the first,
    and both are in the trail."""
    if actor["role"] not in ("superadmin", "hospital_admin"):
        raise HTTPException(status_code=403, detail="Only administrators can review the audit trail")
    if outcome not in REVIEW_OUTCOMES:
        raise HTTPException(status_code=422, detail="Choose checked - fine, or needs follow-up")
    note = (note or "").strip()[:500]
    if outcome == "follow_up" and len(note) < 5:
        raise HTTPException(status_code=422, detail="Say what needs following up")
    if not re.match(r"^(others|export|sign_in):", flag_id or ""):
        raise HTTPException(status_code=404, detail="Not something to review")
    by = {"id": str(actor["_id"]), "email": actor.get("email", ""), "role": actor["role"]}
    _reviews(db).update_one({"_id": flag_id}, {"$set": {"outcome": outcome, "note": note, "by": by,
                                                        "at": _now()}}, upsert=True)
    write(db, entry({**actor, "id": str(actor["_id"])}, APP, "reviewed_flag", "accounts",
                    f"Reviewed a flag: {REVIEW_OUTCOMES[outcome]}"))
    return {"id": flag_id, "outcome": outcome}


# ------------------------------------------------------------------ download
def as_csv(db, actor: dict, **filters) -> str:
    """The trail, as filtered, for an investigation or an auditor. Recorded."""
    data = trail(db, actor, limit=MAX_EVENTS, **filters)
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(["When (UTC)", "Name", "Email", "Role", "App", "Category", "What", "Patient", "Detail",
                  "Rows", "Hospital"])
    for e in data["events"]:
        out.writerow([e["at"], e["name"], e["email"], e["role"], e["app"], e["category_label"], e["label"],
                      e["patient_id"] or "", e["detail"] or "", e["count"] if e["count"] is not None else "",
                      e["hospital_id"] or ""])
    write(db, entry({**actor, "id": str(actor["_id"])}, APP, "audit_exported", "exports",
                    f"Downloaded the audit trail ({len(data['events'])} rows)", count=len(data["events"])))
    return buf.getvalue()
