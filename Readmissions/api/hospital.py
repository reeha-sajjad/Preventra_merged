"""The hospital pages: Overview, Staff, and who looks after each patient.

Everything here is the overview layer (see api/access.py): counts, names and
assignments, never diagnoses, drivers or notes. So none of it needs a reason,
and all of it is limited to the caller's patients through the same scope as
every other route.

Doctors are assigned by their `doctors` registry id, which alert routing also
reads; a doctor account becomes assignable once it is in the registry (the
Staff page offers to add it). Nurses are assigned by account id.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Optional

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException

from api import access, auth, doctor_service, risk_watch
from api.worklist_summary import NEEDS_ATTENTION, is_monitored, needs_attention
from ingestion import scheduler as hospital_clock

OPEN_ALERT_STATUSES = list(doctor_service._STATUS_OPEN)
HIGH = "High"
MAX_BATCH_ASSIGN = 500


def _identity(db):
    return db.client[auth.IDENTITY_DB]


def _object_ids(ids) -> list:
    out = []
    for i in ids:
        try:
            out.append(ObjectId(str(i)))
        except (InvalidId, TypeError):
            continue
    return out


def _person(account: dict) -> dict:
    return {"id": str(account["_id"]), "name": account.get("name") or account.get("email", ""),
            "email": account.get("email", "")}


def _band(row: dict) -> str:
    return str(row.get("current_band") or row.get("risk_band") or "").capitalize()


# ------------------------------------------------------- care-team history
# `care_actions` holds each patient's care team as it is NOW, with the last
# change's author and time. Every change, including the earlier ones that
# record overwrites, is also archived here, one document per patient per
# change, and never updated or deleted.
CARE_TEAM_HISTORY = "care_team_history"


def _team(row: Optional[dict]) -> dict:
    row = row or {}
    return {"doctor_id": row.get("assigned_doctor_id") or None,
            "nurse_ids": [str(n) for n in (row.get("assigned_nurse_ids") or [])],
            "case_manager_id": row.get("assigned_case_manager_id") or None}


def archive_care_team_changes(db, changes: list, user: dict, via: str) -> int:
    """Store (patient_id, hospital_id, before, after) changes; unchanged ones
    are skipped. Returns how many were stored."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    by = {"id": str(user.get("_id", "")), "email": user.get("email", ""),
          "name": user.get("name") or user.get("email", ""), "role": user.get("role", "")}
    docs = [{"patient_id": str(pid), "hospital_id": hospital, "before": before, "after": after,
             "changed_by": by, "changed_at": now, "via": via}
            for pid, hospital, before, after in changes if before != after]
    if docs:
        db[CARE_TEAM_HISTORY].insert_many(docs)
    return len(docs)


def care_team_history(db, patient_id: str, limit: int = 100) -> list:
    """Every change to one patient's care team, newest first, with names."""
    rows = list(db[CARE_TEAM_HISTORY].find(
        {"patient_id": {"$in": access.id_variants([patient_id])}}, {"_id": 0})
        # changed_at is to the second; the id breaks ties in the order written.
        .sort([("changed_at", -1), ("_id", -1)]).limit(limit))
    doctor_ids = {t["doctor_id"] for r in rows for t in (r["before"], r["after"]) if t.get("doctor_id")}
    nurse_ids = {n for r in rows for t in (r["before"], r["after"]) for n in t.get("nurse_ids", [])}
    nurse_ids |= {t["case_manager_id"] for r in rows for t in (r["before"], r["after"]) if t.get("case_manager_id")}
    doctors = {d["doctor_id"]: d.get("name", d["doctor_id"])
               for d in db["doctors"].find({"doctor_id": {"$in": list(doctor_ids)}},
                                           {"doctor_id": 1, "name": 1})}
    nurses = {str(u["_id"]): u.get("name") or u.get("email", "")
              for u in auth.users(db).find({"_id": {"$in": _object_ids(nurse_ids)}},
                                           {"name": 1, "email": 1})}

    def named(team: dict) -> dict:
        return {**team, "doctor": doctors.get(team.get("doctor_id"), team.get("doctor_id")),
                "nurses": [nurses.get(n, n) for n in team.get("nurse_ids", [])],
                "case_manager": nurses.get(team.get("case_manager_id"), team.get("case_manager_id"))}

    return [{**r, "before": named(r["before"]), "after": named(r["after"])} for r in rows]


# ------------------------------------------------------------ care teams
def owners(db, patient_ids) -> dict:
    """patient_id (as a string) -> its ownership record."""
    rows = db["care_actions"].find(
        {"patient_id": {"$in": access.id_variants(list(patient_ids))}},
        {"_id": 0, "patient_id": 1, "hospital_id": 1, "insurer_id": 1,
         "assigned_doctor_id": 1, "assigned_nurse_ids": 1, "assigned_case_manager_id": 1})
    return {str(r["patient_id"]): r for r in rows}


def for_insurer(db, teams: dict) -> dict:
    """What an insurer sees of who looks after its members ({patient_id: team}
    from care_teams): the hospital, who to contact there - the coordinator
    assigned to the patient, and the hospital's case managers - and the member
    ID. Not the doctor or nurses: a payer does not need them (minimum necessary,
    45 CFR 164.502(b)). GLP-1's twin is GLP1/Backend/core/hospital.for_insurer."""
    hids = list({t.get("hospital_id") for t in teams.values() if t.get("hospital_id")})
    names = {h["_id"]: h.get("name", h["_id"]) for h in _identity(db)["hospitals"].find(
        {"_id": {"$in": hids}}, {"name": 1})}
    case_managers: dict = {}
    for u in auth.users(db).find({"role": "case_manager", "status": "active", "hospital_id": {"$in": hids}},
                                 {"email": 1, "name": 1, "hospital_id": 1}):
        case_managers.setdefault(u.get("hospital_id"), []).append(_person(u))
    own = {str(o["patient_id"]): o for o in db["care_actions"].find(
        {"patient_id": {"$in": access.id_variants([str(p) for p in teams])}},
        {"_id": 0, "patient_id": 1, "insurer_member_id": 1, "coordinator_name": 1})}
    out = {}
    for pid, t in teams.items():
        o = own.get(str(pid), {})
        out[pid] = {"viewer": "insurer", "hospital_id": t.get("hospital_id"),
                    "hospital": names.get(t.get("hospital_id"), t.get("hospital_id")),
                    "coordinator": o.get("coordinator_name") or (t.get("case_manager") or {}).get("name"),
                    "case_managers": sorted(case_managers.get(t.get("hospital_id"), []),
                                            key=lambda p: p["name"])[:3],
                    "insurer": t.get("insurer"), "member_id": o.get("insurer_member_id")}
    return out


def care_teams(db, patient_ids) -> dict:
    """patient_id -> {"doctor", "nurses", "insurer", "hospital_id"}, with names.

    Four queries for any number of patients, so a page of 25 rows or an export
    of 5,000 costs the same round trips."""
    own = owners(db, patient_ids)
    doctor_ids = {o["assigned_doctor_id"] for o in own.values() if o.get("assigned_doctor_id")}
    nurse_ids = {n for o in own.values() for n in (o.get("assigned_nurse_ids") or [])}
    cm_ids = {str(o["assigned_case_manager_id"]) for o in own.values() if o.get("assigned_case_manager_id")}
    insurer_ids = {o["insurer_id"] for o in own.values() if o.get("insurer_id")}

    doctors = {d["doctor_id"]: {"id": d["doctor_id"], "name": d.get("name", d["doctor_id"]),
                                "specialty": d.get("specialty", "")}
               for d in db["doctors"].find({"doctor_id": {"$in": list(doctor_ids)}},
                                           {"_id": 0, "doctor_id": 1, "name": 1, "specialty": 1})}
    nurses = {str(u["_id"]): _person(u)
              for u in auth.users(db).find({"_id": {"$in": _object_ids(nurse_ids | cm_ids)}},
                                           {"email": 1, "name": 1})}
    insurers = {i["_id"]: {"id": i["_id"], "name": i.get("name", i["_id"])}
                for i in _identity(db)["insurers"].find({"_id": {"$in": list(insurer_ids)}})}

    out = {}
    for pid in patient_ids:
        o = own.get(str(pid), {})
        out[str(pid)] = {
            "hospital_id": o.get("hospital_id"),
            "doctor": doctors.get(o.get("assigned_doctor_id")) if o.get("assigned_doctor_id") else None,
            "nurses": [nurses[n] for n in (o.get("assigned_nurse_ids") or []) if n in nurses],
            # The case manager this patient is assigned to (assign), if any.
            "case_manager": nurses.get(str(o.get("assigned_case_manager_id"))) if o.get("assigned_case_manager_id") else None,
            "insurer": insurers.get(o.get("insurer_id")) if o.get("insurer_id") else None,
        }
    return out


def care_filter(db, scope: Optional[list], doctor: Optional[str] = None,
                nurse: Optional[str] = None, unassigned: Optional[str] = None,
                case_manager: Optional[str] = None) -> Optional[list]:
    """The patient ids matching a care-team filter, within the scope, or None
    when no filter was asked for. Drives the Staff page's drill-down, the
    Overview's "no doctor assigned" link and a case manager's "Assigned to me"
    (case_manager = their own account id). Only narrows the list: a case
    manager still sees the whole hospital without it."""
    if not (doctor or nurse or unassigned or case_manager):
        return None
    query: dict = dict(access.scope_query(scope))
    if doctor:
        query["assigned_doctor_id"] = doctor
    if nurse:
        query["assigned_nurse_ids"] = nurse
    if case_manager:
        query["assigned_case_manager_id"] = case_manager
    if unassigned == "doctor":
        query["$or"] = [{"assigned_doctor_id": None}, {"assigned_doctor_id": ""},
                        {"assigned_doctor_id": {"$exists": False}}]
    elif unassigned == "nurse":
        query["$or"] = [{"assigned_nurse_ids": {"$size": 0}},
                        {"assigned_nurse_ids": {"$exists": False}}, {"assigned_nurse_ids": None}]
    elif unassigned == "case_manager":
        query["$or"] = [{"assigned_case_manager_id": None}, {"assigned_case_manager_id": ""},
                        {"assigned_case_manager_id": {"$exists": False}}]
    return [r["patient_id"] for r in db["care_actions"].find(query, {"patient_id": 1})]


def assign(db, user: dict, scope: Optional[list], patient_ids: list,
           doctor_id: Optional[str] = None, nurse_ids: Optional[list] = None,
           add_nurse_ids: Optional[list] = None, case_manager_id: Optional[str] = None) -> dict:
    """Set the doctor, nurses and case manager of one or more patients.

    doctor_id      None leaves it, "" clears it, anything else must be an active
                   registry doctor of each patient's hospital
    nurse_ids      replaces the nurses; each must be an active nurse account of
                   each patient's hospital
    add_nurse_ids  adds nurses, keeping the ones already there
    case_manager_id  None leaves it, "" clears it, anything else must be an
                   active case manager account of each patient's hospital. Who
                   the patient and their caretaker are told to ask; it changes
                   nobody's access (a case manager sees the whole hospital).

    All or nothing: every patient and every person is checked before anything
    is written, so a batch with one bad row changes nobody.
    """
    patient_ids = [str(p) for p in dict.fromkeys(patient_ids or [])]
    if not patient_ids:
        raise HTTPException(status_code=422, detail="Choose at least one patient")
    if len(patient_ids) > MAX_BATCH_ASSIGN:
        raise HTTPException(status_code=422, detail=f"At most {MAX_BATCH_ASSIGN} patients at a time")
    if doctor_id is None and nurse_ids is None and not add_nurse_ids and case_manager_id is None:
        raise HTTPException(status_code=422, detail="Nothing to change")
    for pid in patient_ids:
        access.require_patient(scope, pid)

    own = owners(db, patient_ids)
    hospitals = set()
    for pid in patient_ids:
        hospital = own.get(pid, {}).get("hospital_id")
        if not hospital:
            raise HTTPException(status_code=409, detail=f"Patient {pid} is not in any hospital yet")
        hospitals.add(hospital)
    # Checked against the patients' hospital, not the caller's: the superadmin
    # looking at every hospital can assign in any of them, but never a doctor
    # from one hospital to a patient of another.
    if len(hospitals) > 1:
        raise HTTPException(status_code=409, detail="Assign one hospital's patients at a time")
    hospital = hospitals.pop()

    doctor_id = doctor_id.strip() if isinstance(doctor_id, str) else doctor_id
    if doctor_id:
        if not db["doctors"].find_one({"doctor_id": doctor_id, "hospital_id": hospital,
                                       "active": True}, {"_id": 1}):
            raise HTTPException(status_code=404, detail="Doctor not found in this hospital")

    wanted = [str(n) for n in (nurse_ids or []) + (add_nurse_ids or [])]
    if wanted:
        found = {str(u["_id"]) for u in auth.users(db).find(
            {"_id": {"$in": _object_ids(wanted)}, "role": "nurse", "status": "active",
             "hospital_id": hospital}, {"_id": 1})}
        missing = [n for n in wanted if n not in found]
        if missing:
            raise HTTPException(status_code=404, detail="Nurse not found in this hospital")

    case_manager_id = case_manager_id.strip() if isinstance(case_manager_id, str) else case_manager_id
    if case_manager_id:
        if not auth.users(db).find_one({"_id": {"$in": _object_ids([case_manager_id])}, "role": "case_manager",
                                        "status": "active", "hospital_id": hospital}, {"_id": 1}):
            raise HTTPException(status_code=404, detail="Case manager not found in this hospital")

    update: dict = {}
    if case_manager_id is not None:
        update.setdefault("$set", {})["assigned_case_manager_id"] = case_manager_id or None
    if doctor_id is not None:
        update.setdefault("$set", {})["assigned_doctor_id"] = doctor_id or None
    if nurse_ids is not None:
        update.setdefault("$set", {})["assigned_nurse_ids"] = list(dict.fromkeys(nurse_ids))
    elif add_nurse_ids:
        update["$addToSet"] = {"assigned_nurse_ids": {"$each": list(add_nurse_ids)}}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    update.setdefault("$set", {})["care_team_updated_at"] = now
    update["$set"]["care_team_updated_by"] = user.get("email", "")

    result = db["care_actions"].update_many(
        {"patient_id": {"$in": access.id_variants(patient_ids)}}, update)

    changes = []
    for pid in patient_ids:
        before = _team(own.get(pid))
        after = dict(before)
        if doctor_id is not None:
            after["doctor_id"] = doctor_id or None
        if nurse_ids is not None:
            after["nurse_ids"] = [str(n) for n in dict.fromkeys(nurse_ids)]
        elif add_nurse_ids:
            after["nurse_ids"] = list(dict.fromkeys(before["nurse_ids"] + [str(n) for n in add_nurse_ids]))
        if case_manager_id is not None:
            after["case_manager_id"] = case_manager_id or None
        changes.append((pid, hospital, before, after))
    archive_care_team_changes(db, changes, user, via="care_team")
    # Open alerts go to the doctor now responsible for the patient.
    rerouted = (doctor_service.reroute_open_alerts(db, patient_ids, doctor_id or None)
                if doctor_id is not None else 0)
    return {"updated": result.matched_count, "patient_ids": patient_ids, "alerts_rerouted": rerouted}


# --------------------------------------------------------------- overview
def _latest_rows(view, batch_date: str) -> list:
    return list(view["patient_worklist"].find(
        {"batch_date": batch_date},
        {"_id": 0, "patient_id": 1, "risk_band": 1, "current_band": 1,
         "monitoring_status": 1, "discharge_date": 1}))


def _hospital_name(db, hospital_id: Optional[str]) -> Optional[dict]:
    if not hospital_id:
        return None
    h = _identity(db)["hospitals"].find_one({"_id": hospital_id})
    return {"id": hospital_id, "name": h["name"] if h else hospital_id}


def me(db, user: dict, scope: Optional[list]) -> dict:
    """The signed-in person's own account, for Settings: who they are, where
    they work, and how many patients they can see. Their own details only, and
    the same shape as GLP-1's /api/me, so the two Settings pages match."""
    insurer = None
    if user.get("insurer_id"):
        doc = _identity(db)["insurers"].find_one({"_id": user["insurer_id"]})
        insurer = {"id": user["insurer_id"], "name": (doc or {}).get("name", user["insurer_id"])}
    pharmacy = None
    if user.get("pharmacy_id"):
        doc = _identity(db)["pharmacies"].find_one({"_id": user["pharmacy_id"]})
        pharmacy = {"id": user["pharmacy_id"], "name": (doc or {}).get("name", user["pharmacy_id"])}
    return {"id": str(user["_id"]), "name": user.get("name") or "", "email": user.get("email", ""),
            "role": user["role"], "hospital": _hospital_name(db, user.get("hospital_id")),
            "insurer": insurer, "pharmacy": pharmacy,
            "patients": None if scope is None else len({str(p) for p in scope})}


# -------------------------------------------------------------- my patients
ATTENTION_SHOWN = 8
_MY_FIELDS = {"_id": 0, "patient_id": 1, "risk_score": 1, "risk_band": 1, "current_score": 1,
              "current_band": 1, "trend_delta": 1, "monitoring_status": 1, "primary_diagnosis": 1,
              "group_label": 1, "primary_driver_label": 1, "driver_1": 1, "driver_2": 1,
              "driver_3": 1, "discharge_date": 1}


def _score(row: dict) -> float:
    try:
        return float(row.get("current_score", row.get("risk_score", 0)) or 0)
    except (TypeError, ValueError):
        return 0.0


def _top(counts: dict, n: int = 6) -> list:
    return [{"name": k, "count": v} for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:n]]


def my_patients(db, view, user: dict, batch_dates: list, driver_of) -> dict:
    """The home page of a doctor or nurse: their own patients, latest batch.

    Everything is read through `view`, which only holds the caller's patients
    (access.ScopedDB), so nothing here can count or name anyone else's. The
    same layout as GLP-1's "My patients" (GLP1/Frontend/src/pages/CareHome.jsx).
    `driver_of(patient_id, row)` is the worklist's own "main reason" pick, so
    the home page and the patient list name the same reason for a patient.
    """
    out = {"batch_date": batch_dates[-1] if batch_dates else None, "total": 0,
           "bands": {"High": 0, "Medium": 0, "Low": 0}, "needs_attention": 0,
           "rising": 0, "open_alerts": 0, "conditions": [], "reasons": [], "attention": []}
    if not batch_dates:
        return out
    rows = list(view["patient_worklist"].find({"batch_date": batch_dates[-1]}, _MY_FIELDS))
    conditions, reasons, attention = {}, {}, []
    today = hospital_clock.today()
    for r in rows:
        pid = str(r.get("patient_id", "")).strip()
        if not pid:
            continue
        band = _band(r)
        if band in out["bands"]:
            out["bands"][band] += 1
        label = r.get("group_label") or "Other"
        conditions[label] = conditions.get(label, 0) + 1
        reason = r.get("primary_driver_label") or driver_of(pid, r)
        if reason:
            reasons[reason] = reasons.get(reason, 0) + 1
        status = r.get("monitoring_status") or ""
        # "Needs attention" is for patients still inside their 30 days.
        active = is_monitored(r.get("discharge_date"), today)
        if active and status in NEEDS_ATTENTION:
            out["needs_attention"] += 1
        if active and (status in NEEDS_ATTENTION or band == HIGH):
            attention.append({"id": pid, "risk_score": _score(r), "risk_band": band,
                              "trend_delta": r.get("trend_delta"), "monitoring_status": status,
                              "primary_diagnosis": r.get("primary_diagnosis") or "",
                              "main_reason": reason or ""})
    out["total"] = sum(out["bands"].values()) or len(rows)
    out["conditions"], out["reasons"] = _top(conditions), _top(reasons)
    # Getting worse first, then the highest risk.
    attention.sort(key=lambda a: (a["monitoring_status"] not in NEEDS_ATTENTION, -a["risk_score"], a["id"]))
    out["attention_total"] = len(attention)
    out["attention"] = attention[:ATTENTION_SHOWN]

    out["rising"] = risk_watch.watchlist(view, db, user, limit=1)["total"]
    # A doctor's open alerts are the ones addressed to them; a nurse sees the
    # open alerts on the patients they look after.
    alerts = {"status": {"$in": OPEN_ALERT_STATUSES}}
    if user["role"] == "doctor":
        alerts["doctor_id"] = {"$in": access._doctor_ids_for(db, user)}
    out["open_alerts"] = view["clinical_alerts"].count_documents(alerts)
    return out


def overview(db, view, user: dict, batch_dates: list) -> dict:
    """How is my hospital doing - or, for an insurer, how are my members.

    Each database question is a round trip to Atlas (about a second from the
    office), so the ones that do not depend on each other are asked at the same
    time on a few threads rather than one after another (pymongo's client is
    thread-safe). Same answers as before; roughly a third of the wait."""
    if not batch_dates:
        return {"batch_date": None, "total_patients": 0}
    latest = batch_dates[-1]

    # An alert raised by the patient's mood screen alone is the care team's
    # (api/access.py view_mood): the insurer's count leaves it out. Old alerts
    # without the field still count.
    alert_q = {"status": {"$in": OPEN_ALERT_STATUSES}}
    if not access.sees_mood(user):
        alert_q["forecast.severity_without_mood"] = {"$nin": ["none", "moderate"]}
    hospital = access.hospital_of(user)

    jobs = {
        "rows": lambda: _latest_rows(view, latest),
        "registry": lambda: view["risk_registry"].count_documents({}),
        "alerts": lambda: view["alerts"].count_documents({"acknowledged": False}),
        "clinical": lambda: view["clinical_alerts"].count_documents(alert_q),
        "hospital": lambda: _hospital_name(db, hospital),
    }
    if len(batch_dates) > 1:
        jobs["before"] = lambda: _latest_rows(view, batch_dates[-2])
    if user["role"] != "insurer":
        doctor_q = access.doctor_query(user)
        people = {"role": "nurse", "status": "active"}
        if hospital:
            people["hospital_id"] = hospital
        jobs["doctors"] = lambda: db["doctors"].count_documents({**doctor_q, "active": True})
        jobs["nurses"] = lambda: auth.users(db).count_documents(people)
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {k: pool.submit(f) for k, f in jobs.items()}
        got = {k: f.result() for k, f in futures.items()}

    rows = got["rows"]
    pids = [str(r["patient_id"]) for r in rows]
    bands = {"High": 0, "Medium": 0, "Low": 0}
    for r in rows:
        b = _band(r)
        if b in bands:
            bands[b] += 1
    high_before = (sum(1 for r in got["before"] if _band(r) == HIGH) if "before" in got else None)

    try:
        cutoff = (datetime.strptime(latest, "%Y-%m-%d") - timedelta(days=30)).strftime("%Y-%m-%d")
    except ValueError:
        cutoff = ""
    own = owners(db, pids)
    today = hospital_clock.today()
    no_doctor = sum(1 for p in pids if not own.get(p, {}).get("assigned_doctor_id"))
    no_nurse = sum(1 for p in pids if not own.get(p, {}).get("assigned_nurse_ids"))

    mix: dict = {}
    for p in pids:
        key = own.get(p, {}).get("insurer_id")
        mix[key] = mix.get(key, 0) + 1
    names = {i["_id"]: i.get("name", i["_id"])
             for i in _identity(db)["insurers"].find({"_id": {"$in": [k for k in mix if k]}})}
    insurer_mix = sorted(({"id": k, "name": names.get(k, k) if k else "No insurer on file",
                           "count": n} for k, n in mix.items()), key=lambda x: -x["count"])

    staff = ({"doctors": got["doctors"], "nurses": got["nurses"]} if "doctors" in got else None)
    return {
        "batch_date": latest,
        "hospital": got["hospital"],
        "total_patients": len(rows),
        "bands": bands,
        "high_delta": (bands["High"] - high_before) if high_before is not None else 0,
        "needs_attention": sum(needs_attention(r, today) for r in rows),
        "discharged_30d": sum(1 for r in rows if cutoff and str(r.get("discharge_date") or "") >= cutoff),
        "admissions_on_record": got["registry"],
        "open_alerts": got["alerts"] + got["clinical"],
        "no_doctor": no_doctor,
        "no_nurse": no_nurse,
        "insurer_mix": insurer_mix,
        "staff": staff,
    }


# ------------------------------------------------------------------ staff
def staff(db, view, user: dict, batch_dates: list) -> dict:
    """Who looks after whom: each doctor and nurse with their patient counts."""
    hospital = access.hospital_of(user)
    people_q = {"status": "active"}
    if hospital:
        people_q["hospital_id"] = hospital

    high = set()
    if batch_dates:
        high = {str(r["patient_id"]) for r in _latest_rows(view, batch_dates[-1]) if _band(r) == HIGH}

    own = list(view["care_actions"].find({}, {"_id": 0, "patient_id": 1, "assigned_doctor_id": 1,
                                             "assigned_nurse_ids": 1, "assigned_case_manager_id": 1}))
    by_doctor: dict = {}
    by_nurse: dict = {}
    by_case_manager: dict = {}
    for o in own:
        pid = str(o["patient_id"])
        if o.get("assigned_doctor_id"):
            by_doctor.setdefault(o["assigned_doctor_id"], set()).add(pid)
        for n in o.get("assigned_nurse_ids") or []:
            by_nurse.setdefault(str(n), set()).add(pid)
        if o.get("assigned_case_manager_id"):
            by_case_manager.setdefault(str(o["assigned_case_manager_id"]), set()).add(pid)

    alerts: dict = {}
    for a in view["clinical_alerts"].find({"status": {"$in": OPEN_ALERT_STATUSES}},
                                          {"_id": 0, "doctor_id": 1}):
        if a.get("doctor_id"):
            alerts[a["doctor_id"]] = alerts.get(a["doctor_id"], 0) + 1

    def counts(pids: set) -> dict:
        return {"patients": len(pids), "high_risk": len(pids & high)}

    registry = {d["email"].lower(): d for d in view["doctors"].find({}, {"_id": 0})
                if d.get("email")}
    doctors = []
    for acc in auth.users(db).find({**people_q, "role": "doctor"}).sort("email", 1):
        reg = registry.pop((acc.get("email") or "").lower(), None)
        entry = {**_person(acc), "hospital_id": acc.get("hospital_id"), "has_account": True,
                 "doctor_id": reg["doctor_id"] if reg else None,
                 "specialty": reg.get("specialty", "") if reg else "",
                 "registered": bool(reg and reg.get("active", True))}
        pids = by_doctor.get(entry["doctor_id"], set()) if reg else set()
        doctors.append({**entry, **counts(pids),
                        "open_alerts": alerts.get(entry["doctor_id"], 0) if reg else 0})
    # Registry entries with no login yet (registered before doctors had
    # accounts). Still assignable and still routed to, so still listed.
    for reg in registry.values():
        if not reg.get("active", True):
            continue
        pids = by_doctor.get(reg["doctor_id"], set())
        doctors.append({"id": None, "name": reg.get("name", ""), "email": reg.get("email", ""),
                        "hospital_id": reg.get("hospital_id"), "has_account": False,
                        "doctor_id": reg["doctor_id"], "specialty": reg.get("specialty", ""),
                        "registered": True, **counts(pids),
                        "open_alerts": alerts.get(reg["doctor_id"], 0)})

    nurses = []
    for acc in auth.users(db).find({**people_q, "role": "nurse"}).sort("email", 1):
        nurses.append({**_person(acc), "hospital_id": acc.get("hospital_id"),
                       **counts(by_nurse.get(str(acc["_id"]), set()))})

    case_managers = [{**_person(acc), "hospital_id": acc.get("hospital_id"),
                      **counts(by_case_manager.get(str(acc["_id"]), set()))}
                     for acc in auth.users(db).find({**people_q, "role": "case_manager"}).sort("email", 1)]

    assigned_doctor = {pid for pids in by_doctor.values() for pid in pids}
    assigned_nurse = {pid for pids in by_nurse.values() for pid in pids}
    all_pids = {str(o["patient_id"]) for o in own}
    return {
        "hospital": _hospital_name(db, hospital),
        "doctors": doctors,
        "nurses": nurses,
        "case_managers": case_managers,
        "no_doctor": len(all_pids - assigned_doctor),
        "no_nurse": len(all_pids - assigned_nurse),
        "specialties": sorted(set(doctor_service.SPECIALTY_FOR_GROUP.values())),
    }