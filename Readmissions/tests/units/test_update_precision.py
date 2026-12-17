"""Update Patient with stored numbers that have more decimals than their boxes take.

A stored 4.538888931274414 in a step-0.1 box makes the browser refuse to submit the form, so
/edit hands the page numbers at the precision of its boxes (mimic_scoring.at_form_precision).
A number left as shown keeps the exact held value in the preview and in what /update saves,
so an unchanged form previews the list score and an unchanged Save writes the same inputs back.
Same hospitals and accounts as test_isolation.py; A1 holds stored model inputs (test_rescore.seed),
A3 is a patient scored from typed inputs.
"""
import json

import pytest

from api import mimic_scoring
from tests.units.test_isolation import A1, A3, LATEST, as_user, main, world  # noqa: F401
from tests.units.test_manual_lookup import LONG, NUMBERS, STORED, at_precision, same
from tests.units.test_manual_patients import DRIVERS
from tests.units.test_rescore import real_row, seed, series  # noqa: F401

DATE = "2026-04-10"
TYPED = {"los_days": 4.54, "anchor_age": 71, "lab_creatinine_last": 1.234,
         "congestive_heart_failure": True, "discharge_date": DATE}


def edit_url(pid):
    return f"/api/patients/{pid}/edit"


def form(client, pid):
    r = client.get(edit_url(pid))
    assert r.status_code == 200, r.text
    return r.json()["raw_inputs"]


def preview(client, pid, body):
    r = client.post(f"/api/patients/{pid}/predict-update", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def save(client, pid, body):
    r = client.post(f"/api/patients/{pid}/update", json={"raw_inputs": body, "discharge_date": body.get("discharge_date")})
    assert r.status_code == 200, r.text
    return r.json()


def types(features):
    return {k: type(v).__name__ for k, v in features.items()}


def stored(world, pid=A1):
    return world["db"]["model_inputs"].find_one({"patient_id": pid})


def hold_long(world):
    """A1 with LONG as its stored inputs (no matrix needed) and the score they give."""
    db = world["db"]
    scored = mimic_scoring.score_features(LONG)
    band = scored["risk_band"]
    db["patient_worklist"].update_many({"patient_id": A1}, {"$set": {
        "risk_score": scored["risk_score"], "risk_band": band, "current_score": scored["risk_score"],
        "current_band": band, "discharge_date": DATE}})
    db["model_inputs"].insert_one({"patient_id": A1, "features": dict(LONG), "current": True,
                                   "hospital_id": "hosp-a"})
    return scored["risk_score"], band


def type_patient(world, raw):
    """A3 scored from typed inputs, with the score those inputs give."""
    scored = mimic_scoring.score_manual_entry({k: v for k, v in raw.items() if k != "discharge_date"})
    world["db"]["patient_worklist"].update_many({"patient_id": A3}, {"$set": {
        "source": "manual", "raw_inputs": dict(raw), "risk_score": scored["risk_score"],
        "risk_band": scored["risk_band"], "discharge_date": DATE}})
    return scored["risk_score"], scored["risk_band"]


# ------------------------------------------------------------------ /edit
def test_edit_hands_a_stored_patient_over_at_the_precision_of_the_boxes(main, world):  # noqa: F811
    hold_long(world)
    body = form(as_user(main, world, "doc.a@a.test"), A1)
    assert (body["los_days"], body["ed_hours"], body["days_since_prev"]) == (4.5, 6.7, 50)
    assert (body["lab_creatinine_last"], body["lab_hemoglobin_last"], body["lab_wbc_max"]) == (0.7, 12.9, 8.6)
    assert body["lab_platelets_last"] == 211 and body["anchor_age"] == 71
    assert [k for k, v in body.items() if k in NUMBERS and v is not None and not at_precision(k, v)] == []
    assert body["lab_sodium_last"] is None and body["discharge_date"] == DATE


def test_edit_hands_a_real_patient_over_at_the_precision_of_the_boxes(main, world, real_row):  # noqa: F811
    seed(world, real_row)
    body = form(as_user(main, world, "doc.a@a.test"), A1)
    assert [k for k, v in body.items() if k in NUMBERS and v is not None and not at_precision(k, v)] == []
    expected = {**main.ManualPatientInput().model_dump(),
                **json.loads(json.dumps(mimic_scoring.at_form_precision(
                    mimic_scoring.manual_from_features(real_row)))),
                "discharge_date": DATE}
    assert body == expected


def test_edit_hands_a_typed_patient_over_at_the_precision_of_the_boxes(main, world):  # noqa: F811
    type_patient(world, TYPED)
    body = form(as_user(main, world, "cm@a.test"), A3)
    assert (body["los_days"], body["anchor_age"], body["lab_creatinine_last"]) == (4.5, 71, 1.23)
    assert body["congestive_heart_failure"] is True and body["discharge_date"] == DATE


# ------------------------------------------------- a stored patient, form left as shown
def test_an_unchanged_form_previews_the_list_score(main, world, real_row):  # noqa: F811
    score, band = seed(world, real_row)
    client = as_user(main, world, "doc.a@a.test")
    body = preview(client, A1, form(client, A1))
    assert (body["risk_score"], body["risk_band"]) == (score, band)
    assert len(body["weeks"]) == 4 and not any(w["changed"] for w in body["weeks"])


def test_an_unchanged_save_writes_the_same_inputs_back(main, world, real_row):  # noqa: F811
    score, _ = seed(world, real_row)
    db, client = world["db"], as_user(main, world, "doc.a@a.test")
    before = stored(world)["features"]
    alerts = db["alerts"].count_documents({})
    done = save(client, A1, form(client, A1))
    after = stored(world)
    assert after["features"] == before and types(after["features"]) == types(before)
    assert after["loaded_features"] == before and after["edited_by"] == "doc.a@a.test"
    assert (done["old_score"], done["new_score"], done["alert_created"]) == (score, score, False)
    assert db["patient_worklist"].find_one({"patient_id": A1, "batch_date": LATEST})["risk_score"] == score
    assert db["alerts"].count_documents({}) == alerts


def test_an_unchanged_form_needs_no_matrix(main, world):  # noqa: F811
    score, band = hold_long(world)
    db, client = world["db"], as_user(main, world, "doc.a@a.test")
    body = preview(client, A1, form(client, A1))
    assert (body["risk_score"], body["risk_band"]) == (score, band)
    done = save(client, A1, form(client, A1))
    after = stored(world)["features"]
    assert same(after, LONG) and after == stored(world)["loaded_features"]
    assert types(after) == types(db["model_inputs"].find_one({"patient_id": A1})["loaded_features"])
    assert (done["old_score"], done["new_score"], done["alert_created"]) == (score, score, False)


def test_a_visible_change_is_used_in_the_preview_and_the_save(main, world, real_row):  # noqa: F811
    seed(world, real_row)
    client = as_user(main, world, "doc.a@a.test")
    body = form(client, A1)
    if body["los_days"] is None:
        pytest.skip("the sample patient has no length of stay")
    body["los_days"] += 1.0
    changed = {**real_row, "los_days": body["los_days"]}
    assert preview(client, A1, body)["risk_score"] == mimic_scoring.score_features(changed)["risk_score"]
    save(client, A1, body)
    assert same(stored(world)["features"], changed)


def test_a_blank_field_keeps_the_stored_value(main, world, real_row):  # noqa: F811
    score, _ = seed(world, real_row)
    client = as_user(main, world, "doc.a@a.test")
    body = {**form(client, A1), "los_days": None, "lab_creatinine_last": None}
    assert preview(client, A1, body)["risk_score"] == score
    save(client, A1, body)
    assert stored(world)["features"] == real_row


# ------------------------------------------------- a typed patient, form left as shown
def test_an_unchanged_form_of_a_typed_patient_previews_the_list_score(main, world):  # noqa: F811
    score, band = type_patient(world, TYPED)
    client = as_user(main, world, "cm@a.test")
    body = preview(client, A3, form(client, A3))
    assert (body["risk_score"], body["risk_band"]) == (score, band)


def test_an_unchanged_save_of_a_typed_patient_keeps_what_was_typed(main, world):  # noqa: F811
    score, _ = type_patient(world, TYPED)
    db, client = world["db"], as_user(main, world, "cm@a.test")
    done = save(client, A3, form(client, A3))
    row = db["patient_worklist"].find_one({"patient_id": A3, "batch_date": LATEST})
    assert row["raw_inputs"] == TYPED and row["raw_inputs"]["los_days"] == 4.54
    assert (done["old_score"], done["new_score"]) == (score, score)


def test_a_typed_change_replaces_what_was_typed_and_a_blank_is_dropped(main, world):  # noqa: F811
    type_patient(world, TYPED)
    db, client = world["db"], as_user(main, world, "cm@a.test")
    body = {**form(client, A3), "los_days": 6.5, "lab_creatinine_last": None}
    kept = {"los_days": 6.5, "anchor_age": 71, "congestive_heart_failure": True}
    assert preview(client, A3, body)["risk_score"] == mimic_scoring.score_manual_entry(kept)["risk_score"]
    save(client, A3, body)
    row = db["patient_worklist"].find_one({"patient_id": A3, "batch_date": LATEST})
    assert row["raw_inputs"] == {**kept, "discharge_date": DATE}


# ------------------------------- what the scorer is given, whatever score the numbers happen to give
def recording(monkeypatch, name):
    """A scorer that records what it was given, so a test can tell the exact held value from the
    rounded one even when both give the same score."""
    seen = []

    def fake(inputs):
        seen.append(dict(inputs))
        return {"risk_score": 44.4, "risk_band": "High", "drivers": [], "driver_1_raw": DRIVERS[0],
                "driver_2_raw": DRIVERS[1], "driver_3_raw": DRIVERS[2]}
    monkeypatch.setattr(mimic_scoring, name, fake)
    return seen


def test_a_typed_patients_preview_is_scored_on_the_exact_typed_values(main, world, monkeypatch):  # noqa: F811
    type_patient(world, TYPED)
    seen = recording(monkeypatch, "score_manual_entry")
    client = as_user(main, world, "cm@a.test")
    shown_form = form(client, A3)
    assert (shown_form["los_days"], shown_form["lab_creatinine_last"]) == (4.5, 1.23)
    preview(client, A3, shown_form)
    assert len(seen) == 1
    assert seen[0]["los_days"] == 4.54 and seen[0]["lab_creatinine_last"] == 1.234
    assert "discharge_date" not in seen[0]
    seen.clear()
    preview(client, A3, {**shown_form, "los_days": 6.5})
    assert seen[0]["los_days"] == 6.5 and seen[0]["lab_creatinine_last"] == 1.234


def test_a_stored_patients_preview_is_scored_on_the_exact_stored_values(main, world, monkeypatch):  # noqa: F811
    hold_long(world)
    seen = recording(monkeypatch, "score_features")
    client = as_user(main, world, "doc.a@a.test")
    shown_form = form(client, A1)
    assert (shown_form["los_days"], shown_form["lab_creatinine_last"]) == (4.5, 0.7)
    preview(client, A1, shown_form)
    assert len(seen) == 1
    exact = ("los_days", "ed_hours", "days_since_prev", "lab_creatinine_last", "lab_hemoglobin_last",
             "lab_wbc_max")
    assert {k: seen[0][k] for k in exact} == {k: LONG[k] for k in exact}
    assert seen[0]["prior_adm_flag"] == LONG["prior_adm_flag"]
    seen.clear()
    preview(client, A1, {**shown_form, "los_days": 5.5})
    assert seen[0]["los_days"] == 5.5 and seen[0]["ed_hours"] == LONG["ed_hours"]


# ------------------------------------------------------------ the helpers, no database
def shown(features):
    return mimic_scoring.at_form_precision(mimic_scoring.manual_from_features(features))


def test_a_comorbidity_ticked_on_a_stored_patient_adds_to_the_charlson_score():
    out = mimic_scoring.overlay_manual(STORED, {**mimic_scoring.manual_from_features(STORED), "hiv_aids": True})
    assert out["hiv_aids"] == 1.0 and out["charlson_score"] == 9.0


def test_a_comorbidity_unticked_with_a_value_is_removed_from_the_charlson_score():
    out = mimic_scoring.overlay_manual(STORED, {**mimic_scoring.manual_from_features(STORED),
                                                "renal_disease": False})
    assert out["renal_disease"] == 0.0 and out["charlson_score"] == 1.0


def test_the_charlson_score_is_left_alone_when_no_comorbidity_changed():
    out = mimic_scoring.overlay_manual({**STORED, "charlson_score": 7.0}, mimic_scoring.manual_from_features(STORED))
    assert out["charlson_score"] == 7.0


def test_the_prior_admission_flag_follows_the_count_only_when_the_count_changed():
    unchanged = mimic_scoring.overlay_manual({**STORED, "prior_adm_flag": 0.0}, shown(STORED))
    assert unchanged["prior_adm_flag"] == 0.0
    out = mimic_scoring.overlay_manual(STORED, {**shown(STORED), "n_prior_adm": 0})
    assert out["n_prior_adm"] == 0 and out["prior_adm_flag"] == 0.0


def test_a_form_left_as_shown_gives_the_stored_inputs_back_exactly():
    assert shown(LONG)["los_days"] != LONG["los_days"]
    assert same(mimic_scoring.overlay_manual(LONG, shown(LONG)), LONG)
    assert mimic_scoring.overlay_manual(LONG, shown(LONG)) == LONG


def test_a_form_left_as_shown_gives_a_real_row_back_exactly(real_row):  # noqa: F811
    assert mimic_scoring.overlay_manual(real_row, shown(real_row)) == real_row


@pytest.mark.parametrize("key, typed, held, expected", [
    ("los_days", 4.5, 4.538888931274414, True),
    ("los_days", 4.6, 4.538888931274414, False),
    ("lab_creatinine_last", 0.7, 0.699999988079071, True),
    ("days_since_prev", 50, 50.04999923706055, True),
    ("los_days", 4.5, None, False),
    ("los_days", 4.5, float("nan"), False),
    ("los_days", 4.5, True, False),
    ("los_days", "x", 4.5, False),
    ("los_days", None, 4.5, False),
])
def test_a_number_is_as_shown_when_it_equals_the_held_one_at_the_box_precision(key, typed, held, expected):
    assert mimic_scoring.same_at_form_precision(key, typed, held) is expected


def test_held_values_replace_numbers_left_as_shown_and_nothing_else():
    held = {"los_days": 4.538888931274414, "anchor_age": 71, "gender": "F", "lab_creatinine_last": 1.234}
    typed = {"los_days": 4.5, "anchor_age": 72, "gender": "M", "lab_creatinine_last": 1.23,
             "discharge_date": DATE, "note": "x", "lab_sodium_last": 140}
    assert mimic_scoring.held_where_unchanged(typed, held) == {
        "los_days": 4.538888931274414, "anchor_age": 72, "gender": "M", "lab_creatinine_last": 1.234,
        "discharge_date": DATE, "note": "x", "lab_sodium_last": 140}
    assert mimic_scoring.held_where_unchanged(typed, None)["los_days"] == 4.5


def test_the_precision_step_leaves_dates_blanks_flags_and_extras_alone():
    typed = {"los_days": 4.538888931274414, "discharge_date": DATE, "lab_sodium_last": None,
             "congestive_heart_failure": True, "gender": "F", "extra": 1.23456}
    assert mimic_scoring.at_form_precision(typed) == {
        "los_days": 4.5, "discharge_date": DATE, "lab_sodium_last": None,
        "congestive_heart_failure": True, "gender": "F", "extra": 1.23456}
