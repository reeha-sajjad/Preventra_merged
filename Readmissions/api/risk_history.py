"""
The Overview page's "High-risk population trend": on each of the last 12 weekly
points, how many High-risk patients were being monitored.

A patient is being monitored on a point from their discharge day (the week 0
document) to day MONITORING_DAYS, and counts when their latest weekly document
dated on or before the point is High. A week without readings holds its band, so
it counts as stored.
"""
from __future__ import annotations

from datetime import date, timedelta

from models.monitoring_rules import MONITORING_DAYS, _as_date

WEEKS = 12
# How many days of discharges the points can count: 11 weeks between the first
# and the last, plus the window before the first.
SPAN_DAYS = 7 * (WEEKS - 1) + MONITORING_DAYS


def history(view, today: date) -> list:
    """[{"week_label", "as_of", "high_count"}], oldest first. `view` is the database
    as the caller may read it (api/access.ScopedDB)."""
    docs = view["weekly_monitoring"].find(
        {"week_date": {"$gte": (today - timedelta(days=SPAN_DAYS)).isoformat(),
                       "$lt": (today + timedelta(days=1)).isoformat()}},
        {"_id": 0, "patient_id": 1, "week_number": 1, "week_date": 1, "risk_band": 1}).batch_size(10000)
    return count(docs, today)


def count(docs, today: date) -> list:
    """The counting rule, on weekly documents however they were got
    (scripts/spread_discharges.py runs it on planned dates). [] when nobody was
    monitored at any point; a point with no High patient is a real 0."""
    first = today - timedelta(days=SPAN_DAYS)
    series: dict = {}
    for doc in docs:
        when = _as_date(doc.get("week_date"))
        if when is not None and first <= when <= today:
            series.setdefault(str(doc.get("patient_id")), []).append(
                (when, int(doc.get("week_number") or 0), str(doc.get("risk_band") or "").title()))
    points = [today - timedelta(days=7 * k) for k in range(WEEKS - 1, -1, -1)]
    high, monitored = [0] * WEEKS, False
    for weeks in series.values():
        weeks.sort()                                        # by date, then week number
        discharged = next((when for when, number, _ in weeks if number == 0), None)
        if discharged is None:
            continue
        for i, point in enumerate(points):
            if 0 <= (point - discharged).days <= MONITORING_DAYS:
                band = [b for when, _, b in weeks if when <= point][-1]
                high[i] += band == "High"
                monitored = True
    if not monitored:
        return []
    return [{"week_label": f"{p.month}/{p.day}", "as_of": p.isoformat(), "high_count": n}
            for p, n in zip(points, high)]
