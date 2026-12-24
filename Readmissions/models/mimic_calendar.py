"""
The MIMIC calendar: where the loaded patients' dates sit.

MIMIC-IV's de-shifted dates run 2007-2024. Every date of every patient is moved
by the same SHIFT_DAYS, so each interval (length of stay, days between stays, the
weeks after discharge) is unchanged and the newest loaded discharge lands in May
2026.

This one constant is applied to data already loaded by scripts/shift_mimic_dates.py
and to a reload by scripts/load_mimic_to_mongo.py and
scripts/backfill_model_inputs.py, so a reload lands on the same calendar.

For a demo, scripts/spread_discharges.py then moves each patient by a number of
days of their own, over the year before the demo. SHIFT_DAYS and
LATEST_DISCHARGE stay as they are: they describe the calendar underneath, which
that script's undo returns to. While its marker is up (spread_status), the move
here is neither made nor undone and nothing is reloaded, and
backfill_model_inputs.py adds each patient's spread days to their dates.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

# 123 weeks: newest loaded discharge Mon 2024-01-15 -> Mon 2026-05-25; whole weeks keep weekdays.
SHIFT_DAYS = 861
# The newest discharge a patient may have on the moved calendar (the loader leaves out later ones).
LATEST_DISCHARGE = date(2026, 5, 31)
# Before the move every MIMIC-derived date is earlier than this, and every real event time
# (a check-in, an alert, a demo placed near today) is later - so this tells them apart.
UNMOVED_BEFORE = date(2025, 1, 1)

_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}")

# scripts/spread_discharges.py: its marker (one document, _id "spread") and the journal of
# what it moved.
SPREAD = "discharge_spread"
SPREAD_JOURNAL = "discharge_spread_journal"
SPREAD_IN_PLACE = ("applying", "applied", "undoing")      # any of these: the dates are not the calendar's


def spread_status(db):
    """Where the spread stands: None, "applying", "applied", "undoing" or "undone"."""
    return (db[SPREAD].find_one({"_id": "spread"}) or {}).get("status")


def as_day(value):
    """A stored date ("2015-03-05", "2015-03-05 08:00:00", a date or a datetime) as a date, or None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and _DAY.match(value):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def shift(value, days: int):
    """`value` moved by `days`, in the type and format it came in (a string keeps whatever
    follows the date). Anything that is not a date is returned unchanged."""
    if isinstance(value, (datetime, date)):
        return value + timedelta(days=days)
    day = as_day(value)
    if day is None:
        return value
    return (day + timedelta(days=days)).isoformat() + value[10:]


def unmoved(value) -> bool:
    """A date still on the old calendar."""
    day = as_day(value)
    return day is not None and day < UNMOVED_BEFORE
