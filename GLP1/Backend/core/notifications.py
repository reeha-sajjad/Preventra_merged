"""
The bell for doctors and hospital nurses: which of their own patients need a look.
(Case managers get follow-up requests in theirs, and pharmacies hear when a
problem they reported is done - see the end of this docstring.)

Four reasons, worked out on every call from the patients the caller may see
(core/access.patient_scope - exactly as for the patient list), so nothing here
can mention anyone else's patient:

    new         added to the caller's care team since they last looked at the
                patient (core/hospital.assign stamps care_team_added_at.<id>)
    unreviewed  critical risk (75% or more) and never looked at by the caller
    risk_up     risk 10 points or more higher, or in a higher band, than when
                the caller last looked. GLP-1 has one score per patient, so this
                fires only after the scores change (a retrained model or new
                data); until then it stays quiet.
    mood        the patient's latest mood screen, answered in the last 4 weeks,
                carries a flag (core/mood.py), and the caller has not looked at
                the patient since. Only for roles that may read mood
                (core/access.MOOD_ROLES): never a hospital admin, the superadmin,
                an insurer, a pharmacy or a caretaker. An item-9 answer above
                'Not at all' makes it urgent and puts it first.

"Looked at" is stored per person and patient in SEEN_COLLECTION, with the risk
at that moment: opening the patient (core/access.require_detail) or dismissing
the alert updates it, so a patient leaves the bell and comes back only if their
risk rises again. Readmissions' bell (api/risk_watch.py) works the same way on
its weekly scores.

Case managers: requests handed to them, pharmacy reports on requests they
hold, and new requests (core/followups.py), and mood flags (the patient's main
case manager, or all of the hospital's if they have none). Pharmacies: their reports that
were finished, with the outcome only.

Only counts and patient numbers leave this module - no names, and nothing is
sent outside the app (no email or text), so no patient detail travels anywhere
the access controls do not reach.
"""
import asyncio

from datetime import datetime, timezone
from typing import Iterable, Optional

from pymongo import UpdateOne

from core import followups
from core.access import CARE_TEAM_ROLES, scope_query
from core.mongo import get_db

SEEN_COLLECTION = "notification_seen"
CRITICAL = 0.75
RISE = 0.10                     # 10 percentage points
BANDS = (0.25, 0.50, 0.75)      # the same bands as the Patients page
KIND_ORDER = {"followup_handed": 0, "followup_report": 1, "followup_new": 2, "risk_up": 3, "mood": 4,
              "followup_done": 5, "report_done": 6, "new": 7, "unreviewed": 8,
              "insurer_flag": 9, "turned_critical": 10,
              "refill_problem": 11, "dose_due": 12, "booked": 13, "dose_missed": 14}
MAX_ITEMS = 50


def band(prob: float) -> int:
    return sum(prob >= b for b in BANDS)


def _naive(at: Optional[datetime]) -> Optional[datetime]:
    """Compare times the same way whether or not the driver attached a timezone."""
    if at is None:
        return None
    return at.astimezone(timezone.utc).replace(tzinfo=None) if at.tzinfo else at


def _assess(prob: float, seen: Optional[dict], added_at: Optional[datetime]) -> list:
    kinds = []
    seen_at = _naive((seen or {}).get("at"))
    added_at = _naive(added_at)
    if added_at and (seen_at is None or seen_at < added_at):
        kinds.append("new")
    if seen is None and prob >= CRITICAL:
        kinds.append("unreviewed")
    if seen is not None:
        before = float(seen.get("dropout_prob") or 0)
        if prob - before >= RISE or band(prob) > band(before):
            kinds.append("risk_up")
    return kinds


def _request_item(f: dict, kind: str) -> dict:
    return {"patient_idx": f["patient_idx"], "dropout_prob": f.get("dropout_prob", 0.0),
            "kinds": [kind], "followup_id": f["id"], "urgency": f["urgency"],
            "requested_by": f["requested_by"].get("pharmacy") or f["requested_by"]["name"],
            "problem_label": (f.get("pharmacy_reports") or [{}])[-1].get("problem_label")
                             or (f.get("patient_requests") or [{}])[-1].get("reason_label"),
            "overdue": f["overdue"],
            "requested_at": f["requested_at"], "urgent": f["urgency"] == "urgent"}


async def _followup_requests(user: dict) -> list:
    """A case manager's bell: requests handed to them by a colleague, and ones
    they hold that a pharmacy has since reported on (both until they open
    Follow-ups), then new requests nobody has taken yet, urgent first, then
    oldest. New ones leave the bell when someone takes them."""
    # Four separate lookups, made at the same time rather than one after another.
    got_handed, got_reported, got_waiting, got_due = await asyncio.gather(
        followups.handed_for_bell(user), followups.reported_for_bell(user),
        followups.open_for_bell(user), followups.due_for_bell(user))
    handed = [{**_request_item(f, "followup_handed"), "handed_by": f["handed_by"]} for f in got_handed]
    reported = [{**_request_item(f, "followup_report"), "requested_by": f["reported_by"],
                 "problem_label": f["reported_problem"]} for f in got_reported]
    waiting = [_request_item(f, "followup_new") for f in got_waiting]
    # Requests they hold where the next try to reach the patient is due.
    due = [{**_request_item(f, "followup_due"), "try_days": f["try_days"], "tries_needed": f["tries_needed"]}
           for f in got_due]
    for group in (due, handed, reported, waiting):
        group.sort(key=lambda i: (not i["urgent"], i["requested_at"]))
    # A request both handed over and reported on shows once, as handed.
    shown = {i["followup_id"] for i in handed}
    handed_ids = {i["followup_id"] for i in due}
    return (due + [i for i in handed if i["followup_id"] not in handed_ids]
            + [i for i in reported if i["followup_id"] not in shown | handed_ids] + waiting)


async def _pharmacy_done(user: dict) -> list:
    """A pharmacy's bell: its reports that are now done, newest first."""
    return [{"patient_idx": f["patient_idx"], "dropout_prob": f["dropout_prob"], "kinds": ["report_done"],
             "followup_id": f["id"], "outcome_label": f["outcome_label"],
             "problem_label": (f["reports"] or [{}])[-1].get("problem_label"),
             "done_at": f["done_at"], "urgent": False}
            for f in await followups.pharmacy_done_for_bell(user)]


async def alerts(user: dict, scope: Optional[list]) -> list:
    """Every alert the caller has, most serious first."""
    if user["role"] == "pharmacy":
        return await _pharmacy_done(user)
    if user["role"] == "insurer":
        # Hospitals' billing flags and members turned critical (core/insurer_alerts.py).
        from core import insurer_alerts                   # avoid an import cycle
        return await insurer_alerts.bell_items(user, scope)
    if user["role"] == "caretaker":
        # Refill problems, doses due and appointments booked (core/caretaker_home.py).
        from core import caretaker_home                   # avoid an import cycle
        return await caretaker_home.bell_items(user, scope)
    if user["role"] not in CARE_TEAM_ROLES:
        if user["role"] == "case_manager":
            # Their requests, mood flags and patients whose caretaker has stopped
            # logging doses - fetched at the same time.
            from core import caretaker_home               # avoid an import cycle
            from core import mood                         # avoid an import cycle
            items, moods, missed = await asyncio.gather(
                _followup_requests(user), mood.case_manager_items(user, scope),
                caretaker_home.dose_missed_items(scope))
            return ([i for i in moods if i["urgent"]] + items + [i for i in moods if not i["urgent"]] + missed)
        return await _followup_requests(user) if await followups.notifies(user) else []
    db = get_db()
    # Their own patients only: an emergency-access patient is not theirs to watch.
    from core.access import emergency_only                # avoid an import cycle
    emergency = await emergency_only(user, scope)
    scope = [i for i in scope if i not in emergency] if (scope is not None and emergency) else scope
    mine = scope_query(scope)
    patients = await db.patients.find(mine, {"_id": 0, "patient_idx": 1, "dropout_prob": 1,
                                             "driver_1": 1}).to_list(length=None)
    added = {d["patient_idx"]: (d.get("care_team_added_at") or {}).get(user["id"])
             for d in await db.patient_access.find(
                 mine, {"_id": 0, "patient_idx": 1, "care_team_added_at": 1}).to_list(length=None)}
    seen = {d["patient_idx"]: d for d in await db[SEEN_COLLECTION].find(
        {"user_id": user["id"]}, {"_id": 0}).to_list(length=None)}
    # Follow-ups finished since the caller last looked at the patient.
    done = await followups.done_since(scope)
    from core import mood                                 # avoid an import cycle
    moods = await mood.flagged([int(p["patient_idx"]) for p in patients])

    items = []
    for p in patients:
        idx, prob = int(p["patient_idx"]), float(p.get("dropout_prob") or 0)
        kinds = _assess(prob, seen.get(idx), added.get(idx))
        finished = done.get(idx)
        seen_at = _naive(seen.get(idx, {}).get("at"))
        if finished and (seen_at is None or seen_at < _naive(finished["done_at"])):
            kinds.insert(0, "followup_done")
        m = moods.get(idx)
        if m and (seen_at is None or seen_at < _naive(m["at"])):
            kinds.append("mood")
        if not kinds:
            continue
        before = seen.get(idx, {}).get("dropout_prob")
        item = {"patient_idx": idx, "dropout_prob": prob, "main_reason": p.get("driver_1"),
                "kinds": sorted(kinds, key=KIND_ORDER.get),
                "previous_prob": before if "risk_up" in kinds else None,
                "urgent": prob >= CRITICAL or bool("mood" in kinds and m and m["urgent"])}
        if "followup_done" in kinds:
            item["followup"] = {"outcome": finished["outcome"],
                                "outcome_label": followups.OUTCOMES[finished["outcome"]],
                                "done_by": finished["done_by"]["name"]}
        if "mood" in kinds:
            item["mood"] = {"title": m["title"], "answered_on": m["answered_on"], "simulated": m["simulated"],
                            "urgent": m["urgent"]}
        items.append(item)
    items.sort(key=lambda i: (not (i.get("mood") or {}).get("urgent", False),
                              min(KIND_ORDER[k] for k in i["kinds"]), -i["dropout_prob"]))
    return items


async def bell(user: dict, scope: Optional[list], limit: int = 20) -> dict:
    """The first `limit` alerts, the total, and how many of each kind."""
    enabled = user["role"] in CARE_TEAM_ROLES or await followups.notifies(user)
    items = await alerts(user, scope) if enabled else []
    counts = {k: sum(k in i["kinds"] for i in items) for k in KIND_ORDER}
    return {"enabled": enabled, "total": len(items), "counts": counts,
            "items": items[:max(1, min(int(limit), MAX_ITEMS))]}


async def mark_seen(user: dict, patient_idxs: Iterable[int]) -> int:
    """The caller has looked at these patients: remember when, and their risk then."""
    idxs = sorted({int(i) for i in patient_idxs})
    if not idxs:
        return 0
    db = get_db()
    risk = {d["patient_idx"]: float(d.get("dropout_prob") or 0) for d in await db.patients.find(
        {"patient_idx": {"$in": idxs}}, {"_id": 0, "patient_idx": 1, "dropout_prob": 1}).to_list(length=None)}
    now = datetime.now(timezone.utc)
    ops = [UpdateOne({"user_id": user["id"], "patient_idx": i},
                     {"$set": {"dropout_prob": risk.get(i, 0.0), "at": now}}, upsert=True)
           for i in idxs]
    await db[SEEN_COLLECTION].bulk_write(ops, ordered=False)
    return len(ops)