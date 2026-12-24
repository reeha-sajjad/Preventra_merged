#!/usr/bin/env python3
"""
Move the MIMIC patients' dates so the newest discharge falls in May 2026.

The MIMIC data runs 2007-2024, so the demo hospital looked years out of date. This moves
every MIMIC-derived date by the same number of days (models/mimic_calendar.py), which
keeps each interval - stay lengths, the weeks after discharge, the days between stays -
and keeps weekdays. Only the dates move; no score, band, driver or count changes, and
nothing is recomputed.

What moves: the worklist and registry dates of the MIMIC patients, their weekly
readings' dates, the discharge date inside their alert snapshots, the discharge-plan,
check-in and outcome keys that carry a MIMIC discharge date, and the demo's put-back
record (scripts/prepare_demo.py) so a set-up demo resets onto the moved calendar. What
never moves: times that really happened (an alert's created_at, a check-in's `at`, a
patient's own readings), the worklist's batch_date (the load date), and anything on a
patient who is not a MIMIC patient. A demo patient's rows stay where the demo placed
them; only their put-back record moves.

    .venv/bin/python scripts/shift_mimic_dates.py                  # what it would do
    .venv/bin/python scripts/shift_mimic_dates.py --yes            # do it
    .venv/bin/python scripts/shift_mimic_dates.py --undo --yes     # put every date back

"MIMIC patients" means the dataset patients, whose ids are PT-<n> (MIMIC-<n> before
scripts/rename_patient_ids.py); both forms are matched.

Without --yes it only reads: the preview runs through a read-only wrapper. A move
that stops part-way finishes when run again (every write checks the value it expects
first, so nothing moves twice). --undo needs the demo put back first
(scripts/prepare_demo.py --undo --yes).

Writes only to MONGO_DB (never shared_identity / glp1_analytics). Run once: the
standalone Readmissions repo and this one share one database, and a marker in the
`mimic_calendar` collection makes a second run refuse.
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from models import patient_ids  # noqa: E402
from models.mimic_calendar import LATEST_DISCHARGE, SHIFT_DAYS, as_day, shift, unmoved  # noqa: E402
from models.mimic_calendar import SPREAD_IN_PLACE, spread_status  # noqa: E402

CALENDAR = "mimic_calendar"              # the marker: one document, _id "shift"
JOURNAL = "mimic_calendar_journal"       # what was changed, so --undo and a resume know
STATE = "demo_prep"
STRAY_MARGIN = 31                        # days either side of the moved range, for a stray's other dates
MIMIC = {"$regex": patient_ids.MONGO_PATTERN}
NOT_MIMIC = patient_ids.ANY_FORM

# (collection, date fields, which documents, whether a demo patient's rows are left where the demo put them)
TARGETS = (
    ("patient_worklist", ("admit_date", "discharge_date"), {"patient_id": MIMIC}, True),
    ("weekly_monitoring", ("week_date",), {"patient_id": MIMIC, "reported_by": {"$exists": False}}, True),
    ("risk_registry", ("admit_date", "discharge_date", "batch_date"), {"patient_id": MIMIC}, False),
    ("clinical_alerts", ("patient.discharge_date",), {"patient_id": MIMIC}, False),
    ("discharge_plans", ("discharge_date",), {"patient_id": MIMIC}, False),
    ("readmission_outcomes", ("discharge_date", "readmit_date"),
     {"patient_id": MIMIC, "demo": {"$ne": True}}, False),
    ("checkins", ("discharge_date",), {"patient_id": MIMIC, "simulated": {"$ne": True}}, False),
    ("model_inputs", ("discharge_date",), {"patient_id": MIMIC}, False),
)
# The demo's put-back record keeps the original dates; they move with everything else.
STATE_ARRAYS = (("set_aside", "week_date"), ("alerts_aside", "patient.discharge_date"),
                ("rows_before", "admit_date"), ("rows_before", "discharge_date"), ("weeks_before", "week_date"))
# Times that are real events or load dates: shown in the preview, never touched.
REAL_TIMES = {
    "patient_worklist": "batch_date (the load date), summary_refreshed",
    "executive_summary": "batch_date",
    "clinical_alerts": "created_at, updated_at, acknowledged_at, escalated_at, response.responded_at",
    "notifications": "created_at",
    "checkins": "at, week_date (set to the day of the check-in)",
    "weekly_monitoring": "every week a patient reported themselves (reported_by)",
    "followups": "everything, appointment dates included",
    "care_actions / care_team_history / doctors / users": "every *_at time",
    "readmission_outcomes": "recorded_at",
    "model_inputs": "loaded_at",
    "demo_prep": "prepared_at, prepared_local, discharge_date (the demo target), notifications_aside",
}


class Refused(Exception):
    """A reason nothing was written."""


# ------------------------------------------------------------ small helpers
def _get(doc, path):
    for key in path.split("."):
        if not isinstance(doc, dict):
            return None
        doc = doc.get(key)
    return doc


def _set_nested(doc, path, value) -> None:
    *head, last = path.split(".")
    for key in head:
        doc = doc[key]
    doc[last] = value


def _dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


class _ReadOnlyCursor:
    """A find() result that can be iterated and ordered, and nothing else: its `.collection`
    and `.database` would hand back the real thing."""
    __slots__ = ("_raw",)

    def __init__(self, raw):
        self._raw = raw

    def __getattribute__(self, name):
        if name in ("sort", "limit", "skip", "batch_size"):
            call = getattr(object.__getattribute__(self, "_raw"), name)
            return lambda *a, **k: _ReadOnlyCursor(call(*a, **k))
        if _dunder(name):
            return object.__getattribute__(self, name)
        raise PermissionError(f"preview: cursor.{name} is not available")

    def __iter__(self):
        # a generator: iter(raw) would be the raw cursor itself
        yield from object.__getattribute__(self, "_raw")


class _ReadOnlyCollection:
    """The reads a preview needs. No aggregate (a $out / $merge stage writes), and no attribute
    that returns the real collection."""
    ALLOWED = {"find", "find_one", "count_documents", "estimated_document_count", "distinct"}
    __slots__ = ("_raw",)

    def __init__(self, raw):
        self._raw = raw

    def __getattribute__(self, name):
        if name in _ReadOnlyCollection.ALLOWED:
            call = getattr(object.__getattribute__(self, "_raw"), name)
            if name == "find":
                return lambda *a, **k: _ReadOnlyCursor(call(*a, **k))
            return call
        if _dunder(name):
            return object.__getattribute__(self, name)
        raise PermissionError(f"preview: {name} writes")


class _ReadOnly:
    """The database as the preview sees it: reads only, whatever the code asks."""
    __slots__ = ("_raw",)

    def __init__(self, db):
        self._raw = db

    def __getitem__(self, name):
        return _ReadOnlyCollection(object.__getattribute__(self, "_raw")[name])

    def __getattribute__(self, name):
        if name == "list_collection_names":
            raw = object.__getattribute__(self, "_raw")
            return lambda *a, **k: list(raw.list_collection_names(*a, **k))
        if _dunder(name):
            return object.__getattribute__(self, name)
        raise PermissionError(f"preview: {name} writes")


def demo_patients(db) -> set:
    return {str(p) for p in db[STATE].distinct("patient_id", {"kind": {"$ne": "doctor"}}) if p is not None}


def demo_hospitals(db) -> str:
    """The hospitals with a demo set up, named for a refusal."""
    found = db[STATE].distinct("hospital_id", {"kind": {"$ne": "doctor"}})
    return ", ".join(sorted(str(h) for h in found if h)) or "not recorded"


def _fmt(day) -> str:
    return day.isoformat() if day else "-"


def _span(days: list) -> tuple:
    return (min(days), max(days)) if days else (None, None)


# ------------------------------------------------------------ the plan (reads only)
def plan(db, days: int) -> dict:
    demo = demo_patients(db)
    states = list(db[STATE].find({"kind": {"$ne": "doctor"}}))
    came_from = {str(st.get("patient_id")): int(st.get("shift_days") or 0) for st in states}
    plus = _days(days)
    entries, stats, left_alone, held, news = [], {}, {}, {}, []
    for coll, fields, base, leave_demo in TARGETS:
        projection = {**{f: 1 for f in fields}, "patient_id": 1}
        for doc in db[coll].find(base, projection=projection):
            pid = str(doc.get("patient_id"))
            if leave_demo and pid in demo:
                held[coll] = held.get(coll, 0) + 1
                # Put back later, the row will hold its original date on the moved calendar.
                news += [as_day(_get(doc, f)) - _days(came_from[pid]) + plus for f in fields
                         if as_day(_get(doc, f)) is not None]
                continue
            triples, dated = [], False
            for path in fields:
                old = _get(doc, path)
                if unmoved(old):
                    new = shift(old, days)
                    triples.append([path, old, new])
                    news.append(as_day(new))
                    s = stats.setdefault(f"{coll}.{path}", {"count": 0, "before": [], "after": [], "pids": []})
                    s["count"] += 1
                    s["before"].append(as_day(old))
                    s["after"].append(as_day(new))
                    if len(s["pids"]) < 3 and pid not in s["pids"]:
                        s["pids"].append(pid)
                elif as_day(old) is not None:
                    dated = True
            if triples:
                entries.append({"coll": coll, "doc_id": doc["_id"], "pid": pid, "fields": triples})
            elif dated:
                left_alone.setdefault(coll, []).append(doc["_id"])
    for key, s in stats.items():
        s["before_min"], s["before_max"] = _span(s.pop("before"))
        s["after_min"], s["after_max"] = _span(s.pop("after"))

    by_key = {}
    for key, path in STATE_ARRAYS:
        by_key.setdefault(key, []).append(path)
    demo_originals = []
    for st in states:
        fields, counts = [], {}
        sd = st.get("shift_days")
        if sd is not None:
            fields.append(["shift_days", sd, sd - days])
        for key, paths in by_key.items():
            old_list = st.get(key)
            if not old_list:
                continue
            new_list, n = copy.deepcopy(old_list), 0
            for elem in new_list:
                for path in paths:
                    old = _get(elem, path)
                    if unmoved(old):
                        _set_nested(elem, path, shift(old, days))
                        news.append(as_day(_get(elem, path)))
                        n += 1
            if n:
                fields.append([key, old_list, new_list])
                counts[key] = n
        if sd is not None and st.get("scene") != "bulk" and as_day(st.get("discharge_date")):
            demo_originals.append(as_day(st["discharge_date"]) - _days(sd))
        for r in st.get("rows_before") or []:
            if unmoved(r.get("discharge_date")):
                demo_originals.append(as_day(r["discharge_date"]))
        if fields:
            entries.append({"coll": STATE, "doc_id": st["_id"], "pid": str(st.get("patient_id")),
                            "scene": st.get("scene"), "fields": fields, "counts": counts})

    discharges = [as_day(f[1]) for e in entries if e["coll"] in ("patient_worklist", "risk_registry")
                  for f in e["fields"] if f[0] == "discharge_date"] + demo_originals
    latest_before, earliest_before = (max(discharges), min(discharges)) if discharges else (None, None)
    moved_min, moved_max = _span(news)
    return {
        "days": days, "entries": entries, "stats": stats, "left_alone": left_alone, "demo_held": held,
        "counts": {c: sum(1 for e in entries if e["coll"] == c) for c in {e["coll"] for e in entries}},
        "latest_before": latest_before, "earliest_before": earliest_before,
        "latest_after": latest_before + plus if latest_before else None,
        "earliest_after": earliest_before + plus if earliest_before else None,
        "moved_min": moved_min, "moved_max": moved_max,
        "not_mimic_worklist": db["patient_worklist"].count_documents({"patient_id": {"$not": NOT_MIMIC}}),
        "patient_weeks": db["weekly_monitoring"].count_documents({"reported_by": {"$exists": True}}),
    }


def _days(n: int) -> timedelta:
    return timedelta(days=n)


def check(p: dict, today: date) -> list:
    """What is wrong with the plan, in words; [] when it can go ahead."""
    if not p["entries"]:
        return ["nothing to move"]
    problems = []
    latest = p["latest_after"]
    if latest and (latest > LATEST_DISCHARGE or latest < LATEST_DISCHARGE.replace(day=1)):
        problems.append(f"the newest discharge would land on {latest}, not in May 2026; "
                        "SHIFT_DAYS does not fit this data")
    if p["moved_max"] and p["moved_max"] >= today:
        problems.append(f"this would put a date in the future ({p['moved_max']})")
    return problems


# ------------------------------------------------------------ writing
def _refuse_when_spread(db) -> None:
    """scripts/spread_discharges.py works on top of this calendar and is undone before it."""
    if spread_status(db) in SPREAD_IN_PLACE:
        raise Refused("the discharges are spread out: run scripts/spread_discharges.py --undo --yes first")


def _bulk(db, coll: str, ops: list) -> int:
    """Run the updates in chunks; how many found their document in the state they expected."""
    matched = 0
    for i in range(0, len(ops), 1000):
        matched += db[coll].bulk_write(ops[i:i + 1000], ordered=False).matched_count
    return matched


def _write(db, entries: list, back: bool = False) -> dict:
    """Set each field to its new value (or its old one, with `back`), only on a document
    still holding the value expected, so a repeat changes nothing. {collection: (changed, total)}."""
    from pymongo import UpdateOne
    ops = {}
    for e in entries:
        pairs = [(f[0], f[2], f[1]) if back else (f[0], f[1], f[2]) for f in e["fields"]]
        if e["coll"] == STATE:
            guard = {path: frm for path, frm, _ in pairs if path == "shift_days"}
        else:
            guard = {path: frm for path, frm, _ in pairs}
        ops.setdefault(e["coll"], []).append(
            UpdateOne({"_id": e["doc_id"], **guard}, {"$set": {path: to for path, _, to in pairs}}))
    return {coll: (_bulk(db, coll, o), len(o)) for coll, o in ops.items()}


def verify(db, entries: list, back: bool = False) -> dict:
    """{collection: {"at_target": n, "changed": n}}: how many documents hold the value they were
    moved to (or back to), and how many someone has changed since (left as they are). Reads only."""
    out = {}
    by_coll = {}
    for e in entries:
        by_coll.setdefault(e["coll"], []).append(e)
    for coll, es in by_coll.items():
        ok = changed = 0
        for i in range(0, len(es), 1000):
            chunk = es[i:i + 1000]
            roots = {f[0].split(".")[0]: 1 for e in chunk for f in e["fields"]}
            docs = {d["_id"]: d for d in db[coll].find({"_id": {"$in": [e["doc_id"] for e in chunk]}}, roots)}
            for e in chunk:
                doc = docs.get(e["doc_id"]) or {}
                if all(_get(doc, f[0]) == (f[1] if back else f[2]) for f in e["fields"]):
                    ok += 1
                else:
                    changed += 1
        out[coll] = {"at_target": ok, "changed": changed}
    return out


def _journal(db, entries: list, undo: bool) -> None:
    docs = [{**e, "undo": undo} for e in entries]
    for i in range(0, len(docs), 1000):
        db[JOURNAL].insert_many(docs[i:i + 1000])


def _iso(day):
    return day.isoformat() if day else None


def apply(db, days: int = SHIFT_DAYS, today: date = None) -> dict:
    """Move every MIMIC date by `days`. Returns verify()'s summary. The journal is written
    before the first date moves, so a stop part-way is finished by running this again."""
    today = today or date.today()
    _refuse_when_spread(db)
    marker = db[CALENDAR].find_one({"_id": "shift"}) or {}
    status = marker.get("status")
    if status == "applied":
        raise Refused(describe_applied(marker))
    if status == "undoing":
        raise Refused("an undo stopped part-way; run --undo --yes to finish it")
    if status == "applying":
        if marker.get("days") != days:
            raise Refused(f"a move of +{marker.get('days')} days stopped part-way; finish it with the same days")
        entries = list(db[JOURNAL].find({"undo": {"$ne": True}}))
    else:
        p = plan(db, days)
        problems = check(p, today)
        if problems:
            raise Refused("; ".join(problems))
        entries = p["entries"]
        db[JOURNAL].delete_many({})
        _journal(db, entries, False)
        db[CALENDAR].replace_one({"_id": "shift"}, {
            "_id": "shift", "status": "applying", "days": days,
            "latest_before": _iso(p["latest_before"]), "latest_after": _iso(p["latest_after"]),
            "earliest_before": _iso(p["earliest_before"]), "earliest_after": _iso(p["earliest_after"]),
            "moved_min": _iso(p["moved_min"]), "moved_max": _iso(p["moved_max"]),
            "demo_held": p["demo_held"], "left_alone": p["left_alone"], "counts": p["counts"],
            "started_at": datetime.now(timezone.utc), "by": "scripts/shift_mimic_dates.py"}, upsert=True)
        entries = list(db[JOURNAL].find({"undo": {"$ne": True}}))
    _write(db, entries)
    db[CALENDAR].update_one({"_id": "shift"}, {"$set": {"status": "applied", "applied_at": datetime.now(timezone.utc)}})
    return verify(db, entries)


def _strays(db, marker: dict) -> list:
    """Documents that are on the moved calendar but were not moved by this script - made since
    (a demo put back, an outcome recorded): entries that take each one back. Reads only.

    A document is one of these when any of its TARGETS fields lies in moved_min..moved_max.
    The rest of its TARGETS fields then go back with it when they are a date on the moved
    calendar too: not before moved_min - STRAY_MARGIN days and not after moved_max +
    STRAY_MARGIN days. (A discharge on the last moved day has its readmission after
    moved_max, so the range alone would split the pair.) Fields outside TARGETS and times that
    really happened are never looked at; a TARGETS date further out than the margin is left."""
    days = marker["days"]
    low, high = date.fromisoformat(marker["moved_min"]), date.fromisoformat(marker["moved_max"])
    reach_low, reach_high = low - timedelta(days=STRAY_MARGIN), high + timedelta(days=STRAY_MARGIN)
    known = {(e["coll"], e["doc_id"]) for e in db[JOURNAL].find({"undo": {"$ne": True}}, {"coll": 1, "doc_id": 1})}
    for coll, ids in (marker.get("left_alone") or {}).items():
        known.update((coll, i) for i in ids)
    found = []
    for coll, fields, base, _ in TARGETS:
        projection = {**{f: 1 for f in fields}, "patient_id": 1}
        for doc in db[coll].find(base, projection=projection):
            if (coll, doc["_id"]) in known:
                continue
            days_of = {path: as_day(_get(doc, path)) for path in fields}
            if not any(d is not None and low <= d <= high for d in days_of.values()):
                continue
            triples = [[path, _get(doc, path), shift(_get(doc, path), -days)] for path, d in days_of.items()
                       if d is not None and reach_low <= d <= reach_high]
            found.append({"coll": coll, "doc_id": doc["_id"], "pid": str(doc.get("patient_id")), "fields": triples})
    return found


def undo(db, today: date = None) -> dict:
    """Put every moved date back. The demo must be put back first (its rows carry dates on
    whichever calendar they were prepared on)."""
    _refuse_when_spread(db)
    marker = db[CALENDAR].find_one({"_id": "shift"}) or {}
    status = marker.get("status")
    if status not in ("applied", "undoing"):
        raise Refused("nothing to undo")
    if db[STATE].count_documents({"kind": {"$ne": "doctor"}}):
        raise Refused(f"put the demo back first (hospital: {demo_hospitals(db)}): scripts/prepare_demo.py "
                      "--undo --yes, with --hospital set to it; then run this again, and prepare the demo "
                      "afterwards")
    if status == "applied":
        db[JOURNAL].delete_many({"undo": True})
        _journal(db, _strays(db, marker), True)
        db[CALENDAR].update_one({"_id": "shift"}, {"$set": {"status": "undoing"}})
    forward = [e for e in db[JOURNAL].find({"undo": {"$ne": True}}) if e["coll"] != STATE]
    strays = list(db[JOURNAL].find({"undo": True}))
    _write(db, forward, back=True)
    _write(db, strays)
    summary = verify(db, forward, back=True)
    db[JOURNAL].delete_many({})
    db[CALENDAR].update_one({"_id": "shift"}, {"$set": {"status": "undone", "undone_at": datetime.now(timezone.utc)}})
    return summary


# ------------------------------------------------------------ the preview text
def describe(p: dict, marker: dict = None) -> str:
    days = p["days"]
    lines = [f"move +{days} days ({days / 7:g} weeks)"]
    if p["latest_before"]:
        lines.append(f"latest discharge:   {p['latest_before']} -> {p['latest_after']} ({p['latest_after']:%A})")
        lines.append(f"earliest discharge: {p['earliest_before']} -> {p['earliest_after']}")
    status = (marker or {}).get("status")
    lines.append(f"marker: {status or 'not moved yet'}")
    lines.append("")
    lines.append("will move:")
    for key, s in sorted(p["stats"].items()):
        lines.append(f"  {key:<42}{s['count']:>7} rows  {_fmt(s['before_min'])}..{_fmt(s['before_max'])} -> "
                     f"{_fmt(s['after_min'])}..{_fmt(s['after_max'])}   e.g. {', '.join(s['pids'])}")
    for e in p["entries"]:
        if e["coll"] != STATE:
            continue
        shift_row = next((f for f in e["fields"] if f[0] == "shift_days"), None)
        moved = ", ".join(f"{n} {k}" for k, n in e.get("counts", {}).items()) or "no stored dates"
        lines.append(f"  demo_prep {e.get('scene') or '?':<8} {e['pid']:<16} shift_days "
                     f"{shift_row[1] if shift_row else '-'} -> {shift_row[2] if shift_row else '-'}   moved: {moved}")
    lines.append("")
    lines.append("left alone:")
    lines.append(f"  worklist rows of patients who are not MIMIC patients: {p['not_mimic_worklist']}")
    for coll, n in sorted(p["demo_held"].items()):
        lines.append(f"  {coll} rows a demo placed near today: {n}")
    lines.append(f"  weeks a patient reported themselves: {p['patient_weeks']}")
    for coll, ids in sorted(p["left_alone"].items()):
        lines.append(f"  {coll} with a date that is already recent: {len(ids)}")
    lines.append("")
    lines.append("real times, never touched:")
    for coll, what in REAL_TIMES.items():
        lines.append(f"  {coll}: {what}")
    problems = check(p, date.today())
    if problems:
        lines.append("")
        lines.append("PROBLEMS - this would be refused:")
        lines.extend(f"  - {x}" for x in problems)
    return "\n".join(lines)


def describe_applied(marker: dict) -> str:
    """What the no-flag run says once the move is done: the plan would now find nothing left to move."""
    when = marker.get("applied_at")
    return (f"already moved +{marker.get('days')} days on {when.date() if hasattr(when, 'date') else when}; "
            f"latest discharge {marker.get('latest_before')} -> {marker.get('latest_after')}; "
            "nothing to do (--undo puts it back)")


def describe_undo(db) -> str:
    marker = db[CALENDAR].find_one({"_id": "shift"}) or {}
    status = marker.get("status")
    if status not in ("applied", "undoing"):
        return f"marker: {status or 'not moved yet'} - nothing to undo"
    forward = db[JOURNAL].count_documents({"undo": {"$ne": True}, "coll": {"$ne": STATE}})
    strays = db[JOURNAL].count_documents({"undo": True}) if status == "undoing" else len(_strays(db, marker))
    demo = db[STATE].count_documents({"kind": {"$ne": "doctor"}})
    lines = [f"marker: {status} (+{marker['days']} days)",
             f"documents to put back: {forward} that were moved, {strays} made since on the moved calendar"]
    if demo:
        lines.append(f"BLOCKED: {demo} demo patient(s) are set up (hospital: {demo_hospitals(db)}); run "
                     "scripts/prepare_demo.py --undo --yes first, with --hospital set to it")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n\n")[0])
    ap.add_argument("--yes", action="store_true", help="write; without it, only show what would change")
    ap.add_argument("--undo", action="store_true", help="put every moved date back")
    a = ap.parse_args()
    from dotenv import load_dotenv
    load_dotenv()
    from api.db_utils import get_db_name, get_mongo_client
    name = get_db_name()
    not_ours = {os.environ.get("SHARED_IDENTITY_DB", "shared_identity"), "shared_identity", "glp1_analytics",
                os.environ.get("GLP1_DB")} - {None, ""}
    if name in not_ours:
        print(f"{name} is not the product database; nothing was touched")
        sys.exit(1)
    db = get_mongo_client(os.environ.get("MONGO_URI", "mongodb://localhost:27017"))[name]
    print(f"database: {name}")
    today = date.today()
    if not a.yes:
        view = _ReadOnly(db)
        if a.undo:
            print(describe_undo(view))
        else:
            marker = view[CALENDAR].find_one({"_id": "shift"})
            if (marker or {}).get("status") == "applied":
                print(describe_applied(marker))
                return
            print(describe(plan(view, SHIFT_DAYS), marker))
        print("\nnothing written - add --yes to do it.")
        return
    try:
        summary = undo(db, today) if a.undo else apply(db, SHIFT_DAYS, today)
    except Refused as why:
        print(f"refused: {why}")
        sys.exit(1)
    for coll, s in sorted(summary.items()):
        note = f"   {s['changed']} changed since, left as they are" if s["changed"] else ""
        print(f"  {coll:<22}{s['at_target']:>7} {'back' if a.undo else 'moved'}{note}")
    print("\ndone")


if __name__ == "__main__":
    main()
