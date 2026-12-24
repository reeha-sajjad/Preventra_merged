"""The Summary chart (api/outcomes._trend): running readmission rate over the latest month of
finished outcomes, counted by the day each patient's 30 days after discharge ended."""
from datetime import date, timedelta

from api.outcomes import _trend

TODAY = date(2026, 12, 24)


def _row(i, discharged, readmitted, score=28.0):
    return (f"p{i}", discharged.isoformat(), score, "High", readmitted, "records", {})


def test_nothing_finished_sends_no_points():
    assert _trend([], TODAY)["weekly"] == []
    assert _trend([_row(0, TODAY - timedelta(days=5), True)], TODAY)["weekly"] == []


def test_the_month_ends_on_the_latest_outcome_and_covers_a_demo_run():
    # as prepare_demo leaves them, set up 3 days ago: discharged 31-60 days before that day
    setup = TODAY - timedelta(days=3)
    rows = [_row(i, setup - timedelta(days=31 + i % 30), i < 23) for i in range(100)]
    t = _trend(rows, TODAY)
    pts = t["weekly"]
    assert len(pts) == 4 and t["until"] == (setup - timedelta(days=1)).isoformat()
    assert pts[-1]["known"] == 100 and pts[-1]["readmitted"] == 23
    assert pts[-1]["observed_rate"] == 23.0 and pts[-1]["expected_rate"] == 28.0
    assert [p["known"] for p in pts] == sorted(p["known"] for p in pts)     # running totals only grow


def test_outcomes_older_than_the_month_are_left_out():
    rows = [_row(0, TODAY - timedelta(days=35), False),                 # ended 5 days ago
            _row(1, TODAY - timedelta(days=120), True)]                 # ended long before
    pts = _trend(rows, TODAY)["weekly"]
    assert pts[-1]["known"] == 1 and pts[-1]["readmitted"] == 0
