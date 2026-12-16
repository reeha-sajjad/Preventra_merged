"""
Who may see which GLP-1 patients, and which screens - decided here only.

Mirrors Readmissions/api/access.py. Ownership lives in `patient_access`, one
record per patient_idx, which scripts/migrate_csv_to_mongo.py never drops, so a
data reload does not orphan anyone:

    hospital_id         the hospital the patient belongs to
    insurer_id          who pays for them
    assigned_doctor_ids shared_identity user ids of their doctors
    assigned_doctor_id  the first of them - the field records had before a
                        patient could have several doctors, still read (see
                        doctor_ids) and kept in step on every change
    assigned_nurse_ids  shared_identity user ids of their nurses
    patient_account_id  the patient's own login, if they have one
    caretaker_ids       logins of the family or home carers the patient (or the
                        hospital, with the patient's agreement) linked - see
                        core/caretakers.py
    pharmacy            where they collect their prescription

    superadmin                    every patient
    hospital_admin, case_manager  their hospital
    doctor, nurse                 their hospital's patients assigned to them
    insurer                       their members, in any hospital
    pharmacy                      patients who fill at their pharmacy, in any hospital
    patient                       their own record
    caretaker                     the patients who linked them: their home page and the staff
                                  patient page (the clinical layer, logged as CARETAKER_REASON) -
                                  never their mood screen (MOOD_ROLES)
    anyone without a placement    nobody

The superadmin can look at one hospital at a time through the hospital picker
(the X-Hospital-Id header), and then sees what that hospital's admin sees.

Two layers of detail. Hospital admins and insurers get the overview layer of
their patients - adherence risk, care team, insurer - and open the clinical
layer (vitals, drug, pharmacy, risk drivers) one patient at a time with a
reason, which is logged (core/access_log.py). The superadmin, doctors and
nurses are never asked but are logged too: a doctor's or nurse's first look at
each of their patients per sign-in is recorded as "Treatment (care team)".

Model-wide outputs (survival curves, feature importance, segment profiles, model
info) describe the model rather than any patient and are not filtered. Cost and
ROI screens are for the roles that own the budget.
"""

import time
import os
from typing import Optional

from fastapi import Depends, HTTPException, Request

from core import access_log
from core.mongo import get_db, get_shared_identity_db
from core.security import current_user

# The GLP-1 cost and ROI screens. GLP-1 drug spend is paid by the payer, not the
# hospital, so these are the insurer's screens (and the superadmin's). Hospital
# staff, admins included, see patients, adherence and risk - not the money.
COST_VIEW_ROLES = ("superadmin", "insurer")

# The hospital pages. Doctors and nurses work from their own patient list.
OVERVIEW_ROLES = ("superadmin", "hospital_admin", "case_manager", "insurer")
STAFF_ROLES = ("superadmin", "hospital_admin", "case_manager")
ASSIGN_ROLES = ("superadmin", "hospital_admin", "case_manager")

# ------------------------------------------------ overview and clinical layer
REASON_ROLES = ("hospital_admin", "insurer")
# Overview layer only, with no reason that opens the rest: a pharmacy needs to
# know who to call about a refill and how at risk they are, not diagnoses,
# vitals or risk drivers (45 CFR 164.502(b), minimum necessary). Mirrors
# Readmissions/api/access.py.
# A caretaker opens the clinical layer of the patients who linked them - the
# patient agreed to involve them in their care (45 CFR 164.510(b)) - and every
# first look is logged as CARETAKER_REASON (AUTOMATIC_REASONS).
OVERVIEW_ONLY_ROLES = ("pharmacy",)

# Must match REASONS in Readmissions/api/access.py: one access log, one list.
REASONS = {
    "care_coordination": "Care coordination",
    "incident_review":   "Complaint / incident review",
    "audit":             "Audit",
    "billing":           "Billing query",
}
# An insurer's reasons, in a payer's words. A health plan may see a member's
# information for its own payment and health care operations - claims, prior
# authorisation, care management, quality review (45 CFR 164.506(c)(1), (c)(4);
# the definitions in 164.501). Must match PAYER_REASONS in Readmissions/api/access.py.
PAYER_REASONS = {
    "claim_review":      "Claim review",
    "prior_auth_review": "Prior authorisation review",
    "care_management":   "Care management",
    "quality_review":    "Quality review or audit",
}


def reasons_for(user: dict) -> dict:
    """The reasons this account picks from to open a patient's clinical details."""
    return PAYER_REASONS if user.get("role") == "insurer" else REASONS
SUPERADMIN_REASON = "superadmin"

# Roles that are never asked for a reason but whose first look at each patient
# per sign-in is still logged, for the audit trail (45 CFR 164.312(b)).
# Doctors and nurses open only their own patients (patient_scope), so treatment
# is the reason (45 CFR 164.506); a case manager coordinates care across the
# hospital. Like SUPERADMIN_REASON these are not in REASONS: nobody picks them,
# so the list both apps share stays as it is.
# NOT YET IN READMISSIONS: it logs only the superadmin and the reason roles.
CARE_TEAM_ROLES = ("doctor", "nurse")
# The patient's own mood screen (core/mood_screen.py, core/mood.py): the clinical
# care team only - not superadmin, hospital admins, insurers, pharmacies or
# caretakers, and never shown back to the patient. No reason opens it.
# Must match ACTIONS["view_mood"] in Readmissions/api/access.py.
MOOD_ROLES = ("doctor", "nurse", "case_manager")


# The mood screen is switched OFF for now (December 2026): no patient is asked the
# questions, no mood card, bell item, Today block or mood ask is shown to anyone.
# Nothing is deleted - set GLP1_MOOD_SCREEN=on in the backend's environment to
# bring it all back. The tests switch it on (tests/conftest.py).
MOOD_SCREEN_ON = os.getenv("GLP1_MOOD_SCREEN", "off").strip().lower() == "on"


def sees_mood(user: dict) -> bool:
    return MOOD_SCREEN_ON and user.get("role") in MOOD_ROLES


TREATMENT_REASON = "treatment"
COORDINATION_REASON = "case_management"
AUTOMATIC_REASONS = {"superadmin": SUPERADMIN_REASON, "doctor": TREATMENT_REASON,
                     "nurse": TREATMENT_REASON, "case_manager": COORDINATION_REASON,
                     "caretaker": "caretaker"}       # = CARETAKER_REASON, defined below
# Emergency access ("break the glass", core/emergency.py): a doctor or nurse
# opening a patient of their hospital who is not on their care team, with a
# reason and a note, for EMERGENCY_HOURS. Logged under its own reason, and
# reviewed afterwards by the hospital admin (45 CFR 164.312(a)(2)(ii)).
EMERGENCY_REASON = "emergency_access"
# A pharmacy opening one of its patients (core/pharmacy.py): logged, never asked.
DISPENSING_REASON = "dispensing"
# A caretaker opening the home page of a patient who linked them: logged, never
# asked - a disclosure to someone involved in the patient's care (164.510(b)).
CARETAKER_REASON = "caretaker"
EMERGENCY_COLLECTION = "emergency_access"          # in shared_identity, both apps
LOGGED_REASONS = {SUPERADMIN_REASON: "Superadmin (not asked)",
                  TREATMENT_REASON: "Treatment (care team)",
                  COORDINATION_REASON: "Care coordination (case manager)",
                  EMERGENCY_REASON: "Emergency access (break the glass)",
                  DISPENSING_REASON: "Dispensing (pharmacy)",
                  CARETAKER_REASON: "Caretaker (linked by the patient)"}

REASON_REQUIRED = {"code": "reason_required",
                   "message": "Give a reason to open this patient's clinical details"}
OVERVIEW_ONLY = {"code": "overview_only",
                 "message": "This account sees a patient's overview only"}

# Fields of a patient row that belong to the clinical layer. The overview layer
# is what is left: patient_idx, dropout risk and prediction, care team, insurer.
CLINICAL_FIELDS = frozenset({
    "driver_1", "driver_1_direction", "driver_1_shap",
    "driver_2", "driver_2_direction", "driver_2_shap",
    "driver_3", "driver_3_direction", "driver_3_shap",
    "BMXBMI", "RIDAGEYR", "LBXGH", "comorbidity_score", "bio_friction",
    "income_cost_pressure", "system_refill_score", "drug_generation", "time_to_dropout",
    "assigned_molecule", "avg_oop_cost", "pharmacy", "cluster", "segment",
})


def doctor_ids(record: dict) -> list:
    """A patient_access record's doctors: the list, plus the single doctor an
    older record (or a script that fills in `assigned_doctor_id`) holds."""
    ids = [str(d) for d in (record.get("assigned_doctor_ids") or []) if d]
    legacy = record.get("assigned_doctor_id")
    if legacy and str(legacy) not in ids:
        ids.insert(0, str(legacy))
    return ids


def doctor_query(doctor_id: str) -> dict:
    """patient_access records that list this doctor, in either field."""
    return {"$or": [{"assigned_doctor_ids": doctor_id}, {"assigned_doctor_id": doctor_id}]}


def needs_reason(user: dict) -> bool:
    """Gets the overview layer by default (redacted lists)."""
    return user["role"] in REASON_ROLES or user["role"] in OVERVIEW_ONLY_ROLES


def overview_only(user: dict) -> bool:
    """Never gets the clinical layer, whatever reason is given."""
    return user["role"] in OVERVIEW_ONLY_ROLES


def redact(row: dict) -> dict:
    return {k: v for k, v in row.items() if k not in CLINICAL_FIELDS}


def acting_as(user: dict, hospital_id: Optional[str]) -> dict:
    """The superadmin looking at one hospital. Nobody else can use the header."""
    hospital_id = (hospital_id or "").strip()
    if user.get("role") == "superadmin" and hospital_id:
        return {**user, "acting_hospital_id": hospital_id}
    return user


def hospital_of(user: dict) -> Optional[str]:
    """Their own hospital, or the one the superadmin picked; None for a
    superadmin looking at every hospital."""
    return user.get("acting_hospital_id") or user.get("hospital_id")


async def actor(request: Request, user: dict = Depends(current_user)) -> dict:
    """FastAPI dependency: the signed-in user as the rest of GLP-1 treats them."""
    return acting_as(user, request.headers.get("x-hospital-id"))


# A hospital's whole patient list (what a hospital admin, a case manager and the
# superadmin looking at one hospital see) is thousands of numbers and one Atlas
# round trip (~0.7 s from here) on every request. It changes only when patients
# are added to or moved between hospitals, so it is kept for a minute - the same
# trade Readmissions makes (Readmissions/api/access.py, HOSPITAL_LIST_SECONDS).
# Lists that follow one person's assignments (doctor, nurse, insurer...) are
# never kept, so a new assignment shows at once.
HOSPITAL_LIST_SECONDS = 60
_HOSPITAL_LISTS: dict = {}


def forget_scopes() -> None:
    """Drop the kept hospital lists - after patients move hospital, and in tests."""
    _HOSPITAL_LISTS.clear()


async def patient_scope(user: dict) -> Optional[list]:
    """The patient_idx values this user may see, or None for no restriction."""
    role, hospital, uid = user["role"], user.get("hospital_id"), user["id"]
    if role == "superadmin":
        if not user.get("acting_hospital_id"):
            return None
        query = {"hospital_id": user["acting_hospital_id"]}
    elif role in ("hospital_admin", "case_manager"):
        query = {"hospital_id": hospital} if hospital else None
    elif role == "doctor":
        query = {"hospital_id": hospital, **doctor_query(uid)} if hospital else None
    elif role == "nurse":
        query = {"hospital_id": hospital, "assigned_nurse_ids": uid} if hospital else None
    elif role == "insurer":
        query = {"insurer_id": user["insurer_id"]} if user.get("insurer_id") else None
    elif role == "pharmacy":
        query = {"pharmacy_id": user["pharmacy_id"]} if user.get("pharmacy_id") else None
    elif role == "patient":
        query = {"patient_account_id": uid}
    elif role == "caretaker":
        query = {"caretaker_ids": uid}
    else:
        query = None
    if query is None:
        return []
    hospital_wide = list(query) == ["hospital_id"]
    if hospital_wide:
        kept = _HOSPITAL_LISTS.get(query["hospital_id"])
        if kept and time.monotonic() - kept[0] < HOSPITAL_LIST_SECONDS:
            return list(kept[1])
    docs = await get_db().patient_access.find(query, {"_id": 0, "patient_idx": 1}).to_list(length=None)
    mine = [int(d["patient_idx"]) for d in docs]
    if hospital_wide:
        _HOSPITAL_LISTS[query["hospital_id"]] = (time.monotonic(), list(mine))
    if role in CARE_TEAM_ROLES:
        # Plus any patient opened with emergency access in the last 24 hours.
        extra = await emergency_patients(user)
        mine += sorted(extra - set(mine))
    return mine


async def emergency_only(user: dict, scope: Optional[list]) -> dict:
    """{patient_idx: expires_at} - patients a doctor or nurse reaches only by an
    emergency grant, not their care team. Lists and counts leave these out (they
    are not "my patients"); the patient list shows them apart, with when the
    access ends."""
    from datetime import datetime, timezone
    if user["role"] not in CARE_TEAM_ROLES:
        return {}
    docs = await get_shared_identity_db()[EMERGENCY_COLLECTION].find(
        {"app": "glp1", "user_id": user["id"], "expires_at": {"$gt": datetime.now(timezone.utc)}},
        {"_id": 0, "patient_id": 1, "expires_at": 1}).to_list(length=None)
    out = {}
    for d in docs:
        idx = int(d["patient_id"])
        if not await on_care_team(user, idx):
            at = d["expires_at"] if d["expires_at"].tzinfo else d["expires_at"].replace(tzinfo=timezone.utc)
            out[idx] = max(out.get(idx, at), at)
    return out


async def emergency_patients(user: dict) -> set:
    """Patients this doctor or nurse holds an unexpired emergency grant for."""
    from datetime import datetime, timezone
    docs = await get_shared_identity_db()[EMERGENCY_COLLECTION].find(
        {"app": "glp1", "user_id": user["id"], "expires_at": {"$gt": datetime.now(timezone.utc)}},
        {"_id": 0, "patient_id": 1}).to_list(length=None)
    return {int(d["patient_id"]) for d in docs}


async def on_care_team(user: dict, patient_idx: int) -> bool:
    """Is the caller on this patient's care team (as opposed to holding an
    emergency grant)?"""
    query = {"patient_idx": int(patient_idx), "hospital_id": user.get("hospital_id")}
    if user["role"] == "doctor":
        query.update(doctor_query(user["id"]))
    elif user["role"] == "nurse":
        query["assigned_nurse_ids"] = user["id"]
    else:
        return False
    return await get_db().patient_access.find_one(query, {"_id": 1}) is not None


async def scope_of(user: dict = Depends(actor)) -> Optional[list]:
    """FastAPI dependency: the caller's scope, worked out once per request."""
    return await patient_scope(user)


def scope_query(scope: Optional[list], field: str = "patient_idx") -> dict:
    return {} if scope is None else {field: {"$in": list(scope)}}


def require_patient(scope: Optional[list], patient_idx: int) -> None:
    # 404, not 403: the same as for a patient that does not exist, so nobody
    # can find out which patients another hospital has.
    if scope is not None and int(patient_idx) not in set(scope):
        raise HTTPException(status_code=404, detail=f"Patient {patient_idx} not found")


async def patient_hospital(patient_idx: int) -> Optional[str]:
    doc = await get_db().patient_access.find_one({"patient_idx": int(patient_idx)},
                                                 {"_id": 0, "hospital_id": 1})
    return (doc or {}).get("hospital_id")


async def detail_access(user: dict, patient_idx: int) -> str:
    """open | granted | reason_required, for a patient already in scope."""
    if not needs_reason(user):
        return "open"
    if overview_only(user):
        return "overview_only"           # a pharmacy: no reason opens the rest
    granted = await access_log.has_opened(user, patient_idx)
    return "granted" if granted else "reason_required"


async def require_detail(user: dict, scope: Optional[list], patient_idx: int) -> None:
    """The clinical layer of one patient: 404 outside the caller's patients; a
    hospital admin or insurer then needs a reason given this sign-in. The
    superadmin's, a doctor's, a nurse's and a case manager's first look each
    sign-in is logged without asking."""
    require_patient(scope, patient_idx)
    automatic = AUTOMATIC_REASONS.get(user["role"])
    if automatic:
        # A doctor or nurse in a patient they reach only by emergency access is
        # logged as that, not as treatment by the care team.
        if user["role"] in CARE_TEAM_ROLES and not await on_care_team(user, patient_idx):
            automatic = EMERGENCY_REASON
        if not await access_log.has_opened(user, patient_idx):
            await access_log.record(user, patient_idx, await patient_hospital(patient_idx),
                                    automatic)
        if user["role"] in CARE_TEAM_ROLES:
            # Opening a patient clears them from the caller's bell.
            from core import notifications                  # avoid an import cycle
            await notifications.mark_seen(user, [patient_idx])
        return
    state = await detail_access(user, patient_idx)
    if state == "overview_only":
        raise HTTPException(status_code=403, detail=OVERVIEW_ONLY)
    if state == "reason_required":
        raise HTTPException(status_code=403, detail=REASON_REQUIRED)


def require_cost_view(user: dict = Depends(current_user)) -> dict:
    """FastAPI dependency for the cost and ROI screens."""
    if user["role"] not in COST_VIEW_ROLES:
        raise HTTPException(status_code=403,
                            detail="Cost and ROI views are for insurers")
    return user


def require_role(*roles: str):
    """FastAPI dependency factory: 403 unless the caller has one of `roles`."""
    async def check(user: dict = Depends(actor)) -> dict:
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail=f"A {user['role']} cannot use this page")
        return user
    return check