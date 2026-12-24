"""Which driving factors open by themselves: the ones whose advice is to act today."""
import os
import re
from datetime import date, timedelta

import mongomock
import pytest

from models import monitoring_rules as rules

# Wordings that name today only to say it is NOT needed.
NOT_TODAY = ("rather than acting on today", "rather than acting on immediately", "acceptable for now")
ACT_TODAY = re.compile(r"\btoday\b|\bsame[- ]day\b|\bnow\b|\burgent\b|\bimmediately\b")
VALUES = {**rules._PROBE_VALUES,
          "temperature_c": (35.5, 36.8, 37.5, 37.9, 38.0, 38.9, 39.0, 40.0),
          "adherence_pct": (0, 49, 50, 79, 80, 95),
          "sbp": (80, 89, 90, 139, 140, 159, 160, 179, 180, 200),
          "heart_rate": (45, 49, 50, 99, 100, 109, 110, 129, 130, 150),
          "spo2": (80, 84, 85, 87, 88, 89, 90, 91, 92, 95)}
CASES = [(g, s, v) for g in rules.GROUP_PROFILES for s in rules.signals_for(g) for v in VALUES[s]]


def _says_today(text):
    for phrase in NOT_TODAY:
        text = text.replace(phrase, "")
    return bool(ACT_TODAY.search(text))


def _expected(group, signal, value):
    """Urgent when it is a red flag, or when ANY wording of it says to act today."""
    profile = rules.profile_for(group)
    rule = profile["rules"].get(signal, rules.signals_for(group)[signal][2])
    _, branch, texts = rule(value)
    texts = [texts] if isinstance(texts, str) else list(texts)
    texts.append(profile["phrasing"].get((signal, branch), ""))
    return bool(rules.red_flags({signal: value})) or any(map(_says_today, texts))


@pytest.fixture
def service(monkeypatch):
    os.environ.setdefault("MONGO_URI", "mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=100")
    from api import main
    monkeypatch.setattr(main, "db", mongomock.MongoClient()["neuroshield"])
    return main


def test_the_table_agrees_with_every_wording():
    wrong = [c for c in CASES if rules.reading_is_urgent(c[1], c[2], c[0]) != _expected(*c)]
    assert not wrong


@pytest.mark.parametrize("signal, value", [
    ("spo2", 89), ("sbp", 89), ("sbp", 180), ("heart_rate", 130), ("temperature_c", 39.0),
    ("new_confusion", "yes"), ("wound_status", "opening")])
def test_a_red_flag_is_urgent_in_every_group(signal, value):
    assert rules.red_flags({signal: value}) == [signal]
    assert all(rules.reading_is_urgent(signal, value, g) for g in rules.GROUP_PROFILES)


def test_every_red_flag_signal_is_covered_above():
    assert set(rules.RED_FLAGS) == {"spo2", "sbp", "heart_rate", "temperature_c", "new_confusion", "wound_status"}


@pytest.mark.parametrize("group, signal, value, urgent", [
    ("surgical_injury", "wound_status", "opening", True), ("surgical_injury", "wound_status", "discharge", True),
    ("surgical_injury", "wound_status", "red", True), ("surgical_injury", "wound_status", "clean", False),
    ("surgical_injury", "temperature_c", 38.0, True), ("surgical_injury", "temperature_c", 37.9, False),
    ("sepsis_infection", "antibiotic_course", "stopped_early", True),
    ("sepsis_infection", "antibiotic_course", "ongoing", False),
    ("sepsis_infection", "adherence_pct", 49, True), ("general", "adherence_pct", 13, False),
    ("oncology", "heart_rate", 110, True), ("general", "heart_rate", 129, False),
    ("general", "refill_status", "missed", False), ("general", "spo2", 90, False),
    ("heart_failure", "weight_change_kg", 3.0, False), ("general", "spo2", None, False)])
def test_what_counts_as_urgent(group, signal, value, urgent):
    assert rules.reading_is_urgent(signal, value, group) is urgent


def test_the_card_marks_the_reading_whichever_wording_it_got(service):
    """Every wording, with the raw readings and - for an older week - without them."""
    for group, signal, value in CASES:
        label = rules.signals_for(group)[signal][0]
        for variant in range(6):
            line = next(d for _, d in rules.score_week(30, {signal: value}, 0, variant=variant, group=group)[2]
                        if d.startswith(f"{label}: "))
            for stored in ({"monitoring": {signal: value}}, {}):
                doc = {"week_number": 1, "observed": True, "clinical_group": group, "driver_1": line, **stored}
                got = service._drivers_with_sources(doc, "P1")[0]["urgent"]
                assert got is _expected(group, signal, value), (group, signal, value, variant, stored)


def test_the_raw_reading_decides_not_its_rounded_text(service):
    line = {"driver_1": "Oxygen saturation: 90% (red flag - below 90%)", "week_number": 2}
    assert service._drivers_with_sources({**line, "monitoring": {"spo2": 89.6}}, "P1")[0]["urgent"] is True
    assert service._drivers_with_sources({**line, "red_flags": ["spo2"]}, "P1")[0]["urgent"] is True


def test_a_held_week_and_the_discharge_model_are_never_urgent(service):
    held = {"week_number": 2, "observed": False, "monitoring": {"spo2": 85}, "red_flags": [],
            "driver_1": "Oxygen saturation: 85% (red flag - below 90%)"}
    week0 = {"week_number": 0, "scored_by": "model",
             "driver_1": "Prior admissions on record: 3 (repeat admissions signal instability)"}
    for doc in (held, week0):
        assert service._drivers_with_sources(doc, "P1")[0]["urgent"] is False


def test_a_model_input_named_like_a_reading_is_never_urgent(service):
    """A Model Studio driver is labelled from its column name (models/studio_drivers.py)."""
    lines = {"driver_1": "Temperature: 98.6 (x)", "driver_2": "Oxygen saturation: 0.8 (x)"}
    for marks in ({"week_number": 0, "scored_by": "model"}, {"week_number": 0}):
        drivers = service._drivers_with_sources({**marks, **lines}, "P1")
        assert [d["urgent"] for d in drivers] == [False, False], marks
        assert all(d["urgent"] is False for d in drivers)


def test_the_trend_adds_two_fields_and_changes_no_other(service):
    doc = {"patient_id": "P1", "week_number": 1, "week_date": "2020-06-16", "risk_score": 40, "risk_band": "High",
           "observed": True, "clinical_group": "surgical_injury", "monitoring": {"wound_status": "opening"},
           "red_flags": [], "driver_1": "Wound: opening (dehiscence is a same-day problem)"}
    week = service._weekly_trend_response("P1", [doc])["weeks"][0]
    assert set(week["drivers"][0]) == {"category", "label", "value", "explanation", "source", "urgent", "bullets"}
    assert week["drivers"][0]["urgent"] is True and week["red_flags"] == []


DISCHARGE = date(2020, 6, 9)


def _series(flagged, silent=False):
    """A discharge, a week with a red flag and a discharging wound, then a clean week or one with
    a red flag beside a fever short of a red flag. `silent` adds a week nobody reported."""
    common = {"patient_id": "P1", "risk_score": 40, "risk_band": "High", "observed": True,
              "clinical_group": "surgical_injury"}
    week1 = {"monitoring": {"spo2": 88, "wound_status": "discharge"}, "red_flags": ["spo2"],
             "driver_1": "Oxygen saturation: 88% (x)", "driver_2": "Wound: discharge (x)"}
    week2 = ({"monitoring": {"spo2": 85, "temperature_c": 38.4}, "red_flags": ["spo2"],
              "driver_1": "Oxygen saturation: 85% (x)", "driver_2": "Temperature: 38.4 C (x)"}
             if flagged else {"monitoring": {"wound_status": "clean"}, "red_flags": [], "driver_1": "Wound: clean (x)"})
    weeks = [{"scored_by": "model", "driver_1": "Prior admissions on record: 3 (x)"}, week1, week2]
    if silent:
        weeks.append({**week2, "observed": False, "red_flags": []})
    return [{**common, "week_number": n, "days_after_discharge": 7 * n,
             "week_date": (DISCHARGE + timedelta(days=7 * n)).isoformat(), **w} for n, w in enumerate(weeks)]


def _trend_on(service, monkeypatch, day, flagged, silent=False):
    monkeypatch.setattr(service.hospital_clock, "today", lambda: DISCHARGE + timedelta(days=day))
    return service._weekly_trend_response("P1", _series(flagged, silent))


def _urgent(body):
    return [d["urgent"] for w in body["weeks"] for d in w["drivers"]]


def _open_rows(body):
    return {(w["week_number"], d["label"]) for w in body["weeks"] for d in w["drivers"] if d["urgent"]}


@pytest.mark.parametrize("silent", [False, True])
@pytest.mark.parametrize("flagged", [False, True])
@pytest.mark.parametrize("day", [20, 30, 31, 39, 40])
def test_after_30_days_only_an_open_red_flag_keeps_its_row_open(service, monkeypatch, day, flagged, silent):
    body = _trend_on(service, monkeypatch, day, flagged, silent)
    assert body["monitoring_ended"] is (day > (39 if flagged else 30))
    if day <= 30:
        expected = {(1, "Oxygen saturation"), (1, "Wound")}
        if flagged:
            expected |= {(2, "Oxygen saturation"), (2, "Temperature")}
    else:
        expected = {(2, "Oxygen saturation")} if flagged and day <= 39 else set()
    assert _open_rows(body) == expected
    assert all(type(u) is bool for u in _urgent(body))


@pytest.mark.parametrize("flagged", [False, True])
def test_closing_the_rows_changes_nothing_else_about_them(service, monkeypatch, flagged):
    def shown(body):
        return [([(d["label"], d["value"], d["explanation"]) for d in w["drivers"]], w["red_flags"])
                for w in body["weeks"]]

    live, ended = (_trend_on(service, monkeypatch, day, flagged) for day in (20, 40))
    assert any(_urgent(live)) and not any(_urgent(ended))
    assert shown(ended) == shown(live)
