"""The short bullets on the weekly cards (models/driver_bullets.py)."""
import re

import pytest

from models import driver_bullets as db_
from models import mimic_drivers
from models import monitoring_rules as rules
from models.studio_drivers import format_studio_driver
from tests.units.test_isolation import A1, LATEST, as_user, main, world  # noqa: F401
from tests.units.test_urgent_readings import ACT_TODAY, CASES, _trend_on, service  # noqa: F401

# How a bullet that says what to do opens.
INSTRUCTION = re.compile(
    r"^(ask|assess|call|check|contact|follow up|focus|have a|request|review|repeat|raise|watch|treat as|address|"
    r"rebooking|worth|direct contact|nutrition support|a pharmacist)\b|\bsame[- ]day\b", re.IGNORECASE)


def _stored(group, signal, value, variant, groups=None):
    """(shown value, explanation) as score_week writes them and the API reads them back."""
    label = rules.signals_for(group)[signal][0]
    line = next(d for _, d in rules.score_week(30, {signal: value}, 0, variant=variant, group=group, groups=groups)[2]
                if d.startswith(f"{label}: "))
    shown, _, why = line.partition(": ")[2].rpartition(" (")
    return shown, why.rstrip(")")


def test_every_reading_has_short_bullets_that_keep_its_urgency():
    for group, signal, value in CASES:
        for groups in (None, [group], [group, "general"], list(rules.GROUP_PROFILES)):
            for variant in range(6):
                shown, why = _stored(group, signal, value, variant, groups)
                for reading in (value, rules.reading_from_text(shown)):
                    got = db_.reading_bullets(signal, reading, group, why, groups=groups)
                    where = (group, signal, value, groups, variant, got)
                    assert 2 <= len(got) <= 3, where
                    assert all(len(b.split()) <= 10 and b[0].isupper() and not re.search("[-–—.]", b)
                               for b in got), where
                    assert bool(ACT_TODAY.search(" ".join(got).lower())) is \
                        rules.reading_is_urgent(signal, value, group), where


def test_a_red_flag_ends_by_saying_same_day_once():
    for group, signal, value in CASES:
        got = db_.reading_bullets(signal, value, group, _stored(group, signal, value, 0)[1])
        if rules.red_flags({signal: value}):
            assert "same day" in got[-1], (group, signal, value, got)
        assert sum("same day" in b for b in got) <= 1, (group, signal, value, got)


def test_what_to_do_is_always_the_last_bullet():
    written = [t for table in (db_.SHARED, *db_.BY_GROUP.values()) for branches in table.values()
               for t in (branches.values() if isinstance(branches, dict) else [branches])]
    written += list(db_.FLAGGED.values())
    written += [db_.reading_bullets(s, v, g, _stored(g, s, v, 0)[1]) for g, s, v in CASES]
    for bullets in written:
        assert not any(map(INSTRUCTION.search, bullets[:-1])), bullets
    for group, signal, value in CASES:          # an urgent reading ends on what to do
        if not rules.reading_is_urgent(signal, value, group):
            continue
        for groups in (None, [group], [group, "general"], list(rules.GROUP_PROFILES)):
            for variant in range(6):
                why = _stored(group, signal, value, variant, groups)[1]
                got = db_.reading_bullets(signal, value, group, why, groups=groups)
                assert INSTRUCTION.search(got[-1]), (group, signal, value, groups, got)


def test_every_condition_wording_has_bullets():
    for group, profile in rules.GROUP_PROFILES.items():
        assert set(profile.get("phrasing", {})) - {("sbp", "extreme")} <= set(db_.BY_GROUP.get(group, {})), group


def test_a_condition_wording_is_dropped_when_another_condition_raises_the_weight():
    own = db_.BY_GROUP["mental_health"][("weight_change_kg", "gain_major")]
    shared = db_.SHARED["weight_change_kg"]["gain_major"]

    def got(why, groups=None):
        return tuple(db_.reading_bullets("weight_change_kg", 4.0, "mental_health", why, groups=groups))

    assert got("an older wording") == own
    assert got("an older wording", ["mental_health"]) == own
    assert got("an older wording", ["mental_health", "heart_failure"]) == shared
    assert got(rules._rule_weight(4.0)[2][0]) == shared


def test_88_percent_in_lung_disease_is_not_called_expected():
    got = db_.reading_bullets("spo2", 88, "respiratory", "x")
    assert got[-1] == db_.SAME_DAY and not any("Expected" in b for b in got)


@pytest.mark.parametrize("signal, reading, why", [
    ("spo2", None, "x"), ("spo2", "n/a", "x"), ("wound_status", "odd", "x"), ("not_a_signal", 1, "x"), ("spo2", 95, "")])
def test_what_cannot_be_read_gets_none(signal, reading, why):
    assert db_.reading_bullets(signal, reading, "surgical_injury", why) == []


def test_model_drivers_get_short_bullets():
    texts = set()
    for _, explain, _ in mimic_drivers.LABEL_MAP.values():
        values = (None, 0, 1, 2, 5, 8, 20, 29, 50, 70, 80, 120, 200, 1000) if callable(explain) else (1,)
        texts |= {explain(v) if callable(explain) else explain for v in values}
    texts.add(format_studio_driver("anchor_age", 70, 0.032).rpartition(" (")[2].rstrip(")"))
    for text in texts:
        got = db_.model_bullets(text)
        assert 1 <= len(got) <= 3 and all(len(b.split()) <= 10 and not b[0].islower() for b in got), (text, got)
        assert not re.search(r" [-–—] |\d-\d", " ".join(got)), got
    assert db_.model_bullets("") == []
    assert db_.model_bullets(mimic_drivers.LABEL_MAP["med_insulin"][1]) == \
        ["Dosing error is a common readmission trigger", "Insulin requires careful titration"]


def test_the_card_gets_bullets_and_keeps_the_sentence(service):  # noqa: F811
    week = {"week_number": 1, "observed": True, "clinical_group": "mental_health", "red_flags": ["spo2"],
            "monitoring": {"spo2": 89},
            "driver_1": "Oxygen saturation: 89% (red flag - below 90%)", "driver_2": "Pharmacy refill: not due (x)"}
    first, second = service._drivers_with_sources(week, "P1")
    assert first["explanation"] == "red flag - below 90%"
    assert first["bullets"] == ["Below 90%, indicating impaired gas exchange", "Assess the same day to find the cause"]
    assert second["bullets"][0] == "No refill was due this week"
    discharge = {"week_number": 0, "scored_by": "model",
                 "driver_1": "Prior admissions on record: 3 (repeat admissions signal ongoing clinical instability)"}
    assert service._drivers_with_sources(discharge, "P1")[0]["bullets"] == \
        ["Repeat admissions signal ongoing clinical instability"]


def _rows(body):
    return {(w["week_number"], d["label"]): d["bullets"] for w in body["weeks"] for d in w["drivers"]}


def test_an_ended_series_no_longer_says_to_act_the_same_day(service, monkeypatch):  # noqa: F811
    body = _trend_on(service, monkeypatch, 40, flagged=True)
    rows = _rows(body)
    assert body["monitoring_ended"] and all(rows.values())
    assert not any("same day" in b for bullets in rows.values() for b in bullets)
    assert rows[1, "Oxygen saturation"] == ["Below 90%, indicating impaired gas exchange"]
    assert rows[1, "Wound"] == ["Suggests wound infection, treatable if caught early",
                                "A common, preventable cause of readmission"]
    assert db_.past_bullets(["Possible infection", "Treat as urgent, not routine"]) == ["Possible infection"]
    assert db_.past_bullets([db_.SAME_DAY]) == [db_.SAME_DAY]      # never emptied
    assert db_.past_bullets([]) == []


def test_an_active_series_and_an_open_red_flag_still_say_it(service, monkeypatch):  # noqa: F811
    rows = _rows(_trend_on(service, monkeypatch, 20, flagged=True))
    for key in ((1, "Oxygen saturation"), (1, "Wound"), (2, "Oxygen saturation"), (2, "Temperature")):
        assert "same day" in rows[key][-1], (key, rows[key])
    body = _trend_on(service, monkeypatch, 39, flagged=True)        # past 30 days, the flag still open
    assert not body["monitoring_ended"]
    assert "same day" in _rows(body)[2, "Oxygen saturation"][-1]


def test_the_patient_page_agrees_with_the_discharge_card(main, world):  # noqa: F811
    """The patient page's drivers are the discharge model's, even under a weekly signal's label."""
    lines = {"driver_1": "Insulin prescribed: Yes (insulin requires careful titration; "
                         "dosing error is a common readmission trigger)",
             "driver_2": "Temperature: 39.5 (raises this patient's risk by about 3.2 points compared with a "
                         "typical patient in the training data)",
             "driver_3": "No further risk-increasing factor identified."}
    db = world["db"]
    db["patient_worklist"].update_one({"patient_id": A1, "batch_date": LATEST}, {"$set": lines})
    db["weekly_monitoring"].insert_one({"patient_id": A1, "week_number": 0, "week_date": "2026-04-10",
                                        "risk_score": 40, "risk_band": "Low", "scored_by": "model", **lines})
    client = as_user(main, world, "doc.a@a.test")
    page = client.get(f"/api/patients/{A1}").json()["drivers"]
    card = client.get(f"/api/patients/{A1}/trend").json()["weeks"][0]["drivers"]
    assert [d["bullets"] for d in page] == [d["bullets"] for d in card] == [
        ["Dosing error is a common readmission trigger", "Insulin requires careful titration"],
        ["Raises this patient's risk by about 3.2 points", "Compared with a typical patient in the training data"],
        []]
    assert page[0]["explanation"].startswith("insulin requires careful titration")
