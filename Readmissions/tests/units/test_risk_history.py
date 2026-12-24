"""The Overview graph (api/risk_history.py): High-risk patients being monitored on each of the
last 12 weekly points, counted from the weekly series each account may see."""
from datetime import date, timedelta

import mongomock
import pytest

from api import risk_history
from tests.units.test_isolation import A1, A3, B1, as_user, main, world  # noqa: F401

TODAY = date(2027, 1, 19)


def weeks(pid, discharged, bands):
    return [{"patient_id": pid, "week_number": k, "week_date": (discharged + timedelta(days=7 * k)).isoformat(),
             "risk_band": band} for k, band in enumerate(bands)]


def counts(docs, today=TODAY):
    db = mongomock.MongoClient()["neuroshield"]
    if docs:
        db["weekly_monitoring"].insert_many(docs)
    return [p["high_count"] for p in risk_history.history(db, today)]


def test_twelve_weekly_points_ending_today():
    db = mongomock.MongoClient()["neuroshield"]
    db["weekly_monitoring"].insert_many(weeks("P1", TODAY, ["High"]))
    out = risk_history.history(db, TODAY)
    assert [p["as_of"] for p in out] == [(TODAY - timedelta(days=7 * k)).isoformat() for k in range(11, -1, -1)]
    assert out[-1] == {"week_label": "1/19", "as_of": "2027-01-19", "high_count": 1}
    assert [p["high_count"] for p in out[:-1]] == [0] * 11                       # a real 0 stays 0
    assert risk_history.SPAN_DAYS == 107


@pytest.mark.parametrize("day, counted", [(0, 1), (30, 1), (31, 0)])
def test_a_patient_counts_from_discharge_to_day_30(day, counted):
    docs = weeks("P1", TODAY - timedelta(days=day), ["High"]) + weeks("P2", TODAY, ["Low"])
    assert counts(docs)[-1] == counted


def test_the_band_is_the_one_as_of_the_point_not_the_latest():
    assert counts(weeks("P1", TODAY - timedelta(days=14), ["High", "high", "Low"]))[-3:] == [1, 1, 0]
    assert counts(weeks("P1", TODAY - timedelta(days=14), ["Low", "Medium", "High"]))[-3:] == [0, 0, 1]


def test_a_week_without_readings_holds_its_band():
    docs = weeks("P1", TODAY - timedelta(days=21), ["High", "High"])
    docs[1]["observed"] = False
    assert counts(docs)[-4:] == [1, 1, 1, 1]


def test_a_patient_with_no_week_zero_in_range_is_skipped_and_no_data_is_empty():
    old = weeks("P1", TODAY - timedelta(days=risk_history.SPAN_DAYS + 1), ["High", "High"])
    assert counts(old) == []
    assert counts([]) == []
    assert counts([{"patient_id": "P1", "week_number": 1, "week_date": TODAY.isoformat(), "risk_band": "High"}]) == []


def test_it_reads_the_database_once():
    db = mongomock.MongoClient()["neuroshield"]
    db["weekly_monitoring"].insert_many(weeks("P1", TODAY - timedelta(days=10), ["High", "High"]))
    calls = []

    class Counted:
        def __init__(self, name):
            self.name = name

        def __getattr__(self, method):                      # any read of the collection is recorded
            calls.append((self.name, method))
            return getattr(db[self.name], method)

    class View:
        def __getitem__(self, name):
            return Counted(name)

    assert risk_history.history(View(), TODAY)[-1]["high_count"] == 1
    assert calls == [("weekly_monitoring", "find")]


def test_each_account_counts_only_its_own_patients_and_nothing_is_made_up(main, world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main.hospital_clock, "today", lambda: TODAY)
    db = world["db"]

    def get(email):
        return as_user(main, world, email).get("/api/summary/history").json()

    assert get("admin@a.test") == []                                   # undated weeks: nobody monitored, no padding
    db["weekly_monitoring"].delete_many({})
    for pid in (A1, A3, B1):
        db["weekly_monitoring"].insert_many(weeks(pid, TODAY - timedelta(days=3), ["High"]))
    for email, mine in (("admin@a.test", 2), ("admin@b.test", 1), ("claims@acme.test", 2), ("doc.a@a.test", 1),
                        ("ops@team.test", 3)):
        history = get(email)
        assert len(history) == 12 and [p["high_count"] for p in history] == [0] * 11 + [mine], email
    assert get("floating@x.test") == []
