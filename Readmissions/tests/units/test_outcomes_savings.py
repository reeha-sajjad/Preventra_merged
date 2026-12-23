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


def scored(db, pid, score, group="heart_failure", code=None):
    """A patient of hospital A on the latest worklist, in plan group `group` with principal diagnosis
    `code`. No code means no body-system price, so the national $16,300 (patient_row's own code, a
    heart-failure one, would price it at the circulatory $17,700)."""
    db["care_actions"].insert_one({"patient_id": pid, "hospital_id": "hosp-a", "notes": [],
                                   "assigned_nurse_ids": []})
    db["patient_worklist"].insert_one({**patient_row(pid, LATEST, score), "clinical_group": group,
                                       "clinical_groups": [group], "primary_icd_code": code})
    access.forget_hospital_lists()


def known(db, pid, score, readmitted, demo=False, effect=None, group="heart_failure", code=None):
    """A patient of hospital A, discharged 10 April, whose 30-day outcome is known - recorded by
    the care team, or simulated by the demo script when `demo`."""
    scored(db, pid, score, group, code)
    db["readmission_outcomes"].insert_one({
        "patient_id": pid, "discharge_date": "2026-04-10", "readmitted": readmitted,
        "readmit_date": "2026-04-20" if readmitted else None, "discharge_score": float(score),
        "discharge_band": "High" if score >= 60 else "Low", "hospital_id": "hosp-a",
        **({"demo": True, "outcome_simulated": True, **({"demo_effect": effect} if effect is not None else {})}
           if demo else {})})
    access.forget_hospital_lists()


def many(db, n, first, score, back=0, demo=False, effect=None, group="heart_failure", code=None):
    for i in range(n):
        known(db, f"MIMIC-{first + i}", score, i < back, demo, effect, group, code)


def high(db, n, first, group, code=None, score=80):
    """`n` High-band patients of hospital A in plan group `group`."""
    for i in range(n):
        scored(db, f"MIMIC-{first + i}", score, group, code)


def page(main, world, email="admin@a.test"):
    r = as_user(main, world, email).get("/api/outcomes")
    assert r.status_code == 200, r.text
    return r.json()


def savings(main, world, email="admin@a.test"):
    r = as_user(main, world, email).get("/api/outcomes")
    assert r.status_code == 200, r.text
    return r.json()["savings"]


def dicts(value):
    """Every dict at any depth."""
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from dicts(v)
    elif isinstance(value, list):
        for v in value:
            yield from dicts(v)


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
                 "by_group": [{"key": "heart_failure", "label": "Heart failure", "known": 12, "expected": 6.0,
                               "observed": 3, "avoided": 3.0, "cost_usd": 16300.0, "national_share": 1.0,
                               "gross_usd": 48900}],
                 "other": None,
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


# ------------------------------------------------------------ measured, by diagnosis
def test_measured_by_diagnosis_adds_up_to_the_whole(main, world, clock):
    db = world["db"]
    many(db, 12, 6000, 50, back=2, group="heart_failure", code="I509")
    many(db, 11, 6100, 40, back=1, group="diabetes", code="E119")
    m = savings(main, world)["measured"]
    assert [g["key"] for g in m["by_group"]] == ["heart_failure", "diabetes"] and m["other"] is None
    assert sum(g["known"] for g in m["by_group"]) == m["known"] == 23
    assert sum(g["observed"] for g in m["by_group"]) == m["observed"] == 3
    assert sum(g["expected"] for g in m["by_group"]) == pytest.approx(m["expected"]) == pytest.approx(10.4)
    assert sum(g["avoided"] for g in m["by_group"]) == pytest.approx(m["avoided"]) == pytest.approx(7.4)
    hf, diabetes = m["by_group"]
    assert (hf["cost_usd"], hf["national_share"], hf["gross_usd"]) == (17700.0, 0.0, 70800)       # 4.0 x 17,700
    assert (diabetes["cost_usd"], diabetes["national_share"], diabetes["gross_usd"]) == (15200.0, 0.0, 51680)
    assert (m["gross_usd"], m["delivery_usd"], m["net_usd"]) == (122480, 8050, 114430)


def test_a_group_that_did_worse_counts_against_the_total(main, world, clock):
    db = world["db"]
    many(db, 12, 6000, 50, back=3, group="mental_health", code="F200")       # 3.0 avoided at $8,800
    many(db, 11, 6100, 40, back=6, group="oncology", code="C3490")           # 1.6 too many at $20,200
    m = savings(main, world)["measured"]
    assert m["avoided"] == 1.4                                                # 3.0 x 8,800 - 1.6 x 20,200 < 0
    assert not {"gross_usd", "delivery_usd", "net_usd"} & set(m)
    by = {g["key"]: g for g in m["by_group"]}
    assert by["mental_health"]["gross_usd"] == 26400
    assert by["oncology"]["avoided"] == -1.6 and "gross_usd" not in by["oncology"]


def test_a_group_mixing_body_systems_is_priced_by_its_patients(main, world, clock):
    db = world["db"]
    many(db, 6, 6000, 50, group="sepsis_infection", code="A419")             # infectious $18,800
    many(db, 5, 6100, 50, group="sepsis_infection", code="J189")             # respiratory $16,400
    many(db, 1, 6200, 50, group="sepsis_infection", code="R509")             # no body system: $16,300
    row, = savings(main, world)["measured"]["by_group"]
    assert row["cost_usd"] == round(211100 / 12, 2) == 17591.67
    assert row["national_share"] == round(1 / 12, 4)
    assert row["gross_usd"] == round(6.0 * 211100 / 12) == 105550


@pytest.mark.parametrize("email", ["admin@a.test", "cm@a.test"])
@pytest.mark.parametrize("sizes,shown,other_known,hidden", [
    # (HF, diabetes, oncology) known outcomes
    ((14, 12, 3), ["heart_failure"], 15, [("oncology", "small"), ("diabetes", "complement")]),
    ((12, 6, 5), ["heart_failure"], 11, [("oncology", "small"), ("diabetes", "small")]),
    ((12, 0, 3), [], 15, [("heart_failure", "complement"), ("oncology", "small")]),
])
def test_small_diagnosis_groups_are_only_shown_together(main, world, clock, email, sizes, shown, other_known, hidden):
    db = world["db"]
    hf, diabetes, oncology = sizes
    many(db, hf, 6000, 50, back=2)
    many(db, diabetes, 6100, 50, back=1, group="diabetes")
    many(db, oncology, 6200, 50, back=1, group="oncology")
    whole = page(main, world, email)
    m = whole["savings"]["measured"]
    assert [g["key"] for g in m["by_group"]] == shown
    other = m["other"]
    assert other["known"] == other_known >= 11
    assert [(g["key"], g["hidden"]) for g in other["groups"]] == hidden
    assert all(set(g) == {"key", "label", "hidden"} for g in other["groups"])
    assert sum(g["known"] for g in m["by_group"]) + other["known"] == m["known"]
    assert sum(g["observed"] for g in m["by_group"]) + other["observed"] == m["observed"]
    secret = {key for key, _ in hidden}
    # No panel on the page gives a hidden group's counts: not the savings table, and not the Disease mix,
    # whose with-and-without-it counts would give a hidden group away by subtraction.
    assert not [d for d in dicts(whole) if d.get("key") in secret and d.get("known") is not None]
    mix = {c["key"]: c for c in whole["readmission_detail"]["conditions"]["conditions"]}
    for key in secret & set(mix):
        assert mix[key]["hidden"] in ("small", "complement")
        assert all(mix[key][side][k] is None for side in ("with", "without") for k in outcomes.BLOCK)


@pytest.mark.parametrize("email", ["admin@a.test", "cm@a.test"])
def test_the_disease_mix_does_not_undo_the_complement(main, world, clock, email):
    db = world["db"]
    many(db, 14, 6000, 50, back=2)
    many(db, 12, 6100, 50, back=1, group="diabetes")          # hidden with oncology, so oncology cannot be subtracted out
    many(db, 3, 6200, 50, back=1, group="oncology")
    whole = page(main, world, email)
    assert [g["key"] for g in whole["savings"]["measured"]["other"]["groups"]] == ["oncology", "diabetes"]
    mix = {c["key"]: c for c in whole["readmission_detail"]["conditions"]["conditions"]}
    assert mix["diabetes"]["hidden"] == "complement"
    assert all(mix["diabetes"][side][k] is None for side in ("with", "without") for k in outcomes.BLOCK)
    assert mix["oncology"]["hidden"] == "small"
    assert mix["heart_failure"]["hidden"] is None and mix["heart_failure"]["with"]["known"] == 14


# ------------------------------------------------------------ who sees dollars
def test_a_case_manager_gets_counts_and_no_dollar_key_at_all(main, world, clock):
    db = world["db"]
    many(db, 14, 6000, 50, back=3)
    many(db, 12, 6100, 50, back=2, group="diabetes")
    many(db, 3, 6200, 50, back=1, group="oncology")
    s = savings(main, world, "cm@a.test")
    assert s["costs_shown"] is False
    assert not [k for k in keys(s) if "usd" in k]
    assert "$" not in json.dumps(s)
    assert {src["key"] for src in s["sources"]} == {"hcup_rate", "leppin", "project_red", "high_share"}
    m, p = s["measured"], s["projected"]
    assert m["avoided"] == 8.5 and m["observed"] == 6 and m["known"] == 29
    assert "delivery_cost_range_usd" not in p and "body_system_costs_usd" not in p
    assert p["effect_range"]["default"] == 0.18 and p["annual_range"]["max"] == 50000
    assert [sc["key"] for sc in p["scenarios"]] == ["cautious", "base", "strong"]
    assert all(set(sc) == {"key", "label", "effect", "base", "basis", "source", "per_discharge"} for sc in p["scenarios"])
    assert all(set(sc["per_discharge"]) == {"readmissions_avoided"} for sc in p["scenarios"])     # no dollar key
    assert all(set(g) == {"key", "label", "high_share_of_readmissions", "high_share_of_discharges",
                          "national_share"} for g in p["by_group"])
    assert all(set(g) == {"key", "label", "known", "expected", "observed", "avoided", "national_share"}
               for g in m["by_group"])
    assert set(m["other"]) == {"key", "label", "known", "expected", "observed", "avoided", "groups"}


@pytest.mark.parametrize("email", ["admin@a.test", "ops@team.test"])
def test_the_roles_that_see_costs_get_the_dollar_figures(main, world, clock, email):
    many(world["db"], 12, 6000, 50, back=3)
    s = savings(main, world, email)
    assert s["costs_shown"] is True and s["projected"]["readmission_cost_usd"] == 16300
    assert s["projected"]["delivery_cost_usd"] == 350 and s["projected"]["usd_price_year"] == 2020
    p = s["projected"]
    assert p["delivery_cost_range_usd"] == {"min": 0, "max": 1000, "step": 10}
    assert p["effect_range"] == {"min": 0.0, "max": 0.4, "step": 0.01, "default": 0.18}
    assert p["annual_range"] == {"min": 0, "max": 50000, "step": 500, "input_max": 1000000}
    assert len(p["body_system_costs_usd"]) == 18
    assert p["by_group"] and all({"cost_usd", "national_share"} <= set(g) for g in p["by_group"])
    assert all({"gross_usd", "delivery_usd", "net_usd"} <= set(sc["per_discharge"]) for sc in p["scenarios"])
    assert all({"cost_usd", "national_share"} <= set(g) for g in s["measured"]["by_group"])
    assert {src["key"] for src in s["sources"]} == {k["key"] for k in roi_model.SAVINGS_SOURCES}
    assert not any(k == "money" for k in keys(s))


# ------------------------------------------------------------ the High band's share
def test_the_high_share_comes_from_the_hospitals_own_scores(main, world, clock):
    p = savings(main, world, "admin@a.test")["projected"]            # A1-A4 score 40, 50, 60, 70
    assert p["high_share_of_readmissions"] == round(130 / 220, 4) and p["high_share_of_discharges"] == 0.5
    assert p["high_share_basis"] == "hospital" and p["scored_discharges"] == 4
    # The two High-band patients are heart failure with the circulatory code I509. Two is fewer than 11, so
    # they are not a row of their own: the one row is the whole High band, priced at the national average
    # because its price would give away their diagnosis.
    assert p["by_group"] == [{"key": "all", "label": "All diagnoses",
                              "high_share_of_readmissions": round(130 / 220, 6), "high_share_of_discharges": 0.5,
                              "cost_usd": 16300.0, "national_share": 1.0}]
    p = savings(main, world, "ops@team.test")["projected"]           # and B1, B2 at 80, 90
    assert p["high_share_of_readmissions"] == round(300 / 390, 4)
    assert p["high_share_of_discharges"] == round(4 / 6, 4) and p["scored_discharges"] == 6


def test_with_no_scored_discharges_the_published_testing_share_is_used(world):
    user = {"_id": "u", "role": "hospital_admin", "hospital_id": "hosp-a"}
    view = access.ScopedDB(mongomock.MongoClient()["empty"], user, [])
    assert outcomes._high_share(view, None) == {
        "high_share_of_readmissions": 0.601, "high_share_of_discharges": 0.345,
        "high_share_basis": "fallback", "scored_discharges": 0,
        "by_group": [{"key": "all", "label": "All diagnoses", "high_share_of_readmissions": 0.601,
                      "high_share_of_discharges": 0.345, "cost_usd": 16300.0, "national_share": 1.0}]}
    assert outcomes._high_share(view, LATEST)["high_share_basis"] == "fallback"       # a batch with nobody in it


def test_the_projection_by_diagnosis_adds_up_to_the_published_formula(main, world, clock):
    db = world["db"]
    high(db, 12, 5000, "oncology", score=80)
    high(db, 12, 5100, "diabetes", score=81)
    p = savings(main, world)["projected"]
    assert [g["key"] for g in p["by_group"]] == ["oncology", "other"]      # the tie goes to the later group, diabetes
    whole = roi_model.projected_savings(10000, p["high_share_of_readmissions"], p["high_share_of_discharges"])[1]
    flat = [{**g, "cost_usd": p["readmission_cost_usd"]} for g in p["by_group"]]      # every group at the national cost
    by = roi_model.projected_by_group(10000, 0.18, flat, p["high_share_of_discharges"], p["delivery_cost_usd"])
    assert by["gross_usd"] == pytest.approx(whole["gross_usd"], rel=1e-3)
    assert by["delivery_usd"] == pytest.approx(whole["delivery_usd"], rel=1e-3)
    assert by["readmissions_avoided"] == pytest.approx(whole["readmissions_avoided"], rel=1e-3)
    assert p["default_annual_discharges"] == 10000 and p["readmission_rate"] == 0.139


def test_per_discharge_is_kept_for_the_older_frontend(main, world, clock):
    p = savings(main, world)["projected"]
    base = next(sc for sc in p["scenarios"] if sc["base"])
    whole = roi_model.projected_savings(10000, p["high_share_of_readmissions"], p["high_share_of_discharges"])[1]
    assert base["per_discharge"]["gross_usd"] * 10000 == pytest.approx(whole["gross_usd"], abs=1)
    assert base["per_discharge"]["delivery_usd"] * 10000 == pytest.approx(whole["delivery_usd"], abs=1)
    assert base["per_discharge"]["readmissions_avoided"] * 10000 == pytest.approx(whole["readmissions_avoided"], abs=0.1)


def test_projected_shares_by_diagnosis_add_up_to_the_high_band(main, world, clock):
    db = world["db"]
    high(db, 12, 5000, "oncology", score=80)
    high(db, 11, 5100, "diabetes", score=65)
    scored(db, "MIMIC-5200", 20, "diabetes")                 # Low band: in the totals, in no group
    scored(db, "MIMIC-5201", 20, "diabetes")
    scored(db, "MIMIC-5202", 20, "diabetes")
    high(db, 12, 5300, "retired_group", score=70)            # a key the plan no longer has is "general"
    p = savings(main, world)["projected"]                     # with A1-A4: 2,795 in all, 42 patients, 37 High band
    by = {g["key"]: g for g in p["by_group"]}
    # The two heart failure patients are too few for a row; diabetes (11) is the smallest group left,
    # so it is hidden with them - then Other is 13.
    assert [g["key"] for g in p["by_group"]] == ["oncology", "general", "other"]
    assert [g["label"] for g in p["by_group"]] == ["Cancer", "General recovery", "Other diagnoses"]
    assert [g["high_share_of_readmissions"] for g in p["by_group"]] == [
        round(960 / 2795, 6), round(840 / 2795, 6), round(845 / 2795, 6)]
    assert [g["high_share_of_discharges"] for g in p["by_group"]] == [round(12 / 42, 6), round(12 / 42, 6), round(13 / 42, 6)]
    assert by["other"]["groups"] == [{"key": "heart_failure", "label": "Heart failure", "hidden": "small"},
                                     {"key": "diabetes", "label": "Diabetes", "hidden": "complement"}]
    assert p["high_share_of_readmissions"] == round(2645 / 2795, 4) and p["scored_discharges"] == 42
    assert sum(g["high_share_of_readmissions"] for g in p["by_group"]) == pytest.approx(
        p["high_share_of_readmissions"], abs=1e-4)
    assert sum(g["high_share_of_discharges"] for g in p["by_group"]) == pytest.approx(
        p["high_share_of_discharges"], abs=1e-4)


def test_projected_cost_follows_each_diagnosis(main, world, clock):
    db = world["db"]
    high(db, 10, 5000, "heart_failure", "I509", score=90)    # with the world's two: 12 heart failure patients
    high(db, 6, 5100, "sepsis_infection", "A419", score=80)
    high(db, 6, 5200, "sepsis_infection", "R509", score=65)  # a symptom code: the national average
    by = {g["key"]: g for g in savings(main, world)["projected"]["by_group"]}
    assert set(by) == {"heart_failure", "sepsis_infection"}
    assert by["heart_failure"]["cost_usd"] == 17700.0 and by["heart_failure"]["national_share"] == 0.0
    assert by["sepsis_infection"]["cost_usd"] == round((480 * 18800 + 390 * 16300) / 870, 2)
    assert by["sepsis_infection"]["national_share"] == round(390 / 870, 4)


@pytest.mark.parametrize("email", ["admin@a.test", "cm@a.test", "ops@team.test"])
def test_one_high_band_patient_is_never_singled_out(main, world, clock, email):
    db = world["db"]
    scored(db, "MIMIC-5001", 83, "mental_health", "F200")     # the only High-band patient with this diagnosis
    p = savings(main, world, email)["projected"]
    assert [g["key"] for g in p["by_group"]] == ["all"]        # too few in every group: the whole High band
    row = p["by_group"][0]
    assert row["label"] == "All diagnoses" and "groups" not in row
    assert row["high_share_of_discharges"] == pytest.approx(p["high_share_of_discharges"], abs=1e-4)
    assert "mental_health" not in json.dumps(p) and "Mental health" not in json.dumps(p)
    if email != "cm@a.test":
        assert row["cost_usd"] == 16300.0 and row["national_share"] == 1.0   # not priced by her diagnosis or anyone's


@pytest.mark.parametrize("email", ["admin@a.test", "cm@a.test", "ops@team.test"])
def test_the_only_high_band_patient_is_not_priced_by_her_diagnosis(main, world, clock, email):
    db = world["db"]
    db["patient_worklist"].update_many({}, {"$set": {"risk_band": "Low"}})      # nobody else is High band
    scored(db, "MIMIC-5001", 83, "mental_health", "F200")                       # circulatory would be 17,700; hers 8,800
    p = savings(main, world, email)["projected"]
    row, = p["by_group"]
    assert row["key"] == "all" and row["national_share"] == 1.0
    if email != "cm@a.test":
        assert row["cost_usd"] == 16300.0
    assert "8800" not in json.dumps(p["by_group"]) and "8,800" not in json.dumps(p["by_group"])


def test_a_whole_high_band_of_eleven_or_more_is_still_priced_by_diagnosis(main, world, clock):
    db = world["db"]
    high(db, 5, 5000, "oncology", "C3490")
    high(db, 4, 5100, "diabetes", "E119")
    high(db, 3, 5200, "mental_health", "F200")                # with the world's two: 14 High band, every group small
    row, = savings(main, world)["projected"]["by_group"]
    assert row["key"] == "all" and row["national_share"] == 0.0
    cost = (130 * 17700 + 400 * 20200 + 320 * 15200 + 240 * 8800) / 1090
    assert row["cost_usd"] == round(cost, 2) != 16300.0


@pytest.mark.parametrize("email", ["admin@a.test", "cm@a.test"])
@pytest.mark.parametrize("sizes,shown,hidden", [
    # High-band patients (oncology, diabetes, mental_health) on top of the world's two heart failure ones
    ((14, 12, 3), ["oncology"], [("heart_failure", "small"), ("diabetes", "complement"), ("mental_health", "small")]),
    ((14, 6, 5), ["oncology"], [("heart_failure", "small"), ("diabetes", "small"), ("mental_health", "small")]),
    ((0, 0, 1), [], None),
])
def test_projected_groups_of_few_high_band_patients_are_folded(main, world, clock, email, sizes, shown, hidden):
    db = world["db"]
    onc, diabetes, mh = sizes
    high(db, onc, 5000, "oncology")
    high(db, diabetes, 5100, "diabetes")
    high(db, mh, 5200, "mental_health")
    p = savings(main, world, email)["projected"]
    assert [g["key"] for g in p["by_group"]] == shown + ["other" if hidden else "all"]
    last = p["by_group"][-1]
    if hidden:
        assert [(g["key"], g["hidden"]) for g in last["groups"]] == hidden
        assert all(set(g) == {"key", "label", "hidden"} for g in last["groups"])
    # Every row but the whole High band is a group of 11 or more High-band discharges, and the rows add up to it.
    assert all(round(g["high_share_of_discharges"] * p["scored_discharges"]) >= 11
               for g in p["by_group"] if g["key"] != "all")
    assert sum(g["high_share_of_readmissions"] for g in p["by_group"]) == pytest.approx(
        p["high_share_of_readmissions"], abs=1e-4)
    assert sum(g["high_share_of_discharges"] for g in p["by_group"]) == pytest.approx(
        p["high_share_of_discharges"], abs=1e-4)


def test_with_no_scored_discharges_there_is_one_row_for_all_diagnoses():
    view_for = lambda role: access.ScopedDB(mongomock.MongoClient()["empty"],
                                            {"_id": "u", "role": role, "hospital_id": "hosp-a"}, [])
    row = {"key": "all", "label": "All diagnoses", "high_share_of_readmissions": 0.601,
           "high_share_of_discharges": 0.345, "cost_usd": 16300.0, "national_share": 1.0}
    admin = {"_id": "u", "role": "hospital_admin", "hospital_id": "hosp-a"}
    assert outcomes.savings(view_for("hospital_admin"), admin, [], None, {})["projected"]["by_group"] == [row]
    cm = {"_id": "u", "role": "case_manager", "hospital_id": "hosp-a"}
    assert outcomes.savings(view_for("case_manager"), cm, [], None, {})["projected"]["by_group"] == [
        {k: v for k, v in row.items() if k != "cost_usd"}]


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
    follow = outcomes._followups(db, view, dt.datetime(2026, 4, 1, tzinfo=dt.timezone.utc))
    assert (follow["requested"], follow["done"], follow["simulated"]) == (2, 2, 1)
    db["discharge_plans"].insert_many([
        {"patient_id": A1, "discharge_date": "2026-04-10", "checklist": {}},
        {"patient_id": A2, "discharge_date": "2026-04-10", "checklist": {}, "simulated": True}])
    plans = discharge_plan.summary(db, [{"patient_id": A1, "discharge_date": "2026-04-10"},
                                        {"patient_id": A2, "discharge_date": "2026-04-10"},
                                        {"patient_id": A3, "discharge_date": "2026-04-10"}])
    assert (plans["discharges"], plans["with_plan"], plans["simulated"]) == (3, 2, 1)
    assert discharge_plan.summary(db, [])["simulated"] == 0
