"""
Unit tests for the early-warning forecast.

Pure functions over a list of weeks — no database, no network. What is under
test is the arithmetic of the projection and the condition-specific rules,
because those are what a clinician is being asked to trust.

Run with:
  .venv/bin/python -m pytest tests/units/test_early_warning.py -v
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ingestion.schema import Readings
from models.early_warning import (
    _NAMES_READING,
    ACCELERATION_NOISE_BAND,
    DEFAULT_BANDS,
    VELOCITY_NOISE_BAND,
    band_for,
    forecast,
)
from models.monitoring_rules import RED_FLAGS, red_flags


def wk(number, score, **observations):
    return {"week_number": number, "risk_score": score, "monitoring": observations}


def codes(result):
    return {t["code"] for t in result["triggers"]}


def steady(*scores, **observations):
    """A series with one observation set applied to the final week."""
    weeks = [wk(i, s) for i, s in enumerate(scores, start=1)]
    weeks[-1]["monitoring"] = observations
    return weeks


# ---------------------------------------------------------------------------
# Bands and projection arithmetic
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("score, expected", [
    (0, "Low"), (19.9, "Low"), (20, "Medium"), (39.9, "Medium"),
    (40, "High"), (100, "High"),
])
def test_band_edges(score, expected):
    assert band_for(score, DEFAULT_BANDS) == expected


def test_velocity_is_points_per_week():
    result = forecast(steady(10.0, 15.0, 20.0))
    assert result["velocity_per_week"] == pytest.approx(5.0)


def test_projection_extends_the_slope():
    result = forecast(steady(10.0, 15.0, 20.0), horizon_weeks=2)
    assert result["projected_score"] == pytest.approx(30.0)


def test_projection_is_clamped_to_100():
    result = forecast(steady(50.0, 70.0, 90.0), horizon_weeks=2)
    assert result["projected_score"] == 100.0


def test_gap_in_reporting_flattens_the_slope():
    """
    A patient who reported at weeks 1 and 5 has not been climbing for four weeks
    at the rate the two points suggest per-index. Using week_number as the x axis
    is what keeps that honest.
    """
    spread = forecast([wk(1, 10.0), wk(5, 30.0)])
    adjacent = forecast([wk(1, 10.0), wk(2, 30.0)])
    assert spread["velocity_per_week"] < adjacent["velocity_per_week"]


def test_flat_series_raises_nothing():
    result = forecast(steady(30.0, 30.2, 29.8))
    assert result["severity"] == "none"
    assert result["triggers"] == []


def test_falling_series_raises_nothing():
    assert forecast(steady(60.0, 50.0, 40.0))["severity"] == "none"


# ---------------------------------------------------------------------------
# Lead time — the reason this exists
# ---------------------------------------------------------------------------

def test_forecasts_a_crossing_before_it_happens():
    result = forecast(steady(24.0, 29.0, 34.0))
    crossing = result["band_crossing"]
    assert result["current_band"] == "Medium"
    assert crossing["to_band"] == "High"
    assert 1 <= crossing["lead_time_days"] <= 14


def test_no_crossing_when_already_in_the_band():
    result = forecast(steady(44.0, 48.0, 52.0))
    assert result["band_crossing"] is None
    assert "rising_trajectory" in codes(result)


def test_a_projection_alone_is_never_critical():
    """
    Critical means review today. A forecast carrying a week of lead time is by
    definition not that, however steep it is.
    """
    result = forecast(steady(24.0, 30.0, 36.0))
    assert result["band_crossing"] is not None
    assert result["severity"] != "critical"


def test_noise_below_the_band_is_not_a_trend():
    result = forecast(steady(30.0, 30.5, 31.0))
    assert result["velocity_per_week"] < VELOCITY_NOISE_BAND
    assert "rising_trajectory" not in codes(result)


# ---------------------------------------------------------------------------
# Acceleration
# ---------------------------------------------------------------------------

def test_acceleration_fires_on_a_curve_bending_up():
    result = forecast(steady(20.0, 22.0, 30.0, 45.0))
    assert result["acceleration"] > ACCELERATION_NOISE_BAND
    assert "accelerating" in codes(result)


def test_slowing_improvement_is_not_acceleration():
    """
    A patient improving more slowly than last week has a positive second
    derivative and is still getting better. Calling that "deterioration is
    accelerating" was the single largest source of false alerts.
    """
    result = forecast(steady(90.0, 60.0, 40.0, 35.0))
    assert result["acceleration"] > 0
    assert "accelerating" not in codes(result)
    assert result["severity"] == "none"


# ---------------------------------------------------------------------------
# Condition-specific rules
# ---------------------------------------------------------------------------

def test_weight_gain_is_critical_in_heart_failure():
    result = forecast(steady(30.0, 31.0, 32.0, weight_change_kg=2.4),
                      group="heart_failure")
    assert "hf_fluid_overload" in codes(result)
    assert result["severity"] == "critical"


def test_the_same_weight_gain_is_silent_after_surgery():
    result = forecast(steady(30.0, 31.0, 32.0, weight_change_kg=2.4),
                      group="surgical_injury")
    assert "hf_fluid_overload" not in codes(result)


def test_weight_loss_is_the_oncology_flag_and_the_direction_inverts():
    losing = forecast(steady(30.0, 31.0, 32.0, weight_change_kg=-2.5), group="oncology")
    assert "onc_weight_loss" in codes(losing)
    # The identical reading means nothing in heart failure, where gain is the risk.
    gaining = forecast(steady(30.0, 31.0, 32.0, weight_change_kg=-2.5),
                       group="heart_failure")
    assert gaining["triggers"] == []


def test_two_sub_threshold_weeks_still_flag_cumulative_gain():
    weeks = [wk(1, 30.0), wk(2, 31.0, weight_change_kg=1.2),
             wk(3, 32.0, weight_change_kg=1.3)]
    assert "hf_cumulative_gain" in codes(forecast(weeks, group="heart_failure"))


def test_fever_after_sepsis_is_critical():
    result = forecast(steady(30.0, 31.0, 32.0, temperature_c=38.4),
                      group="sepsis_infection")
    assert "sepsis_fever_return" in codes(result)
    assert result["severity"] == "critical"


def test_new_confusion_is_critical_after_sepsis():
    result = forecast(steady(30.0, 31.0, 32.0, new_confusion=True),
                      group="sepsis_infection")
    assert "sepsis_confusion" in codes(result)


@pytest.mark.parametrize("answer, fires", [("yes", True), ("no", False), (None, False)])
def test_the_stored_confusion_answer_is_read_as_a_word(answer, fires):
    result = forecast(steady(30.0, 31.0, 32.0, spo2=97, new_confusion=answer), group="sepsis_infection")
    assert ("sepsis_confusion" in codes(result)) is fires


@pytest.mark.parametrize("adherence, said", [(None, "Adherence unknown,"), (40.0, "Adherence 40%,")])
def test_unknown_adherence_is_not_written_as_a_percentage(adherence, said):
    obs = {"refill_status": "missed", "followup_status": "missed"}
    if adherence is not None:
        obs["adherence_pct"] = adherence
    flag = next(f for f in forecast(steady(30.0, 31.0, 32.0, **obs))["triggers"] if f["code"] == "disengagement")
    assert flag["detail"].startswith(said)


def held(number, kg):
    """A week nobody reported: it repeats the last weight read."""
    return {**wk(number, 30.0, weight_change_kg=kg), "observed": False}


def read(number, kg):
    return wk(number, 30.0, weight_change_kg=kg)


@pytest.mark.parametrize("weeks, said", [
    # one real reading is not two weeks in a row, however long the silence
    ([read(1, 1.2), held(2, 1.2)], None),
    ([read(1, 1.2), held(2, 1.2), held(3, 1.2)], None),
    # two real readings still stand through the silence after them
    ([read(1, 1.2), read(2, 1.3), held(3, 1.3)], "+1.2 kg then +1.3 kg."),
    ([read(1, 1.2), read(2, 1.3), held(3, 1.3), held(4, 1.3)], "+1.2 kg then +1.3 kg."),
    ([read(0, 1.2), read(1, 1.3), held(2, 1.3)], "+1.2 kg then +1.3 kg."),
    # only the later of the two meets the rule
    ([read(1, 0.5), read(2, 1.3), held(3, 1.3)], None),
    # a silent week between two readings: unchanged, the held copy is compared
    ([read(1, 1.2), held(2, 1.2), read(3, 1.3)], "+1.2 kg then +1.3 kg."),
    ([read(1, 1.2), held(2, 1.2), read(3, 1.3), held(4, 1.3)], "+1.2 kg then +1.3 kg."),
])
def test_steady_weight_gain_is_judged_on_weeks_that_were_read(weeks, said):
    found = [t["detail"] for t in forecast(weeks, group="heart_failure")["triggers"]
             if t["code"] == "hf_cumulative_gain"]
    assert found == ([said] if said else [])


def test_a_held_week_does_not_report_a_fall_in_adherence_again():
    weeks = [wk(1, 30.0, weight_change_kg=1.2, adherence_pct=95.0),
             wk(2, 30.0, weight_change_kg=1.3, adherence_pct=55.0),
             {**wk(3, 30.0, weight_change_kg=1.3, adherence_pct=55.0), "observed": False}]
    assert "adherence_collapse" in codes(forecast(weeks[:2], group="heart_failure"))
    found = codes(forecast(weeks, group="heart_failure"))
    assert "hf_cumulative_gain" in found and "adherence_collapse" not in found


def test_respiratory_desaturation_escalates_above_the_universal_rule():
    obs = {"spo2": 90}
    respiratory = forecast(steady(30.0, 31.0, 32.0, **obs), group="respiratory")
    general = forecast(steady(30.0, 31.0, 32.0, **obs), group="general")
    assert respiratory["severity"] == "critical"
    assert general["severity"] == "moderate"


def test_borderline_saturation_is_not_a_page():
    """92% is often this patient's baseline and no baseline is recorded."""
    result = forecast(steady(30.0, 30.2, 30.1, spo2=92), group="general")
    assert "hypoxia" in codes(result)
    assert result["severity"] == "moderate"


@pytest.mark.parametrize("group, observations, expected", [
    ("renal",         {"weight_change_kg": 2.5, "sbp": 165}, "renal_overload_hypertensive"),
    ("neuro_stroke",  {"sbp": 190},                          "stroke_hypertension"),
    ("diabetes",      {"adherence_pct": 40},                 "dm_adherence"),
    ("surgical_injury", {"wound_status": "opening"},         "surg_wound"),
    ("mental_health", {"followup_status": "missed"},         "mh_missed_contact"),
    ("cardiac_other", {"heart_rate": 40},                    "cardiac_rate"),
])
def test_each_group_has_its_own_red_flag(group, observations, expected):
    assert expected in codes(forecast(steady(30.0, 31.0, 32.0, **observations), group=group))


@pytest.mark.parametrize("wound, severity, title", [
    ("opening", "critical", "Wound opening"),
    ("discharge", "critical", "Discharge from the wound"),
    ("red", "high", "Redness around the wound"),
])
def test_each_stored_wound_reading_raises_its_own_alert(wound, severity, title):
    """The check looked for words that are never stored, so it never fired."""
    Readings(wound_status=wound)                       # refused if it is not a stored value
    result = forecast(steady(30.0, 30.1, 30.2, wound_status=wound), group="surgical_injury")
    assert [t["code"] for t in result["triggers"]] == ["surg_wound"]     # not listed twice
    flag = result["triggers"][0]
    assert (flag["severity"], flag["title"], flag["detail"]) == (severity, title, f"Wound: {wound}.")
    assert result["severity"] == severity


def test_a_clean_wound_raises_nothing():
    assert forecast(steady(30.0, 30.1, 30.2, wound_status="clean"), group="surgical_injury")["triggers"] == []


def test_a_red_wound_with_a_fever_is_a_same_day_alert():
    result = forecast(steady(30.0, 30.1, 30.2, wound_status="red", temperature_c=38.2), group="surgical_injury")
    assert codes(result) == {"surg_wound", "surg_fever"} and result["severity"] == "critical"


def test_an_opening_wound_is_a_same_day_alert_outside_the_surgical_group_too():
    """A hospital's feed can send a wound reading for any patient."""
    opening = forecast(steady(30.0, 30.1, 30.2, wound_status="opening"), group="heart_failure")
    assert codes(opening) == {"red_flag"} and opening["severity"] == "critical"
    assert opening["triggers"][0]["title"].endswith("wound opening")
    assert forecast(steady(30.0, 30.1, 30.2, wound_status="discharge"), group="heart_failure")["triggers"] == []


@pytest.mark.parametrize("swelling, severity, title, reason", [
    ("marked", "high", "Marked ankle swelling",
     "Swelling this marked is visible fluid retention. Read it with the weight: "
     "the two rising together point to congestion."),
    ("mild", "moderate", "Mild ankle swelling",
     "Peripheral oedema corroborates a fluid trend but is a late and unreliable signal on its own."),
])
def test_each_stored_swelling_answer_raises_its_own_alert(swelling, severity, title, reason):
    """The check looked for words that are never stored, so it never fired."""
    Readings(ankle_swelling=swelling)                  # refused if it is not a stored value
    result = forecast(steady(30.0, 30.1, 30.2, ankle_swelling=swelling), group="heart_failure")
    assert [(t["code"], t["stream"], t["severity"], t["title"], t["detail"], t["rationale"])
            for t in result["triggers"]] == [
        ("hf_oedema", "symptoms", severity, title, f"Ankle swelling: {swelling}.", reason)]
    assert result["severity"] == severity


@pytest.mark.parametrize("sputum, severity, title, detail", [
    ("both", "high", "More sputum, and a change in colour", "Sputum: more than usual and changed colour."),
    ("purulent", "high", "Change in sputum colour", "Sputum: changed colour."),
    ("volume", "moderate", "More sputum than usual", "Sputum: more than usual."),
])
def test_each_stored_sputum_answer_raises_its_own_alert(sputum, severity, title, detail):
    Readings(sputum_change=sputum)
    result = forecast(steady(30.0, 30.1, 30.2, sputum_change=sputum), group="respiratory")
    assert [(t["code"], t["stream"], t["severity"], t["title"], t["detail"], t["rationale"])
            for t in result["triggers"]] == [
        ("resp_sputum", "symptoms", severity, title, detail,
         "A change in sputum colour or volume is a recognised exacerbation "
         "criterion and often the first thing the patient notices.")]
    assert result["severity"] == severity


@pytest.mark.parametrize("group, observations", [
    ("heart_failure", {"ankle_swelling": "none"}),
    ("respiratory", {"sputum_change": "none"}),
])
def test_no_swelling_and_no_sputum_change_raise_nothing(group, observations):
    Readings(**observations)
    assert forecast(steady(30.0, 30.1, 30.2, **observations), group=group)["triggers"] == []


@pytest.mark.parametrize("swelling, severity", [("marked", "critical"), ("mild", "high")])
def test_only_marked_swelling_makes_a_steady_weight_gain_same_day(swelling, severity):
    weeks = [wk(1, 30.0), wk(2, 30.1, weight_change_kg=1.2),
             wk(3, 30.2, weight_change_kg=1.3, ankle_swelling=swelling)]
    result = forecast(weeks, group="heart_failure")
    assert codes(result) == {"hf_cumulative_gain", "hf_oedema"}
    assert result["severity"] == severity


@pytest.mark.parametrize("sputum, severity", [("both", "critical"), ("purulent", "critical"), ("volume", "high")])
def test_only_a_colour_change_makes_a_fast_heart_rate_same_day(sputum, severity):
    result = forecast(steady(30.0, 30.1, 30.2, sputum_change=sputum, heart_rate=125), group="respiratory")
    assert codes(result) == {"tachycardia", "resp_sputum"}
    assert result["severity"] == severity


@pytest.mark.parametrize("course, fires", [
    ("stopped_early", True), ("completed", False), ("ongoing", False), ("not_prescribed", False)])
def test_only_a_stopped_antibiotic_course_is_flagged(course, fires):
    Readings(antibiotic_course=course)
    result = forecast(steady(30.0, 30.1, 30.2, antibiotic_course=course), group="sepsis_infection")
    found = [(t["code"], t["severity"], t["title"], t["detail"]) for t in result["triggers"]]
    assert found == ([("sepsis_course_incomplete", "high", "Antibiotic course not completed",
                       "Antibiotic course: stopped early.")] if fires else [])


# ---------------------------------------------------------------------------
# Universal rules and the engagement pattern
# ---------------------------------------------------------------------------

def test_hypotension_is_critical_for_anyone():
    assert "hypotension" in codes(forecast(steady(30.0, 31.0, 32.0, sbp=84)))


def test_one_missed_thing_is_not_disengagement():
    result = forecast(steady(30.0, 30.1, 30.2, refill_status="missed",
                             adherence_pct=95, followup_status="attended"))
    assert "disengagement" not in codes(result)


def test_two_missed_things_together_are():
    result = forecast(steady(30.0, 30.1, 30.2, refill_status="missed",
                             adherence_pct=40, followup_status="attended"))
    assert "disengagement" in codes(result)


def test_adherence_collapse_needs_the_previous_week():
    weeks = [wk(1, 30.0, adherence_pct=95), wk(2, 30.5, adherence_pct=92),
             wk(3, 31.0, adherence_pct=50)]
    assert "adherence_collapse" in codes(forecast(weeks))


# ---------------------------------------------------------------------------
# Corroboration
# ---------------------------------------------------------------------------

def test_two_serious_streams_escalate():
    weeks = [wk(1, 24.0), wk(2, 29.0),
             wk(3, 34.0, adherence_pct=30, refill_status="missed")]
    result = forecast(weeks)
    assert result["corroborated"] is True
    assert result["severity"] == "critical"


def test_a_moderate_finding_does_not_corroborate():
    """
    Counting mild findings as corroboration turned any small trend plus any
    borderline vital into a critical alert, which is how an inbox becomes noise.
    """
    result = forecast(steady(30.0, 32.0, 34.0, spo2=92))
    assert {"trajectory", "vitals"} <= set(result["streams"])
    assert result["corroborated"] is False
    assert result["severity"] == "moderate"


# ---------------------------------------------------------------------------
# Honesty about what is known
# ---------------------------------------------------------------------------

def test_no_weeks_is_reported_not_guessed():
    result = forecast([])
    assert result["status"] == "no_data"
    assert result["severity"] == "none"


def test_one_week_cannot_produce_a_trend():
    result = forecast([wk(1, 30.0, spo2=96)])
    assert result["status"] == "insufficient_history"
    assert result["velocity_per_week"] == 0.0
    assert result["band_crossing"] is None
    assert result["confidence"] == "low"


def test_one_week_still_raises_a_red_flag():
    """A single alarming reading is worth acting on with no trend at all."""
    result = forecast([wk(1, 30.0, weight_change_kg=3.0)], group="heart_failure")
    assert result["status"] == "insufficient_history"
    assert "hf_fluid_overload" in codes(result)
    assert result["severity"] == "critical"


def test_confidence_is_separate_from_severity():
    result = forecast([wk(1, 30.0, sbp=80)])
    assert result["severity"] == "critical"
    assert result["confidence"] == "low"


def test_every_result_states_its_basis():
    for weeks in ([], [wk(1, 30.0)], steady(10.0, 20.0, 30.0)):
        assert "not a trained predictor" in forecast(weeks)["basis"].lower()


def test_every_trigger_carries_a_rationale():
    result = forecast(steady(24.0, 30.0, 36.0, weight_change_kg=2.5, sbp=80),
                      group="heart_failure")
    assert result["triggers"]
    for trigger in result["triggers"]:
        assert trigger["rationale"].strip()
        assert trigger["detail"].strip()


def test_triggers_are_ordered_worst_first():
    result = forecast(steady(24.0, 30.0, 36.0, weight_change_kg=2.5, spo2=92),
                      group="heart_failure")
    severities = [t["severity"] for t in result["triggers"]]
    assert severities == sorted(
        severities, key=["none", "moderate", "high", "critical"].index, reverse=True)


def test_unknown_group_falls_back_to_universal_rules_only():
    result = forecast(steady(30.0, 31.0, 32.0, sbp=84), group="not_a_real_group")
    assert "hypotension" in codes(result)


def test_missing_observations_are_not_treated_as_normal():
    """An unreported vital must produce no flag, not a reassuring one."""
    assert forecast(steady(30.0, 30.1, 30.2))["triggers"] == []


def test_a_red_flag_on_the_weekly_card_is_a_same_day_alert():
    """SpO2 89% was a red flag on the card ("assess today") and only moderate
    here, so the week it appeared raised no alert."""
    from models import early_warning as ew
    weeks = [{"week_number": 0, "risk_score": 40.0, "monitoring": {}},
             {"week_number": 1, "risk_score": 41.0, "monitoring": {"spo2": 89}}]
    result = ew.forecast(weeks, "mental_health")
    assert result["severity"] == "critical"
    assert result["triggers"][0]["code"] == "red_flag"
    assert "oxygen saturation below 90%" in result["triggers"][0]["title"]
    # already critical for the same reading: not listed twice
    weeks[1]["monitoring"] = {"spo2": 86}
    assert "red_flag" not in [t["code"] for t in ew.forecast(weeks, "mental_health")["triggers"]]


@pytest.mark.parametrize("wound", ["opening", "discharge"])
@pytest.mark.parametrize("other, label", [
    ({"sbp": 185}, "systolic blood pressure below 90 or 180 and over"), ({"new_confusion": "yes"}, "new confusion"),
    ({"spo2": 89}, "oxygen saturation below 90%"), ({"heart_rate": 135}, "heart rate 130 or over"),
    ({"temperature_c": 39.2}, "temperature 39 C or over")])
def test_a_wound_alert_names_the_other_red_flag_too(wound, other, label):
    result = forecast(steady(30.0, 30.1, 30.2, wound_status=wound, **other), group="surgical_injury")
    flag = next(t for t in result["triggers"] if t["code"] == "red_flag")
    assert "surg_wound" in codes(result) and result["severity"] == "critical"
    assert flag["title"] == f"Red flag on this week's readings: {label}"        # and not the wound again


@pytest.mark.parametrize("group", ["general", "surgical_injury", "sepsis_infection", "respiratory",
                                   "neuro_stroke", "renal", "oncology", "heart_failure"])
def test_every_red_flag_is_named_once_among_the_critical_findings(group):
    obs = {"spo2": 85, "sbp": 185, "heart_rate": 135, "temperature_c": 39.5, "new_confusion": "yes",
           "wound_status": "opening", "weight_change_kg": 2.5}
    critical = [t for t in forecast(steady(30.0, 30.1, 30.2, **obs), group=group)["triggers"]
                if t["severity"] == "critical"]
    named = [_NAMES_READING.get(t["code"]) for t in critical]
    title = next((t["title"] for t in critical if t["code"] == "red_flag"), "")
    for key in red_flags(obs):
        assert (key in named) != (RED_FLAGS[key][1] in title), key


def test_a_second_condition_is_checked_too():
    obs = {"wound_status": "discharge"}
    assert forecast(steady(30.0, 30.1, 30.2, **obs), group="heart_failure")["triggers"] == []
    both = forecast(steady(30.0, 30.1, 30.2, **obs), group="heart_failure",
                    groups=["heart_failure", "surgical_injury"])
    assert codes(both) == {"surg_wound"} and both["severity"] == "critical"
    assert both["clinical_group"] == "heart_failure"                    # still routed by the plan


@pytest.mark.parametrize("groups, obs, code, severity", [
    (["diabetes", "neuro_stroke", "mental_health"], {"adherence_pct": 40}, "dm_adherence", "high"),
    (["renal", "cardiac_other", "neuro_stroke"], {"sbp": 185}, "stroke_hypertension", "critical"),
    (["oncology", "surgical_injury"], {"temperature_c": 38.4}, "onc_neutropenic_fever", "critical"),
    (["sepsis_infection", "oncology"], {"temperature_c": 38.4}, "sepsis_fever_return", "critical")])
def test_the_same_finding_in_two_conditions_is_reported_once_at_its_worst(groups, obs, code, severity):
    result = forecast(steady(30.0, 30.1, 30.2, **obs), group=groups[0], groups=groups)
    assert codes(result) == {code} and result["severity"] == severity
