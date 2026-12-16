"""Score a patient, filled from a patient id on the list (api/patient_rescore.form_values).

Typing the id of a patient on the caller's list fills the form from the database, under the
same access rules as opening the patient. An unchanged form gives the score the list shows,
a changed field moves only that field, and nothing is saved. Same hospitals and accounts as
test_isolation.py; A1 is a loaded patient with stored inputs (see test_rescore.seed).
"""
import json

import numpy as np
import pytest

from api import access, access_log, manual_patients, mimic_scoring, patient_rescore
from tests.units.test_isolation import A1, A2, A3, A4, B1, LATEST, as_user, main, world  # noqa: F401
from tests.units.test_manual_patients import CATEGORIES, DRIVERS
from tests.units.test_rescore import real_row, seed  # noqa: F401

LOOKUP = "/api/manual-entry/lookup/{}"
SCORE = "/api/manual-entry/score"


@pytest.fixture
def schema(monkeypatch):
    monkeypatch.setattr(mimic_scoring, "manual_entry_schema", lambda: {"categorical": CATEGORIES})


@pytest.fixture
def fake_model(monkeypatch, schema):
    """A scorer that records what it was given."""
    seen = []

    def fake(inputs):
        seen.append(dict(inputs))
        return {"risk_score": 44.4, "risk_band": "High", "drivers": [],
                "driver_1_raw": DRIVERS[0], "driver_2_raw": DRIVERS[1], "driver_3_raw": DRIVERS[2]}
    monkeypatch.setattr(mimic_scoring, "score_manual_entry", fake)
    return seen


def log(world):
    return list(access_log.collection(world["db"]).find({}))


def snapshot(db):
    return {name: sorted(map(str, db[name].find({}, {"_id": 0}))) for name in db.list_collection_names()}


def lookup(main, world, email, pid):
    return as_user(main, world, email).get(LOOKUP.format(pid))


def record_from(body, pid):
    """What the page sends: the filled model fields and identity, with the id as the reference."""
    identity = {k: v for k, v in body["identity"].items() if v not in (None, [])}
    return {**body["inputs"], **identity, "external_ref": pid}


# ------------------------------------------------------------ the fill
def test_a_patient_with_stored_inputs_fills_the_form(main, world, real_row):  # noqa: F811
    score, band = seed(world, real_row)
    world["db"]["patient_worklist"].update_many(
        {"patient_id": A1}, {"$set": {"secondary_diagnoses": ["Hypertension", " "]}})
    r = lookup(main, world, "doc.a@a.test", A1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["patient_id"], body["basis"], body["reason"], body["vitals"]) == (A1, "stored", None, None)
    assert body["inputs"] == json.loads(json.dumps(
        mimic_scoring.at_form_precision(mimic_scoring.manual_from_features(real_row))))
    assert body["identity"] == {"admit_date": "2026-04-01", "discharge_date": "2026-04-10",
                                "primary_icd_code": "I509", "primary_diagnosis": "Heart failure",
                                "secondary_diagnoses": ["Hypertension"], "weight_kg": None, "spo2": None,
                                "sbp": None, "heart_rate": None}
    assert (body["list"]["risk_score"], body["list"]["risk_band"]) == (score, band)


def test_an_unchanged_form_scores_what_the_list_shows(main, world, real_row):  # noqa: F811
    score, band = seed(world, real_row)
    client = as_user(main, world, "doc.a@a.test")
    body = client.get(LOOKUP.format(A1)).json()
    r = client.post(SCORE, json={"records": [record_from(body, A1)], "from_patient": A1})
    assert r.status_code == 200, r.text
    row = r.json()["rows"][0]
    assert row["errors"] == []
    assert (row["risk_score"], row["risk_band"]) == (score, band)
    assert r.json()["from_patient"] == A1


def test_a_changed_field_moves_only_that_field(main, world, real_row):  # noqa: F811
    seed(world, real_row)
    client = as_user(main, world, "doc.a@a.test")
    body = client.get(LOOKUP.format(A1)).json()
    held = body["inputs"].get("anchor_age")
    if held is None:
        pytest.skip("the sample patient has no age")
    record = {**record_from(body, A1), "anchor_age": held + 15}
    r = client.post(SCORE, json={"records": [record], "from_patient": A1})
    assert r.status_code == 200, r.text
    expected = mimic_scoring.score_features({**real_row, "anchor_age": held + 15})
    assert r.json()["rows"][0]["risk_score"] == expected["risk_score"]


# ------------------------------------------------------ overlay_form, no model
STORED = {"anchor_age": 70.0, "gender": "F", "n_prior_adm": 2.0, "prior_adm_flag": 1.0, "los_days": 4.0,
          "lab_sodium_last": 140.0, "lab_sodium_min": 138.0, "inr_max": 1.2, "ed_visit": 1.0,
          "congestive_heart_failure": 1.0, "renal_disease": 1.0, "dementia": 0.0, "hiv_aids": None,
          "charlson_score": 3.0}


def same(a, b):
    return mimic_scoring.features_for_storage(a) == mimic_scoring.features_for_storage(b)


def test_an_unchanged_form_gives_the_stored_inputs_back():
    typed = mimic_scoring.manual_from_features(STORED)
    assert typed["dementia"] is False and "hiv_aids" not in typed       # known absent / not known
    assert same(mimic_scoring.overlay_form(STORED, typed), STORED)


def test_a_cleared_lab_becomes_unknown_and_other_fields_keep_their_values():
    typed = {k: v for k, v in mimic_scoring.manual_from_features(STORED).items() if k != "lab_sodium_last"}
    out = mimic_scoring.overlay_form(STORED, typed)
    assert np.isnan(out["lab_sodium_last"])
    assert out["lab_sodium_min"] == 138.0 and out["inr_max"] == 1.2          # not on the form: kept


def test_an_unticked_comorbidity_is_absent_and_the_charlson_score_follows():
    typed = {**mimic_scoring.manual_from_features(STORED), "renal_disease": False}
    out = mimic_scoring.overlay_form(STORED, typed)
    assert out["renal_disease"] == 0.0 and out["congestive_heart_failure"] == 1.0
    assert out["charlson_score"] == 1.0


def test_an_unknown_comorbidity_left_unticked_stays_unknown():
    out = mimic_scoring.overlay_form(STORED, mimic_scoring.manual_from_features(STORED))
    assert out["hiv_aids"] is None


def test_a_ticked_comorbidity_is_added():
    typed = {**mimic_scoring.manual_from_features(STORED), "hiv_aids": True}
    out = mimic_scoring.overlay_form(STORED, typed)
    assert out["hiv_aids"] == 1.0 and out["charlson_score"] == 9.0


def test_changing_prior_admissions_derives_the_flag_again():
    base = mimic_scoring.manual_from_features(STORED)
    assert mimic_scoring.overlay_form(STORED, {**base, "n_prior_adm": 0.0})["prior_adm_flag"] == 0.0
    cleared = {k: v for k, v in base.items() if k != "n_prior_adm"}
    assert np.isnan(mimic_scoring.overlay_form(STORED, cleared)["prior_adm_flag"])
    assert mimic_scoring.overlay_form(STORED, {**base, "n_prior_adm": 5.0})["prior_adm_flag"] == 1.0


# ------------------------------------------------- patients without stored inputs
def test_a_patient_without_stored_inputs_gets_age_and_gender_only(main, world, schema):  # noqa: F811
    world["db"]["patient_worklist"].update_many({"patient_id": A2}, {"$set": {"anchor_age": 80, "gender": "male"}})
    body = lookup(main, world, "doc.a@a.test", A2).json()
    assert body["basis"] == "none" and body["reason"] == patient_rescore.NOT_HELD_FORM
    assert body["inputs"] == {"anchor_age": 80.0, "gender": "M"}


def test_a_gender_the_model_does_not_know_is_dropped(main, world, schema):  # noqa: F811
    world["db"]["patient_worklist"].update_many({"patient_id": A2}, {"$set": {"anchor_age": 80, "gender": "X"}})
    assert lookup(main, world, "doc.a@a.test", A2).json()["inputs"] == {"anchor_age": 80.0}


def test_a_typed_patient_fills_from_what_was_typed(main, world, fake_model):  # noqa: F811
    world["db"]["patient_worklist"].update_many({"patient_id": A3}, {"$set": {
        "source": "manual", "anchor_age": 33,
        "raw_inputs": {"anchor_age": 71, "los_days": 5, "discharge_date": "2026-04-10",
                       "num_lab_procedures": 3}}})
    client = as_user(main, world, "cm@a.test")
    body = client.get(LOOKUP.format(A3)).json()
    assert body["basis"] == "typed" and body["reason"] is None
    assert body["inputs"] == {"anchor_age": 71.0, "los_days": 5.0}
    r = client.post(SCORE, json={"records": [record_from(body, A3)], "from_patient": A3})
    assert r.status_code == 200, r.text
    # exactly what the list score was calculated from: the held inputs, the form unchanged
    assert fake_model == [{"anchor_age": 71, "los_days": 5, "num_lab_procedures": 3}]
    assert r.json()["rows"][0]["risk_score"] == 44.4


def test_a_patient_from_the_hospitals_feed_is_filled_with_a_plain_reason(main, world, fake_model):  # noqa: F811
    world["db"]["patient_worklist"].update_many({"patient_id": A3}, {"$set": {"source": "ingest",
                                                                               "anchor_age": 60}})
    client = as_user(main, world, "cm@a.test")
    r = client.get(LOOKUP.format(A3))
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["basis"], body["reason"], body["inputs"]) == ("feed", patient_rescore.FEED_FORM,
                                                              {"anchor_age": 60.0})
    scored = client.post(SCORE, json={"records": [record_from(body, A3)], "from_patient": A3})
    assert scored.status_code == 200, scored.text
    assert fake_model == [{"anchor_age": 60.0}]


def test_the_discharge_vitals_are_filled_and_say_where_they_came_from(main, world, schema):  # noqa: F811
    world["db"]["weekly_monitoring"].insert_one({
        "patient_id": A1, "week_number": 0, "batch_date": LATEST, "risk_score": 40, "risk_band": "Low",
        "discharge_baseline": {"dry_weight_kg": 82.0, "baseline_spo2": 94.0, "baseline_sbp": 118.0,
                               "baseline_hr": 76.0, "source": "simulated"}})
    body = lookup(main, world, "doc.a@a.test", A1).json()
    assert body["vitals"] == "simulated"
    assert {k: body["identity"][k] for k in ("weight_kg", "spo2", "sbp", "heart_rate")} == {
        "weight_kg": 82.0, "spo2": 94.0, "sbp": 118.0, "heart_rate": 76.0}


def test_a_vital_outside_its_range_is_not_filled(main, world, schema):  # noqa: F811
    world["db"]["weekly_monitoring"].insert_one({
        "patient_id": A1, "week_number": 0, "batch_date": LATEST, "risk_score": 40, "risk_band": "Low",
        "discharge_baseline": {"dry_weight_kg": 0.0, "baseline_spo2": 94.0, "source": "recorded"}})
    body = lookup(main, world, "doc.a@a.test", A1).json()
    assert body["vitals"] == "recorded"
    assert (body["identity"]["weight_kg"], body["identity"]["spo2"]) == (None, 94.0)


# ------------------------------------------------------------------ access
def test_a_patient_outside_the_callers_list_is_a_404_and_logs_nothing(main, world, schema):  # noqa: F811
    assert lookup(main, world, "doc.a@a.test", "MIMIC-9999").status_code == 404
    assert lookup(main, world, "doc.a@a.test", A3).status_code == 404            # not on this doctor's team
    assert lookup(main, world, "admin@a.test", B1).status_code == 404            # another hospital
    assert log(world) == []


def test_a_hospital_admin_gives_a_reason_first(main, world, schema):  # noqa: F811
    client = as_user(main, world, "admin@a.test")
    r = client.get(LOOKUP.format(A1))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "reason_required"
    assert log(world) == []
    summary = client.get(f"/api/patients/{A1}/summary").json()
    assert summary["detail_access"] == "reason_required" and summary["reasons"]
    refused = client.post(SCORE, json={"records": [{"anchor_age": 70}], "from_patient": A1})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "reason_required"

    assert client.post(f"/api/patients/{A1}/open", json={"reason": "audit"}).status_code == 200
    assert client.get(LOOKUP.format(A1)).status_code == 200
    assert client.post(SCORE, json={"records": [{"anchor_age": 70}], "from_patient": A1}).status_code == 200
    entries = log(world)
    assert [(e["patient_id"], e["reason"]) for e in entries] == [(A1, "audit")]


@pytest.mark.parametrize("email, pid", [("claims@acme.test", A1), ("me@patient.test", A4),
                                         ("carer@home.test", A4), ("rx@bay.test", A2)])
def test_roles_that_cannot_score_are_refused_and_not_logged(main, world, schema, email, pid):  # noqa: F811
    r = lookup(main, world, email, pid)
    assert r.status_code == 403
    assert not isinstance(r.json()["detail"], dict) or r.json()["detail"].get("code") != "reason_required"
    assert log(world) == []
    scored = as_user(main, world, email).post(SCORE, json={"records": [{"anchor_age": 70}], "from_patient": pid})
    assert scored.status_code == 403


def test_looking_up_and_scoring_write_nothing_beyond_the_access_log(main, world, real_row):  # noqa: F811
    seed(world, real_row)
    client = as_user(main, world, "doc.a@a.test")
    before = snapshot(world["db"])
    for _ in range(2):
        body = client.get(LOOKUP.format(A1)).json()
    assert client.post(SCORE, json={"records": [record_from(body, A1)], "from_patient": A1}).status_code == 200
    assert snapshot(world["db"]) == before
    assert [(e["patient_id"], e["reason"]) for e in log(world)] == [(A1, access.TREATMENT_REASON)]


# ----------------------------------------------------------- the score request
def test_one_patient_at_a_time_when_filling_from_the_list(main, world, fake_model):  # noqa: F811
    r = as_user(main, world, "doc.a@a.test").post(
        SCORE, json={"records": [{"anchor_age": 70}, {"anchor_age": 71}], "from_patient": A1})
    assert r.status_code == 422 and fake_model == []


def test_another_hospitals_patient_is_never_scored(main, world, fake_model):  # noqa: F811
    client = as_user(main, world, "admin@a.test")
    r = client.post(SCORE, json={"records": [{"anchor_age": 70}], "from_patient": B1})
    assert r.status_code == 404 and fake_model == []
    r = client.post(SCORE, json={"records": [{"anchor_age": 70}], "from_patient": "MIMIC-9999"})
    assert r.status_code == 404 and fake_model == []
    assert log(world) == []


def test_without_from_patient_the_score_is_unchanged(main, world, fake_model):  # noqa: F811
    r = as_user(main, world, "doc.a@a.test").post(SCORE, json={"records": [{"anchor_age": 70}]})
    assert r.status_code == 200 and "from_patient" not in r.json()
    assert fake_model == [{"anchor_age": 70.0}]
    assert manual_patients.score({"anchor_age": 1}, lambda inputs: {
        "risk_score": 1.0, "risk_band": "Low", "drivers": [], "driver_1_raw": "", "driver_2_raw": "",
        "driver_3_raw": ""})["risk_score"] == 1.0


# ------------------------------------------------ numbers at the precision of their boxes
LONG = {"anchor_age": 71.0, "gender": "F", "los_days": 4.538888931274414, "ed_hours": 6.733333110809326,
        "days_since_prev": 50.04999923706055, "lab_creatinine_last": 0.699999988079071,
        "lab_hemoglobin_last": 12.899999618530273, "lab_wbc_max": 8.600000381469727,
        "lab_platelets_last": 211.0, "n_prior_adm": 2.0, "prior_adm_flag": 1.0, "inr_max": 1.2}
NUMBERS = set(mimic_scoring.ENTERABLE_NUMERIC) | set(mimic_scoring.ENTERABLE_LABS)


def at_precision(key, value):
    return round(value, mimic_scoring.FORM_DECIMALS.get(key, 0)) == value


def test_the_form_is_filled_with_numbers_its_boxes_accept(main, world, schema):  # noqa: F811
    world["db"]["model_inputs"].insert_one({"patient_id": A1, "features": LONG, "current": True,
                                            "hospital_id": "hosp-a"})
    world["db"]["weekly_monitoring"].insert_one({
        "patient_id": A1, "week_number": 0, "batch_date": LATEST, "risk_score": 40, "risk_band": "Low",
        "discharge_baseline": {"dry_weight_kg": 81.97, "baseline_spo2": 93.6, "baseline_sbp": 118.4,
                               "baseline_hr": 76.5, "source": "recorded"}})
    body = lookup(main, world, "doc.a@a.test", A1).json()
    inputs = body["inputs"]
    assert (inputs["los_days"], inputs["ed_hours"], inputs["days_since_prev"]) == (4.5, 6.7, 50)
    assert (inputs["lab_creatinine_last"], inputs["lab_hemoglobin_last"], inputs["lab_wbc_max"]) == (0.7, 12.9, 8.6)
    assert {k: v for k, v in body["identity"].items() if k in ("weight_kg", "spo2", "sbp", "heart_rate")} == {
        "weight_kg": 82.0, "spo2": 94, "sbp": 118, "heart_rate": 76}
    for key, value in inputs.items():
        if key in NUMBERS:
            assert at_precision(key, value), key
    for key in ("weight_kg", "spo2", "sbp", "heart_rate"):
        assert at_precision(key, body["identity"][key]), key


def test_every_number_of_a_real_patient_is_at_its_precision(main, world, real_row):  # noqa: F811
    seed(world, real_row)
    body = lookup(main, world, "doc.a@a.test", A1).json()
    assert [k for k, v in body["inputs"].items() if k in NUMBERS and not at_precision(k, v)] == []


def test_a_form_left_as_filled_gives_the_stored_inputs_back_exactly():
    shown = mimic_scoring.at_form_precision(mimic_scoring.manual_from_features(LONG))
    assert shown["los_days"] != LONG["los_days"]
    assert same(mimic_scoring.overlay_form(LONG, shown), LONG)


def test_a_real_row_left_as_filled_gives_the_stored_inputs_back_exactly(real_row):  # noqa: F811
    shown = mimic_scoring.at_form_precision(mimic_scoring.manual_from_features(real_row))
    assert same(mimic_scoring.overlay_form(real_row, shown), real_row)


def test_a_visible_change_is_used():
    shown = mimic_scoring.at_form_precision(mimic_scoring.manual_from_features(LONG))
    out = mimic_scoring.overlay_form(LONG, {**shown, "los_days": shown["los_days"] + 1.0,
                                            "lab_creatinine_last": 0.71})
    assert out["los_days"] == 5.5 and out["lab_creatinine_last"] == 0.71
    assert out["ed_hours"] == LONG["ed_hours"] and out["days_since_prev"] == LONG["days_since_prev"]


def test_a_visible_change_moves_the_score_like_the_stored_inputs_would(main, world, real_row):  # noqa: F811
    seed(world, real_row)
    client = as_user(main, world, "doc.a@a.test")
    body = client.get(LOOKUP.format(A1)).json()
    held = body["inputs"].get("los_days")
    if held is None:
        pytest.skip("the sample patient has no length of stay")
    r = client.post(SCORE, json={"records": [{**record_from(body, A1), "los_days": held + 1.0}],
                                 "from_patient": A1})
    assert r.status_code == 200, r.text
    expected = mimic_scoring.score_features({**real_row, "los_days": held + 1.0})
    assert r.json()["rows"][0]["risk_score"] == expected["risk_score"]


def test_a_typed_patient_keeps_the_exact_values_they_were_scored_on(main, world, fake_model):  # noqa: F811
    world["db"]["patient_worklist"].update_many({"patient_id": A3}, {"$set": {
        "source": "manual", "raw_inputs": {"los_days": 4.54, "anchor_age": 71, "discharge_date": "2026-04-10"}}})
    client = as_user(main, world, "cm@a.test")
    body = client.get(LOOKUP.format(A3)).json()
    assert body["inputs"] == {"los_days": 4.5, "anchor_age": 71}
    client.post(SCORE, json={"records": [record_from(body, A3)], "from_patient": A3})
    client.post(SCORE, json={"records": [{**record_from(body, A3), "los_days": 6.5}], "from_patient": A3})
    assert fake_model == [{"los_days": 4.54, "anchor_age": 71}, {"los_days": 6.5, "anchor_age": 71}]


# ---------------------------------------- a reference that names nobody, and old ids
def test_a_superadmin_typing_an_unknown_reference_writes_no_log_entry(main, world, schema):  # noqa: F811
    client = as_user(main, world, "ops@team.test")
    assert client.get(LOOKUP.format("EXT-001")).status_code == 404
    assert client.post(SCORE, json={"records": [{"anchor_age": 70}], "from_patient": "EXT-001"}).status_code == 404
    assert log(world) == []
    assert client.get(LOOKUP.format(A1)).status_code == 200            # a real patient is still logged
    assert [e["patient_id"] for e in log(world)] == [A1]


def test_a_nurse_sees_only_patients_on_her_team(main, world, schema):  # noqa: F811
    assert lookup(main, world, "nurse@a.test", B1).status_code == 404
    assert log(world) == []
    assert lookup(main, world, "nurse@a.test", A3).status_code == 200
    assert [(e["patient_id"], e["reason"]) for e in log(world)] == [(A3, access.TREATMENT_REASON)]


@pytest.mark.parametrize("typed", ["PT-1101", "pt-1101", "mimic-1101", " MIMIC-1101 "])
def test_either_form_of_a_dataset_id_finds_the_stored_patient(main, world, schema, typed):  # noqa: F811
    r = lookup(main, world, "doc.a@a.test", typed.strip())
    assert r.status_code == 200, r.text
    assert r.json()["patient_id"] == A1


def test_scoring_from_a_patient_accepts_either_form_of_the_id(main, world, fake_model):  # noqa: F811
    r = as_user(main, world, "doc.a@a.test").post(
        SCORE, json={"records": [{"anchor_age": 70}], "from_patient": "PT-1101"})
    assert r.status_code == 200, r.text
    assert r.json()["from_patient"] == A1


def test_the_reason_prompt_is_given_the_stored_id(main, world, schema):  # noqa: F811
    r = lookup(main, world, "admin@a.test", "PT-1101")
    assert r.status_code == 403
    assert r.json()["detail"] == {**access.REASON_REQUIRED, "patient_id": A1}


# ------------------------------------------------------------------ round 3
def test_a_typed_patients_unticked_comorbidities_score_like_a_fresh_form(main, world, real_row):  # noqa: F811
    """Ticked in what was typed, unticked in the form: the total is unknown, as on a fresh form."""
    world["db"]["patient_worklist"].update_many({"patient_id": A3}, {"$set": {
        "source": "manual", "raw_inputs": {"anchor_age": 71, "los_days": 5, "n_prior_adm": 2,
                                           "lab_sodium_last": 138, "congestive_heart_failure": True,
                                           "renal_disease": True, "discharge_date": "2026-04-10"}}})
    client = as_user(main, world, "cm@a.test")
    body = client.get(LOOKUP.format(A3)).json()
    assert body["inputs"]["congestive_heart_failure"] is True
    form = {k: v for k, v in body["inputs"].items() if k not in ("congestive_heart_failure", "renal_disease")}
    r = client.post(SCORE, json={"records": [{**form, "external_ref": A3}], "from_patient": A3})
    assert r.status_code == 200, r.text
    fresh = mimic_scoring.score_manual_entry({"anchor_age": 71, "los_days": 5, "n_prior_adm": 2,
                                              "lab_sodium_last": 138})
    assert r.json()["rows"][0]["risk_score"] == fresh["risk_score"]


def test_two_hospitals_ids_that_differ_only_in_case_are_not_mixed_up(main, world, schema):  # noqa: F811
    db = world["db"]
    for pid, hospital in (("ABC-1", "hosp-b"), ("abc-1", "hosp-a")):
        db["patient_worklist"].insert_one({**db["patient_worklist"].find_one({"patient_id": A1, "batch_date": LATEST}, {"_id": 0}),
                                           "patient_id": pid, "source": "ingest", "hospital_id": hospital})
        db["care_actions"].insert_one({"patient_id": pid, "hospital_id": hospital, "notes": [],
                                       "assigned_nurse_ids": []})
    r = lookup(main, world, "cm@a.test", "abc-1")
    assert r.status_code == 200, r.text
    assert r.json()["patient_id"] == "abc-1"
