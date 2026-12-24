"""Who may see which patients, and do what - decided here and nowhere else.

Ownership lives on each patient's `care_actions` record, the per-patient record
that already holds the assigned doctor and coordinator. It survives the
worklist being rebuilt by scripts/load_mimic_to_mongo.py, which the worklist
itself does not:

    hospital_id         the hospital the patient belongs to
    insurer_id          who pays for them
    pharmacy_id         the pharmacy they fill at (scripts/seed_pharmacies.py)
    assigned_doctor_id  a doctor_id in the `doctors` registry (unchanged)
    assigned_nurse_ids  shared_identity user ids
    patient_account_id  the patient's own login, if they have one

A doctor login is matched to its registry entry by email, the registry's
natural key, so no second id is introduced.

What each role sees:

    superadmin                    everything
    hospital_admin, case_manager  their hospital
    doctor                        their hospital's patients assigned to them
    nurse                         their hospital's patients assigned to them
    insurer                       their members, in any hospital
    pharmacy                      patients who fill at their pharmacy, in any hospital
    patient                       their own record
    caretaker                     the patients who linked them (caretaker_ids),
                                  overview only - api/caretakers.py
    anyone without a placement    nothing

A patient with no ownership record is visible to the superadmin only; the seed
script and every create path write one.

The superadmin can also look at one hospital at a time, through the hospital
picker (the X-Hospital-Id header). It then sees exactly what that hospital's
admin sees. Nobody else can use the header.

Two layers of detail. Hospital admins and insurers oversee patients rather than
treat them, so by default they get the overview layer: who the patient is,
their risk, their care team and their insurer. The clinical layer - diagnoses,
risk drivers, notes, alerts, trend - opens one patient at a time, after they
give a reason, which is written to the access log (api/access_log.py). The
superadmin is never asked but is logged too. A pharmacy's staff get the overview
layer only and cannot open the clinical layer at all - no reason unlocks a
diagnosis for a pharmacy (45 CFR 164.502(b), minimum necessary). Everyone else
who can see a patient sees all of it.

The patient's own mood screen (models/mood_screen.py) is narrower still: the
clinical care team only - not the superadmin or hospital admins - never shown
back to the patient and never opened by a reason (`view_mood`).
"""
from __future__ import annotations

import time
from typing import Optional

from fastapi import HTTPException

from api import auth

# Collections holding one or more rows per patient, keyed by patient_id. Reads
# through a ScopedDB are limited to the caller's patients on all of them.
PATIENT_COLLECTIONS = ("patient_worklist", "weekly_monitoring", "care_actions", "alerts",
                       "clinical_alerts", "risk_registry", "notifications", "followups",
                       "care_team_history", "checkins", "discharge_plans", "readmission_outcomes",
                       "model_inputs", "rescore_log")

# Which roles may do each kind of change. Reading is governed by the scope
# alone; insurers and patients are read-only.
ACTIONS = {
    "add_notes":      ("superadmin", "doctor", "nurse", "case_manager"),
    "edit_patients":  ("superadmin", "hospital_admin", "doctor", "nurse", "case_manager"),
    "assign":         ("superadmin", "hospital_admin", "case_manager"),
    "add_patients":   ("superadmin", "hospital_admin"),
    # Calculating a risk score for a typed or uploaded patient writes nothing,
    # so every role that works with patients may; ADDING one stays add_patients.
    "score_patients": ("superadmin", "hospital_admin", "doctor", "nurse", "case_manager"),
    # Re-running the models on one patient already on the list (api/patient_rescore.py):
    # the server re-scores from the inputs it holds, never from a number the browser sends.
    "rescore_patients": ("superadmin", "hospital_admin", "doctor", "nurse", "case_manager"),
    "manage_doctors": ("superadmin", "hospital_admin"),
    "respond_alerts": ("superadmin", "doctor", "nurse", "case_manager"),
    # A forecast sweep scans and writes alerts for every hospital's monitored
    # patients at once, so it stays with our team until it can run per hospital.
    "run_sweeps":     ("superadmin",),
    "clear_cache":    ("superadmin",),
    # The hospital pages. Doctors and nurses work from their own patient list,
    # so they get neither.
    "view_overview":  ("superadmin", "hospital_admin", "case_manager", "insurer"),
    "view_staff":     ("superadmin", "hospital_admin", "case_manager"),
    # "My patients", the home page of the people who look after patients.
    "view_my_patients": ("doctor", "nurse"),
    # A doctor's alert inbox is clinical content about several patients at
    # once, so it is for the care team, not for the roles that must give a
    # reason per patient.
    "read_inboxes":   ("superadmin", "doctor", "nurse", "case_manager"),
    # The rising-risk watchlist (api/risk_watch.py): the care team's own
    # patients whose latest week got worse. Clinical, so not for reason roles.
    "watch_risk":     ("superadmin", "doctor", "nurse", "case_manager"),
    # Model Studio (api/model_studio.py): training on uploaded hospital data and
    # choosing which model scores that hospital's patients. An administrative
    # decision about the hospital's tooling, so the roles that run the account.
    # Hidden from hospital admins for now (2026-12-17): the superadmin only.
    # To put them back: ("superadmin", "hospital_admin") here, the same in
    # STUDIO_ROLES (frontend/src/roles.js), and flip tests/units/test_studio_access.py.
    # A model a hospital admin already deployed keeps scoring meanwhile.
    "manage_models":  ("superadmin",),
    # The hospital's ingest credentials and code mappings (api/ingest.py):
    # which systems may send its records, and how its codes are read.
    "manage_ingest":  ("superadmin", "hospital_admin"),
    # Cost and ROI figures (api/roi_model.py): what a readmission costs, what an
    # intervention costs, and the return. A case manager coordinates care and
    # manages neither people nor money, so they get the clinical half of those
    # panels - the verdict's actions and the counterfactual - without the
    # figures (docs/case_manager.md).
    "view_costs":     ("superadmin", "hospital_admin", "doctor", "nurse", "insurer", "patient"),
    # The patient's own mood screen (models/mood_screen.py) is for the clinical
    # care team: not the superadmin or hospital admins (they run the account and the
    # hospital, they do not treat), insurers, pharmacies or caretakers, and not
    # shown back to the patient. Stripped on the server (api/main._hide_mood), not
    # just hidden. Must match MOOD_ROLES in GLP1/Backend/core/access.py.
    "view_mood":      ("doctor", "nurse", "case_manager"),
    # The Outcomes page (api/outcomes.py): how the hospital acted on alerts,
    # follow-ups and discharge plans, and readmissions observed against
    # expected. Counts about the whole hospital, so the roles that run its care -
    # a case manager included. Its "What it saves" dollar figures go only to the
    # view_costs roles: a case manager gets the readmissions avoided as counts,
    # with the dollar keys removed on the server (outcomes._without_money).
    "view_outcomes":  ("superadmin", "hospital_admin", "case_manager"),
    # Adding or removing a patient's own checklist items and check-in questions
    # (api/discharge_plan.py): the doctor and case manager who plan their care.
    # Nurses and hospital admins tick but do not author.
    "customise_plan": ("superadmin", "doctor", "case_manager"),
    # The model card (GET /api/model/metrics, the About page's "Model Card
    # Transparency" section): what the serving model is, what it was trained on,
    # and its measured performance - AUC, precision, recall, the operating
    # threshold and the base rate. Our own team's evidence about the model, not
    # something a hospital role reads: every other role gets a 403, and the About
    # page leaves the section out (MODEL_CARD_ROLES in frontend/src/roles.js).
    # Readmissions only - GLP-1 has no such endpoint, so there is no twin in its
    # access.py.
    "view_model_metrics": ("superadmin",),
}

# ------------------------------------------------ overview and clinical layer
REASON_ROLES = ("hospital_admin", "insurer")
# Overview layer only, with no reason that opens the rest: a pharmacy needs to
# know who to call about a refill and how at risk they are, not their diagnoses.
# A caretaker (a family or home carer the patient linked) is the same: the
# patient's plain-words home page (api/patient_home.py) is what is relevant to
# helping with their care (45 CFR 164.510(b)), not the clinical layer.
# A caretaker opens the clinical layer of the patients who linked them - the
# patient agreed to involve them in their care (45 CFR 164.510(b)) - and every
# first look is logged as CARETAKER_REASON (AUTOMATIC_REASONS). GLP-1's twin.
OVERVIEW_ONLY_ROLES = ("pharmacy",)

# What a hospital admin may give as the reason for opening a patient's
# clinical details. Stored as the key, shown as the label.
REASONS = {
    "care_coordination": "Care coordination",
    "incident_review":   "Complaint / incident review",
    "audit":             "Audit",
    "billing":           "Billing query",
}
# An insurer's reasons, in a payer's words. A health plan may see a member's
# information for its own payment and health care operations - claims, prior
# authorisation, care management, quality review (45 CFR 164.506(c)(1), (c)(4);
# the definitions in 164.501). Must match PAYER_REASONS in GLP1/Backend/core/access.py.
PAYER_REASONS = {
    "claim_review":      "Claim review",
    "prior_auth_review": "Prior authorisation review",
    "care_management":   "Care management",
    "quality_review":    "Quality review or audit",
}


def reasons_for(user: dict) -> dict:
    """The reasons this account picks from to open a patient's clinical details."""
    return PAYER_REASONS if user.get("role") == "insurer" else REASONS
SUPERADMIN_REASON = "superadmin"            # logged, never asked for

# Roles that are never asked for a reason but whose first look at each patient
# per sign-in is still logged, for the audit trail (45 CFR 164.312(b)).
# Doctors and nurses open only their own patients (patient_scope), so treatment
# is the reason (45 CFR 164.506); a case manager coordinates care across the
# hospital. Like SUPERADMIN_REASON these are not in REASONS: nobody picks them,
# so the list both apps share stays as it is. Mirrors GLP1/Backend/core/access.py.
TREATMENT_REASON = "treatment"
COORDINATION_REASON = "case_management"
AUTOMATIC_REASONS = {"superadmin": SUPERADMIN_REASON, "doctor": TREATMENT_REASON,
                     "nurse": TREATMENT_REASON, "case_manager": COORDINATION_REASON,
                     "caretaker": "caretaker"}       # = CARETAKER_REASON, defined below
# Emergency access ("break the glass", api/emergency.py): a doctor or nurse
# opening a patient of their hospital who is not on their care team, with a
# reason and a note, for 24 hours. Logged under its own reason and reviewed by
# the hospital admin (45 CFR 164.312(a)(2)(ii)). Same as GLP-1's.
EMERGENCY_REASON = "emergency_access"
# A pharmacy opening one of its patients (api/pharmacy.py): logged, never asked.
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

# The 403 a reason-role gets for the clinical layer of a patient it has not
# opened this session. A structured detail so the frontends can tell it from
# any other refusal and show the prompt instead of an error.
REASON_REQUIRED = {"code": "reason_required",
                   "message": "Give a reason to open this patient's clinical details"}
# The 403 a pharmacy gets for the clinical layer: there is no reason to give.
OVERVIEW_ONLY = {"code": "overview_only",
                 "message": "This account sees a patient's overview only"}

# Fields of a worklist row, or a patient record, that belong to the clinical
# layer. Everything else - id, risk scores and bands, trend status, discharge
# date, care team, insurer - is the overview layer.
CLINICAL_FIELDS = frozenset({
    "primary_diagnosis", "primary_icd_code", "secondary_diagnoses", "diagnoses",
    "n_diagnoses_coded", "conditions", "clinical_group", "clinical_groups",
    "group_label", "group_evidence", "group_confidence",
    "primary_driver_label", "driver_1", "driver_2", "driver_3", "drivers",
})

# Worklist filters and sorts that would reveal the clinical layer one patient
# at a time ("which of these patients has heart failure?"). Ignored for the
# reason roles; counts by condition stay available, as counts.
CLINICAL_SORTS = frozenset({"diagnosis", "driver"})


def sees_costs(user: dict) -> bool:
    return user["role"] in ACTIONS["view_costs"]


def sees_mood(user: dict) -> bool:
    return user["role"] in ACTIONS["view_mood"]


def sees_model_metrics(user: dict) -> bool:
    return user["role"] in ACTIONS["view_model_metrics"]


def needs_reason(user: dict) -> bool:
    """Gets the overview layer by default (redacted lists and views)."""
    return user["role"] in REASON_ROLES or user["role"] in OVERVIEW_ONLY_ROLES


def overview_only(user: dict) -> bool:
    """Never gets the clinical layer, whatever reason is given."""
    return user["role"] in OVERVIEW_ONLY_ROLES


def redact(row: dict) -> dict:
    """A row with the clinical layer taken out."""
    return {k: v for k, v in row.items() if k not in CLINICAL_FIELDS}


def acting_as(user: dict, hospital_id: Optional[str]) -> dict:
    """The superadmin looking at one hospital through the hospital picker.
    Anyone else sending the header is unaffected by it."""
    hospital_id = (hospital_id or "").strip()
    if user.get("role") == "superadmin" and hospital_id:
        return {**user, "acting_hospital_id": hospital_id}
    return user


def hospital_of(user: dict) -> Optional[str]:
    """The hospital the user is working in: their own, or the one the
    superadmin picked. None for a superadmin looking at every hospital."""
    return user.get("acting_hospital_id") or user.get("hospital_id")


def require(user: dict, action: str) -> None:
    if user["role"] not in ACTIONS[action]:
        raise HTTPException(status_code=403, detail=f"A {user['role']} cannot {action.replace('_', ' ')}")


def _doctor_ids_for(db, user: dict) -> list:
    return [d["doctor_id"] for d in db["doctors"].find({"email": user.get("email", "")},
                                                       {"doctor_id": 1})]


def patient_scope(db, user: dict) -> Optional[list]:
    """The patient_ids this user may see, or None for no restriction."""
    role, hospital, uid = user["role"], user.get("hospital_id"), str(user["_id"])
    if role == "superadmin":
        if not user.get("acting_hospital_id"):
            return None
        query = {"hospital_id": user["acting_hospital_id"]}
    elif role in ("hospital_admin", "case_manager"):
        query = {"hospital_id": hospital} if hospital else None
    elif role == "doctor":
        doctor_ids = _doctor_ids_for(db, user)
        query = ({"hospital_id": hospital, "assigned_doctor_id": {"$in": doctor_ids}}
                 if hospital and doctor_ids else None)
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
    return PatientScope(db, user, query)


# A whole hospital's patient list, kept for a few seconds. One page asks for it
# from several requests at once (the list, the bell, the condition filter), and
# fetching a hospital's thousands of ids was most of each. Only hospital-wide
# scopes (hospital admin, case manager, the superadmin acting for a hospital):
# assignment-based ones are small and change by hand. Membership checks - "may
# this user open this patient?" - never use it; they always ask the database.
HOSPITAL_LIST_SECONDS = 15
_hospital_lists: dict = {}


def forget_hospital_lists() -> None:
    _hospital_lists.clear()


class PatientScope:
    """The patients one user may see, fetched only as far as a request needs.

    Every request used to fetch the id of every patient the user may see before
    doing anything else - for a hospital's case manager, four thousand ids - and
    then carried all of them (twice: as text and as a number) in every query,
    even to open one patient. Most requests are about one patient, and "is this
    patient mine?" is one indexed lookup. So:

        patient in scope     that lookup (several patients: one lookup for all),
                             remembered for the rest of the request
        len, iteration, [i]  the full list, fetched once, in one round trip

    Who may see what is unchanged - the same ownership query answers both.
    Doctors and nurses also see the patients they hold an unexpired emergency
    grant for (emergency_patients).
    """

    def __init__(self, db, user: dict, query: dict):
        self._db, self._user, self._query = db, user, query
        self._ids = None
        self._idset = None
        self._known: dict = {}
        self._grants = None

    def _emergency(self) -> set:
        if self._grants is None:
            self._grants = ({str(p) for p in emergency_patients(self._db, self._user)}
                            if self._user["role"] in ("doctor", "nurse") else set())
        return self._grants

    def ids(self) -> list:
        if self._ids is None:
            cached = None
            hospital_wide = set(self._query) == {"hospital_id"}
            if hospital_wide:
                hit = _hospital_lists.get(self._query["hospital_id"])
                if hit and hit[0] > time.monotonic() and hit[2] is self._db:
                    cached = list(hit[1])
            mine = cached if cached is not None else [d["patient_id"] for d in self._db["care_actions"].find(
                self._query, {"_id": 0, "patient_id": 1}).batch_size(100000)]
            if hospital_wide and cached is None:
                _hospital_lists[self._query["hospital_id"]] = (time.monotonic() + HOSPITAL_LIST_SECONDS,
                                                               tuple(mine), self._db)
            have = {str(p) for p in mine}
            mine += sorted(p for p in self._emergency() if p not in have)
            self._ids = mine
            # A list read fresh also answers membership; a kept one does not.
            self._idset = {str(p) for p in mine} if cached is None else None
        return self._ids

    def allowed(self, patient_ids) -> list:
        """Those of `patient_ids` this user may see, in one lookup at most."""
        if self._idset is not None:
            return [p for p in patient_ids if str(p) in self._idset]
        unknown = [p for p in patient_ids if str(p) not in self._known]
        if unknown:
            found = {str(d["patient_id"]) for d in self._db["care_actions"].find(
                {"$and": [self._query, {"patient_id": {"$in": id_variants(unknown)}}]},
                {"_id": 0, "patient_id": 1})}
            for p in unknown:
                self._known[str(p)] = str(p) in found
            if not all(self._known[str(p)] for p in unknown) and self._emergency():
                for p in unknown:
                    self._known[str(p)] = self._known[str(p)] or str(p) in self._emergency()
        return [p for p in patient_ids if self._known[str(p)]]

    def __contains__(self, patient_id) -> bool:
        return bool(self.allowed([patient_id]))

    def __iter__(self):
        return iter(self.ids())

    def __len__(self) -> int:
        return len(self.ids())

    def __getitem__(self, i):
        return self.ids()[i]

    def __bool__(self) -> bool:
        return bool(self.ids())

    # Compares, and prints, like the list it stands for.
    def __eq__(self, other) -> bool:
        return self.ids() == (other.ids() if isinstance(other, PatientScope) else other)

    __hash__ = None

    def __repr__(self) -> str:
        return f"PatientScope({self.ids()!r})"


def emergency_patients(db, user: dict) -> set:
    """Patients this doctor or nurse holds an unexpired emergency grant for."""
    from datetime import datetime, timezone
    return {d["patient_id"] for d in db.client[auth.IDENTITY_DB][EMERGENCY_COLLECTION].find(
        {"app": "readmissions", "user_id": str(user["_id"]),
         "expires_at": {"$gt": datetime.now(timezone.utc)}}, {"patient_id": 1})}


def on_care_team(db, user: dict, patient_id) -> bool:
    """Is the caller on this patient's care team (as opposed to holding an
    emergency grant)?"""
    query: dict = {"patient_id": {"$in": id_variants([patient_id])},
                   "hospital_id": user.get("hospital_id")}
    if user["role"] == "doctor":
        query["assigned_doctor_id"] = {"$in": _doctor_ids_for(db, user)}
    elif user["role"] == "nurse":
        query["assigned_nurse_ids"] = str(user["_id"])
    else:
        return False
    return db["care_actions"].find_one(query, {"_id": 1}) is not None


def id_variants(ids) -> list:
    """Each id in both stored forms. Patient ids are strings ("PT-12345"),
    but older data stored plain numbers, and a browser always sends strings."""
    out = []
    for pid in ids:
        out.append(pid)
        text = str(pid)
        if text.lstrip("-").isdigit():
            out.append(int(text) if isinstance(pid, str) else text)
    return out


def scope_query(scope: Optional[list], field: str = "patient_id") -> dict:
    return {} if scope is None else {field: {"$in": id_variants(scope)}}


def in_scope(scope: Optional[list], patient_id) -> bool:
    if scope is None:
        return True
    if isinstance(scope, PatientScope):
        return patient_id in scope
    return str(patient_id) in {str(p) for p in scope}


# A query naming at most this many patients is checked patient by patient
# (one lookup for all of them) rather than carrying the whole scope.
PINNED_MAX = 500


def _pinned(filter, field: str):
    """The patients a filter names outright - field equal to one id, or $in a
    short list - or None when it names none (a list query)."""
    if not isinstance(filter, dict) or field not in filter:
        return None
    value = filter[field]
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return [value]
    if (isinstance(value, dict) and set(value) == {"$in"} and isinstance(value["$in"], (list, tuple))
            and 0 < len(value["$in"]) <= PINNED_MAX):
        return list(value["$in"])
    return None


def require_patient(scope: Optional[list], patient_id) -> None:
    # 404, not 403: the same answer as for a patient that does not exist, so
    # nobody can find out which ids exist in another hospital.
    if not in_scope(scope, patient_id):
        raise HTTPException(status_code=404, detail="Patient not found")


def doctor_query(user: dict) -> dict:
    """Which registry doctors this user may see: their hospital's."""
    if user["role"] == "superadmin" and not user.get("acting_hospital_id"):
        return {}
    return {"hospital_id": hospital_of(user) or "__none__"}


# ------------------------------------------------------------ scoped reads
def _and(query: Optional[dict], extra: dict) -> dict:
    if not extra:
        return query or {}
    return {"$and": [query or {}, extra]}


class ScopedCollection:
    """Read-only view of one collection, limited to the caller's patients.

    Writes are deliberately absent: an update or upsert through a filtered view
    would silently create a row for a patient the caller cannot see. Code that
    changes a patient checks it with require_patient() and writes to the real
    collection.
    """

    def __init__(self, collection, restriction: Optional[dict] = None, scope=None, field: str = "patient_id"):
        self._c = collection
        self._fixed = restriction
        self._scope = scope
        self._field = field

    def _r(self, filter=None) -> dict:
        """The restriction for this filter. A filter that already names its
        patients needs only those checked: when all are the caller's, the
        filter is restriction enough, and the results are the same as with the
        whole scope attached."""
        if self._fixed is not None:
            return self._fixed
        if self._scope is None:
            return {}
        pinned = _pinned(filter, self._field)
        if pinned is not None:
            allowed = (self._scope.allowed(pinned) if isinstance(self._scope, PatientScope)
                       else [p for p in pinned if in_scope(self._scope, p)])
            return {} if len(allowed) == len(pinned) else {self._field: {"$in": id_variants(allowed)}}
        return scope_query(self._scope, self._field)

    def find(self, filter=None, *args, **kwargs):
        return self._c.find(_and(filter, self._r(filter)), *args, **kwargs)

    def find_one(self, filter=None, *args, **kwargs):
        return self._c.find_one(_and(filter, self._r(filter)), *args, **kwargs)

    def count_documents(self, filter, *args, **kwargs):
        return self._c.count_documents(_and(filter, self._r(filter)), *args, **kwargs)

    def aggregate(self, pipeline, *args, **kwargs):
        first = (pipeline[0].get("$match") if pipeline and isinstance(pipeline[0], dict) else None)
        restriction = self._r(first)
        stages = ([{"$match": restriction}] if restriction else []) + list(pipeline)
        return self._c.aggregate(stages, *args, **kwargs)

    def distinct(self, key, filter=None, *args, **kwargs):
        return self._c.distinct(key, _and(filter, self._r(filter)), *args, **kwargs)


class ScopedDB:
    """A database handle whose patient collections only show the caller's
    patients, and whose doctor registry only shows the caller's hospital.
    Everything else passes through untouched."""

    def __init__(self, db, user: dict, scope: Optional[list], opened=None):
        self._db = db
        self.user = user
        self.scope = scope
        self.client = db.client
        # For the reason roles: the patients whose clinical layer they opened
        # this session. The chatbot reads these two (chatbot_service.guard).
        self.redacted = needs_reason(user)
        self.opened = {str(p) for p in (opened or ())}

    def __getitem__(self, name):
        if name in PATIENT_COLLECTIONS:
            return ScopedCollection(self._db[name], scope=self.scope)
        if name == "doctors":
            return ScopedCollection(self._db[name], doctor_query(self.user))
        return self._db[name]

    def __getattr__(self, name):
        return self[name]


def scoped(db, user: dict) -> ScopedDB:
    return ScopedDB(db, user, patient_scope(db, user))