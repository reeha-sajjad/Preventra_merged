#!/usr/bin/env python3
"""
Spread the dataset patients' discharges over the year before a demo.

After scripts/shift_mimic_dates.py every dataset patient still left hospital by May
2026, so by the next winter nobody left recently and the Overview graph has nothing
to count. This moves each patient by a number of days of their own, the same for
every stay, reading and snapshot of theirs, so every interval is kept:

    High patients the demo will not take   evenly over days 61-107 before the demo day
    everyone else                          evenly over days 61-365 before it

Those the demo will take (scripts/prepare_demo.py --count N) rest in the second
group until it moves them to around the demo day. Nobody lands less than 61 days
before it, so every reading and every 30-day window is in the past. High patients
are confined to days 61-107 so that, with the demo's own, High discharges come at
one even rate over the weeks the graph shows. Nothing else is adjusted to shape it.

It also sets aside the old alerts nobody acted on (patients home for more than 39
days), so the inbox shows what the demo raises, and moves the latest batch_date to
the day it runs. No score, band or driver changes.

What moves is exactly what shift_mimic_dates.py moves (its TARGETS). Times that
really happened are never touched. A patient with a record of their own - a login,
a caretaker, care-team notes, a follow-up, a check-in, an alert someone acted on
and the like - keeps their dates.

    .venv/bin/python scripts/spread_discharges.py --as-of 2027-01-19 --count 500          # what it would do
    .venv/bin/python scripts/spread_discharges.py --as-of 2027-01-19 --count 500 --yes    # do it
    .venv/bin/python scripts/spread_discharges.py --batch-date --yes     # a later day: the batch date only
    .venv/bin/python scripts/spread_discharges.py --fingerprint          # to compare before and after
    .venv/bin/python scripts/spread_discharges.py --undo --yes           # put every date back

Order matters: prepare_demo.py --undo, then this, then prepare_demo.py; to take it
back, prepare_demo.py --undo and then this --undo. A run that stops part-way
finishes when run again with --yes, even once its --as-of has passed, or is taken
back with --undo (every write checks the value it expects first).

Without --yes it only reads, through a read-only wrapper. Writes only to MONGO_DB.
The marker is in `discharge_spread`, what was moved in `discharge_spread_journal`
and the alerts set aside in `discharge_spread_aside`.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
from datetime import date, datetime, timedelta, timezone

from bson import json_util

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.dirname(_HERE))
import prepare_demo  # noqa: E402
import shift_mimic_dates as mimic  # noqa: E402
from shift_mimic_dates import TARGETS, Refused  # noqa: E402
from api.db_utils import get_latest_batch_date  # noqa: E402
from api.risk_history import SPAN_DAYS, count as high_risk_curve  # noqa: E402
from models import patient_ids  # noqa: E402
from models.mimic_calendar import SPREAD, SPREAD_JOURNAL, as_day, shift as move_date  # noqa: E402
from models.monitoring_rules import CONTACT_DUE_DAYS, MONITORING_DAYS  # noqa: E402

ASIDE = "discharge_spread_aside"         # the alerts and notifications set aside, whole
NEAREST_DAY = 61                         # nobody lands closer than this to the demo day
YEAR_DAYS = 365
MAX_AHEAD = 30                           # how far ahead --as-of may be
UNTOUCHED_ALERT = ("pending", "unrouted")
# An alert nobody acted on. Checked again as it is removed, so one acted on since it was copied stays.
UNTOUCHED = {"status": {"$in": list(UNTOUCHED_ALERT)}, "simulated": {"$ne": True},
             "acknowledged_at": {"$in": [None, ""]}, "response": None}
# Written onto worklist rows from the weekly series (api/worklist_summary.fields_for) and
# recomputed at will, so --fingerprint leaves them out.
DERIVED = ("discharge_score", "current_score", "current_band", "trend_delta", "monitoring_status",
           "weeks_tracked", "primary_driver_label", "status_rank", "band_rank", "summary_refreshed")
FINGERPRINTED = tuple(t[0] for t in TARGETS) + ("notifications", "followups", "executive_summary")


# ------------------------------------------------------------ who moves, and where
def kept(db, pids: list) -> dict:
    """{reason: patient ids} of those with a record of their own, who keep their dates."""
    def who(coll, **query):
        return {str(p) for p in db[coll].distinct("patient_id", {"patient_id": {"$in": pids}, **query})}

    acted = {"$or": [{"status": {"$nin": list(UNTOUCHED_ALERT)}}, {"acknowledged_at": {"$nin": [None, ""]}}]}
    return {
        "a patient login or caretaker": who("care_actions", **{"$or": [
            {"patient_account_id": {"$nin": [None, ""]}}, {"caretaker_ids.0": {"$exists": True}}]}),
        "care-team notes": who("care_actions", **{"notes.0": {"$exists": True}}),
        "a follow-up request": who("followups", simulated={"$ne": True}),
        "a check-in": who("checkins", simulated={"$ne": True}),
        "a discharge plan": who("discharge_plans", simulated={"$ne": True}),
        "a recorded 30-day outcome": who("readmission_outcomes", demo={"$ne": True}),
        "medicines marked as given": who("medicines_given"),
        "an insurer flag": who("insurer_flags"),
        "a re-score on record": who("rescore_log"),
        "a week they reported themselves": who("weekly_monitoring", reported_by={"$exists": True}),
        "an alert someone has acted on": who("clinical_alerts", simulated={"$ne": True}, **acted),
        "model inputs edited by hand": who("model_inputs", edited_at={"$exists": True}),
        # The loader writes a list with no changes; a doctor adding, changing or stopping one records it.
        "medicines a doctor has changed": who("patient_medicines", **{"changes.0": {"$exists": True}}),
        "emergency access on record": _emergency(db, pids),
    }


def _emergency(db, pids: list) -> set:
    """Those with an emergency access grant, live or past. The grants are in the shared identity
    database, which is only read."""
    from api.access import EMERGENCY_COLLECTION
    raw = object.__getattribute__(db, "_raw") if isinstance(db, mimic._ReadOnly) else db
    grants = mimic._ReadOnly(raw.client[os.environ.get("SHARED_IDENTITY_DB", "shared_identity")])
    held = {patient_ids.canonical(p) for p in
            grants[EMERGENCY_COLLECTION].distinct("patient_id", {"app": "readmissions"})}
    return {str(p) for p in pids if patient_ids.canonical(p) in held}


def latest_discharges(db, pids: list) -> dict:
    """{patient_id: the later of their worklist and registry discharge dates}."""
    out = {}
    for coll in ("patient_worklist", "risk_registry"):
        for doc in db[coll].find({"patient_id": {"$in": pids}}, {"patient_id": 1, "discharge_date": 1}):
            day = as_day(doc.get("discharge_date"))
            pid = str(doc["patient_id"])
            if day and (pid not in out or day > out[pid]):
                out[pid] = day
    return out


def group_of(pid: str, band: str, picked: set) -> str:
    if pid in picked:
        return "demo"
    return band if band in ("High", "Medium") else "Low"


def place(movers: list, bands: dict, picked: set) -> dict:
    """{patient_id: days before the demo day}. Each group is spread evenly over its range, in a
    fixed shuffled order: High up to SPAN_DAYS, the rest up to a year."""
    groups = {}
    for pid in movers:
        groups.setdefault(group_of(pid, bands[pid], picked), []).append(pid)
    out = {}
    for name, members in groups.items():
        high = SPAN_DAYS if name == "High" else YEAR_DAYS
        members.sort(key=lambda p: prepare_demo._rank(p, "spread"))
        for j, pid in enumerate(members):
            out[pid] = NEAREST_DAY + j * (high - NEAREST_DAY + 1) // len(members)
    return out


def moves(db, shifts: dict, leave: set) -> list:
    """One entry per document to move: {coll, doc_id, pid, days, fields: [[path, old, new]]}.
    `leave` are the alerts being set aside, which keep their dates."""
    entries = []
    for coll, fields, base, _ in TARGETS:
        query = {**base, "patient_id": {"$in": list(shifts)}}
        for doc in db[coll].find(query, projection={**{f: 1 for f in fields}, "patient_id": 1}):
            pid = str(doc.get("patient_id"))
            days = shifts.get(pid)
            if not days or (coll == "clinical_alerts" and doc["_id"] in leave):
                continue
            triples = [[path, old, move_date(old, days)] for path in fields
                       for old in [mimic._get(doc, path)] if as_day(old) is not None]
            if triples:
                entries.append({"coll": coll, "doc_id": doc["_id"], "pid": pid, "days": days, "fields": triples})
    return entries


def old_alerts(db, discharged: dict, run: date) -> tuple:
    """(alerts, notifications) to set aside: never acted on, about a patient home too long for anyone
    to act now. Patients with a login are included."""
    age = MONITORING_DAYS + CONTACT_DUE_DAYS
    alerts = [a for a in db["clinical_alerts"].find(UNTOUCHED)
              if str(a.get("patient_id")) in discharged and (run - discharged[str(a["patient_id"])]).days > age]
    ids = [a["alert_id"] for a in alerts if a.get("alert_id")]
    notes = list(db["notifications"].find({"alert_id": {"$in": ids}})) if ids else []
    return alerts, notes


def projected_curve(db, hospital: str, shifts: dict, scenes: list, bulk: list, as_of: date, run: date) -> list:
    """The Overview graph as the demo hospital would see it on `as_of`, once this and prepare_demo.py
    have run: the graph's own counting rule on the planned dates."""
    demo = {pid: (shift, prepare_demo.SCENES[scene][1], run) for scene, pid, _, shift in scenes}
    demo.update({e["patient_id"]: (e["shift"], e["keep"], None) for e in bulk})
    pids = [str(o["patient_id"]) for o in db["care_actions"].find({"hospital_id": hospital}, {"patient_id": 1})]
    docs = []
    for w in db["weekly_monitoring"].find({"patient_id": {"$in": pids}},
                                          {"_id": 0, "patient_id": 1, "week_number": 1, "week_date": 1,
                                           "risk_band": 1}):
        pid, day = str(w["patient_id"]), as_day(w.get("week_date"))
        if day is None:
            continue
        if pid in demo:
            days, keep, cut = demo[pid]
            day += timedelta(days=days)
            if (keep is not None and int(w.get("week_number") or 0) > keep) or (cut and day > cut):
                continue
        else:
            day += timedelta(days=shifts.get(pid, 0))
        docs.append({**w, "week_date": day})
    return high_risk_curve(docs, as_of)


def plan(db, hospital: str, as_of: date, count: int, run: date) -> dict:
    """Everything a run would do. Reads only. While a demo is set up its patients are left out."""
    batch = get_latest_batch_date(db, "patient_worklist")
    held = mimic.demo_patients(db)
    rows = {str(r["patient_id"]): r for r in db["patient_worklist"].find(
        {"batch_date": batch}, {"_id": 0, "patient_id": 1, "risk_band": 1}) if str(r["patient_id"]) not in held}
    stored = [r["patient_id"] for r in rows.values()]
    dataset = [r["patient_id"] for p, r in rows.items() if patient_ids.is_dataset_id(p)]
    reasons = kept(db, dataset)
    own = set().union(*reasons.values()) if reasons else set()
    discharged = latest_discharges(db, stored)
    movers = [str(p) for p in dataset if str(p) not in own and str(p) in discharged]

    # Who the demo will take depends on ids and bands, not on dates, so it is the same after the spread.
    # The graph is projected as if the demo is prepared the day before it, the usual day, or today.
    prepared = max(run, as_of - timedelta(days=1))
    scenes = prepare_demo.prepare(db, hospital, as_of, write=False, run=prepared)
    scene_ids = {p for _, p, _, _ in scenes}
    bulk, _ = prepare_demo.choose_bulk(db, hospital, count, scene_ids, as_of, prepared)
    picked = scene_ids | {e["patient_id"] for e in bulk}
    bands = {p: str(rows[p].get("risk_band") or "").title() for p in movers}
    days = place(movers, bands, picked)
    shifts = {p: ((as_of - timedelta(days=days[p])) - discharged[p]).days for p in movers}

    alerts, notes = old_alerts(db, discharged, run)
    entries = moves(db, shifts, {a["_id"] for a in alerts})

    stats = {}
    for e in entries:
        for path, old, new in e["fields"]:
            s = stats.setdefault(f"{e['coll']}.{path}", [0, [], []])
            s[0] += 1
            s[1].append(as_day(old))
            s[2].append(as_day(new))
    groups = {}
    for p in movers:
        name = group_of(p, bands[p], picked)
        groups.setdefault(name, []).append((days[p], bands[p]))

    curve = None if held else projected_curve(db, hospital, shifts, scenes, bulk, as_of, prepared)
    return {
        "as_of": as_of, "run": run, "count": count, "hospital": hospital, "held": len(held),
        "held_in": mimic.demo_hospitals(db), "prepared": prepared,
        "dataset": len(dataset), "movers": len(movers), "no_date": len(set(map(str, dataset)) - own - set(movers)),
        "kept": {name: len(found) for name, found in reasons.items()}, "kept_total": len(own),
        "shifts": shifts, "days": days, "entries": entries,
        "stats": {key: (n, min(before), max(before), min(after), max(after))
                  for key, (n, before, after) in stats.items()},
        "bands": {b: sum(1 for p in movers if bands[p] == b) for b in sorted(set(bands.values()))},
        "groups": {name: (len(found), min(d for d, _ in found), max(d for d, _ in found))
                   for name, found in groups.items()},
        "alerts": alerts, "notifications": notes,
        "batch": {"from": batch, "to": run.isoformat()}, "curve": curve,
    }


# ------------------------------------------------------------ writing
def _marker(db) -> dict:
    return db[SPREAD].find_one({"_id": "spread"}) or {}


def _demo_up(db) -> bool:
    return db[prepare_demo.STATE].count_documents({"kind": {"$ne": "doctor"}}) > 0


def _insert(db, coll: str, docs: list) -> None:
    for i in range(0, len(docs), 1000):
        db[coll].insert_many(docs[i:i + 1000])


def _move_batch(db, sources: list, to: str) -> int:
    """Give the rows of these batches the date `to`; how many moved."""
    sources = [s for s in sources if s != to]
    if not sources:
        return 0
    return sum(db[coll].update_many({"batch_date": {"$in": sources}}, {"$set": {"batch_date": to}}).modified_count
               for coll in ("patient_worklist", "executive_summary"))


def _remove_aside(db) -> None:
    """Take out the alerts copied to ASIDE that are still as nobody left them, with their
    notifications. One acted on since the copy stays, and so do its notifications."""
    aside = list(db[ASIDE].find())
    ids = [a["doc"]["_id"] for a in aside if a["coll"] == "clinical_alerts"]
    for i in range(0, len(ids), 1000):
        db["clinical_alerts"].delete_many({**UNTOUCHED, "_id": {"$in": ids[i:i + 1000]}})
    stayed = {a.get("alert_id") for a in db["clinical_alerts"].find({"_id": {"$in": ids}}, {"alert_id": 1})} - {None}
    gone = [a["doc"]["_id"] for a in aside
            if a["coll"] == "notifications" and a["doc"].get("alert_id") not in stayed]
    for i in range(0, len(gone), 1000):
        db["notifications"].delete_many({"_id": {"$in": gone[i:i + 1000]}})


def apply(db, hospital: str, as_of: date, count: int, run: date) -> dict:
    """Spread the discharges. Returns verify()'s summary. The journal and the copies of what is set
    aside are written before anything moves, so a stop part-way is finished by running this again."""
    if _demo_up(db):
        raise Refused(f"a demo is set up (hospital: {mimic.demo_hospitals(db)}): run scripts/prepare_demo.py "
                      "--undo --yes first, with --hospital set to it")
    marker = _marker(db)
    status = marker.get("status")
    if status == "applied":
        raise Refused(describe_applied(marker))
    if status == "undoing":
        raise Refused("an undo stopped part-way; run --undo --yes to finish it")
    if status == "applying":
        if (marker.get("as_of"), marker.get("count")) != (as_of.isoformat(), count):
            raise Refused(f"a spread for --as-of {marker.get('as_of')} --count {marker.get('count')} stopped "
                          "part-way; finish it with the same two, or take it back with --undo --yes")
    else:
        p = plan(db, hospital, as_of, count, run)
        if not p["entries"]:
            raise Refused("nothing to move")
        db[SPREAD_JOURNAL].delete_many({})
        db[ASIDE].delete_many({})
        _insert(db, SPREAD_JOURNAL, [{**e, "undo": False} for e in p["entries"]])
        _insert(db, ASIDE, [{"coll": coll, "doc": doc}
                            for coll, docs in (("clinical_alerts", p["alerts"]), ("notifications", p["notifications"]))
                            for doc in docs])
        db[SPREAD].replace_one({"_id": "spread"}, {
            "_id": "spread", "status": "applying", "as_of": as_of.isoformat(), "run": run.isoformat(),
            "count": count, "hospital": hospital, "batch": {**p["batch"], "via": []},
            "movers": p["movers"], "kept": p["kept"],
            "started_at": datetime.now(timezone.utc), "by": "scripts/spread_discharges.py"}, upsert=True)
        marker = _marker(db)
    _remove_aside(db)
    entries = list(db[SPREAD_JOURNAL].find({"undo": False}))
    mimic._write(db, entries)
    _move_batch(db, [marker["batch"]["from"]], marker["batch"]["to"])
    db[SPREAD].update_one({"_id": "spread"}, {"$set": {"status": "applied",
                                                       "applied_at": datetime.now(timezone.utc)}})
    return mimic.verify(db, entries)


def move_batch_date(db, run: date, write: bool = True) -> tuple:
    """(rows moved, from, to): the batch date brought up to `run` on a later day. The date undo
    returns to stays the one from before the spread."""
    marker = _marker(db)
    if marker.get("status") != "applied":
        raise Refused("there is no applied spread; the batch date moves with it")
    batch, to = marker["batch"], run.isoformat()
    sources = sorted({batch["to"], *batch.get("via", [])} - {to})
    latest = get_latest_batch_date(db, "patient_worklist")
    if latest != to and latest not in sources:
        raise Refused(f"a batch dated {latest} has been loaded since; it is not this script's to move")
    if not write:
        return db["patient_worklist"].count_documents({"batch_date": {"$in": sources}}), batch["to"], to
    # The marker first, so a stop part-way is still undone, and finished by running this again.
    db[SPREAD].update_one({"_id": "spread"}, {"$set": {"batch.to": to, "batch.via": sources}})
    return _move_batch(db, sources, to), batch["to"], to


def _strays(db, part_way: bool = False) -> list:
    """Documents of the patients moved that were made since (none is in the journal): entries that
    take their dates back by the same days. After a spread that stopped `part_way`, only for the
    patients whose list row had been moved - the list is written first (TARGETS) and what is made
    since takes its dates from it. Reads only."""
    forward = list(db[SPREAD_JOURNAL].find({"undo": False}))
    days = {e["pid"]: e["days"] for e in forward}
    known = {(e["coll"], e["doc_id"]) for e in forward}
    # What was set aside is not made since, whether it has been removed yet or was left because
    # someone acted on it.
    known |= {(a["coll"], a["doc"]["_id"]) for a in db[ASIDE].find()}
    found = []
    for coll, fields, base, _ in TARGETS:
        query = {**base, "patient_id": {"$in": list(days)}}
        for doc in db[coll].find(query, projection={**{f: 1 for f in fields}, "patient_id": 1}):
            if (coll, doc["_id"]) in known:
                continue
            pid = str(doc.get("patient_id"))
            triples = [[path, old, move_date(old, -days[pid])] for path in fields
                       for old in [mimic._get(doc, path)] if as_day(old) is not None]
            if triples:
                found.append({"coll": coll, "doc_id": doc["_id"], "pid": pid, "days": days[pid], "fields": triples})
    if part_way and found:
        made = {s["pid"] for s in found}
        rows = [e for e in forward if e["coll"] == "patient_worklist" and e["pid"] in made]
        now = {r["_id"]: r for r in db["patient_worklist"].find({"_id": {"$in": [e["doc_id"] for e in rows]}})}
        moved = {e["pid"] for e in rows
                 if all(mimic._get(now.get(e["doc_id"]) or {}, path) == new for path, _, new in e["fields"])}
        found = [s for s in found if s["pid"] in moved]
    return found


def undo(db) -> dict:
    """Put every date, the batch date and the set-aside alerts back, after a spread or one that stopped
    part-way: the journal and the copies are complete before the first write, and every date is
    written back only over the value the spread gave it. The demo must be put back first."""
    from pymongo import UpdateOne
    if _demo_up(db):
        raise Refused(f"put the demo back first (hospital: {mimic.demo_hospitals(db)}): scripts/prepare_demo.py "
                      "--undo --yes, with --hospital set to it; then run this again, and prepare the demo "
                      "afterwards")
    marker = _marker(db)
    if marker.get("status") not in ("applying", "applied", "undoing"):
        raise Refused("nothing to undo")
    if marker["status"] != "undoing":
        db[SPREAD_JOURNAL].delete_many({"undo": True})
        _insert(db, SPREAD_JOURNAL, [{**e, "undo": True} for e in _strays(db, marker["status"] == "applying")])
        db[SPREAD].update_one({"_id": "spread"}, {"$set": {"status": "undoing"}})
    forward = list(db[SPREAD_JOURNAL].find({"undo": False}))
    batch = marker["batch"]
    _move_batch(db, [batch["to"], *batch.get("via", [])], batch["from"])
    mimic._write(db, forward, back=True)
    mimic._write(db, list(db[SPREAD_JOURNAL].find({"undo": True})))
    summary = mimic.verify(db, forward, back=True)
    aside = list(db[ASIDE].find())
    for coll in ("clinical_alerts", "notifications"):
        # Only what is missing: one still there may have been acted on, and is newer than the copy.
        ops = [UpdateOne({"_id": a["doc"]["_id"]},
                         {"$setOnInsert": {k: v for k, v in a["doc"].items() if k != "_id"}}, upsert=True)
               for a in aside if a["coll"] == coll]
        for i in range(0, len(ops), 1000):
            db[coll].bulk_write(ops[i:i + 1000], ordered=False)
    db[SPREAD_JOURNAL].delete_many({})
    db[ASIDE].delete_many({})
    db[SPREAD].update_one({"_id": "spread"}, {"$set": {"status": "undone", "undone_at": datetime.now(timezone.utc)}})
    return summary


def fingerprint(db) -> dict:
    """{collection: (documents, SHA-256)} of everything a spread or a demo can move, to compare a
    database before and after. Reads only."""
    out = {}
    for name in FINGERPRINTED:
        docs = sorted(db[name].find(), key=lambda d: json_util.dumps(d["_id"]))
        digest = hashlib.sha256()
        for doc in docs:
            if name == "patient_worklist":
                doc = {k: v for k, v in doc.items() if k not in DERIVED}
            digest.update(json_util.dumps(doc, sort_keys=True).encode() + b"\n")
        out[name] = (len(docs), digest.hexdigest())
    return out


# ------------------------------------------------------------ the text
def describe(p: dict) -> str:
    lines = [f"spread for a demo on {p['as_of']} ({(p['as_of'] - p['run']).days} day(s) after the run date "
             f"{p['run']}), demo --count {p['count']}"]
    if p["held"]:
        lines.append(f"BLOCKED: {p['held']} demo patient(s) are set up (hospital: {p['held_in']}); run "
                     "scripts/prepare_demo.py --undo --yes first, with --hospital set to it. The counts below "
                     "leave them out.")
    lines.append(f"dataset patients in batch {p['batch']['from']}: {p['dataset']}; would move {p['movers']}, "
                 f"{p['kept_total']} keep their dates")
    lines.append("")
    lines.append("keep their dates (a patient can have more than one reason):")
    for name, n in p["kept"].items():
        lines.append(f"  {name:<34}{n:>7}")
    if p["no_date"]:
        lines.append(f"  {'no discharge date':<34}{p['no_date']:>7}")
    lines.append("")
    lines.append("bands of those moving: " + ", ".join(
        f"{b or 'unscored'} {n} ({n / p['movers']:.0%})" for b, n in p["bands"].items()) if p["movers"] else
        "bands: nobody moves")
    for name in ("High", "Medium", "Low", "demo"):
        if name in p["groups"]:
            n, low, high = p["groups"][name]
            label = "taken by the demo, until then" if name == "demo" else name
            lines.append(f"  {label:<34}{n:>7}   home {low}-{high} days on the demo day")
    lines.append("")
    lines.append("will move:")
    for key, (n, b_min, b_max, a_min, a_max) in sorted(p["stats"].items()):
        lines.append(f"  {key:<42}{n:>7} rows  {b_min}..{b_max} -> {a_min}..{a_max}")
    lines.append("")
    lines.append(f"set aside: {len(p['alerts'])} alerts nobody acted on, {len(p['notifications'])} notifications")
    lines.append(f"batch date: {p['batch']['from']} -> {p['batch']['to']}"
                 f"{' (already there)' if p['batch']['from'] == p['batch']['to'] else ''}")
    if p["curve"] is not None:
        lines.append(f"projected High-risk trend for {p['hospital']} on {p['as_of']}, the demo prepared on "
                     f"{p['prepared']}: "
                     + (", ".join(f"{c['week_label']}: {c['high_count']}" for c in p["curve"]) or "nobody monitored"))
    return "\n".join(lines)


def describe_applied(marker: dict) -> str:
    return (f"already spread for --as-of {marker.get('as_of')} --count {marker.get('count')} on "
            f"{marker.get('run')}; nothing to do (--batch-date moves the batch date, --undo puts it all back)")


def describe_undo(db) -> str:
    marker = _marker(db)
    status = marker.get("status")
    if status not in ("applying", "applied", "undoing"):
        return f"marker: {status or 'not spread'} - nothing to undo"
    forward = db[SPREAD_JOURNAL].count_documents({"undo": False})
    strays = (db[SPREAD_JOURNAL].count_documents({"undo": True}) if status == "undoing"
              else len(_strays(db, status == "applying")))
    lines = [f"marker: {status} (--as-of {marker.get('as_of')})",
             f"documents to put back: {forward} {'planned' if status == 'applying' else 'that were moved'}, "
             f"{strays} made since",
             f"alerts and notifications to restore: {db[ASIDE].count_documents({})}",
             f"batch date: {marker['batch']['to']} -> {marker['batch']['from']}"]
    if _demo_up(db):
        lines.append(f"BLOCKED: a demo is set up (hospital: {mimic.demo_hospitals(db)}); run "
                     "scripts/prepare_demo.py --undo --yes first, with --hospital set to it")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n\n")[0])
    ap.add_argument("--as-of", type=date.fromisoformat, help="the day the demo is for, YYYY-MM-DD")
    ap.add_argument("--count", type=int, help="the --count prepare_demo.py will be run with (default 500)")
    ap.add_argument("--hospital", default="your-hospital-name")
    ap.add_argument("--yes", action="store_true", help="write; without it, only show what would change")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--undo", action="store_true", help="put every date back")
    what.add_argument("--batch-date", action="store_true", help="only bring the batch date up to today")
    what.add_argument("--fingerprint", action="store_true", help="print a count and hash of each collection")
    a = ap.parse_args()
    if a.count is not None and not 0 <= a.count <= prepare_demo.MAX_COUNT:
        print(f"--count must be between 0 and {prepare_demo.MAX_COUNT}")
        sys.exit(1)
    from dotenv import load_dotenv
    load_dotenv()
    from api.db_utils import get_db_name, get_mongo_client
    from ingestion import scheduler
    name = get_db_name()
    not_ours = {os.environ.get("SHARED_IDENTITY_DB", "shared_identity"), "shared_identity", "glp1_analytics",
                os.environ.get("GLP1_DB")} - {None, ""}
    if name in not_ours:
        print(f"{name} is not the product database; nothing was touched")
        sys.exit(1)
    print(prepare_demo.target_line(name))
    today = scheduler.today()
    spreading = not (a.undo or a.batch_date or a.fingerprint)
    db = get_mongo_client(os.environ.get("MONGO_URI", "mongodb://localhost:27017"))[name]
    view = mimic._ReadOnly(db)
    marker = _marker(view)                             # read before the date is judged
    resuming = spreading and marker.get("status") == "applying"
    if resuming:
        # The stored spread is finished, whatever day it is now: its --as-of may have passed.
        a.as_of = a.as_of or date.fromisoformat(marker["as_of"])
        a.count = marker["count"] if a.count is None else a.count
    elif spreading and (a.as_of is None or not 0 <= (a.as_of - today).days <= MAX_AHEAD):
        print(f"--as-of YYYY-MM-DD is needed, today or up to {MAX_AHEAD} days ahead")
        sys.exit(1)
    a.count = 500 if a.count is None else a.count
    try:
        if a.fingerprint:
            for coll, (n, digest) in fingerprint(view).items():
                print(f"  {coll:<22}{n:>8}  {digest}")
            return
        if not a.yes:
            if a.undo:
                print(describe_undo(view))
            elif a.batch_date:
                rows, old, new = move_batch_date(view, today, write=False)
                print(f"batch date: {old} -> {new} ({rows} worklist rows)")
            else:
                if marker.get("status") == "applied":
                    print(describe_applied(marker))
                elif marker.get("status") == "applying":
                    print(f"a spread for --as-of {marker.get('as_of')} --count {marker.get('count')} stopped "
                          "part-way; --yes finishes it, --undo --yes takes it back")
                elif marker.get("status") == "undoing":
                    print("an undo stopped part-way; --undo --yes finishes it")
                else:
                    print(describe(plan(view, a.hospital, a.as_of, a.count, today)))
                    print("\nnothing written - add --yes to do it.")
                return
            print("\nnothing written - add --yes to do it.")
            return
        if a.batch_date:
            rows, old, new = move_batch_date(db, today)
            print(f"batch date: {old} -> {new} ({rows} rows)")
            return
        if resuming:
            print(f"finishing the spread for --as-of {a.as_of} --count {a.count} that stopped part-way")
        summary = undo(db) if a.undo else apply(db, a.hospital, a.as_of, a.count, today)
    except Refused as why:
        print(f"refused: {why}")
        sys.exit(1)
    for coll, s in sorted(summary.items()):
        note = f"   {s['changed']} changed since, left as they are" if s["changed"] else ""
        print(f"  {coll:<22}{s['at_target']:>7} {'back' if a.undo else 'moved'}{note}")
    print("\ndone")


if __name__ == "__main__":
    main()
