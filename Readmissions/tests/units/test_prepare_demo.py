"""scripts/prepare_demo.py: a handful of old demo patients moved to around
today for a live demo, the same ones every run, and put back with --undo."""
import datetime as dt
import itertools
import sys
from pathlib import Path

import mongomock
import pytest

from api import auth, checkins, discharge_plan, doctor_service, outcomes, roi_model
from models.monitoring_rules import contact_gap
from tests.units.test_isolation import main  # noqa: F401  - imports the service with a dead MONGO_URI

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import prepare_demo  # noqa: E402

TODAY = dt.date(2026, 10, 27)
HID = "demo-h"
# pid -> (group, band, linked to a patient login)
PEOPLE = {
    "MIMIC-1": ("heart_failure", "High", True),
    "MIMIC-2": ("respiratory", "Medium", False),
    "MIMIC-3": ("heart_failure", "High", False),
    "MIMIC-4": ("general", "Low", False),
    "MIMIC-5": ("renal", "High", False),
    "MIMIC-6": ("surgical_injury", "Low", False),
    "MIMIC-7": ("oncology", "High", False),
}


@pytest.fixture
def db(main, monkeypatch):  # noqa: F811
    db = mongomock.MongoClient()["neuroshield"]
    monkeypatch.setattr("api.main._worklist_driver", lambda pid, row: "")
    uid = str(auth.users(db).insert_one({"email": "patient1@demo-h.test", "role": "patient", "status": "active",
                                         "hospital_id": HID}).inserted_id)
    for i, (pid, (group, band, linked)) in enumerate(PEOPLE.items()):
        disch = dt.date(2014, 3, 1) + dt.timedelta(days=11 * i)
        db["patient_worklist"].insert_one({"patient_id": pid, "batch_date": "2026-04-29", "risk_score": 45.0,
                                           "risk_band": band, "clinical_group": group, "clinical_groups": [group],
                                           "discharge_date": disch.isoformat(),
                                           "admit_date": (disch - dt.timedelta(days=5)).isoformat()})
        db["care_actions"].insert_one({"patient_id": pid, "hospital_id": HID, "assigned_doctor_id": "DR-1",
                                       **({"patient_account_id": uid} if linked else {})})
        for wk in range(5):
            db["weekly_monitoring"].insert_one({
                "patient_id": pid, "week_number": wk, "days_after_discharge": 7 * wk,
                "week_date": (disch + dt.timedelta(days=7 * wk)).isoformat(), "risk_score": 45.0,
                "risk_band": band, "observed": True, "red_flags": [], "source": "simulated",
                "clinical_group": group, **({"discharge_baseline": {"dry_weight_kg": 80.0}} if wk == 0 else {})})
    db["doctors"].insert_one({"doctor_id": "DR-1", "name": "Dr Amina Rahman", "email": "cardiology@demo-h.test",
                              "specialty": "Cardiology", "clinical_groups": ["heart_failure"], "active": True,
                              "hospital_id": HID})
    # Another hospital's patient is never touched.
    db["patient_worklist"].insert_one({"patient_id": "MIMIC-9", "batch_date": "2026-04-29", "risk_band": "High",
                                       "discharge_date": "2014-01-01", "clinical_group": "heart_failure"})
    db["care_actions"].insert_one({"patient_id": "MIMIC-9", "hospital_id": "other"})
    db["weekly_monitoring"].insert_one({"patient_id": "MIMIC-9", "week_number": 0, "risk_band": "High",
                                        "week_date": "2014-01-01"})
    db["clinical_alerts"].insert_one({"alert_id": "OLD", "patient_id": "MIMIC-1", "created_at": "2014-03-08 10:00:00"})
    return db


def series(db, pid):
    return list(db["weekly_monitoring"].find({"patient_id": pid}, {"_id": 0}).sort("week_number", 1))


def test_the_same_patients_are_chosen_for_each_scene(db):
    assert prepare_demo.choose(db, HID) == [("checkin", "MIMIC-1"), ("quiet", "MIMIC-2"), ("never", "MIMIC-3"),
                                            ("active", "MIMIC-4"), ("active", "MIMIC-5"), ("outcome", "MIMIC-7")]


def test_a_preview_writes_nothing(db):
    before = series(db, "MIMIC-1")
    plan = prepare_demo.prepare(db, HID, TODAY)
    assert plan[0][:3] == ("checkin", "MIMIC-1", "2026-10-24")
    assert series(db, "MIMIC-1") == before and db[prepare_demo.STATE].count_documents({}) == 0


def test_prepared_patients_show_every_feature(db):
    prepare_demo.prepare(db, HID, TODAY, write=True)
    # Check-in: home 3 days, nothing after discharge, the form is open.
    assert [w["week_number"] for w in series(db, "MIMIC-1")] == [0]
    assert series(db, "MIMIC-1")[0]["week_date"] == "2026-10-24"
    user = auth.users(db).find_one({"email": "patient1@demo-h.test"})
    form = checkins._state(db, "MIMIC-1", TODAY)
    assert form["open"] and form["week_number"] == 1
    assert checkins.form(db, user, ["MIMIC-1"], today=TODAY)["open"]
    # Gone quiet after week 1; never heard from since a High discharge.
    quiet = contact_gap(series(db, "MIMIC-2"), TODAY)
    assert quiet["overdue"] and quiet["days_without_contact"] == 11
    never = contact_gap(series(db, "MIMIC-3"), TODAY)
    assert never["overdue"] and never["days_without_contact"] == 12
    # On track: readings every week to yesterday.
    active = series(db, "MIMIC-4")
    assert active[-1]["week_date"] == "2026-10-26" and not contact_gap(active, TODAY)["overdue"]
    # Outcome: the 30 days are over.
    assert outcomes.patient_outcome(db, {"role": "case_manager"}, "MIMIC-7", TODAY)["window_closed"]
    # The worklist agrees, and nobody else moved.
    statuses = {r["patient_id"]: r.get("monitoring_status") for r in db["patient_worklist"].find()}
    assert statuses["MIMIC-2"] == statuses["MIMIC-3"] == "action_required"
    assert db["patient_worklist"].find_one({"patient_id": "MIMIC-6"})["discharge_date"] == "2014-04-25"
    assert db["patient_worklist"].find_one({"patient_id": "MIMIC-9"})["discharge_date"] == "2014-01-01"


def test_prepared_patients_carry_simulated_mood_answers_that_are_never_scored(db):
    plan = prepare_demo.prepare(db, HID, TODAY, write=True)
    week4 = next(w for w in series(db, "MIMIC-4") if w["week_number"] == 4)
    assert week4["mood"]["phq8"] == 13 and week4["mood"]["simulated"]
    assert {"phq8_moderate", "phq8_rise"} <= set(week4["mood"]["flags"])
    assert week4["risk_score"] == 45.0 and "mood" not in week4.get("monitoring", {})
    assert [w["mood"]["phq8"] for w in series(db, "MIMIC-4") if w.get("mood") and w["mood"]["phq8"]] == [7, 13]
    assert any(w.get("mood") for w in series(db, "MIMIC-7"))
    assert not any(w.get("mood") for pid in ("MIMIC-5", "MIMIC-1", "MIMIC-2", "MIMIC-3") for w in series(db, pid))
    assert db["checkins"].count_documents({"simulated": True}) == 8
    assert db["clinical_alerts"].count_documents({}) == 0                  # the demo raises these itself
    sheet = prepare_demo.cheat_sheet(db, plan)
    assert "Mood answers (simulated) in weeks 1-4: week 4 PHQ-8 13, moderate, up 6" in sheet
    # Item 9 (thoughts of self-harm) is never simulated.
    assert not any("phq_selfharm" in a for a in prepare_demo.DEMO_MOOD.values())
    assert db["weekly_monitoring"].count_documents({"mood.flags": "phq9_item9"}) == 0
    assert db["weekly_monitoring"].count_documents({"mood.answers.phq_selfharm": {"$exists": True}}) == 0
    prepare_demo.undo(db, HID)
    assert db["weekly_monitoring"].count_documents({"mood": {"$exists": True}}) == 0
    assert db["checkins"].count_documents({}) == 0


def test_running_again_resets_the_demo_rather_than_moving_twice(db):
    prepare_demo.prepare(db, HID, TODAY, write=True)
    # The demo happens: a check-in, an alert, a checklist tick.
    db["weekly_monitoring"].insert_one({"patient_id": "MIMIC-1", "week_number": 1, "reported_by": "patient",
                                        "week_date": "2026-10-27"})
    db["checkins"].insert_one({"patient_id": "MIMIC-1", "discharge_date": "2026-10-24", "week_number": 1})
    db["discharge_plans"].insert_one({"patient_id": "MIMIC-3", "discharge_date": "2026-10-15",
                                      "custom_items": [{"id": "ci_00000001", "label": "Oxygen delivered"}]})
    db["clinical_alerts"].insert_one({"alert_id": "NEW", "patient_id": "MIMIC-1",
                                      "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    prepare_demo.prepare(db, HID, TODAY, write=True)
    assert [w["week_number"] for w in series(db, "MIMIC-1")] == [0]
    assert series(db, "MIMIC-1")[0]["week_date"] == "2026-10-24"
    assert db["checkins"].count_documents({"simulated": {"$ne": True}}) == 0
    assert db["discharge_plans"].count_documents({}) == 0
    assert db["clinical_alerts"].count_documents({}) == 0       # OLD is set aside while the demo runs
    prepare_demo.undo(db, HID)
    assert {a["alert_id"] for a in db["clinical_alerts"].find()} == {"OLD"}


def test_undo_puts_everything_back(db):
    before = {pid: series(db, pid) for pid in PEOPLE}
    rows = {r["patient_id"]: (r["admit_date"], r["discharge_date"]) for r in db["patient_worklist"].find(
        {"patient_id": {"$in": list(PEOPLE)}})}
    prepare_demo.prepare(db, HID, TODAY, write=True)
    assert sorted(prepare_demo.undo(db, HID)) == ["MIMIC-1", "MIMIC-2", "MIMIC-3", "MIMIC-4", "MIMIC-5", "MIMIC-7"]
    after = {pid: series(db, pid) for pid in PEOPLE}
    strip = lambda s: [{k: v for k, v in w.items() if k != "_id"} for w in s]  # noqa: E731
    assert {p: strip(s) for p, s in after.items()} == {p: strip(s) for p, s in before.items()}
    assert {r["patient_id"]: (r["admit_date"], r["discharge_date"]) for r in db["patient_worklist"].find(
        {"patient_id": {"$in": list(PEOPLE)}})} == rows
    assert db[prepare_demo.STATE].count_documents({}) == 0


def test_the_cheat_sheet_names_the_logins_to_use(db):
    sheet = prepare_demo.cheat_sheet(db, prepare_demo.prepare(db, HID, TODAY, write=True))
    assert "Sign in as patient1@demo-h.test" in sheet
    assert "Dr Amina Rahman - cardiology@demo-h.test" in sheet
    assert "MIMIC-2" in sheet and "Needs Attention" in sheet


# ------------------------------------------------------------ presenting logins
def add_login(db, email, role, hospital=HID, status="active"):
    return str(auth.users(db).insert_one({"email": email, "role": role, "status": status, "name": email.split("@")[0],
                                          "hospital_id": hospital}).inserted_id)


@pytest.mark.parametrize("setup, problem", [
    (lambda db: None, "casemanager@test.com: there is no account with this email."),
    (lambda db: add_login(db, "casemanager@test.com", "nurse"), "is a nurse account, not a case manager"),
    (lambda db: add_login(db, "casemanager@test.com", "case_manager", status="pending"), "approve it"),
    (lambda db: add_login(db, "casemanager@test.com", "case_manager", hospital="elsewhere"),
     "is in hospital 'elsewhere', not 'demo-h'"),
])
def test_the_presenting_logins_are_checked_first(db, setup, problem):
    setup(db)
    add_login(db, "doctor@test.com", "doctor")
    problems = prepare_demo.check_staff(db, HID, "casemanager@test.com", "doctor@test.com")
    assert len(problems) == 1 and problem in problems[0]


def test_a_doctor_registered_elsewhere_is_reported(db):
    add_login(db, "doctor@test.com", "doctor")
    db["doctors"].insert_one({"doctor_id": "DR-X", "email": "doctor@test.com", "hospital_id": "elsewhere",
                              "active": True})
    assert "registered for alerts in 'elsewhere'" in prepare_demo.check_staff(db, HID, None, "doctor@test.com")[0]


def test_the_presenting_doctor_gets_all_six_and_their_alerts_and_undo_gives_them_back(db):
    from api import access
    add_login(db, "casemanager@test.com", "case_manager")
    uid = add_login(db, "doctor@test.com", "doctor")
    assert prepare_demo.check_staff(db, HID, "casemanager@test.com", "doctor@test.com") == []
    db["clinical_alerts"].insert_one({"alert_id": "OPEN", "patient_id": "MIMIC-2", "status": "pending",
                                      "doctor_id": "DR-1", "created_at": "2014-03-20 10:00:00",
                                      "forecast": {"clinical_group": "respiratory"}})
    plan = prepare_demo.prepare(db, HID, TODAY, write=True, doctor="doctor@test.com")
    chosen = {p for _, p, _, _ in plan}
    registered = db["doctors"].find_one({"email": "doctor@test.com"})
    assert registered and registered["hospital_id"] == HID and registered["active"]
    doctor = {"_id": uid, "role": "doctor", "hospital_id": HID, "email": "doctor@test.com"}
    assert set(access.patient_scope(db, doctor)) == chosen                 # exactly the six demo patients
    assert db["clinical_alerts"].find_one({"alert_id": "OPEN"}) is None     # old alerts set aside for the demo
    sheet = prepare_demo.cheat_sheet(db, plan, "casemanager@test.com", "doctor@test.com")
    assert "Tab A  casemanager@test.com" in sheet and "Tab C  doctor@test.com" in sheet
    # Running again keeps the same doctor; undo gives the patients and alert back.
    prepare_demo.prepare(db, HID, TODAY, write=True, doctor="doctor@test.com")
    assert set(access.patient_scope(db, doctor)) == chosen
    prepare_demo.undo(db, HID)
    assert {c["assigned_doctor_id"] for c in db["care_actions"].find({"patient_id": {"$in": list(chosen)}})} == {"DR-1"}
    assert db["clinical_alerts"].find_one({"alert_id": "OPEN"})["doctor_id"] == "DR-1"     # back, untouched
    assert db["doctors"].find_one({"email": "doctor@test.com"}) is None    # the script registered them
    assert db[prepare_demo.STATE].count_documents({}) == 0


# ------------------------------------------------------------ --count: the more patients
BANDS = ("High", "Medium", "Low")
SCORES = {"High": 55.0, "Medium": 30.0, "Low": 10.0}
PLAN_GROUPS = ("heart_failure", "respiratory", "renal", "general")


def crowd_person(db, pid, band, group, groups, disch, linked=None):
    db["patient_worklist"].insert_one({"patient_id": pid, "batch_date": "2026-04-29", "risk_score": SCORES[band],
                                       "risk_band": band, "clinical_group": group, "clinical_groups": groups,
                                       "discharge_date": disch.isoformat(),
                                       "admit_date": (disch - dt.timedelta(days=5)).isoformat()})
    db["care_actions"].insert_one({"patient_id": pid, "hospital_id": HID, "assigned_doctor_id": "DR-1",
                                   **({"patient_account_id": linked} if linked else {})})


def crowd_weeks(db, pid, band, group, disch, observed=lambda wk: True):
    for wk in range(5):
        db["weekly_monitoring"].insert_one({
            "patient_id": pid, "week_number": wk, "days_after_discharge": 7 * wk,
            "week_date": (disch + dt.timedelta(days=7 * wk)).isoformat(), "risk_score": SCORES[band],
            "risk_band": band, "observed": observed(wk), "red_flags": [], "source": "simulated",
            "clinical_group": group})


@pytest.fixture
def crowd(db):
    """90 more MIMIC patients who can be brought to life, and the ones who cannot."""
    for i in range(90):
        pid, band, group = f"MIMIC-{9000 + i}", BANDS[i % 3], PLAN_GROUPS[i % 4]
        disch = dt.date(2014, 6, 1) + dt.timedelta(days=i)
        crowd_person(db, pid, band, group, [group] + (["diabetes"] if i % 2 else []), disch)
        crowd_weeks(db, pid, band, group, disch, lambda wk, i=i: not (wk == 3 and i % 5 == 0))
        for wk in (0, 4):                                    # an old alert on the series as it was
            alert = f"AL-{i}-{wk}"
            db["clinical_alerts"].insert_one({"alert_id": alert, "patient_id": pid, "week_number": wk,
                                              "created_at": "2014-06-08 10:00:00"})
            db["notifications"].insert_one({"alert_id": alert, "patient_id": pid, "created_at": "2014-06-08 10:00:00"})
    when = dt.date(2014, 9, 1)
    crowd_person(db, "MIMIC-9090", "Low", "general", ["general"], when, linked="a-login")        # has a login
    crowd_weeks(db, "MIMIC-9090", "Low", "general", when)
    crowd_person(db, "MIMIC-9091", "Low", "general", ["general"], when)                          # has a care-team outcome
    crowd_weeks(db, "MIMIC-9091", "Low", "general", when)
    db["readmission_outcomes"].insert_one({
        "patient_id": "MIMIC-9091", "discharge_date": when.isoformat(), "readmitted": False, "readmit_date": None,
        "discharge_score": 10.0, "discharge_band": "Low", "hospital_id": HID, "note": "",
        "recorded_by": {"id": "u", "name": "CM", "role": "case_manager"}, "recorded_at": dt.datetime(2014, 11, 1)})
    crowd_person(db, "MIMIC-9092", "Low", "general", ["general"], when)                          # a patient's own reading
    crowd_weeks(db, "MIMIC-9092", "Low", "general", when)
    db["weekly_monitoring"].insert_one({"patient_id": "MIMIC-9092", "week_number": 5, "reported_by": "patient",
                                        "week_date": "2014-10-06"})
    crowd_person(db, "MIMIC-9093", "Low", "general", ["general"], when)                          # no week-1 reading
    crowd_weeks(db, "MIMIC-9093", "Low", "general", when, lambda wk: wk != 1)
    crowd_person(db, "TYPED-1", "Low", "general", ["general"], when)                               # typed in, not MIMIC
    crowd_weeks(db, "TYPED-1", "Low", "general", when)
    return db


SCENE_IDS = {"MIMIC-1", "MIMIC-2", "MIMIC-3", "MIMIC-4", "MIMIC-5", "MIMIC-7"}
NOT_CHOSEN = {"MIMIC-9090", "MIMIC-9091", "MIMIC-9092", "MIMIC-9093", "TYPED-1"}
CM = {"_id": "cm", "role": "case_manager", "hospital_id": HID}


def set_up(db, count=60, doctor=None):
    scenes = prepare_demo.prepare(db, HID, TODAY, write=True, doctor=doctor)
    bulk, report = prepare_demo.prepare_bulk(db, HID, count, TODAY, True, {p for _, p, _, _ in scenes})
    return scenes, bulk, report


def page_of(db):
    from api import access
    access.forget_hospital_lists()
    return outcomes.page(db, access.ScopedDB(db, CM, access.patient_scope(db, CM)), CM, 30, TODAY)


def snapshot(db, drop=()):
    names = ("weekly_monitoring", "patient_worklist", "clinical_alerts", "notifications", "readmission_outcomes",
             "checkins", "demo_prep", "followups", "discharge_plans")
    order = lambda d: tuple(str(d.get(k)) for k in ("patient_id", "week_number", "alert_id", "discharge_date"))  # noqa: E731
    return {n: sorted(({k: v for k, v in d.items() if k not in drop} for d in db[n].find()), key=order)
            for n in names}


def dates(db):
    return ({r["patient_id"]: (r.get("admit_date"), r["discharge_date"]) for r in db["patient_worklist"].find()},
            sorted((w["patient_id"], w["week_number"], w["week_date"]) for w in db["weekly_monitoring"].find()))


def test_the_six_scenes_are_unchanged_with_more_patients(crowd):
    db = crowd
    assert prepare_demo.choose(db, HID) == [("checkin", "MIMIC-1"), ("quiet", "MIMIC-2"), ("never", "MIMIC-3"),
                                            ("active", "MIMIC-4"), ("active", "MIMIC-5"), ("outcome", "MIMIC-7")]
    set_up(db)
    assert [w["week_number"] for w in series(db, "MIMIC-1")] == [0]
    assert contact_gap(series(db, "MIMIC-2"), TODAY)["days_without_contact"] == 11
    assert outcomes.patient_outcome(db, {"role": "case_manager"}, "MIMIC-7", TODAY)["window_closed"]
    assert db["readmission_outcomes"].find_one({"patient_id": "MIMIC-7"}) is None


def test_more_patients_are_spread_over_bands_and_conditions_and_never_the_same_twice_differently(crowd):
    db = crowd
    taken = {p for _, p in prepare_demo.choose(db, HID)}
    plan, report = prepare_demo.choose_bulk(db, HID, 60, taken, TODAY)
    assert (plan, report) == prepare_demo.choose_bulk(db, HID, 60, taken, TODAY)
    ids = {e["patient_id"] for e in plan}
    assert len(plan) == 60 and not ids & taken and not ids & NOT_CHOSEN
    live, past = [e for e in plan if e["live"]], [e for e in plan if not e["live"]]
    assert len(live) == len(past) == 30
    assert {e["band"] for e in live} == {e["band"] for e in past} == set(BANDS)
    assert len({e["group"] for e in past}) >= 3
    assert min(e["days"] for e in live) >= 1 and max(e["days"] for e in live) <= 30
    assert min(e["days"] for e in past) == 31 and max(e["days"] for e in past) == 60
    assert report["by_band"] == {"High": 18, "Medium": 21, "Low": 21} and report["linked"] == 1
    assert report["kept_out"] == 2 and report["no_week1"] == 1 and report["found"] == 91


def entry(i, band, score):
    return {"patient_id": f"MIMIC-{i}", "band": band, "score": float(score)}


def test_outcomes_land_on_the_stated_effect_below_expected_and_follow_the_score():
    past = [entry(i, "High", 70) for i in range(50)] + [entry(100 + i, "Low", 10) for i in range(50)]
    assert prepare_demo._draw_outcomes(past) == {"expected": 40.0, "quota": 33, "readmitted": 33, "floor": None}
    back = {e["patient_id"] for e in past if e["readmitted"]}
    assert len(back) == 33
    assert sum(1 for e in past[:50] if e["readmitted"]) > sum(1 for e in past[50:] if e["readmitted"])
    again = [entry(i, "High", 70) for i in range(50)] + [entry(100 + i, "Low", 10) for i in range(50)]
    prepare_demo._draw_outcomes(again)
    assert {e["patient_id"] for e in again if e["readmitted"]} == back          # the same set every run


def test_the_panels_floor_wins_over_the_quota_when_there_is_room():
    past = [entry(i, "Low", 10) for i in range(30)]                             # quota 2
    assert prepare_demo._draw_outcomes(past) == {"expected": 3.0, "quota": 2, "readmitted": 11, "floor": "raised"}
    assert sum(e["readmitted"] for e in past) == 11
    past = [entry(i, "High", 100) for i in range(30)]                           # quota 25
    assert prepare_demo._draw_outcomes(past) == {"expected": 30.0, "quota": 25, "readmitted": 19, "floor": "lowered"}
    assert sum(e["readmitted"] for e in past) == 19
    past = [entry(i, "Medium", 50) for i in range(10)]                          # too few for a floor
    assert prepare_demo._draw_outcomes(past) == {"expected": 5.0, "quota": 4, "readmitted": 4, "floor": None}
    assert prepare_demo._draw_outcomes([]) == {"expected": 0.0, "quota": 0, "readmitted": 0, "floor": None}


def test_a_patient_scored_zero_is_drawn_last():
    past = [entry(i, "Low", 20) for i in range(40)] + [entry(900, "Low", 0)]
    prepare_demo._draw_outcomes(past)
    assert not next(e for e in past if e["patient_id"] == "MIMIC-900")["readmitted"]
    assert sum(e["readmitted"] for e in past) == 11                              # the floor, from 40 scored


def test_the_demo_effect_is_the_published_base_case():
    assert prepare_demo.DEMO_EFFECT == roi_model.BASE_EFFECT == 0.18


def test_a_readmission_comes_in_week_one_to_three_after_that_weeks_reading():
    for i in range(500):
        week, day = prepare_demo._readmit_day(f"MIMIC-{i}")
        assert week in (1, 2, 3) and 8 <= day <= 27 and day > 7 * week


def test_a_preview_of_more_patients_writes_nothing(crowd):
    db = crowd
    before = snapshot(db)
    scenes = prepare_demo.prepare(db, HID, TODAY)
    plan, report = prepare_demo.prepare_bulk(db, HID, 60, TODAY, False, {p for _, p, _, _ in scenes})
    assert len(plan) == 60 and snapshot(db) == before


def test_patients_still_in_their_30_days_have_readings_to_yesterday(crowd):
    db = crowd
    _, bulk, _ = set_up(db)
    live = [e for e in bulk if e["live"]]
    assert len(live) == 30
    for e in live:
        pid, weeks = e["patient_id"], series(db, e["patient_id"])
        assert db["patient_worklist"].find_one({"patient_id": pid})["discharge_date"] == e["target"].isoformat()
        assert [w["week_number"] for w in weeks] == list(range(e["keep"] + 1))
        assert dt.date.fromisoformat(weeks[-1]["week_date"]) <= TODAY - dt.timedelta(days=1)
        assert not contact_gap(weeks, TODAY)["overdue"]
        assert weeks[-1]["observed"] and not e["quiet"]               # the last reading is a reading
        assert db["readmission_outcomes"].find_one({"patient_id": pid}) is None


def test_patients_past_day_30_have_a_labelled_drawn_outcome_and_readings_before_it(crowd):
    db = crowd
    _, bulk, report = set_up(db)
    past = [e for e in bulk if not e["live"]]
    docs = {d["patient_id"]: d for d in db["readmission_outcomes"].find({"demo": True})}
    assert set(docs) == {e["patient_id"] for e in past} and len(docs) == 30
    back = [e for e in past if e["readmitted"]]
    assert len(back) >= 11 and len(past) - len(back) >= 11
    for e in past:
        pid, doc = e["patient_id"], docs[e["patient_id"]]
        # 30 patients are too few for the 18% (the panels' floor wins), so the effect is not claimed.
        assert doc["demo"] and doc["outcome_simulated"] and doc["note"] == prepare_demo.NOTES_ADJUSTED[doc["readmitted"]]
        assert "demo_effect" not in doc and "18%" not in doc["note"]
        assert doc["recorded_by"]["id"] == "scripts/prepare_demo.py" and doc["readmitted"] == e["readmitted"]
        assert doc["discharge_date"] == e["target"].isoformat() and doc["discharge_score"] == e["score"]
        weeks = series(db, pid)
        if e["readmitted"]:
            came = dt.date.fromisoformat(doc["readmit_date"])
            assert e["target"] + dt.timedelta(days=8) <= came <= e["target"] + dt.timedelta(days=27)
            assert all(dt.date.fromisoformat(w["week_date"]) < came for w in weeks)
            assert any(w["week_number"] >= 1 and w["observed"] for w in weeks)
        else:
            assert doc["readmit_date"] is None and len(weeks) == 5
        assert outcomes.patient_outcome(db, CM, pid, TODAY)["recorded"]["by"] == "Demo data (simulated)"
    assert db["checkins"].count_documents({}) == 8                       # the scenes' own mood check-ins only
    assert not any(w.get("mood") for e in bulk for w in series(db, e["patient_id"]))
    assert {c["assigned_doctor_id"] for c in db["care_actions"].find({"patient_id": {"$in": [e["patient_id"] for e in bulk]}})} == {"DR-1"}
    assert report["asked"] == 60


def test_the_outcomes_page_shows_all_three_panels_and_says_what_is_simulated(crowd):
    db = crowd
    _, bulk, report = set_up(db)
    page = page_of(db)
    assert page["readmissions"]["demo"] == 30 and page["readmissions"]["sources"]["care_team"] == 1
    assert page["readmissions"]["demo_effect"] is None            # the floor overrode the 18% on this small crowd
    assert page["savings"]["measured"]["demo"] == 30 and page["savings"]["measured"]["demo_effect"] is None
    detail = page["readmission_detail"]
    assert detail["enough"] and detail["demo"] == 30
    assert any(c["hidden"] is None and c["known"] > 0 for dim in detail["who"] for c in dim["groups"])
    assert [c["key"] for c in detail["conditions"]["conditions"] if c["hidden"] is None] == ["diabetes"]
    lr = detail["last_readings"]
    assert lr["hidden"] is None and lr["simulated"] == lr["readmitted"]["with_readings"] + lr["not_readmitted"]["with_readings"]
    for side in ("readmitted", "not_readmitted"):
        assert lr[side]["no_readings"] == 0 and lr[side]["with_readings"] >= 11
    assert lr["undated"] == 0
    assert page["contact"]["monitored_now"] == 5 + 30
    # The forecast made before writing agrees.
    forecast = prepare_demo.forecast_panels(bulk, 1)
    assert forecast["enough"] and forecast["readings"] and forecast["conditions"] == ["Diabetes"]
    assert (forecast["readmitted"], forecast["not_readmitted"]) == (lr["readmitted"]["known"], lr["not_readmitted"]["known"] - 1)
    checked = prepare_demo.panel_check(db, HID, TODAY)
    assert checked["enough"] and checked["readings"] and checked["conditions"] == forecast["conditions"]
    past = [e for e in bulk if not e["live"]]
    assert len(checked["who"]) == 5 and report["draw"]["readmitted"] == sum(e["readmitted"] for e in past)


def test_a_small_crowd_is_held_to_the_panels_floor_and_says_so(crowd):
    db = crowd
    _, bulk, report = set_up(db)
    past = [e for e in bulk if not e["live"]]
    # 30 patients expect about 9 readmissions, so the 18% quota is 7: the floor of 11 wins.
    assert report["draw"]["floor"] == "raised" and report["draw"]["readmitted"] == 11
    assert report["draw"]["quota"] < 11 and sum(e["readmitted"] for e in past) == 11
    assert (sum(1 for e in past if e["readmitted"] and e["band"] == "High")
            >= sum(1 for e in past if e["readmitted"] and e["band"] == "Low"))
    assert page_of(db)["readmission_detail"]["last_readings"]["hidden"] is None
    # So the page does not say "drawn 18% below" of a run where observed is above expected.
    page = page_of(db)
    assert page["readmissions"]["demo_effect"] is None and page["savings"]["measured"]["demo_effect"] is None
    for doc in db["readmission_outcomes"].find({"demo": True}):
        assert "demo_effect" not in doc and "18%" not in doc["note"] and "adjusted so" in doc["note"]


def test_a_crowd_big_enough_for_the_quota_claims_the_stated_effect(crowd):
    db = crowd
    _, bulk, report = set_up(db, count=90)
    past = [e for e in bulk if not e["live"]]
    assert len(past) == 45 and report["draw"]["floor"] is None
    assert report["draw"]["readmitted"] == report["draw"]["quota"] == sum(e["readmitted"] for e in past)
    docs = list(db["readmission_outcomes"].find({"demo": True}))
    assert len(docs) == 45 and all(d["demo_effect"] == 0.18 and "18% below" in d["note"] for d in docs)
    page = page_of(db)
    assert page["readmissions"]["demo_effect"] == 0.18 and page["savings"]["measured"]["demo_effect"] == 0.18
    m = page["savings"]["measured"]
    assert m["observed"] < m["expected"]                                 # fewer came back than expected


def test_alerts_about_weeks_set_aside_go_with_them_and_the_rest_stay(crowd):
    db = crowd
    _, bulk, _ = set_up(db)
    for e in (e for e in bulk if e["patient_id"].startswith("MIMIC-9")):
        i = int(e["patient_id"][6:]) - 9000
        gone4 = e["keep"] is not None and e["keep"] < 4
        for name in ("clinical_alerts", "notifications"):
            assert db[name].count_documents({"alert_id": f"AL-{i}-0"}) == 1
            assert db[name].count_documents({"alert_id": f"AL-{i}-4"}) == (0 if gone4 else 1)
    assert db["clinical_alerts"].count_documents({"created_at": {"$gte": "2026"}, "simulated": {"$ne": True}}) == 0


def test_running_again_gives_the_same_patients_whatever_the_last_demo_left(crowd):
    db = crowd
    _, bulk, _ = set_up(db)
    drop = ("_id", "recorded_at", "prepared_at", "prepared_local", "summary_refreshed")
    first = snapshot(db, drop)
    live = next(e["patient_id"] for e in bulk if e["live"])
    db["checkins"].insert_one({"patient_id": live, "discharge_date": "x", "week_number": 1})
    db["readmission_outcomes"].insert_one({"patient_id": live, "discharge_date": "x", "readmitted": False})
    set_up(db)
    assert snapshot(db, drop) == first
    assert db[prepare_demo.STATE].count_documents({}) == 66


def test_undo_puts_back_the_six_and_every_one_of_the_more(crowd):
    db = crowd
    before, rows_before = snapshot(db), dates(db)
    scenes, bulk, _ = set_up(db)
    with pytest.raises(RuntimeError, match="put the last run back first"):
        prepare_demo.prepare_bulk(db, HID, 60, TODAY, True, {p for _, p, _, _ in scenes})
    done = prepare_demo.undo(db, HID)
    assert sorted(done) == sorted(SCENE_IDS | {e["patient_id"] for e in bulk})
    after = snapshot(db)
    for name in ("weekly_monitoring", "clinical_alerts", "notifications"):
        assert after[name] == before[name]
    assert dates(db) == rows_before
    assert [d["patient_id"] for d in db["readmission_outcomes"].find()] == ["MIMIC-9091"]
    assert db["followups"].count_documents({}) == 0 and db["discharge_plans"].count_documents({}) == 0
    assert db[prepare_demo.STATE].count_documents({}) == 0
    assert prepare_demo.undo(db, HID) == []


def test_a_presenting_doctor_still_gets_exactly_the_six(crowd):
    from api import access
    db = crowd
    add_login(db, "casemanager@test.com", "case_manager")
    uid = add_login(db, "doctor@test.com", "doctor")
    scenes, bulk, _ = set_up(db, doctor="doctor@test.com")
    doctor = {"_id": uid, "role": "doctor", "hospital_id": HID, "email": "doctor@test.com"}
    assert set(access.patient_scope(db, doctor)) == {p for _, p, _, _ in scenes}


def test_the_sheet_says_what_was_done_and_what_to_watch(crowd):
    db = crowd
    scenes, bulk, report = set_up(db)
    sheet = prepare_demo.bulk_sheet(db, scenes, bulk, report, prepare_demo.panel_check(db, HID, TODAY), 1)
    for words in ("60 more:", "being monitored", "simulated 30-day outcome", "readmitted", "Demo data (simulated)",
                  "week-1 reading (2026-09-24)", "backfill_model_inputs", "18% below expected",
                  "simulated care-team activity"):
        assert words in sheet
    assert "last stay" not in sheet


def test_the_care_teams_word_replaces_a_simulated_one(crowd):
    db = crowd
    _, bulk, _ = set_up(db)
    pid = next(e["patient_id"] for e in bulk if not e["live"])
    outcomes.record(db, {"_id": "u", "role": "case_manager", "name": "CM"}, None, pid, False, today=TODAY)
    doc = db["readmission_outcomes"].find_one({"patient_id": pid})
    assert "demo" not in doc and "outcome_simulated" not in doc
    assert page_of(db)["readmissions"]["demo"] == 29


# ---- simulated care-team activity (--count)
YESTERDAY = TODAY - dt.timedelta(days=1)


def day_of(value):
    """The date of an alert's "YYYY-MM-DD HH:MM:SS" string or of a datetime."""
    return dt.date.fromisoformat(str(value)[:10])


def test_simulated_alerts_are_closed_labelled_and_inside_the_patients_own_days(crowd):
    db = crowd
    _, bulk, _ = set_up(db)
    by = {e["patient_id"]: e for e in bulk}
    alerts = list(db["clinical_alerts"].find({"simulated": True}))
    assert len(alerts) > 10 and {a["patient_id"] for a in alerts} <= set(by)
    assert len({a["alert_id"] for a in alerts}) == len(alerts)
    for a in alerts:
        e = by[a["patient_id"]]
        assert a["status"] in ("responded", "dismissed") and a["acknowledged_at"]
        assert a["week_number"] is None and a["doctor_id"] == "DR-1" and a["doctor_name"] == "Dr Amina Rahman"
        assert a["simulated"] and a["demo"] and a["routing_reason"] == "Demo data (simulated)"
        assert a["forecast"]["current_band"] == e["band"] and a["patient"]["discharge_date"] == e["target"].isoformat()
        if a["status"] == "responded":
            assert a["response"]["doctor_name"] == "Demo data (simulated)"
            assert a["response"]["recommendation"].startswith("Demo data (simulated)")
        else:
            assert a["dismissal_reason"] == "Demo data (simulated)" and a["response"] is None
        assert db["notifications"].count_documents({"alert_id": a["alert_id"]}) == 0
        raised = day_of(a["created_at"])
        assert e["target"] + dt.timedelta(days=8) <= raised <= e["target"] + dt.timedelta(days=30)
        if e["readmit_date"]:
            assert raised < e["readmit_date"]
        stamps = [a["created_at"], a["acknowledged_at"], (a["response"] or {}).get("responded_at") or a["dismissed_at"]]
        assert stamps == sorted(stamps) and all(day_of(t) <= YESTERDAY for t in stamps)
        if e["readmit_date"]:
            assert all(day_of(t) < e["readmit_date"] for t in stamps)      # answered before they came back
    assert {e["band"] for e in bulk if any(a["patient_id"] == e["patient_id"] for a in alerts)} >= {"High", "Medium"}
    assert any(a["status"] == "dismissed" for a in alerts) and any(a["status"] == "responded" for a in alerts)


def test_a_simulated_alert_is_closed_before_the_patient_comes_back():
    target = TODAY - dt.timedelta(days=40)
    plan = [{"patient_id": f"MIMIC-{i}", "band": "High", "group": "general", "score": 70.0, "target": target,
             "readmit_date": target + dt.timedelta(days=9)} for i in range(300)]    # back the day after the first alert
    alerts = prepare_demo._sim_alerts(plan, TODAY, {})
    assert alerts and len(alerts) < 300                                             # some answered on day 9 or later are dropped
    assert all(day_of(a["created_at"]) == target + dt.timedelta(days=8) for a in alerts)
    for a in alerts:
        closed = (a["response"] or {}).get("responded_at") or a["dismissed_at"]
        assert day_of(closed) < target + dt.timedelta(days=9)


def test_simulated_followups_are_done_labelled_and_leave_nothing_open(crowd):
    db = crowd
    _, bulk, _ = set_up(db)
    by = {e["patient_id"]: e for e in bulk}
    docs = list(db["followups"].find({"simulated": True}))
    assert len(docs) > 10 and len({d["patient_id"] for d in docs}) == len(docs)
    assert db["followups"].count_documents({}) == len(docs)
    assert {d["outcome"] for d in docs} <= {"booked", "unreachable", "not_needed"} and len({d["outcome"] for d in docs}) == 3
    for d in docs:
        e = by[d["patient_id"]]
        assert d["status"] == "done" and d["demo"] and d["source"] == "demo"
        assert "active_patient" not in d and "appointment" not in d and "reason" not in d
        assert d["requested_by"] == d["done_by"] == d["taken_by"] == prepare_demo.DEMO_BY
        assert d["note"] == d["outcome_note"] == "Demo data (simulated)"
        assert e["target"] + dt.timedelta(days=2) <= day_of(d["requested_at"]) <= day_of(d["done_at"]) <= YESTERDAY
        if e["readmit_date"]:
            assert day_of(d["done_at"]) < e["readmit_date"]
        if d["outcome"] == "unreachable":
            assert len({day_of(t["at"]) for t in d["tries"]}) == 3 and all(t["result"] == "no_answer" for t in d["tries"])
        assert all(h["by"] == prepare_demo.DEMO_BY for h in d["history"]) and d["history"][-1]["action"] == "done"


def test_every_bulk_patient_gets_a_simulated_checklist_and_most_are_complete(crowd):
    db = crowd
    _, bulk, _ = set_up(db)
    plans = {d["patient_id"]: d for d in db["discharge_plans"].find({"simulated": True})}
    assert set(plans) == {e["patient_id"] for e in bulk} and db["discharge_plans"].count_documents({}) == 60
    for e in bulk:
        doc = plans[e["patient_id"]]
        assert doc["discharge_date"] == e["target"].isoformat() and doc["demo"]
        assert all(t["by"] == prepare_demo.DEMO_BY and t["done"] for t in doc["checklist"].values())
        assert "social_screened" not in doc["checklist"]                     # ticks itself from the answers
    done = discharge_plan.complete_for(db, [(e["patient_id"], e["target"].isoformat()) for e in bulk])
    assert len(done) == 60 and sum(done.values()) >= 30


def test_the_counts_reach_the_outcomes_page(crowd):
    from api import access
    db = crowd
    _, bulk, report = set_up(db)
    view = access.ScopedDB(db, CM, access.patient_scope(db, CM))
    since = dt.datetime(2026, 1, 1)
    alerts = outcomes._alerts(view, since)
    assert alerts["simulated"] == alerts["raised"] == report["activity"]["alerts"] > 0
    assert alerts["answered"] == report["activity"]["answered"] and alerts["dismissed"] == report["activity"]["dismissed"]
    assert alerts["median_hours_to_acknowledge"] is not None and alerts["median_hours_to_answer"] is not None
    follow = outcomes._followups(db, view, since.replace(tzinfo=dt.timezone.utc))
    assert follow["simulated"] == follow["requested"] == follow["done"] == report["activity"]["followups"] > 0
    by = {o["key"]: o["count"] for o in follow["outcomes"]}
    assert {k: by[k] for k in ("booked", "unreachable", "not_needed")} == report["activity"]["by_outcome"]
    rows = list(db["patient_worklist"].find({"patient_id": {"$in": [e["patient_id"] for e in bulk]}}))
    plans = discharge_plan.summary(db, rows)
    assert plans["simulated"] == plans["with_plan"] == 60 and plans["complete"] == report["activity"]["complete"]
    assert report["activity"]["plans"] == 60


def test_a_simulated_alert_does_not_meet_the_nightly_forecast(crowd):
    db = crowd
    set_up(db)
    mine = db["clinical_alerts"].find_one({"simulated": True})
    before = dict(mine)
    alert, created = doctor_service.create_alert(
        db, mine["patient_id"], {"severity": "high", "as_of_week": 2, "clinical_group": "general"}, {"hospital_id": HID})
    assert created is True and alert["alert_id"] != mine["alert_id"]
    assert db["clinical_alerts"].find_one({"alert_id": mine["alert_id"]}) == before


def test_a_preview_reports_the_activity_and_writes_none(crowd):
    db = crowd
    scenes = prepare_demo.prepare(db, HID, TODAY)
    before = snapshot(db)
    plan, report = prepare_demo.prepare_bulk(db, HID, 60, TODAY, False, {p for _, p, _, _ in scenes})
    act = report["activity"]
    assert act["alerts"] > 0 and act["plans"] == 60 and act["answered"] + act["dismissed"] == act["alerts"]
    assert sum(act["by_outcome"].values()) == act["followups"]
    assert snapshot(db) == before and db["followups"].count_documents({}) == 0
    # The same counts as a real run writes.
    prepare_demo.prepare(db, HID, TODAY, write=True)
    _, written = prepare_demo.prepare_bulk(db, HID, 60, TODAY, True, {p for _, p, _, _ in scenes})
    assert written["activity"] == act
    assert db["clinical_alerts"].count_documents({"simulated": True}) == act["alerts"]


def test_simulated_activity_goes_with_undo_even_though_it_is_back_dated(crowd):
    db = crowd
    alerts_before = db["clinical_alerts"].count_documents({})
    set_up(db)
    assert db["clinical_alerts"].count_documents({"simulated": True}) > 0
    prepare_demo.undo(db, HID)
    for name in ("clinical_alerts", "followups", "discharge_plans"):
        assert db[name].count_documents({"simulated": True}) == 0
    assert db["clinical_alerts"].count_documents({}) == alerts_before          # the old alerts are back


def run_cli(monkeypatch, capsys, db, *args):
    """prepare_demo.main() against the test database (never the .env one)."""
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr("api.main.db", db)
    monkeypatch.setattr(sys, "argv", ["prepare_demo.py", "--hospital", HID, *args])
    capsys.readouterr()
    try:
        prepare_demo.main()
    except SystemExit as stop:
        return f"exit {stop.code}\n" + capsys.readouterr().out
    return capsys.readouterr().out


def test_the_command_line_previews_writes_warns_and_puts_back(crowd, monkeypatch, capsys):
    db = crowd
    assert run_cli(monkeypatch, capsys, db, "--count", "501").startswith("exit 1")
    assert db[prepare_demo.STATE].count_documents({}) == 0
    out = run_cli(monkeypatch, capsys, db, "--count", "20")
    assert "below 44" in out and "nothing written" in out and db[prepare_demo.STATE].count_documents({}) == 0
    out = run_cli(monkeypatch, capsys, db, "--count", "60")
    assert "60 more:" in out and "expected:" in out and "nothing written" in out
    assert db[prepare_demo.STATE].count_documents({}) == 0
    out = run_cli(monkeypatch, capsys, db, "--count", "60", "--yes")
    assert "ready for the demo." in out and "Who comes back now:" in out
    assert db[prepare_demo.STATE].count_documents({}) == 66
    out = run_cli(monkeypatch, capsys, db)
    assert "also has 60 more" in out and db[prepare_demo.STATE].count_documents({}) == 66
    out = run_cli(monkeypatch, capsys, db, "--undo")
    assert "would put back 66 patient(s) (60 of them from --count)" in out
    run_cli(monkeypatch, capsys, db, "--yes")                      # no --count: the six only, the rest put back
    assert db[prepare_demo.STATE].count_documents({}) == 6
    assert "put back 6 patient(s)" in run_cli(monkeypatch, capsys, db, "--undo", "--yes")


def test_a_patient_with_the_new_dataset_id_can_be_brought_to_life(crowd):
    """After scripts/rename_patient_ids.py the dataset patients are PT-<n>; the old MIMIC-<n> ones still work."""
    db = crowd
    when = dt.date(2014, 7, 1)
    crowd_person(db, "PT-9500", "Low", "general", ["general"], when)
    crowd_weeks(db, "PT-9500", "Low", "general", when)
    taken = {p for _, p in prepare_demo.choose(db, HID)}
    plan, _ = prepare_demo.choose_bulk(db, HID, 500, taken, TODAY)
    chosen = {e["patient_id"] for e in plan}
    assert "PT-9500" in chosen and "MIMIC-9000" in chosen and "TYPED-1" not in chosen


def test_a_live_patient_whose_last_whole_week_was_no_reading_is_given_another_day(crowd):
    db = crowd
    taken = {p for _, p in prepare_demo.choose(db, HID)}
    plan, _ = prepare_demo.choose_bulk(db, HID, 60, taken, TODAY)
    silent = [e for e in plan if e["live"] and e["patient_id"].startswith("MIMIC-9")
              and (int(e["patient_id"][6:]) - 9000) % 5 == 0]
    assert silent and all(not e["quiet"] and not 22 <= e["days"] <= 28 for e in silent)    # week 3 is silent
    weeks = {0: (0, True), 1: (7, True), 2: (14, False)}
    assert prepare_demo._quiet(weeks, 15) and not prepare_demo._quiet(weeks, 10)      # no reading at week 2 / 3 days ago
    assert prepare_demo._quiet({0: (0, True), 1: (7, True)}, 20)                      # the last reading is 13 days old
    only = {0: (0, False), 1: (7, True)}
    assert prepare_demo._quiet(only, 3)                                                # unavoidable: counted, not hidden
    live = [dict(e, quiet=i < 2) for i, e in enumerate(plan) if e["live"]]
    sheet = prepare_demo.bulk_sheet(db, [], live, {"asked": 60, "found": 91, "kept_out": 0, "linked": 0, "no_week1": 0,
                                                   "topped_up": 0, "by_band": {}, "by_group": {}}, {}, 0)
    assert "(2 of them have gone quiet)" in sheet


def test_a_patient_whose_week_one_was_not_in_the_first_week_home_is_not_chosen(crowd):
    db = crowd
    taken = {p for _, p in prepare_demo.choose(db, HID)}
    before = {e["patient_id"] for e in prepare_demo.choose_bulk(db, HID, 60, taken, TODAY)[0]}
    pid = sorted(before)[0]
    db["weekly_monitoring"].update_one({"patient_id": pid, "week_number": 1}, {"$set": {"days_after_discharge": 10}})
    disch = dt.date.fromisoformat(db["patient_worklist"].find_one({"patient_id": pid})["discharge_date"])
    db["weekly_monitoring"].update_one({"patient_id": pid, "week_number": 1},
                                       {"$set": {"week_date": (disch + dt.timedelta(days=10)).isoformat()}})
    plan, report = prepare_demo.choose_bulk(db, HID, 60, taken, TODAY)
    assert pid not in {e["patient_id"] for e in plan} and report["no_week1"] == 2


def test_the_risk_bell_markers_people_had_before_survive_and_those_made_since_go(crowd):
    db = crowd
    pid = "MIMIC-9001"
    mark = lambda at, week: db["risk_watch_seen"].insert_one(            # noqa: E731
        {"user_id": "u", "patient_id": pid, "week_number": week, "seen_at": at.isoformat()})
    mark(dt.datetime(2026, 9, 1, tzinfo=dt.timezone.utc), 1)
    _, bulk, _ = set_up(db)
    assert pid in {e["patient_id"] for e in bulk}
    mark(dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=5), 2)
    prepare_demo.undo(db, HID)
    assert [m["week_number"] for m in db["risk_watch_seen"].find()] == [1]


def test_undo_refreshes_the_scenes_even_if_putting_back_the_rest_fails(crowd, monkeypatch):
    db = crowd
    set_up(db)
    refreshed = []
    monkeypatch.setattr(prepare_demo, "_refresh", lambda db, pids: refreshed.append(set(pids)))
    monkeypatch.setattr(prepare_demo, "_undo_bulk", lambda db, hospital: (_ for _ in ()).throw(RuntimeError("crash")))
    with pytest.raises(RuntimeError, match="crash"):
        prepare_demo.undo(db, HID)
    assert refreshed == [SCENE_IDS]


# ------------------------------------------------------------ --as-of: set up before the demo day
HIGH_IN_HORDE = 100


@pytest.fixture
def horde(db):
    """300 more dataset patients (100 High), enough for the High cap, the quiet ones and open follow-ups."""
    for i in range(300):
        pid, group = f"MIMIC-{80000 + i}", PLAN_GROUPS[i % 4]
        band = "High" if i < HIGH_IN_HORDE else ("Medium", "Low")[i % 2]
        disch = dt.date(2014, 6, 1) + dt.timedelta(days=i)
        crowd_person(db, pid, band, group, [group], disch)
        crowd_weeks(db, pid, band, group, disch)
    return db


def set_up_for(db, as_of, run, count=240):
    scenes = prepare_demo.prepare(db, HID, as_of, write=True, run=run)
    bulk, report = prepare_demo.prepare_bulk(db, HID, count, as_of, True, {p for _, p, _, _ in scenes}, run=run)
    return scenes, bulk, report


@pytest.mark.parametrize("ahead", [1, 3])
def test_nothing_is_dated_after_the_day_of_the_run(horde, ahead):
    db = horde
    run, as_of = TODAY, TODAY + dt.timedelta(days=ahead)
    before, rows_before = snapshot(db, ("summary_refreshed",)), dates(db)
    scenes, bulk, _ = set_up_for(db, as_of, run)
    moved = [p for _, p, _, _ in scenes] + [e["patient_id"] for e in bulk]
    mine = {"patient_id": {"$in": moved}}
    for row in db["patient_worklist"].find(mine):
        assert day_of(row["discharge_date"]) <= run
    assert max(day_of(w["week_date"]) for w in db["weekly_monitoring"].find(mine)) <= run
    for c in db["checkins"].find(mine):
        assert day_of(c["week_date"]) <= run and c["at"].replace(tzinfo=None) <= dt.datetime.combine(
            run, dt.time(12))
        assert c["at"].hour == (0 if day_of(c["week_date"]) == run else 12)
    day_before = run - dt.timedelta(days=1)
    for a in db["clinical_alerts"].find({"simulated": True}):
        response = a["response"] or {}
        for stamp in (a["created_at"], a["acknowledged_at"], response.get("responded_at") or a["dismissed_at"]):
            assert day_of(stamp) <= day_before
    for f in db["followups"].find():
        assert day_of(f["requested_at"]) <= day_before and (f["status"] == "open" or day_of(f["done_at"]) <= day_before)
    for plan_doc in db["discharge_plans"].find():
        assert day_of(plan_doc["created_at"]) <= run
        assert plan_doc["created_at"].hour == (0 if day_of(plan_doc["created_at"]) == run else 9)
    for o in db["readmission_outcomes"].find({"demo": True}):
        assert day_of(o["discharge_date"]) <= run and (o["readmit_date"] is None or day_of(o["readmit_date"]) <= run)
    # The past patients' 30 days are over on the day of the run; the live ones' are not on the demo day.
    for e in bulk:
        if e["live"]:
            assert max(1, ahead) <= (as_of - e["target"]).days <= 30
        else:
            assert (run - e["target"]).days > 30 and (as_of - e["target"]).days <= 60
    first = snapshot(db, ("_id", "recorded_at", "prepared_at", "prepared_local", "summary_refreshed"))
    set_up_for(db, as_of, run)                                          # a re-run gives the same result
    assert snapshot(db, ("_id", "recorded_at", "prepared_at", "prepared_local", "summary_refreshed")) == first
    prepare_demo.undo(db, HID)
    after = snapshot(db, ("summary_refreshed",))
    for name in ("weekly_monitoring", "clinical_alerts", "notifications"):
        assert after[name] == before[name]
    assert dates(db) == rows_before and db["followups"].count_documents({}) == 0
    assert db["readmission_outcomes"].count_documents({}) == 0 and db["checkins"].count_documents({}) == 0


def test_a_date_after_the_run_stops_the_more_patients_before_any_write(crowd):
    db = crowd
    for i in range(90):                  # a sixth week, which would land in the future on a patient past day 30
        pid = f"MIMIC-{9000 + i}"
        disch = dt.date(2014, 6, 1) + dt.timedelta(days=i)
        db["weekly_monitoring"].insert_one({"patient_id": pid, "week_number": 10, "observed": True,
                                            "week_date": (disch + dt.timedelta(days=70)).isoformat()})
    taken = {p for _, p in prepare_demo.choose(db, HID)}
    before = snapshot(db)
    with pytest.raises(RuntimeError, match="nothing written"):
        prepare_demo.prepare_bulk(db, HID, 60, TODAY, True, taken)
    assert snapshot(db) == before


def test_the_high_cap_applies_only_above_200(horde):
    db = horde
    taken = {p for _, p in prepare_demo.choose(db, HID)}
    _, report = prepare_demo.choose_bulk(db, HID, 200, taken, TODAY)
    assert report["by_band"] == {"High": 60, "Medium": 70, "Low": 70}                  # the usual shares
    plan, report = prepare_demo.choose_bulk(db, HID, 240, taken, TODAY)
    cap = round(HIGH_IN_HORDE * 60 / prepare_demo.SPAN_DAYS)                            # 56, under 30% of 240
    assert cap < round(240 * 0.30)
    assert report["by_band"] == {"High": cap, "Medium": 84, "Low": 240 - cap - 84}
    # Half of them live, half past: High discharges at one rate over days 1-60.
    high = [e for e in plan if e["band"] == "High"]
    assert abs(sum(e["live"] for e in high) - sum(not e["live"] for e in high)) <= 1


@pytest.mark.parametrize("ahead", [0, 1, 3])
def test_a_few_live_patients_have_gone_quiet_on_the_run_and_on_the_demo_day(horde, ahead):
    db = horde
    as_of = TODAY + dt.timedelta(days=ahead)
    _, bulk, _ = set_up_for(db, as_of, TODAY)
    live = [e for e in bulk if e["live"]]
    quiet = [e for e in live if e["quiet"]]
    assert len(live) == 120 and len(quiet) == 2                                        # min(6, live // 50)
    for e in quiet:
        weeks = series(db, e["patient_id"])
        assert weeks[-1]["risk_band"] in ("Medium", "High") and weeks[-1]["observed"]
        for day in (TODAY, as_of):
            assert contact_gap(weeks, day)["overdue"]
        assert contact_gap(weeks, as_of)["days_without_contact"] <= 17
    for e in live:
        if not e["quiet"]:
            assert not contact_gap(series(db, e["patient_id"]), as_of)["overdue"]


@pytest.mark.parametrize("ahead", [1, 3])
def test_a_few_follow_ups_are_left_open_none_overdue_and_undo_takes_them(horde, ahead):
    from api import followups
    db = horde
    as_of = TODAY + dt.timedelta(days=ahead)
    taken = {p for _, p in prepare_demo.choose(db, HID)}
    plan, _ = prepare_demo.choose_bulk(db, HID, 240, taken, as_of, TODAY)
    first = prepare_demo._sim_open_followups(plan, HID, TODAY, set())
    assert len(first) == 3                                                             # min(6, live // 40)
    # Someone already has a request open for one of them: that patient is passed over.
    asked = first[0]["patient_id"]
    mine = {"patient_id": asked, "active_patient": asked, "hospital_id": HID, "status": "open", "urgency": "routine",
            "note": "", "requested_by": {"id": "u", "name": "Dr A"}, "requested_at": dt.datetime(2014, 1, 1)}
    db["followups"].insert_one(dict(mine))
    _, bulk, report = set_up_for(db, as_of, TODAY)
    opened = list(db["followups"].find({"status": "open", "simulated": True}))
    assert len(opened) == report["activity"]["open"] == 3
    assert asked not in {f["patient_id"] for f in opened} and db["followups"].count_documents({"patient_id": asked, "status": "open"}) == 1
    by = {e["patient_id"]: e for e in bulk}
    done = {f["patient_id"] for f in db["followups"].find({"status": "done"})}
    demo_day_end = dt.datetime.combine(as_of, dt.time(23, 59), tzinfo=dt.timezone.utc)
    for f in opened:
        e = by[f["patient_id"]]
        assert e["live"] and e["band"] in ("High", "Medium") and f["patient_id"] not in done
        assert (TODAY - e["target"]).days >= 6 and e["target"] < f["requested_at"].date() < TODAY
        assert f["active_patient"] == f["patient_id"] and f["urgency"] == ("urgent" if e["band"] == "High" else "routine")
        assert f["simulated"] and f["demo"] and f["source"] == "demo" and f["alert_id"] is None
        assert f["note"] == f["requested_by"]["name"] == "Demo data (simulated)"
        assert [h["action"] for h in f["history"]] == ["requested"] and f["notes"] == []
        assert not followups.is_overdue(f, demo_day_end)
        assert followups.public(f)["status"] == "open"
    sheet = prepare_demo.bulk_sheet(db, [], bulk, report, {}, 0)
    assert "3 follow-up requests left open" in sheet
    # Taken during the demo, it still goes; the real request stays.
    db["followups"].update_one({"_id": opened[0]["_id"]}, {"$set": {"status": "in_progress", "taken_by": {"id": "u"}}})
    prepare_demo.undo(db, HID)
    assert [f["patient_id"] for f in db["followups"].find()] == [asked]


def test_the_command_line_limits_how_far_ahead_the_demo_day_may_be(crowd, monkeypatch, capsys):
    from ingestion import scheduler
    db = crowd
    monkeypatch.setattr(scheduler, "today", lambda: TODAY)
    day = lambda n: (TODAY + dt.timedelta(days=n)).isoformat()  # noqa: E731
    out = run_cli(monkeypatch, capsys, db, "--as-of", day(-1))
    assert out.startswith("exit 1") and "in the past" in out
    out = run_cli(monkeypatch, capsys, db, "--as-of", day(4), "--yes")
    assert out.startswith("exit 1") and "at most 3 days before" in out
    out = run_cli(monkeypatch, capsys, db, "--as-of", day(10))
    assert f"(previewing as if run on {day(9)})" in out and "nothing written" in out
    assert db[prepare_demo.STATE].count_documents({}) == 0
    for status in ("applying", "undoing"):
        db["discharge_spread"].replace_one({"_id": "spread"}, {"_id": "spread", "status": status}, upsert=True)
        out = run_cli(monkeypatch, capsys, db, "--yes")
        assert out.startswith("exit 1") and "finish that first" in out
    assert db[prepare_demo.STATE].count_documents({}) == 0
    db["discharge_spread"].update_one({"_id": "spread"}, {"$set": {"status": "applied"}})
    out = run_cli(monkeypatch, capsys, db, "--as-of", day(3), "--yes")
    assert "ready for the demo." in out
    assert db["patient_worklist"].find_one({"patient_id": "MIMIC-1"})["discharge_date"] == day(0)   # home 3 days then


@pytest.mark.parametrize("uri, host, atlas", [
    ("mongodb+srv://demo-user:s3cr3t-pw@cluster0.ab1.mongodb.net/?retryWrites=true", "cluster0.ab1.mongodb.net", True),
    ("mongodb://demo-user:s3cr3t%40pw@proxy.rlwy.net:5433/neuroshield", "proxy.rlwy.net:5433", False),
    ("mongodb://demo-user:s3cr3t@p/w?x@host.internal:27017", "host.internal:27017", False),
    ("mongodb://localhost:27017", "localhost:27017", False),
    # An "@" in an option is not the end of the login.
    ("mongodb+srv://demo-user:s3cr3t@cluster0.ab1.mongodb.net/?appName=x@y", "cluster0.ab1.mongodb.net", True),
    ("mongodb://db.example.com:27017/?appName=x@y", "db.example.com:27017", False),
    ("mongodb://a.example.com:27017,b.example.com:27017/db", "a.example.com:27017,b.example.com:27017", False),
    # Not clearly a host: nothing of it is printed.
    ("mongodb://demo-user:s3cr3t", "unknown", False),
    ("mongodb://demo-user:12345", "unknown", False),
    ("mongodb://demo-user:s3/cr3t", "unknown", False),
    ("mongodb://demo-user:s3cr3t@", "unknown", False),
    ("mongodb://demo-user:s3cr3t/?a=b@host.internal", "unknown", False),
    ("demo-user:s3cr3t@host.internal", "unknown", False),
])
def test_the_target_line_never_shows_the_login(monkeypatch, uri, host, atlas):
    monkeypatch.setenv("MONGO_URI", uri)
    line = prepare_demo.target_line("neuroshield")
    assert line.startswith(f"database: neuroshield   host: {host}")
    assert ("rollback copy, not the live site" in line) is atlas
    assert not any(part in line for part in ("demo-user", "s3cr3t", "cr3t", "12345", "appName"))


# ------------------------------------------------------------ stopping part-way
class Stop(Exception):
    pass


WRITES = ("insert_one", "insert_many", "delete_one", "delete_many", "update_one", "update_many", "replace_one",
          "bulk_write")


def stop_at(m, n):
    """The program stops just after its n-th write (a write made inside another counts once)."""
    from mongomock.collection import Collection
    seen = {"writes": 0, "inside": False}
    for name in WRITES:
        def write(self, *a, _real=getattr(Collection, name), **k):
            if seen["inside"]:
                return _real(self, *a, **k)
            seen["inside"] = True
            try:
                out = _real(self, *a, **k)
            finally:
                seen["inside"] = False
            seen["writes"] += 1
            if seen["writes"] == n:
                raise Stop()
            return out
        m.setattr(Collection, name, write)


def copy_of(db):
    copy = mongomock.MongoClient()["neuroshield"]
    for name in db.list_collection_names():
        docs = list(db[name].find())
        if docs:
            copy[name].insert_many(docs)
    return copy


def every_stop(monkeypatch, start, action):
    """A copy of `start` for each write `action` makes, stopped just after that write."""
    for n in itertools.count(1):
        db = copy_of(start)
        with monkeypatch.context() as m:
            stop_at(m, n)
            try:
                action(db)
                return
            except Stop:
                pass
        yield db


def everything(db):
    """Every collection, without what the worklist summary works out."""
    import spread_discharges
    out = {}
    for name in db.list_collection_names():
        docs = [{k: v for k, v in d.items() if k not in spread_discharges.DERIVED} for d in db[name].find()]
        if docs:
            out[name] = sorted(docs, key=lambda d: str(d["_id"]))
    return out


DOCTOR = "doctor@test.com"


def move_in(db, doctor=DOCTOR):
    prepare_demo.prepare(db, HID, TODAY, write=True, doctor=doctor)


def as_written_before(db):
    """The put-back records as an earlier version wrote them: no original rows or weeks."""
    db["demo_prep"].update_many({}, {"$unset": {"rows_before": "", "weeks_before": "", "doctor_absent": ""}})


@pytest.fixture
def lived_in(db):
    """The demo patients with more for a put-back to give back: an old alert's notification, a
    mood answer of their own on a week the demo writes one on, a record with no doctor."""
    db["notifications"].insert_one({"alert_id": "OLD", "patient_id": "MIMIC-1", "created_at": "2014-03-08 10:00:00"})
    db["weekly_monitoring"].update_one({"patient_id": "MIMIC-4", "week_number": 2},
                                       {"$set": {"mood": {"week_number": 2, "phq2": 1}}})
    db["care_actions"].update_one({"patient_id": "MIMIC-2"}, {"$unset": {"assigned_doctor_id": ""}})
    return db


def test_a_demo_stopped_after_any_write_is_put_back_exactly(lived_in, monkeypatch):
    start, stops = everything(lived_in), 0
    for half in every_stop(monkeypatch, lived_in, move_in):
        prepare_demo.undo(half, HID)
        stops += 1
        assert everything(half) == start, stops
    assert stops > 40


def test_a_put_back_stopped_after_any_write_finishes_the_same(lived_in, monkeypatch):
    start, stops = everything(lived_in), 0
    move_in(lived_in)
    for half in every_stop(monkeypatch, lived_in, lambda d: prepare_demo.undo(d, HID)):
        prepare_demo.undo(half, HID)
        stops += 1
        assert everything(half) == start, stops
    assert stops > 40
    prepare_demo.undo(lived_in, HID)                                       # and a second time changes nothing
    assert everything(lived_in) == start


def test_an_earlier_versions_record_is_put_back_after_a_stop_at_any_write(db, monkeypatch):
    db["notifications"].insert_one({"alert_id": "OLD", "patient_id": "MIMIC-1", "created_at": "2014-03-08 10:00:00"})
    start, stops = everything(db), 0
    move_in(db)
    as_written_before(db)
    for half in every_stop(monkeypatch, db, lambda d: prepare_demo.undo(d, HID)):
        prepare_demo.undo(half, HID)
        stops += 1
        assert everything(half) == start, stops
    assert stops > 40


@pytest.mark.parametrize("weeks_back", [0, 1, 99])
def test_an_earlier_versions_put_back_that_stopped_part_way_is_finished(db, weeks_back):
    start = everything(db)
    move_in(db)
    as_written_before(db)
    # As that version's undo went: the list rows back first, then the weeks, then what was set aside.
    for st in list(db["demo_prep"].find({"kind": {"$ne": "doctor"}})):
        pid, days = st["patient_id"], -st["shift_days"]
        for row in db["patient_worklist"].find({"patient_id": pid}):
            db["patient_worklist"].update_one({"_id": row["_id"]}, {"$set": {
                k: prepare_demo._shift(row[k], days) for k in ("admit_date", "discharge_date")}})
        for w in list(db["weekly_monitoring"].find({"patient_id": pid, "reported_by": {"$exists": False}}))[:weeks_back]:
            db["weekly_monitoring"].update_one({"_id": w["_id"]},
                                               {"$set": {"week_date": prepare_demo._shift(w["week_date"], days)}})
        if weeks_back == 99 and st["set_aside"]:
            db["weekly_monitoring"].insert_many(st["set_aside"])
    prepare_demo.undo(db, HID)
    assert everything(db) == start


def test_a_demo_doctor_an_earlier_run_left_unrecorded_is_taken_away(db):
    move_in(db)
    db["demo_prep"].delete_many({"kind": "doctor"})                 # registered, then stopped before the record
    move_in(db)
    assert db["demo_prep"].count_documents({"kind": "doctor"}) == 1
    prepare_demo.undo(db, HID)
    assert db["doctors"].count_documents({"email": DOCTOR}) == 0 and db["demo_prep"].count_documents({}) == 0


def test_a_future_date_is_found_before_anything_new_is_written(crowd, monkeypatch, capsys):
    from ingestion import scheduler
    db = crowd
    monkeypatch.setattr(scheduler, "today", lambda: TODAY)
    for i in range(90):                  # a sixth week, which would land in the future on a patient past day 30
        disch = dt.date(2014, 6, 1) + dt.timedelta(days=i)
        db["weekly_monitoring"].insert_one({"patient_id": f"MIMIC-{9000 + i}", "week_number": 10, "observed": True,
                                            "week_date": (disch + dt.timedelta(days=70)).isoformat()})
    start = everything(db)
    for args in (("--count", "60"), ("--count", "60", "--yes")):
        out = run_cli(monkeypatch, capsys, db, *args)
        assert out.startswith("exit 1") and "nothing was written" in out and everything(db) == start
    assert "ready for the demo." in run_cli(monkeypatch, capsys, db, "--yes")
    assert "would be after" not in run_cli(monkeypatch, capsys, db, "--count", "60")    # a preview over a demo
    out = run_cli(monkeypatch, capsys, db, "--count", "60", "--yes")
    assert out.startswith("exit 1") and "the last demo was put back; nothing else was written" in out
    assert everything(db) == start
