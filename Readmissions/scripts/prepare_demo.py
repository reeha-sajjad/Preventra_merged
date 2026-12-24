#!/usr/bin/env python3
"""
Get the demo hospital ready for a live demo in one command - and again before
the next one.

The demo patients (records from a de-identified research dataset) went home years ago,
so on their own they never show what lives inside the 30 days after discharge: the
weekly check-in, the "gone quiet" warning, the 30-day outcome. This moves a handful of them to
around today, and changes nothing else:

    checkin   a patient login's record, home 3 days, readings after discharge
              set aside - sign in as that patient and do this week's check-in
    quiet     a Medium/High patient, home 18 days, readings to week 1 and none
              since - "No readings for 11 days since week 1"
    never     a High patient, home 12 days, nothing since discharge
    active    two patients with a month of readings to yesterday - on track
    outcome   a High patient, home 40 days - record whether they came back

The first "active" patient and the "outcome" patient also get four weeks of
simulated mood answers (marked simulated everywhere they show), so the week card,
the forecast and Outcomes -> Mental health have something to show; the check-in
patient answers the mood questions live. The simulated answers never include PHQ-9
item 9 (thoughts of self-harm): a demo never shows a fabricated self-harm answer.

Their old alerts (from the series as it was) are set aside too, so the
clinician inbox shows only what the demo raises. With --doctor, all six are
assigned to that doctor (registered for alerts if they are not yet), so the
red-flag alert and the patients reach the login you present with; --case-manager checks the case manager login you will use. Both
accounts must already be active in the demo hospital - the script says what to
fix in User Management if not, and writes nothing.

Their original dates, doctors, and the readings set aside, are kept in `demo_prep`.
Running it again first puts the last run back - clearing the check-ins,
alerts, follow-ups, checklist ticks and outcomes made on these patients since -
so every demo starts the same, wherever the last one ended. --undo puts it all
back for good. The record is written before anything it covers is changed, so a
run or an --undo that stops part-way is put right by --undo or by running again.

--as-of YYYY-MM-DD sets up for a demo on a later day: the days above are counted
back from that day, and nothing is dated after the day the script runs. Run it at
most 3 days before (a preview may look further ahead).

    .venv/bin/python scripts/prepare_demo.py                  # what it would do
    .venv/bin/python scripts/prepare_demo.py --yes            # do it (before each demo)
    .venv/bin/python scripts/prepare_demo.py --case-manager casemanager@test.com --doctor doctor@test.com --yes
    .venv/bin/python scripts/prepare_demo.py --undo --yes     # put everything back
    .venv/bin/python scripts/prepare_demo.py --as-of 2027-01-19 --count 500         # preview for that day
    .venv/bin/python scripts/prepare_demo.py --as-of 2027-01-19 --count 500 --yes   # the day before it

Default hospital: your-hospital-name (the production demo hospital). Writes to
whichever database MONGO_URI / MONGO_DB point at.

With --count N, N more demo patients move too (up to 500; 200 fills the Outcomes
page): half still inside their 30 days, on track (the last reading under a week old; from
100 live patients up, a few have gone quiet on purpose), and half
past day 30 with a SIMULATED outcome. Each outcome is drawn so that observed lands 18% below
expected (round(expected x 0.82)) - a demo scenario at the published average effect
(Leppin 2014), built into the data, not a result - choosing who comes back by a fixed
score-weighted draw (High mostly readmitted, Low rarely), with at least 11 of each so the
Who comes back panels can show; a readmission falls in week 1, 2 or 3 and always
after a week-1 reading that stays. The patients are spread over risk bands and
conditions, and each outcome is labelled "Recorded by Demo data (simulated)" on the
patient's page; Outcomes says how many are simulated. An alert about a week set
aside goes with it; the rest stay. These ride the same put-back: a re-run or --undo
returns them - so repeat --count N on every run that should keep them. Above 200,
High patients are taken at one even rate (60 days' worth of the weeks the Overview
graph shows) rather than as 30% of the run.

    .venv/bin/python scripts/prepare_demo.py --count 200 --yes   # the six, plus 200 more

The --count patients also get SIMULATED care-team activity, so the Acting on
alerts, Follow-ups and Discharge planning sections have something to count: one or two
clinical alerts for most High patients (fewer for Medium and Low), each routed to the
patient's own doctor and already answered or dismissed; a follow-up request a case
manager finished (booked, not needed or unreachable); and a discharge checklist, mostly
complete. All of these are closed. From 80 live patients up, a few follow-up requests are
also left open (none overdue), so the Follow-ups queue is not empty. Every one is labelled
"Demo data (simulated)" and marked `simulated`, is dated inside the patient's own days and
before the day the script runs (a checklist may be that day), and the closed ones raise no
bell. Outcomes counts them and says how many. Nothing here uses the clock, so a re-run
writes the same records. --undo removes them by the `simulated` mark.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from models import patient_ids  # noqa: E402
from api.risk_history import SPAN_DAYS  # noqa: E402  - the days of discharges the Overview graph counts
from api.roi_model import BASE_EFFECT as DEMO_EFFECT  # noqa: E402  - Leppin 2014 base case
from models.mimic_calendar import spread_status  # noqa: E402

STATE = "demo_prep"
WEEKLY = "weekly_monitoring"
# scene -> (days since discharge, the last week kept: None keeps them all)
SCENES = {"checkin": (3, 0), "quiet": (18, 1), "never": (12, 0), "active": (29, None), "outcome": (40, None)}
ORDER = ("checkin", "quiet", "never", "active", "active", "outcome")
# Simulated mood answers (models/mood_screen.py) for the first patient of each of these
# scenes: week -> answers. Week 4 is PHQ-8 13, up 6 from week 3 (7).
DEMO_MOOD = {1: {"phq_interest": 1, "phq_down": 0, "gad_nervous": 1, "gad_worry": 0},
             2: {"phq_interest": 1, "phq_down": 1, "gad_nervous": 1, "gad_worry": 1},
             3: {"phq_interest": 2, "phq_down": 1, "phq_sleep": 1, "phq_tired": 1, "phq_appetite": 1,
                 "phq_failure": 0, "phq_concentration": 1, "phq_movement": 0, "gad_nervous": 2, "gad_worry": 1},
             4: {"phq_interest": 2, "phq_down": 2, "phq_sleep": 2, "phq_tired": 2, "phq_appetite": 1,
                 "phq_failure": 2, "phq_concentration": 1, "phq_movement": 1, "gad_nervous": 2, "gad_worry": 2}}
MOOD_SCENES = ("active", "outcome")   # the first of each
# What a demo leaves on these patients, cleared when it is put back.
LEFTOVERS = ("checkins", "discharge_plans", "readmission_outcomes", "risk_watch_seen")

# --count: the more patients. Share of each discharge band (the Outcomes page needs all three).
MAX_COUNT = 500
BULK_MIX = (("High", 0.30), ("Medium", 0.35), ("Low", 0.35))
HIGH_CAP_ABOVE = 200          # above this many, High is taken at an even rate instead of its share
MAX_AHEAD = 3                 # --yes: how far before the demo day (--as-of) it may be run
DEMO_BY = {"id": "scripts/prepare_demo.py", "name": "Demo data (simulated)", "role": "script"}
# A patient with any of these is a real person's record: left alone.
KEPT_OUT = ("readmission_outcomes", "checkins", "discharge_plans")
# What marks a record this script made up for --count (outcomes, alerts, follow-ups, checklists).
SIM = {"simulated": True, "demo": True, "simulated_by": DEMO_BY}
_STATED = (f"Demo data: a simulated 30-day outcome. Across the demo patients, readmissions are drawn "
           f"{round(DEMO_EFFECT * 100)}% below what their discharge scores expect - a demo scenario at the "
           f"published average effect (Leppin 2014), built into the data, not a result")
NOTES = {True: f"{_STATED}; the day is chosen at random from week 1 on.",
         False: f"{_STATED}."}
# When the Who comes back floor overrode the quota (_draw_outcomes, raised or lowered), the 18% is not true of the
# run, so it is not claimed.
_ADJUSTED = ("Demo data: a simulated 30-day outcome drawn from this patient's discharge risk score, then adjusted so "
             "the Who comes back panels have at least 11 readmitted and 11 not; it is not a result")
NOTES_ADJUSTED = {True: f"{_ADJUSTED}; the day is chosen at random from week 1 on.",
                  False: f"{_ADJUSTED}."}


def _as_date(value):
    from models.monitoring_rules import _as_date as as_date
    return as_date(value)


def _shift(value, days: int):
    when = _as_date(value)
    return (when + timedelta(days=days)).isoformat() if when else value


def _after(value, days: int, run) -> bool:
    """Would this stored date, moved by `days`, fall after the day the script runs?"""
    when = _as_date(value)
    return bool(when) and when + timedelta(days=days) > run


def _variants(pid):
    from api.access import id_variants
    return id_variants([pid])


def target_line(db_name: str) -> str:
    """Which database a run would touch: its name and host, never the address (it holds the password)."""
    host = _host(os.environ.get("MONGO_URI", "mongodb://localhost:27017"))
    atlas = " - Atlas, the rollback copy, not the live site" if "mongodb.net" in host else ""
    return f"database: {db_name}   host: {host}{atlas}"


# A dotted name, localhost or [IPv6], with a port or not. A single word is not taken for a host: in a
# mistyped address it may be a password.
_HOST = re.compile(r"(?:localhost|[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+\.?|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?")


def _host(uri: str) -> str:
    """The host part of a connection address, or "unknown" when it is not clearly one."""
    found = re.match(r"mongodb(?:\+srv)?://(.*)", uri.strip(), re.S)
    if not found:
        return "unknown"
    body = found[1]
    # An "@" inside an option's value (/?appName=x@y) is not the one that ends the login.
    options = re.search(r"/[\w.-]*\?(?=[^=&@#]+=)", body)
    if options and all("=" in part.split("@", 1)[0] for part in body[options.end():].split("&") if "@" in part):
        body = body[:options.start()]
    host = re.split(r"[/?#]", body.rsplit("@", 1)[-1], maxsplit=1)[0]
    return host if all(_HOST.fullmatch(h) for h in host.split(",")) else "unknown"


# ------------------------------------------------------------ choosing
def choose(db, hospital: str) -> list:
    """[(scene, patient_id)] - the same patients every time for the same data."""
    from api.db_utils import get_latest_batch_date
    batch = get_latest_batch_date(db, "patient_worklist")
    own = {str(o["patient_id"]): o for o in db["care_actions"].find(
        {"hospital_id": hospital}, {"patient_id": 1, "patient_account_id": 1})}
    rows = {str(r["patient_id"]): r for r in db["patient_worklist"].find(
        {"batch_date": batch, "patient_id": {"$in": [p for o in own.values() for p in _variants(o["patient_id"])]}},
        {"_id": 0, "patient_id": 1, "risk_band": 1, "clinical_group": 1, "discharge_date": 1})}
    series = {}
    for doc in db[WEEKLY].find({"patient_id": {"$in": [r["patient_id"] for r in rows.values()]}},
                               {"_id": 0, "patient_id": 1, "week_number": 1, "risk_band": 1, "observed": 1,
                                "discharge_baseline": 1}):
        series.setdefault(str(doc["patient_id"]), {})[int(doc.get("week_number", 0))] = doc
    ready = sorted(p for p in rows if 0 in series.get(p, {}) and _as_date(rows[p].get("discharge_date")))
    taken, picks = set(), []

    def pick(scene, candidates, key=lambda p: p):
        found = sorted((p for p in candidates if p not in taken), key=key)
        if found:
            taken.add(found[0])
            picks.append((scene, found[0]))

    band = lambda p: str(rows[p].get("risk_band") or "").title()  # noqa: E731
    weeks = lambda p: series.get(p, {})  # noqa: E731
    for scene in ORDER:
        if scene == "checkin":
            # A patient login's record; heart failure and High make the best
            # check-in (its own questions), and a discharge weight adds weight.
            pick(scene, [p for p in ready if own.get(p, {}).get("patient_account_id")],
                 key=lambda p: (rows[p].get("clinical_group") != "heart_failure", band(p) != "High",
                                not (weeks(p)[0].get("discharge_baseline") or {}).get("dry_weight_kg"), p))
        elif scene == "quiet":
            pick(scene, [p for p in ready if weeks(p).get(1, {}).get("observed", True) is not False
                         and str(weeks(p).get(1, {}).get("risk_band") or "").title() in ("Medium", "High")])
        elif scene == "never":
            # Nothing heard since a High discharge: week 0 is what the silence rule reads.
            pick(scene, [p for p in ready if str(weeks(p)[0].get("risk_band") or "").title() == "High"])
        elif scene == "outcome":
            pick(scene, [p for p in ready if band(p) == "High"])
        elif scene == "active":
            pick(scene, [p for p in ready if len(weeks(p)) >= 5
                         and all(w.get("observed", True) is not False for w in weeks(p).values())])
    return picks


# ------------------------------------------------------------ the people presenting
def check_staff(db, hospital: str, case_manager: str = None, doctor: str = None) -> list:
    """What is wrong with the logins the demo will use, in words; [] when fine."""
    from api import auth
    problems = []
    for email, role in ((case_manager, "case_manager"), (doctor, "doctor")):
        if not email:
            continue
        user = auth.users(db).find_one({"email": email.strip().lower()})
        if not user:
            problems.append(f"{email}: there is no account with this email.")
        elif user.get("role") != role:
            problems.append(f"{email} is a {user.get('role')} account, not a {role.replace('_', ' ')}.")
        elif user.get("status") != "active":
            problems.append(f"{email} is {user.get('status')}: approve it in User Management.")
        elif user.get("hospital_id") != hospital:
            problems.append(f"{email} is in hospital '{user.get('hospital_id') or 'none'}', not '{hospital}': "
                            f"set their hospital in User Management.")
    if doctor and not problems:
        listed = db["doctors"].find_one({"email": doctor.strip().lower()})
        if listed and (listed.get("hospital_id") != hospital or not listed.get("active", True)):
            problems.append(f"{doctor} is registered for alerts in '{listed.get('hospital_id')}'"
                            f"{'' if listed.get('active', True) else ' (inactive)'}: fix it on the Staff page.")
    return problems


def _demo_doctor(db, hospital: str, email: str) -> str:
    """The registry id of the presenting doctor, registering them if needed
    (as the Staff page's Register would). Recorded so undo can take it away."""
    from api import auth
    email = email.strip().lower()
    listed = db["doctors"].find_one({"email": email})
    if listed and listed.get("registered_by") != "scripts/prepare_demo.py":
        return listed["doctor_id"]
    doctor_id = listed["doctor_id"] if listed else f"DR-demo-{email.split('@')[0]}"[:40]
    # Recorded before they are registered (and again for one an earlier run left unrecorded), so
    # undo can always take them away.
    if not db[STATE].count_documents({"kind": "doctor", "doctor_id": doctor_id}):
        db[STATE].insert_one({"hospital_id": hospital, "kind": "doctor", "doctor_id": doctor_id})
    if not listed:
        user = auth.users(db).find_one({"email": email}, {"name": 1})
        db["doctors"].insert_one({"doctor_id": doctor_id, "name": (user or {}).get("name") or email,
                                  "specialty": "Internal Medicine", "email": email, "clinical_groups": [],
                                  "active": True, "hospital_id": hospital,
                                  "registered_at": datetime.now(timezone.utc),
                                  "registered_by": "scripts/prepare_demo.py"})
    return doctor_id


# ------------------------------------------------------------ doing and undoing
def prepare(db, hospital: str, today=None, write: bool = False, doctor: str = None, run=None) -> list:
    """Move the chosen patients to around today, and with `doctor` (an email)
    give them all to that doctor. `today` is the day the demo is for and `run` the
    day this is run (the same unless --as-of): nothing is dated after `run`.
    Returns the plan: [(scene, patient_id, new discharge date, shift in days)]."""
    from ingestion import scheduler
    today = today or scheduler.today()
    run = run or today
    if write and db[STATE].count_documents({"hospital_id": hospital}):
        undo(db, hospital)
    doctor_id = _demo_doctor(db, hospital, doctor) if (write and doctor) else None
    plan, mooded = [], set()
    for scene, pid in choose(db, hospital):
        days, keep = SCENES[scene]
        row = db["patient_worklist"].find_one({"patient_id": {"$in": _variants(pid)}},
                                              {"discharge_date": 1}, sort=[("batch_date", -1)])
        target = today - timedelta(days=days)
        shift = (target - _as_date(row["discharge_date"])).days
        plan.append((scene, pid, target.isoformat(), shift))
        if not write:
            continue
        ids = _variants(pid)
        rows = list(db["patient_worklist"].find({"patient_id": {"$in": ids}}, {"admit_date": 1, "discharge_date": 1}))
        # The weeks after the scene's last, and any that would be dated after the run.
        set_aside, left = [], []
        for d in db[WEEKLY].find({"patient_id": {"$in": ids}}):
            gone = (keep is not None and int(d.get("week_number", 0)) > keep) or _after(d.get("week_date"), shift, run)
            (set_aside if gone else left).append(d)
        alerts = list(db["clinical_alerts"].find({"patient_id": {"$in": ids}}))
        notes = list(db["notifications"].find({"patient_id": {"$in": ids}}))
        care = db["care_actions"].find_one({"patient_id": {"$in": ids}}, {"assigned_doctor_id": 1}) or {}
        # The put-back record first, complete, so --undo (or running again) puts right a run that
        # stops part-way.
        db[STATE].insert_one({"hospital_id": hospital, "patient_id": pid, "scene": scene, "shift_days": shift,
                              "discharge_date": target.isoformat(),
                              "rows_before": [{"_id": r["_id"],
                                               **{k: r[k] for k in ("admit_date", "discharge_date") if k in r}}
                                              for r in rows],
                              "weeks_before": [{"_id": d["_id"],
                                                **{k: d[k] for k in ("week_date", "mood") if k in d}} for d in left],
                              "set_aside": set_aside, "alerts_aside": alerts, "notifications_aside": notes,
                              **({"doctor_before": care.get("assigned_doctor_id"),
                                  "doctor_absent": "assigned_doctor_id" not in care} if doctor_id else {}),
                              "prepared_at": datetime.now(timezone.utc),
                              # Alerts are stamped on the server's local clock (doctor_service._now).
                              "prepared_local": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
        for name, docs in ((WEEKLY, set_aside), ("clinical_alerts", alerts), ("notifications", notes)):
            if docs:
                db[name].delete_many({"_id": {"$in": [d["_id"] for d in docs]}})
        for r in rows:
            dates = {k: _shift(r[k], shift) for k in ("admit_date", "discharge_date") if k in r}
            if dates:
                db["patient_worklist"].update_one({"_id": r["_id"]}, {"$set": dates})
        for d in left:
            if "week_date" in d:
                db[WEEKLY].update_one({"_id": d["_id"]}, {"$set": {"week_date": _shift(d["week_date"], shift)}})
        if scene in MOOD_SCENES and scene not in mooded:
            _add_mood(db, hospital, pid, target, run)
            mooded.add(scene)
        if doctor_id:
            db["care_actions"].update_one({"patient_id": {"$in": ids}},
                                          {"$set": {"assigned_doctor_id": doctor_id}})
    if write:
        _refresh(db, [p for _, p, _, _ in plan], today)
    return plan


def _add_mood(db, hospital: str, pid: str, target, run) -> None:
    """Simulated mood answers on the weeks this patient has, with check-in records
    for Outcomes -> Mental health (labelled simulated, never counted as check-ins sent).
    No alert is raised: the demo's alerts come from what the presenter does."""
    from models.mood_screen import assess
    history = []
    for doc in db[WEEKLY].find({"patient_id": {"$in": _variants(pid)}, "week_number": {"$in": list(DEMO_MOOD)},
                                "observed": {"$ne": False}}).sort("week_number", 1):
        n = int(doc["week_number"])
        mood = assess(DEMO_MOOD[n], history, n, (doc.get("monitoring") or {}).get("adherence_pct"), simulated=True)
        history.append(mood)
        db[WEEKLY].update_one({"_id": doc["_id"]}, {"$set": {"mood": mood}})
        day = _as_date(doc.get("week_date"))
        if day is None:
            continue
        db["checkins"].insert_one({
            "patient_id": str(pid), "discharge_date": target.isoformat(), "week_number": n,
            # Midday, or the start of the day for one taken on the day of the run: never ahead of the clock.
            "week_date": day.isoformat(), "at": _utc(day, 0 if day == run else 12),
            "by_role": "patient", "by_user": "scripts/prepare_demo.py", "answered": [], "mood": mood,
            "red_flags": [], "hospital_id": hospital, "simulated": True})


def undo(db, hospital: str) -> list:
    """Put back every patient the last run moved, and clear what the demo left. Every step sets
    the value it was (or deletes) and the put-back records go last, so it can be repeated after
    a stop part-way."""
    done, back = [], []
    for st in list(db[STATE].find({"hospital_id": hospital, "kind": {"$ne": "doctor"}, "scene": {"$ne": "bulk"}})):
        pid, ids = st["patient_id"], _variants(st["patient_id"])
        if "weeks_before" not in st:
            st = _originals(db, st)
        since, since_local = st["prepared_at"], st.get("prepared_local", "9999")
        db[WEEKLY].delete_many({"patient_id": {"$in": ids}, "reported_by": {"$exists": True}})
        db[WEEKLY].update_many({"patient_id": {"$in": ids}, "mood.simulated": True}, {"$unset": {"mood": ""}})
        for name in LEFTOVERS:
            db[name].delete_many({"patient_id": {"$in": ids}})
        for name in ("clinical_alerts", "notifications"):
            db[name].delete_many({"patient_id": {"$in": ids}, "created_at": {"$gte": since_local}})
        db["followups"].delete_many({"patient_id": {"$in": ids}, "requested_at": {"$gte": since}})
        _as_they_were(db, [st])
        if "doctor_before" in st:
            db["care_actions"].update_one({"patient_id": {"$in": ids}},
                                          {"$unset": {"assigned_doctor_id": ""}} if st.get("doctor_absent") else
                                          {"$set": {"assigned_doctor_id": st["doctor_before"]}})
        done.append(pid)
        back.append(st["_id"])
    _refresh(db, done)              # the scenes are back for good, whatever happens to the rest
    if back:
        db[STATE].delete_many({"_id": {"$in": back}})
    done += _undo_bulk(db, hospital)
    # A doctor the script registered goes again, unless someone has since
    # given them a patient of their own.
    for st in list(db[STATE].find({"hospital_id": hospital, "kind": "doctor"})):
        if not db["care_actions"].count_documents({"assigned_doctor_id": st["doctor_id"]}):
            db["doctors"].delete_one({"doctor_id": st["doctor_id"], "registered_by": "scripts/prepare_demo.py"})
        db[STATE].delete_one({"_id": st["_id"]})
    return done


def _originals(db, st: dict) -> dict:
    """A record written before the original dates were kept in it (no rows_before, weeks_before):
    work them out from the days moved and keep them in it, before anything else is written, so
    this undo can be repeated too. An older undo that stopped part-way has already put some back:
    those are not moved a second time."""
    ids, shift = _variants(st["patient_id"]), int(st["shift_days"])
    target = _as_date(st.get("discharge_date"))
    origin = target - timedelta(days=shift) if target else None
    rows = list(db["patient_worklist"].find({"patient_id": {"$in": ids}}, {"admit_date": 1, "discharge_date": 1}))
    part_back = bool(shift and origin) and any(_as_date(r.get("discharge_date")) == origin for r in rows)

    def back(value, week: int = 0):
        day = _as_date(value)
        if day is None or (part_back and abs((day - origin).days - 7 * week) <= abs((day - target).days - 7 * week)):
            return value
        return _shift(value, -shift)

    aside = {d["_id"] for d in st.get("set_aside") or []}
    kept = {"rows_before": [], "weeks_before": []}
    for r in rows:
        whole = part_back and back(r.get("discharge_date")) == r.get("discharge_date")     # this row is already back
        kept["rows_before"].append({"_id": r["_id"], **{k: r[k] if whole else back(r[k])
                                                        for k in ("admit_date", "discharge_date") if k in r}})
    for w in db[WEEKLY].find({"patient_id": {"$in": ids}, "reported_by": {"$exists": False}},
                             {"week_date": 1, "week_number": 1}):
        if w["_id"] not in aside and "week_date" in w:
            kept["weeks_before"].append({"_id": w["_id"],
                                         "week_date": back(w["week_date"], int(w.get("week_number", 0)))})
    db[STATE].update_one({"_id": st["_id"]}, {"$set": kept})
    return {**st, **kept}


def _as_they_were(db, states: list) -> None:
    """The dates these put-back records hold, and the weeks, alerts and notifications they set
    aside, written back. Batched; each sets a whole value by id, so it can be repeated."""
    from pymongo import ReplaceOne, UpdateOne
    for name, key in (("patient_worklist", "rows_before"), (WEEKLY, "weeks_before")):
        ops = [UpdateOne({"_id": r["_id"]}, {"$set": {k: v for k, v in r.items() if k != "_id"}})
               for st in states for r in st.get(key) or [] if len(r) > 1]
        for i in range(0, len(ops), 1000):
            db[name].bulk_write(ops[i:i + 1000], ordered=False)
    for name, key in ((WEEKLY, "set_aside"), ("clinical_alerts", "alerts_aside"),
                      ("notifications", "notifications_aside")):
        ops = [ReplaceOne({"_id": d["_id"]}, d, upsert=True) for st in states for d in st.get(key) or []]
        for i in range(0, len(ops), 1000):
            db[name].bulk_write(ops[i:i + 1000], ordered=False)


def _refresh(db, pids: list, today=None) -> None:
    from api.db_utils import get_latest_batch_date
    from api.worklist_summary import refresh
    batch = get_latest_batch_date(db, "patient_worklist")
    if pids and batch:
        refresh(db, batch, pids, today)


# ------------------------------------------------------------ the more patients (--count)
def _rank(pid, salt: str = "bulk") -> str:
    """A fixed shuffle: the same patients in the same order every run (never hash(), which varies)."""
    return hashlib.sha256(f"{salt}:{patient_ids.hash_key(pid)}".encode()).hexdigest()


def _uniform(pid, salt: str) -> float:
    return int(_rank(pid, salt)[:12], 16) / 16 ** 12


def _readmit_day(pid) -> tuple:
    """(week, day) a readmitted patient came back: week 1-3, day 8-27 - after that
    week's reading (day 7 x week), which stays, and inside the 30 days."""
    week = 1 + int(_rank(pid, "week"), 16) % 3
    return week, 7 * week + 1 + int(_rank(pid, "day"), 16) % 6


def _quiet(weeks: dict, days: int, lag: int = 1) -> bool:
    """Would a patient home `days` days, with readings only up to the last whole week, look gone quiet:
    that last week was no reading, or it is more than the calendar allows ago. `lag` is the least
    age of a reading: the days from the run to the demo day, and at least 1."""
    from models.monitoring_rules import CONTACT_DUE_DAYS
    offset, observed = weeks[max(w for w in weeks if w <= (days - lag) // 7)][:2]
    return not observed or days - offset > CONTACT_DUE_DAYS


def _draw_outcomes(past: list) -> dict:
    """Sets `readmitted` on each patient (a dict) past their 30 days, so that observed lands on exactly
    round(expected x (1 - DEMO_EFFECT)) - the same figure every run. Who comes back is a fixed
    score-weighted sample (each patient's key is a fixed uniform draw raised to 1 / score): High
    mostly, Low rarely, a score of 0 last. The Who comes back panels need MIN_GROUP of each, so with
    room for that (twice MIN_GROUP patients) the number readmitted is held between MIN_GROUP and
    all but MIN_GROUP - the floor wins over the quota. Returns what was drawn."""
    from api import outcomes
    expected = sum(e["score"] for e in past) / 100
    quota = max(0, min(len(past), round(expected * (1 - DEMO_EFFECT))))
    ranked = sorted(past, key=lambda e: (e["score"] <= 0,
                                         -(_uniform(e["patient_id"], "outcome") ** (1 / max(e["score"], 0.01))),
                                         _rank(e["patient_id"])))
    target, floor, need = quota, None, outcomes.MIN_GROUP
    if len(past) >= 2 * need:
        target = min(max(quota, need), len(past) - need)
        floor = "raised" if target > quota else "lowered" if target < quota else None
    for place, e in enumerate(ranked):
        e["readmitted"] = place < target
    return {"expected": round(expected, 1), "quota": quota, "readmitted": target, "floor": floor}


def choose_bulk(db, hospital: str, count: int, taken, today, run=None) -> tuple:
    """(plan, report): `count` more dataset patients (PT-...) of this hospital, spread over risk
    bands and conditions, the same ones every time. Half live (inside the 30 days, home
    1-30 days), half past day 30 (home 31-60) with a drawn outcome. Plan entries are
    dicts. A patient with a login, a caretaker, a care-team record or a reading of their
    own is left alone, and so is one with no week-1 reading (a readmission needs a
    reading before it to be compared). With `run` before `today` (--as-of), nothing is
    dated after `run`: live patients are home at least that many days, and the others'
    30 days are already over on it. Reads only."""
    from api.db_utils import get_latest_batch_date
    from models.monitoring_rules import CONTACT_WATCH_BANDS
    ahead = (today - (run or today)).days
    lag = max(1, ahead)
    report = {"asked": count, "found": 0, "linked": 0, "kept_out": 0, "no_week1": 0, "draw": None,
              "activity": None, "by_band": {}, "by_group": {}}
    batch = get_latest_batch_date(db, "patient_worklist")
    if count <= 0 or not batch:
        return [], report
    pids, linked = set(), 0
    for o in db["care_actions"].find({"hospital_id": hospital},
                                     {"patient_id": 1, "patient_account_id": 1, "caretaker_ids": 1}):
        pid = str(o["patient_id"])
        if not patient_ids.is_dataset_id(pid) or pid in taken:
            continue
        if o.get("patient_account_id") or o.get("caretaker_ids"):
            linked += 1
        else:
            pids.add(pid)
    pids = sorted(pids)
    report["linked"] = linked
    # Patients this script already moved: their dates, and the weeks it set aside, as they were.
    prepared = {str(s["patient_id"]): s for s in db[STATE].find(
        {"hospital_id": hospital, "kind": {"$ne": "doctor"}, "patient_id": {"$in": pids}})}
    busy = set()
    for name in KEPT_OUT:
        busy.update(str(p) for p in db[name].distinct("patient_id", {"patient_id": {"$in": pids}}))
    busy.update(str(p) for p in db[WEEKLY].distinct(
        "patient_id", {"patient_id": {"$in": pids}, "reported_by": {"$exists": True}}))
    busy -= set(prepared)
    rows = {str(r["patient_id"]): r for r in db["patient_worklist"].find(
        {"batch_date": batch, "patient_id": {"$in": pids}},
        {"_id": 0, "patient_id": 1, "risk_band": 1, "risk_score": 1, "clinical_group": 1, "clinical_groups": 1,
         "discharge_date": 1})}
    # Each patient's weeks 0-4 as {week: (days after the original discharge, whether it was a reading, band)}.
    weeks: dict = {}
    for w in db[WEEKLY].find({"patient_id": {"$in": pids}, "week_number": {"$in": list(range(5))}},
                             {"_id": 0, "patient_id": 1, "week_number": 1, "observed": 1, "week_date": 1,
                              "reported_by": 1, "risk_band": 1}):
        pid, row = str(w["patient_id"]), rows.get(str(w["patient_id"]))
        start = _as_date(row.get("discharge_date")) if row else None
        if start and not w.get("reported_by") and _as_date(w.get("week_date")):
            weeks.setdefault(pid, {})[int(w["week_number"])] = (
                (_as_date(w["week_date"]) - start).days, w.get("observed", True) is not False, w.get("risk_band"))
    for pid, st in prepared.items():             # the weeks it set aside still have their original dates
        start = _as_date(rows[pid].get("discharge_date")) if pid in rows else None
        for w in st.get("set_aside") or []:
            if start and 0 <= int(w.get("week_number", -1)) <= 4 and not w.get("reported_by") \
                    and _as_date(w.get("week_date")):
                original = start - timedelta(days=int(st.get("shift_days") or 0))
                weeks.setdefault(pid, {}).setdefault(int(w["week_number"]), (
                    (_as_date(w["week_date"]) - original).days, w.get("observed", True) is not False,
                    w.get("risk_band")))
    pool = []
    for pid in pids:
        if pid in busy:
            report["kept_out"] += 1
            continue
        seen, row = weeks.get(pid, {}), rows.get(pid)
        # Week 1 is a reading, taken in the first week home: a readmission after it has something to compare.
        if row and _as_date(row.get("discharge_date")) and 0 in seen and 1 in seen and seen[1][1] \
                and 1 <= seen[1][0] <= 7:
            pool.append(pid)
        else:
            report["no_week1"] += 1
    pool.sort(key=_rank)
    report["found"] = len(pool)
    band = {p: str(rows[p].get("risk_band") or "").title() for p in pool}
    group = {p: str(rows[p].get("clinical_group") or "general") for p in pool}
    groups = {p: [g for g in (rows[p].get("clinical_groups") or [rows[p].get("clinical_group")])
                  if g and g != "general"] for p in pool}

    quotas = {name: round(count * share) for name, share in BULK_MIX}
    capped = count > HIGH_CAP_ABOVE
    if capped:
        # High is scarce: its share of a large run would be nearly all of them, sent home inside 60
        # days, and the Overview graph would jump. Instead their discharges come at one even rate over
        # the weeks that graph shows (scripts/spread_discharges.py places the rest), so these patients
        # take 60 days' worth and Low takes the places freed.
        quotas["High"] = min(quotas["High"], round(sum(1 for p in pool if band[p] == "High") * 60 / SPAN_DAYS))
        quotas["Low"] = count - quotas["High"] - quotas["Medium"]

    # Each band its share, taking turns between that band's conditions.
    picked = []
    for name, _ in BULK_MIX:
        lists = {}
        for p in pool:
            if band[p] == name:
                lists.setdefault(group[p], []).append(p)
        queues, quota, got = [lists[g] for g in sorted(lists)], quotas[name], 0
        while got < quota and any(queues):
            for q in queues:
                if q and got < quota:
                    picked.append(q.pop(0))
                    got += 1
    chosen = set(picked)
    # A band ran short: whoever is next, and under the cap High only when nobody else is left.
    picked += sorted((p for p in pool if p not in chosen), key=lambda p: capped and band[p] == "High")
    picked = picked[:count]
    order = {name: i for i, (name, _) in enumerate(BULK_MIX)}
    picked.sort(key=lambda p: (order.get(band[p], len(order)), group[p], _rank(p)))

    plan = []
    for half, live, first, last in ((picked[0::2], True, lag, 30), (picked[1::2], False, 31 + ahead, 60)):
        half = sorted(half, key=lambda p: _rank(p, "days"))
        for j, pid in enumerate(half):
            days = first + (j * (last - first + 1)) // len(half)
            quiet = False
            if live:                            # still being monitored: not shown as gone quiet
                near = sorted(range(first, last + 1), key=lambda d: (abs(d - days), d))
                days = next((d for d in near if not _quiet(weeks[pid], d, lag)), days)
                quiet = _quiet(weeks[pid], days, lag)
            target = today - timedelta(days=days)
            shift = (target - _as_date(rows[pid]["discharge_date"])).days
            if pid in prepared:                              # the date as it was before this script moved it
                shift += int(prepared[pid].get("shift_days") or 0)
            plan.append({"patient_id": pid, "band": band[pid], "group": group[pid], "groups": groups[pid],
                         "score": float(rows[pid].get("risk_score") or 0), "days": days, "target": target,
                         "shift": shift, "live": live, "quiet": quiet, "readmitted": None, "keep": (days - lag) // 7,
                         "readmit_date": None})
    # A few have gone quiet on purpose, so the call list is not empty: readings stop at a Medium or
    # High week k, 10 to 17 days before the demo day - more than contact_gap allows on that day, and
    # on the day of the run.
    still = [e for e in plan if e["live"]]
    wanted = min(6, len(still) // 50)
    for e in sorted(still, key=lambda e: _rank(e["patient_id"], "quiet")):
        if not wanted:
            break
        seen, k = weeks[e["patient_id"]], (e["days"] - 10 - lag) // 7
        if k >= 1 and k in seen and seen[k][1] and seen[k][2] in CONTACT_WATCH_BANDS and e["days"] - seen[k][0] <= 17:
            e["keep"], e["quiet"] = k, True
            wanted -= 1
    past = [e for e in plan if not e["live"]]
    report["draw"] = _draw_outcomes(past)
    for e in past:
        if e["readmitted"]:
            week, day = _readmit_day(e["patient_id"])
            e["keep"], e["readmit_date"] = week, e["target"] + timedelta(days=day)
        else:
            e["keep"] = None
    for e in plan:
        report["by_band"][e["band"]] = report["by_band"].get(e["band"], 0) + 1
        report["by_group"][e["group"]] = report["by_group"].get(e["group"], 0) + 1
    return plan, report


# ------------------------------------------------------------ simulated care-team activity (--count)
# Records labelled "Demo data (simulated)", so the Outcomes page's alert, follow-up and discharge
# planning sections have something to count. Nothing here reads the clock: every time comes from a
# patient's own discharge date, the run date and a fixed hash of their id, so a re-run writes the same
# records. Every event ends on or before the day before the run (a checklist may be dated that day).
# Alerts and finished follow-ups are closed, so no bell rings for them; only _sim_open_followups
# leaves a few requests waiting.
def _pick(pid, salt: str, low: int, high: int) -> int:
    """A fixed whole number from low to high, the same for the same patient and salt."""
    return low + int(_rank(pid, salt)[:12], 16) % (high - low + 1)


def _utc(day, hour: int = 9):
    return datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)


def _stamp(at) -> str:
    """The server's local-clock format for alert times (doctor_service._now)."""
    return at.strftime("%Y-%m-%d %H:%M:%S")


def _sim_alerts(plan: list, today, doctors: dict) -> list:
    """Clinical alerts raised in a patient's weeks 1 and 2, already acknowledged and then answered (85%)
    or dismissed. `doctors` is {patient_id: (doctor_id, doctor_name)}. week_number stays None so the
    nightly forecast, which matches alerts by (patient, week), never meets one of these."""
    from models.monitoring_rules import MONITORING_DAYS
    last = today - timedelta(days=1)
    out = []
    for e in plan:
        pid = e["patient_id"]
        if e["band"] == "High":
            wanted = 1 + (_uniform(pid, "alert2") < 0.5)
        else:
            wanted = int(_uniform(pid, "alert") < (0.5 if e["band"] == "Medium" else 0.15))
        doctor_id, doctor_name = doctors.get(pid, (None, None))
        for k in range(wanted):
            raised = 7 * (k + 1) + 1                                       # day 8, then day 15
            came = (e["readmit_date"] - e["target"]).days if e["readmit_date"] else None
            if raised > MONITORING_DAYS or (came is not None and raised >= came):
                continue
            created = (datetime.combine(e["target"] + timedelta(days=raised), datetime.min.time())
                       + timedelta(hours=9, minutes=_pick(pid, f"alert-min{k}", 0, 479)))
            acked = created + timedelta(hours=_pick(pid, f"alert-ack{k}", 1, 10))
            answered = _uniform(pid, f"alert-status{k}") < 0.85
            closed = acked + timedelta(hours=_pick(pid, f"alert-close{k}", 1, 24 if answered else 6))
            if closed.date() > last or (e["readmit_date"] and closed.date() >= e["readmit_date"]):
                continue                                  # not after today, and answered before they came back
            severity = "critical" if _uniform(pid, f"alert-sev{k}") < 0.2 else "high"
            doc = {
                "alert_id": f"AL-demo-{_rank(pid, f'alert{k}')[:12]}", "patient_id": pid, "week_number": None,
                "created_at": _stamp(created), "severity": severity,
                "status": "responded" if answered else "dismissed",
                "doctor_id": doctor_id, "doctor_name": doctor_name, "routing_reason": DEMO_BY["name"],
                "forecast": {"severity": severity, "current_score": e["score"], "current_band": e["band"],
                             "projected_score": e["score"], "projected_band": e["band"],
                             "velocity_per_week": 0, "acceleration": 0, "horizon_weeks": 2, "triggers": [],
                             "recommended_review_by": "within 48 hours", "clinical_group": e["group"],
                             "as_of_week": None},
                "patient": {"group_label": None, "clinical_group": e["group"], "current_score": e["score"],
                            "current_band": e["band"], "discharge_date": e["target"].isoformat()},
                "acknowledged_at": _stamp(acked), "acknowledged_by": doctor_id, "acknowledged_by_account": DEMO_BY,
                "response": None, **SIM}
            if answered:
                doc["response"] = {
                    "doctor_id": doctor_id, "doctor_name": DEMO_BY["name"], "specialty": None,
                    "answered_by": DEMO_BY["name"], "answered_as": "doctor", "responder": DEMO_BY,
                    "recommendation": "Demo data (simulated): telephoned the patient; plan unchanged.",
                    "actions": ["contact_patient"], "action_labels": ["Telephone the patient"],
                    "urgency": "routine", "responded_at": _stamp(closed)}
            else:
                doc.update(dismissed_at=_stamp(closed), dismissed_by=doctor_id, dismissed_by_account=DEMO_BY,
                           dismissal_reason=DEMO_BY["name"])
            out.append(doc)
    return out


def _sim_followups(plan: list, hospital: str, today) -> list:
    """A follow-up request a case manager finished: asked for 2-9 days after discharge, then booked
    (65%), no longer needed (20%) or unreachable after three tries on three days (15%). It has no
    appointment and no reason, and is not `active_patient`: nothing is left open."""
    last = today - timedelta(days=1)
    chance = {"High": 0.9, "Medium": 0.6, "Low": 0.25}
    out = []
    for e in plan:
        pid = e["patient_id"]
        if _uniform(pid, "fu") >= chance.get(e["band"], 0):
            continue
        asked = e["target"] + timedelta(days=_pick(pid, "fu-asked", 2, 9))
        draw = _uniform(pid, "fu-outcome")
        outcome = "booked" if draw < 0.65 else "not_needed" if draw < 0.85 else "unreachable"
        wait = {"booked": _pick(pid, "fu-wait", 1, 3), "not_needed": _pick(pid, "fu-wait", 0, 2),
                "unreachable": 3}[outcome]
        finished = asked + timedelta(days=wait)
        if finished > last or (e["readmit_date"] and finished >= e["readmit_date"]):
            continue
        requested_at = _utc(asked, 10)
        urgency = "urgent" if e["band"] == "High" else "routine"
        history = [{"action": "requested", "by": DEMO_BY, "at": requested_at, "urgency": urgency,
                    "source": "demo"},
                   {"action": "taken", "by": DEMO_BY, "at": requested_at}]
        tries = []
        if outcome == "unreachable":
            for n in range(3):
                at = _utc(asked + timedelta(days=n), 15)
                tries.append({"result": "no_answer", "note": "", "by": DEMO_BY, "at": at})
                history.append({"action": "try", "by": DEMO_BY, "at": at, "result": "no_answer",
                                "try_number": n + 1})
        done_at = _utc(finished, 14)
        history.append({"action": "done", "by": DEMO_BY, "at": done_at, "outcome": outcome})
        out.append({
            "patient_id": pid, "hospital_id": hospital, "status": "done", "urgency": urgency,
            "note": DEMO_BY["name"], "requested_by": DEMO_BY, "requested_at": requested_at, "notes": [],
            "source": "demo", "alert_id": None, "risk_at_request": e["score"], "taken_by": DEMO_BY,
            "taken_at": requested_at, **({"tries": tries} if tries else {}), "outcome": outcome,
            "outcome_note": DEMO_BY["name"], "done_by": DEMO_BY, "done_at": done_at, "history": history, **SIM})
    return out


def _sim_open_followups(plan: list, hospital: str, run, busy) -> list:
    """A few follow-up requests still waiting, shaped as followups._insert writes them, for live High
    or Medium patients home at least 6 days on the run date. `busy` patients are left out: a patient
    has one unfinished request at a time (the unique index on active_patient)."""
    live = [e for e in plan if e["live"]]
    if not live:
        return []
    ahead = (live[0]["target"] + timedelta(days=live[0]["days"]) - run).days
    ready = sorted((e for e in live if e["band"] in ("High", "Medium") and e["days"] >= 6 + ahead
                    and e["patient_id"] not in busy), key=lambda e: _rank(e["patient_id"], "fu-open"))
    out = []
    for e in ready[:min(6, len(live) // 40)]:
        pid = e["patient_id"]
        # 1-4 days before the run, and fewer when that would be overdue (followups.OVERDUE_DAYS)
        # by the demo day.
        at = _utc(run - timedelta(days=_pick(pid, "fu-open-ago", 1, max(1, min(4, 6 - ahead)))), 10)
        urgency = "urgent" if e["band"] == "High" else "routine"
        out.append({
            "patient_id": pid, "active_patient": pid, "hospital_id": hospital, "status": "open",
            "urgency": urgency, "note": DEMO_BY["name"], "requested_by": DEMO_BY, "requested_at": at,
            "notes": [], "source": "demo", "alert_id": None, "risk_at_request": e["score"],
            "history": [{"action": "requested", "by": DEMO_BY, "at": at, "urgency": urgency, "source": "demo"}],
            **SIM})
    return out


def _sim_plans(plan: list, hospital: str, run) -> tuple:
    """One discharge checklist per patient, written on their discharge day: social needs asked of 80%,
    and every item ticked except now and then one (the teach-back, else the booked follow-up), so most
    plans read complete (all but the ones with no social answers: that item ticks itself from them).
    Returns (checklists, how many are complete)."""
    from api import discharge_plan
    # question -> (the answer that is a need, the other answer, chance of the need)
    asked = {"lives_alone": ("yes", "no", 0.25), "help_at_home": ("no", "yes", 0.15),
             "transport": ("no", "yes", 0.15), "medicine_cost": ("no", "yes", 0.10),
             "food": ("no", "yes", 0.05), "housing": ("unstable", "stable", 0.05)}
    out, complete = [], 0
    for e in plan:
        pid, day = e["patient_id"], e["target"]
        social = {}
        if _uniform(pid, "social") < 0.8:
            social = {key: need if _uniform(pid, f"social-{key}") < chance else other
                      for key, (need, other, chance) in asked.items()}
        keys = [k for k in discharge_plan.items_for(e["group"], e["band"], social)
                if k not in discharge_plan.AUTOMATIC_ONLY]
        gap = None
        if _uniform(pid, "plan-gap") < 0.25:
            gap = "teach_back" if "teach_back" in keys else "followup_booked"
        at = _utc(day, 0 if day == run else 9)
        doc = {"patient_id": pid, "discharge_date": day.isoformat(), "hospital_id": hospital,
               "checklist": {k: {"done": True, "by": DEMO_BY, "at": at} for k in keys if k != gap},
               "created_at": at, "updated_at": at, **SIM}
        if social:
            doc.update(social=social, social_by=DEMO_BY, social_at=at)
        complete += bool(social) and gap is None
        out.append(doc)
    return out, complete


def _sim_activity(db, plan: list, hospital: str, run) -> tuple:
    """(alerts, followups, plans, counts) for the --count patients, built from the plan alone, so a
    preview reports the counts a real run would write."""
    from api.access import id_variants
    pids = [e["patient_id"] for e in plan]
    owner = {str(o["patient_id"]): o.get("assigned_doctor_id") for o in db["care_actions"].find(
        {"patient_id": {"$in": id_variants(pids)}}, {"patient_id": 1, "assigned_doctor_id": 1})}
    names = {d["doctor_id"]: d.get("name") for d in db["doctors"].find({}, {"doctor_id": 1, "name": 1})}
    doctors = {pid: (owner.get(pid), names.get(owner.get(pid))) for pid in pids}
    alerts, followups = _sim_alerts(plan, run, doctors), _sim_followups(plan, hospital, run)
    plans, complete = _sim_plans(plan, hospital, run)
    # A request someone really has open; the simulated ones of a demo still set up go with its undo.
    busy = {f["patient_id"] for f in followups} | {str(f["active_patient"]) for f in db["followups"].find(
        {"active_patient": {"$in": id_variants(pids)}, "simulated": {"$ne": True}}, {"active_patient": 1})}
    waiting = _sim_open_followups(plan, hospital, run, busy)
    counts = {"alerts": len(alerts), "answered": sum(1 for a in alerts if a["status"] == "responded"),
              "dismissed": sum(1 for a in alerts if a["status"] == "dismissed"),
              "followups": len(followups),
              "by_outcome": {k: sum(1 for f in followups if f["outcome"] == k)
                             for k in ("booked", "unreachable", "not_needed")},
              "open": len(waiting), "plans": len(plans), "complete": complete}
    return alerts, followups + waiting, plans, counts


def existing_outcomes(db, hospital: str) -> int:
    """Known 30-day outcomes in this hospital that are not demo data: they join the Outcomes panels too."""
    return (db["readmission_outcomes"].count_documents({"hospital_id": hospital, "demo": {"$ne": True}})
            + db["ingest_stays"].count_documents({"hospital_id": hospital, "readmitted_30d": {"$ne": None}}))


def forecast_panels(plan: list, existing: int = 0) -> dict:
    """What the three Who comes back panels will show, from the plan alone (exact for the
    demo patients; `existing` other outcomes may change it). Same keys as panel_check."""
    from api import outcomes
    from models.icd_groups import GROUP_LABELS
    past = [e for e in plan if not e["live"]]
    back = sum(1 for e in past if e["readmitted"])
    known, need = len(past) + existing, outcomes.MIN_GROUP
    held = {}
    for e in past:
        for g in e["groups"]:
            held[g] = held.get(g, 0) + 1
    return {"checked": False, "known": known, "enough": known >= need,
            "who": [label for _, label, _ in outcomes.DIMENSIONS] if known >= need else [],
            "conditions": [label for g, label in sorted(GROUP_LABELS.items(), key=lambda kv: -held.get(kv[0], 0))
                           if g != "general" and need <= held.get(g, 0) <= known - need],
            "readings": back >= need and len(past) - back >= need, "readmitted": back,
            "not_readmitted": len(past) - back}


def panel_check(db, hospital: str, today) -> dict:
    """What the three panels show now, as the hospital's case manager sees them (read-only)."""
    from api import access, outcomes
    access.forget_hospital_lists()
    user = {"_id": "scripts/prepare_demo.py", "role": "case_manager", "hospital_id": hospital}
    view = access.ScopedDB(db, user, access.patient_scope(db, user))
    detail = outcomes.page(db, view, user, 30, today)["readmission_detail"]
    if not detail["enough"]:
        return {"checked": True, "known": detail["known"], "enough": False, "who": [], "conditions": [],
                "readings": False}
    lr = detail["last_readings"]
    return {"checked": True, "known": detail["known"], "enough": True,
            "who": [d["label"] for d in detail["who"]
                    if any(c["hidden"] is None and c["known"] > 0 for c in d["groups"])],
            "conditions": [c["label"] for c in detail["conditions"]["conditions"] if c["hidden"] is None],
            "readings": lr["hidden"] is None, "readmitted": lr["readmitted"]["with_readings"],
            "not_readmitted": lr["not_readmitted"]["with_readings"]}


class FutureDates(RuntimeError):
    """The --count plan would date something after the day the script runs."""


def _check_dates(plan: list, weekly: dict, rows: dict, run) -> None:
    """Every new date a write of this plan would make; raises FutureDates if one is after `run`."""
    dated = [d for e in plan for d in (e["target"], e["readmit_date"]) if d]
    for e in plan:
        pid, keep = e["patient_id"], e["keep"]
        dated += [_as_date(_shift(r["discharge_date"], e["shift"])) for r in rows.get(pid, []) if "discharge_date" in r]
        dated += [_as_date(_shift(w.get("week_date"), e["shift"])) for w in weekly.get(pid, [])
                  if keep is None or int(w.get("week_number", 0)) <= keep]
    future = [d for d in dated if d and d > run]
    if future:
        raise FutureDates(f"{len(future)} date(s) would be after {run}, the latest {max(future)}; "
                          "nothing written for the --count patients")


def prepare_bulk(db, hospital: str, count: int, today=None, write: bool = False, taken=(), run=None) -> tuple:
    """Move the `choose_bulk` patients to around today and give those past day 30 their
    drawn outcome. Returns (plan, report). The put-back record is written first, so a
    crash part-way is put right by --undo or by running again. `run` as in prepare. No date
    may land after `run`: checked before the first write, and in a preview while no demo is set up."""
    from pymongo import UpdateOne
    from api import outcomes
    from ingestion import scheduler
    today = today or scheduler.today()
    run = run or today
    if write and db[STATE].count_documents({"hospital_id": hospital, "scene": "bulk"}):
        raise RuntimeError("put the last run back first")
    plan, report = choose_bulk(db, hospital, count, set(taken), today, run)
    if plan:                                        # built in a preview too, so the sheet can say what it will write
        alerts_made, followups_made, plans_made, report["activity"] = _sim_activity(db, plan, hospital, run)
    # Under a demo the stored dates are not the ones a write starts from (it is put back first).
    if not plan or (not write and db[STATE].count_documents({"hospital_id": hospital, "kind": {"$ne": "doctor"}})):
        return plan, report
    pids = [e["patient_id"] for e in plan]
    weekly, rows, alerts, notes = {}, {}, {}, {}
    for w in db[WEEKLY].find({"patient_id": {"$in": pids}}):
        weekly.setdefault(str(w["patient_id"]), []).append(w)
    for r in db["patient_worklist"].find({"patient_id": {"$in": pids}}, {"admit_date": 1, "discharge_date": 1,
                                                                         "patient_id": 1}):
        rows.setdefault(str(r["patient_id"]), []).append(r)
    _check_dates(plan, weekly, rows, run)
    if not write:
        return plan, report
    with_end = [e["patient_id"] for e in plan if e["keep"] is not None]
    for a in db["clinical_alerts"].find({"patient_id": {"$in": with_end}}):
        alerts.setdefault(str(a["patient_id"]), []).append(a)
    # An alert about a week that is set aside goes with it (the nightly sweep would only raise it
    # again); the others stay, and nothing else the patient has is touched.
    keep_of = {e["patient_id"]: e["keep"] for e in plan}
    aside_alerts = {pid: [a for a in found if a.get("week_number") is not None and int(a["week_number"]) > keep_of[pid]]
                    for pid, found in alerts.items()}
    for n in db["notifications"].find({"alert_id": {"$in": [a["alert_id"] for found in aside_alerts.values()
                                                           for a in found if a.get("alert_id")]}}):
        notes.setdefault(n["alert_id"], []).append(n)
    now, local = datetime.now(timezone.utc), datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    states, gone = [], {WEEKLY: [], "clinical_alerts": [], "notifications": []}
    moves = {"patient_worklist": [], WEEKLY: []}
    for e in plan:
        pid, keep = e["patient_id"], e["keep"]
        mine = weekly.get(pid, [])
        aside = [w for w in mine if keep is not None and int(w.get("week_number", 0)) > keep]
        left = [w for w in mine if w not in aside]
        old = aside_alerts.get(pid, [])
        old_notes = [n for a in old for n in notes.get(a.get("alert_id"), [])]
        gone[WEEKLY] += [w["_id"] for w in aside]
        gone["clinical_alerts"] += [a["_id"] for a in old]
        gone["notifications"] += [n["_id"] for n in old_notes]
        states.append({
            "hospital_id": hospital, "patient_id": pid, "scene": "bulk", "shift_days": e["shift"],
            "discharge_date": e["target"].isoformat(), "days_since_discharge": e["days"],
            "rows_before": [{"_id": r["_id"], **{k: r[k] for k in ("admit_date", "discharge_date") if k in r}}
                            for r in rows.get(pid, [])],
            "weeks_before": [{"_id": w["_id"], "week_date": w.get("week_date")} for w in left],
            "set_aside": aside, "alerts_aside": old, "notifications_aside": old_notes,
            "outcome": ({"readmitted": e["readmitted"],
                         "readmit_date": e["readmit_date"].isoformat() if e["readmit_date"] else None}
                        if not e["live"] else None),
            "prepared_at": now, "prepared_local": local})
        for r in rows.get(pid, []):
            dates = {k: _shift(r[k], e["shift"]) for k in ("admit_date", "discharge_date") if k in r}
            if dates:
                moves["patient_worklist"].append(UpdateOne({"_id": r["_id"]}, {"$set": dates}))
        for w in left:
            moves[WEEKLY].append(UpdateOne({"_id": w["_id"]},
                                           {"$set": {"week_date": _shift(w.get("week_date"), e["shift"])}}))
    db[STATE].insert_many(states)
    for name, ids in gone.items():
        if ids:
            db[name].delete_many({"_id": {"$in": ids}})
    for name, ops in moves.items():
        for i in range(0, len(ops), 1000):
            db[name].bulk_write(ops[i:i + 1000], ordered=False)
    past = [e for e in plan if not e["live"]]
    if past:
        outcomes.ensure_indexes(db)
        # The stated effect is claimed only when the draw landed on it: the floor overrides the quota on a small run.
        stated = (report.get("draw") or {}).get("floor") is None
        notes = NOTES if stated else NOTES_ADJUSTED
        ops = [UpdateOne({"patient_id": e["patient_id"], "discharge_date": e["target"].isoformat()}, {"$set": {
            "readmitted": e["readmitted"], "readmit_date": e["readmit_date"].isoformat() if e["readmit_date"] else None,
            "note": notes[e["readmitted"]], "discharge_score": e["score"], "discharge_band": e["band"], "hospital_id": hospital,
            "recorded_by": DEMO_BY, "recorded_at": now, "demo": True, "outcome_simulated": True,
            **({"demo_effect": DEMO_EFFECT} if stated else {})}}, upsert=True)
            for e in past]
        for i in range(0, len(ops), 1000):
            db["readmission_outcomes"].bulk_write(ops[i:i + 1000], ordered=False)
    for name, docs in (("clinical_alerts", alerts_made), ("followups", followups_made),
                       ("discharge_plans", plans_made)):
        for i in range(0, len(docs), 1000):
            db[name].insert_many(docs[i:i + 1000])
    _refresh(db, pids, today)
    return plan, report


def _undo_bulk(db, hospital: str) -> list:
    """Put back every patient --count moved. Batched, and every step sets the value it was
    (or deletes), so it can be repeated after a crash."""
    from api.access import id_variants
    states = list(db[STATE].find({"hospital_id": hospital, "scene": "bulk"}))
    if not states:
        return []
    pids = [st["patient_id"] for st in states]
    ids = id_variants(pids)
    since = min(st["prepared_at"] for st in states)
    since_local = min(st.get("prepared_local", "9999") for st in states)
    db[WEEKLY].delete_many({"patient_id": {"$in": ids}, "reported_by": {"$exists": True}})
    db[WEEKLY].update_many({"patient_id": {"$in": ids}, "mood.simulated": True}, {"$unset": {"mood": ""}})
    for name in LEFTOVERS:
        if name != "risk_watch_seen":
            db[name].delete_many({"patient_id": {"$in": ids}})
    # Which weeks someone opened in the risk bell is not kept in demo_prep, so only what was marked since
    # the run goes (risk_watch.mark_seen stamps seen_at as a UTC ISO string).
    started = (since if since.tzinfo else since.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
    db["risk_watch_seen"].delete_many({"patient_id": {"$in": ids}, "seen_at": {"$gte": started}})
    for name in ("clinical_alerts", "notifications"):
        db[name].delete_many({"patient_id": {"$in": ids}, "created_at": {"$gte": since_local}})
    db["followups"].delete_many({"patient_id": {"$in": ids}, "requested_at": {"$gte": since}})
    # The simulated ones are back-dated into each patient's own days, so the time cut-offs above miss them.
    # (discharge_plans is cleared through LEFTOVERS.)
    for name in ("clinical_alerts", "followups"):
        db[name].delete_many({"patient_id": {"$in": ids}, "simulated": True})
    _as_they_were(db, states)
    _refresh(db, pids)
    db[STATE].delete_many({"_id": {"$in": [st["_id"] for st in states]}})
    return pids


# ------------------------------------------------------------ the cheat sheet
SAY = {
    "checkin": "Sign in as {login} -> do this week's check-in (try oxygen 88 for the red flag; "
               "'More than half the days' to both mood questions opens the rest of the PHQ-8)",
    "quiet": "Patients -> Needs Attention: 'No readings for 11 days since week 1'",
    "never": "Patients -> Needs Attention: 'No readings for 12 days since discharge'",
    "active": "On track: readings every week to yesterday",
    "outcome": "Open it -> 30-day outcome -> record a readmission or 'Not readmitted'",
}


def cheat_sheet(db, plan: list, case_manager: str = None, doctor: str = None) -> str:
    from bson import ObjectId
    from bson.errors import InvalidId
    from api import auth
    lines = []
    if case_manager or doctor:
        lines.append("  Who presents:")
        if case_manager:
            lines.append(f"    Tab A  {case_manager:<34} case manager - sees every patient in the hospital")
        lines.append(f"    Tab B  {'(the patient login below)':<34} sends the check-in")
        if doctor:
            lines.append(f"    Tab C  {doctor:<34} doctor - assigned all six patients, gets the alert")
        lines.append("")
    for scene, pid, discharged, _ in plan:
        login = ""
        own = db["care_actions"].find_one({"patient_id": {"$in": _variants(pid)}},
                                          {"patient_account_id": 1, "assigned_doctor_id": 1}) or {}
        if scene == "checkin":
            try:
                user = auth.users(db).find_one({"_id": ObjectId(own.get("patient_account_id"))}, {"email": 1})
            except (InvalidId, TypeError):
                user = None
            login = (user or {}).get("email") or "(the patient linked to it)"
        lines.append(f"  {scene:<8} {pid:<16} home {discharged}   {SAY[scene].format(login=login)}")
        if scene == "checkin" and not doctor:
            # Who the red-flag alert goes to: sign in as them to show it arrive.
            assigned = db["doctors"].find_one({"doctor_id": own.get("assigned_doctor_id")}, {"email": 1, "name": 1})
            if assigned:
                lines.append(f"  {'':<8} {'':<16} {'':<16}   Their doctor, who gets the alert: "
                             f"{assigned.get('name', '')} - {assigned.get('email', '')}")
        moods = list(db[WEEKLY].find({"patient_id": {"$in": _variants(pid)}, "mood.simulated": True},
                                     {"week_number": 1, "mood": 1}).sort("week_number", 1))
        if moods:
            last = moods[-1]["mood"]
            phq8 = (f" PHQ-8 {last['phq8']}, {last['phq8_band']}"
                    f"{', up ' + str(last['change']) if (last.get('change') or 0) > 0 else ''}"
                    if last.get("phq8") is not None else "")
            lines.append(f"  {'':<8} {'':<16} {'':<16}   Mood answers (simulated) in weeks "
                         f"{moods[0]['week_number']}-{moods[-1]['week_number']}: week {moods[-1]['week_number']}{phq8}"
                         f" - week cards, the forecast, Outcomes -> Mental health")
    return "\n".join(lines)


def bulk_sheet(db, scene_plan: list, plan: list, report: dict, panels: dict, existing: int = 0) -> str:
    """What --count did (or would do), in words, for the person about to present."""
    if not plan and not report["asked"]:
        return ""
    live = [e for e in plan if e["live"]]
    past = [e for e in plan if not e["live"]]
    back = sum(1 for e in past if e["readmitted"])
    head = f"  {report['asked']} more: {len(live)} being monitored (home 1-30 days, last reading under a week old)"
    if past:
        head += (f", {len(past)} past day 30 with a simulated 30-day outcome ({back} readmitted in weeks 1-3, "
                 f"{len(past) - back} not; expected {round(sum(e['score'] for e in past) / len(past))}% from their scores)")
    quiet = sum(1 for e in live if e["quiet"])
    if quiet:
        head += f" ({quiet} of them have gone quiet)"
    lines = [head]
    if len(plan) < report["asked"]:
        lines.append(f"    only {len(plan)} could be found: {report['found']} had a week-1 reading and no record "
                     f"of their own ({report['kept_out']} have care-team or patient records, {report['linked']} a login "
                     f"or caretaker, {report['no_week1']} no observed week-1 reading)")
    if plan:
        lines.append("    bands: " + ", ".join(f"{n} {b or 'unscored'}" for b, n in sorted(report["by_band"].items())))
        groups = sorted(report["by_group"].items(), key=lambda kv: (-kv[1], kv[0]))
        lines.append("    conditions: " + ", ".join(f"{n} {g.replace('_', ' ')}" for g, n in groups))
    draw = report.get("draw")
    pct = round(DEMO_EFFECT * 100)
    if draw:
        lines.append(f"    observed is drawn {pct}% below expected - a demo scenario at the published average effect "
                     f"(Leppin 2014), built into the data, not a result: {draw['readmitted']} readmitted against "
                     f"{draw['expected']} expected")
        if draw["floor"]:
            lines.append(f"    (the {pct}% quota was {draw['quota']}; "
                         f"{'raised' if draw['floor'] == 'raised' else 'lowered'} to {draw['readmitted']} so the "
                         "Who comes back panels have 11 readmitted and 11 not - the floor wins)")
    act = report.get("activity")
    if act:
        by = act["by_outcome"]
        lines.append(f"    simulated care-team activity: {act['alerts']} alerts ({act['answered']} answered, "
                     f"{act['dismissed']} dismissed - all closed, no bells), {act['followups']} follow-ups done "
                     f"({by['booked']} booked, {by['unreachable']} unreachable, {by['not_needed']} not needed), "
                     f"{act['open']} follow-up requests left open, "
                     f"{act['plans']} discharge checklists ({act['complete']} complete) - labelled 'Demo data "
                     "(simulated)'; Outcomes counts them and says how many")
    if past:
        lines.append("    labelled 'Recorded by Demo data (simulated)' on each patient's page; "
                     "Outcomes says how many are simulated")
        status = ("now" if panels.get("checked") else "expected") + ":"
        if not panels.get("enough"):
            lines.append(f"    Who comes back {status} not enough known outcomes ({panels.get('known', 0)}) to compare")
        else:
            lines.append(f"    Who comes back {status} by who - {len(panels['who'])} of 5 tables; disease mix - "
                         f"{len(panels['conditions'])} condition(s) ({', '.join(panels['conditions']) or 'none'}); readings "
                         f"before readmission - {'shown' if panels['readings'] else 'WITHHELD'}")
        if existing:
            lines.append(f"    note: {existing} other known outcome(s) in this hospital count in these panels too"
                         f"{'' if panels.get('checked') else '; check again after --yes'}")
        have = db["model_inputs"].count_documents(
            {"patient_id": {"$in": [e["patient_id"] for e in past]}, "current": True})
        if have < len(past):
            lines.append("    Age, sex, insurance and destination in Who comes back need "
                         "scripts/backfill_model_inputs.py --yes")
    outcome = next((d for scene, _, d, _ in scene_plan if scene == "outcome"), None)
    if outcome and past:
        day = (datetime.strptime(outcome, "%Y-%m-%d") + timedelta(days=7)).strftime("%Y-%m-%d")
        lines.append(f"    If you record a readmission for the outcome scene, choose a date after its week-1 reading "
                     f"({day}) - a readmitted patient with no reading before it is a group of 1, and Readings "
                     "before readmission is then withheld")
    if plan:
        lines.append("    Needs Attention and doctors' bells now hold more patients - search for the scene ids")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n\n")[0])
    ap.add_argument("--hospital", default="your-hospital-name")
    ap.add_argument("--yes", action="store_true", help="write; without it, only show what would change")
    ap.add_argument("--undo", action="store_true", help="put back what the last run moved")
    ap.add_argument("--case-manager", help="the case manager login you will present with (checked)")
    ap.add_argument("--doctor", help="the doctor login you will present with; gets all six patients")
    ap.add_argument("--count", type=int, default=0,
                    help=f"also move this many more demo patients, half with a simulated 30-day outcome "
                         f"(0-{MAX_COUNT}; 200 fills Outcomes)")
    ap.add_argument("--as-of", type=date.fromisoformat,
                    help=f"the day the demo is for, YYYY-MM-DD (default today; --yes at most {MAX_AHEAD} days before)")
    a = ap.parse_args()
    if not 0 <= a.count <= MAX_COUNT:
        print(f"--count must be between 0 and {MAX_COUNT}")
        sys.exit(1)
    from dotenv import load_dotenv
    load_dotenv()
    from api.db_utils import get_db_name
    print(target_line(get_db_name()))                  # first, before anything is read or written
    from api.main import db  # noqa: E402  - the same database the API uses
    from ingestion import scheduler
    print(f"hospital: {a.hospital}")
    if a.yes and spread_status(db) in ("applying", "undoing"):
        # Putting a demo back stays allowed: the spread cannot go on while one is set up, and the put-back
        # record holds the dates as they were when this demo was set up, so it gives back that state.
        up = sorted(str(h) for h in db[STATE].distinct("hospital_id"))
        if not (a.undo and a.hospital in up):
            print("scripts/spread_discharges.py stopped part-way: finish that first - nothing was written")
            if up:
                print(f"a demo is set up in {', '.join(up)}: put it back first with --undo --yes "
                      f"--hospital <name>, then finish the spread")
            sys.exit(1)
    today = scheduler.today()
    as_of, run = a.as_of or today, today
    if not a.undo and as_of < today:
        print(f"--as-of {as_of} is in the past - nothing was written")
        sys.exit(1)
    if not a.undo and (as_of - today).days > MAX_AHEAD:
        if a.yes:
            print(f"--as-of {as_of} is {(as_of - today).days} days away: run this at most {MAX_AHEAD} days "
                  "before - nothing was written")
            sys.exit(1)
        run = as_of - timedelta(days=1)
        print(f"(previewing as if run on {run})")
    bulk_now = db[STATE].count_documents({"hospital_id": a.hospital, "scene": "bulk"})
    if a.undo:
        if not a.yes:
            n = db[STATE].count_documents({"hospital_id": a.hospital, "kind": {"$ne": "doctor"}})
            print(f"would put back {n} patient(s) ({bulk_now} of them from --count); add --yes")
            return
        print(f"put back {len(undo(db, a.hospital))} patient(s)")
        return
    problems = check_staff(db, a.hospital, a.case_manager, a.doctor)
    if problems:
        print("Fix these first - nothing was written:")
        print("\n".join(f"  - {p}" for p in problems))
        sys.exit(1)
    if 0 < a.count < 44:
        print("(below 44 the past half cannot hold 11 readmitted and 11 not; the Who comes back panels may not show)")
    if not a.yes and db[STATE].count_documents({"hospital_id": a.hospital}):
        print("(a demo is set up now; --yes puts those patients back first, then sets them up fresh)")
    if a.count == 0 and bulk_now:
        print(f"(the demo set up now also has {bulk_now} more; --yes without --count puts them back - "
              "add --count N to keep them)")
    # The --count plan is worked out and checked before anything new is written. It reads the dates as
    # they are without a demo, so the last one goes back first.
    put_back = bool(a.yes and db[STATE].count_documents({"hospital_id": a.hospital}))
    if put_back:
        undo(db, a.hospital)
    try:
        if a.yes:
            scenes = prepare(db, a.hospital, as_of, write=False, run=run)
            prepare_bulk(db, a.hospital, a.count, as_of, False, {p for _, p, _, _ in scenes}, run=run)
        plan = prepare(db, a.hospital, as_of, write=a.yes, doctor=a.doctor, run=run)
        bulk, report = prepare_bulk(db, a.hospital, a.count, as_of, a.yes, {p for _, p, _, _ in plan}, run=run)
    except FutureDates as why:
        print(why)
        print("the last demo was put back; nothing else was written" if put_back else "nothing was written")
        sys.exit(1)
    if not plan and not bulk:
        print("no demo patients found in this hospital")
        return
    existing = existing_outcomes(db, a.hospital) if bulk else 0
    panels = (panel_check(db, a.hospital, as_of) if a.yes else forecast_panels(bulk, existing)) if bulk else {}
    print(cheat_sheet(db, plan, a.case_manager, a.doctor))
    if bulk or report["asked"]:
        print("\n" + bulk_sheet(db, plan, bulk, report, panels, existing))
    print("\nready for the demo." if a.yes else "\nnothing written - add --yes to do it.")


if __name__ == "__main__":
    main()
