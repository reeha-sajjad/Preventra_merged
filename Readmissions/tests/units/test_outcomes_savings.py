"""What it saves (api/outcomes.py savings): readmissions avoided at this hospital, what they are
worth, and the projection from published figures.

Same accounts as test_isolation.py. The dollar figures are for the roles that see costs
(access.ACTIONS view_costs): for a case manager every key naming dollars must be missing from the
JSON itself, not hidden by the page. Hospital A's patients are A1-A4; the 30-day outcomes added
here all use the 10 April discharge the world fixture gives them.
"""
import datetime as dt
import json

import mongomock
import pytest

from api import access, discharge_plan, outcomes, roi_model
from ingestion import scheduler
from tests.units.test_isolation import A1, A2, A3, LATEST, as_user, main, patient_row, world  # noqa: F401


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(scheduler, "today", lambda: dt.date(2026, 6, 1))


def known(db, pid, score, readmitted, demo=False, effect=None):
    """A patient of hospital A, discharged 10 April, whose 30-day outcome is known - recorded by
    the care team, or simulated by the demo script when `demo`."""
    db["care_actions"].insert_one({"patient_id": pid, "hospital_id": "hosp-a", "notes": [],
                                   "assigned_nurse_ids": []})
    db["patient_worklist"].insert_one(patient_row(pid, LATEST, score))
    db["readmission_outcomes"].insert_one({
        "patient_id": pid, "discharge_date": "2026-04-10", "readmitted": readmitted,
        "readmit_date": "2026-04-20" if readmitted else None, "discharge_score": float(score),
        "discharge_band": "High" if score >= 60 else "Low", "hospital_id": "hosp-a",
        **({"demo": True, "outcome_simulated": True, **({"demo_effect": effect} if effect is not None else {})}
           if demo else {})})
    access.forget_hospital_lists()


def many(db, n, first, score, back=0, demo=False, effect=None):
    for i in range(n):
        known(db, f"MIMIC-{first + i}", score, i < back, demo, effect)


def savings(main, world, email="admin@a.test"):
    r = as_user(main, world, email).get("/api/outcomes")
    assert r.status_code == 200, r.text
    return r.json()["savings"]


def keys(value):
    """Every key at any depth."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from keys(v)


# ------------------------------------------------------------ measured
def test_measured_savings_count_the_demo_outcomes_and_say_how_many(main, world, clock):
    db = world["db"]
    many(db, 6, 6000, 50, back=2)
    many(db, 6, 6100, 50, back=1, demo=True, effect=0.18)
    m = savings(main, world)["measured"]
    assert m == {"min_group": 11, "known": 12, "demo": 6, "demo_effect": 0.18, "enough": True,
                 "expected": 6.0, "observed": 3, "avoided": 3.0,
                 "gross_usd": 48900, "delivery_usd": 4200, "net_usd": 44700}


def test_below_the_minimum_nothing_is_measured_or_priced(main, world, clock):
    db = world["db"]
    many(db, 10, 6000, 50, back=2)
    m = savings(main, world)["measured"]
    assert m == {"min_group": 11, "known": 10, "demo": 0, "demo_effect": None, "enough": False}
    assert not any("usd" in k for k in m)
    many(db, 4, 6100, 50, back=1, demo=True, effect=0.18)
    m = savings(main, world)["measured"]
    assert (m["known"], m["demo"], m["demo_effect"], m["enough"]) == (14, 4, 0.18, True)


def test_nothing_avoided_is_never_shown_as_savings(main, world, clock):
    many(world["db"], 12, 6000, 20, back=5)                 # 2.4 expected, 5 came back
    for email in ("admin@a.test", "ops@team.test"):
        m = savings(main, world, email)["measured"]
        assert m["avoided"] == -2.6 and m["expected"] == 2.4 and m["observed"] == 5
        assert not any("usd" in k for k in m)


def test_the_effect_is_none_when_the_demo_outcomes_do_not_say(main, world, clock):
    db = world["db"]
    many(db, 6, 6000, 50, back=2)
    many(db, 6, 6100, 50, back=2, demo=True)                # drawn before the effect was recorded
    page = as_user(main, world, "admin@a.test").get("/api/outcomes").json()
    assert page["savings"]["measured"]["demo"] == 6 and page["savings"]["measured"]["demo_effect"] is None
    assert page["readmissions"]["demo_effect"] is None
    many(db, 3, 6200, 50, back=1, demo=True, effect=0.18)   # demo outcomes at different effects
    many(db, 3, 6300, 50, back=1, demo=True, effect=0.30)
    assert as_user(main, world, "admin@a.test").get("/api/outcomes").json()["readmissions"]["demo_effect"] is None


def test_the_effect_reaches_the_readmissions_block(main, world, clock):
    many(world["db"], 12, 6000, 50, back=3, demo=True, effect=0.18)
    page = as_user(main, world, "cm@a.test").get("/api/outcomes").json()
    assert page["readmissions"]["demo"] == 12 and page["readmissions"]["demo_effect"] == 0.18


def test_the_care_teams_word_clears_the_demo_effect_with_the_demo_mark(main, world, clock):
    db = world["db"]
    many(db, 1, 6000, 50, back=0, demo=True, effect=0.18)
    r = as_user(main, world, "cm@a.test").post("/api/patients/MIMIC-6000/outcome", json={"readmitted": False})
    assert r.status_code == 200, r.text
    doc = db["readmission_outcomes"].find_one({"patient_id": "MIMIC-6000"})
    assert doc["readmitted"] is False
    assert not {"demo", "outcome_simulated", "demo_effect"} & set(doc)


# ------------------------------------------------------------ who sees dollars
def test_a_case_manager_gets_counts_and_no_dollar_key_at_all(main, world, clock):
    many(world["db"], 12, 6000, 50, back=3)
    s = savings(main, world, "cm@a.test")
    assert s["costs_shown"] is False
    assert not [k for k in keys(s) if "usd" in k]
    assert "$" not in json.dumps(s)
    assert {src["key"] for src in s["sources"]} == {"hcup_rate", "leppin", "project_red", "high_share"}
    assert s["measured"]["avoided"] == 3.0 and s["measured"]["observed"] == 3
    scenarios = s["projected"]["scenarios"]
    assert [sc["key"] for sc in scenarios] == ["cautious", "base", "strong"]
    assert all(set(sc["per_discharge"]) == {"readmissions_avoided"} for sc in scenarios)


@pytest.mark.parametrize("email", ["admin@a.test", "ops@team.test"])
def test_the_roles_that_see_costs_get_the_dollar_figures(main, world, clock, email):
    many(world["db"], 12, 6000, 50, back=3)
    s = savings(main, world, email)
    assert s["costs_shown"] is True and s["projected"]["readmission_cost_usd"] == 16300
    assert s["projected"]["delivery_cost_usd"] == 350 and s["projected"]["usd_price_year"] == 2020
    assert all({"gross_usd", "delivery_usd", "net_usd"} <= set(sc["per_discharge"]) for sc in s["projected"]["scenarios"])
    assert {src["key"] for src in s["sources"]} == {k["key"] for k in roi_model.SAVINGS_SOURCES}
    assert not any(k == "money" for k in keys(s))


# ------------------------------------------------------------ the High band's share
def test_the_high_share_comes_from_the_hospitals_own_scores(main, world, clock):
    p = savings(main, world, "admin@a.test")["projected"]            # A1-A4 score 40, 50, 60, 70
    assert p["high_share_of_readmissions"] == round(130 / 220, 4) and p["high_share_of_discharges"] == 0.5
    assert p["high_share_basis"] == "hospital" and p["scored_discharges"] == 4
    p = savings(main, world, "ops@team.test")["projected"]           # and B1, B2 at 80, 90
    assert p["high_share_of_readmissions"] == round(300 / 390, 4)
    assert p["high_share_of_discharges"] == round(4 / 6, 4) and p["scored_discharges"] == 6


def test_with_no_scored_discharges_the_published_testing_share_is_used(world):
    user = {"_id": "u", "role": "hospital_admin", "hospital_id": "hosp-a"}
    view = access.ScopedDB(mongomock.MongoClient()["empty"], user, [])
    assert outcomes._high_share(view, None) == {
        "high_share_of_readmissions": 0.601, "high_share_of_discharges": 0.345,
        "high_share_basis": "fallback", "scored_discharges": 0}
    assert outcomes._high_share(view, LATEST)["high_share_basis"] == "fallback"       # a batch with nobody in it


def test_per_discharge_figures_scale_to_the_published_formula(main, world, clock):
    p = savings(main, world)["projected"]
    base = next(sc for sc in p["scenarios"] if sc["base"])
    whole = roi_model.projected_savings(10000, p["high_share_of_readmissions"], p["high_share_of_discharges"])[1]
    assert base["per_discharge"]["gross_usd"] * 10000 == pytest.approx(whole["gross_usd"], abs=1)
    assert base["per_discharge"]["delivery_usd"] * 10000 == pytest.approx(whole["delivery_usd"], abs=1)
    assert base["per_discharge"]["readmissions_avoided"] * 10000 == pytest.approx(whole["readmissions_avoided"], abs=0.1)
    assert p["default_annual_discharges"] == 10000 and p["readmission_rate"] == 0.139


# ------------------------------------------------------------ what the notes count
def test_patients_whose_readings_are_simulated_are_counted(main, world, monkeypatch):
    db = world["db"]
    monkeypatch.setattr(scheduler, "today", lambda: dt.date(2026, 10, 15))
    db["weekly_monitoring"].delete_many({})
    db["weekly_monitoring"].insert_many([
        {"patient_id": A1, "week_number": 0, "risk_score": 50, "risk_band": "High", "week_date": "2026-10-01",
         "source": "simulated"},
        {"patient_id": A2, "week_number": 0, "risk_score": 10, "risk_band": "Low", "week_date": "2026-10-01"},
    ])
    db["patient_worklist"].update_many({"patient_id": {"$in": [A1, A2]}}, {"$set": {"discharge_date": "2026-10-01"}})
    c = as_user(main, world, "cm@a.test").get("/api/outcomes?days=30").json()["contact"]
    assert c["monitored_now"] == 2 and c["monitored_simulated"] == 1


def test_alerts_followups_and_plans_say_how_many_are_simulated(main, world):
    db = world["db"]
    user = {"_id": "u", "role": "hospital_admin", "hospital_id": "hosp-a"}
    view = access.ScopedDB(db, user, access.patient_scope(db, user))
    db["clinical_alerts"].delete_many({})
    db["clinical_alerts"].insert_many([
        {"alert_id": "R", "patient_id": A1, "status": "responded", "created_at": "2026-04-12 10:00:00"},
        {"alert_id": "S", "patient_id": A2, "status": "responded", "created_at": "2026-04-12 10:00:00",
         "simulated": True}])
    alerts = outcomes._alerts(view, dt.datetime(2026, 4, 1))
    assert (alerts["raised"], alerts["answered"], alerts["simulated"]) == (2, 2, 1)
    at = dt.datetime(2026, 4, 12, tzinfo=dt.timezone.utc)
    db["followups"].insert_many([
        {"patient_id": A1, "status": "done", "outcome": "booked", "requested_at": at, "done_at": at},
        {"patient_id": A2, "status": "done", "outcome": "booked", "requested_at": at, "done_at": at,
         "simulated": True}])
    follow = outcomes._followups(view, dt.datetime(2026, 4, 1, tzinfo=dt.timezone.utc))
    assert (follow["requested"], follow["done"], follow["simulated"]) == (2, 2, 1)
    db["discharge_plans"].insert_many([
        {"patient_id": A1, "discharge_date": "2026-04-10", "checklist": {}},
        {"patient_id": A2, "discharge_date": "2026-04-10", "checklist": {}, "simulated": True}])
    plans = discharge_plan.summary(db, [{"patient_id": A1, "discharge_date": "2026-04-10"},
                                        {"patient_id": A2, "discharge_date": "2026-04-10"},
                                        {"patient_id": A3, "discharge_date": "2026-04-10"}])
    assert (plans["discharges"], plans["with_plan"], plans["simulated"]) == (3, 2, 1)
    assert discharge_plan.summary(db, [])["simulated"] == 0
