"""
Each patient's current score, band, trend and primary driver, copied onto their
worklist row so the worklist can sort and page in MongoDB.

Shared by scripts/refresh_worklist_summary.py (every patient, after a reload)
and the ingestion worker (only the patients a job touched), so a row written
either way carries the same fields. See the script for why these are stored
rather than computed per request.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from pymongo import UpdateOne

WEEKLY_COLLECTION = "weekly_monitoring"

# Sort keys. The worklist sorts by trend severity and by risk band, neither of
# which orders correctly as a string - "High" < "Low" < "Medium" alphabetically.
STATUS_RANK = {"action_required": 4, "deteriorating": 3, "stable": 2,
               "improving": 1, "insufficient_data": 0}
BAND_RANK = {"High": 3, "Medium": 2, "Low": 1}

# The trend statuses that call for follow-up, behind every "Needs attention" number.
NEEDS_ATTENTION = ("action_required", "deteriorating")


def summaries(db, patient_ids: Optional[list] = None, today=None) -> dict:
    """{patient_id: summary} from the weekly monitoring series. `today` (the
    hospital's date) lets silence be measured against the calendar
    (models/monitoring_rules.contact_gap); it defaults to the hospital clock."""
    from api.main import _classify_trend_status        # one definition, shared with the API
    from api.access import id_variants
    from ingestion.scheduler import today as hospital_today
    from models.monitoring_rules import contact_gap
    today = today or hospital_today()
    pipeline = ([{"$match": {"patient_id": {"$in": id_variants(patient_ids)}}}] if patient_ids is not None
                else []) + [
        {"$sort": {"week_number": 1}},
        {"$group": {"_id": "$patient_id", "scores": {"$push": "$risk_score"},
                    "bands": {"$push": "$risk_band"}, "flags": {"$push": "$red_flags"},
                    "weeks": {"$push": {"week_number": "$week_number",
                                        "observed": {"$ifNull": ["$observed", True]},
                                        "risk_band": "$risk_band", "red_flags": "$red_flags",
                                        "week_date": {"$ifNull": ["$week_date", None]},
                                        "days_after_discharge": {"$ifNull": ["$days_after_discharge",
                                                                             None]}}}}},
    ]
    out = {}
    for doc in db[WEEKLY_COLLECTION].aggregate(pipeline):
        scores = []
        for raw in doc.get("scores", []):
            try:
                scores.append(float(raw))
            except (TypeError, ValueError):
                continue
        if not scores:
            continue
        # A red flag in the latest week overrides the trend (see
        # models/monitoring_rules.RED_FLAGS), and so does going without contact
        # after warning signs, so the worklist agrees with the patient's page.
        overdue = contact_gap(doc.get("weeks") or [], today)["overdue"]
        # One score is no trend - unless nobody has heard from a Medium or High
        # patient since discharge, which is exactly the silence to act on.
        if len(scores) < 2 and not overdue:
            continue
        bands = doc.get("bands") or []
        gaps = [None] + [7] * (len(scores) - 1)
        out[str(doc["_id"])] = {
            "discharge_score": scores[0],
            "current_score": scores[-1],
            "current_band": bands[-1] if bands else None,
            "trend_delta": round(scores[-1] - scores[0], 1) if len(scores) > 1 else None,
            "monitoring_status": ("action_required" if (doc.get("flags") or [None])[-1] or overdue
                                  else _classify_trend_status(scores, gaps)),
            "weeks_tracked": len(scores),
        }
    return out


def fields_for(row: dict, summary: Optional[dict]) -> dict:
    """The fields written onto one worklist row."""
    from api.main import _worklist_driver
    pid = str(row.get("patient_id", ""))
    if summary:
        fields = dict(summary)
        if not fields.get("current_band"):
            fields["current_band"] = row.get("risk_band", "Low")
    else:
        # No weekly history: current IS the discharge score, and the status
        # says so rather than implying a flat trend was observed.
        score = float(row.get("risk_score", 0) or 0)
        fields = {"discharge_score": score, "current_score": score,
                  "current_band": row.get("risk_band", "Low"), "trend_delta": None,
                  "monitoring_status": "insufficient_data", "weeks_tracked": 1}
    fields["primary_driver_label"] = _worklist_driver(pid, row)
    fields["status_rank"] = STATUS_RANK.get(fields["monitoring_status"], 0)
    fields["band_rank"] = BAND_RANK.get(fields.get("current_band"), 0)
    fields["summary_refreshed"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return fields


def refresh(db, batch_date: str, patient_ids: Optional[list] = None, today=None) -> int:
    """Rewrite the summary fields of the given patients' rows in this batch
    (every row when patient_ids is None). `today` as in summaries(). Returns how
    many rows it wrote."""
    from api.access import id_variants
    query = {"batch_date": batch_date}
    if patient_ids is not None:
        query["patient_id"] = {"$in": id_variants(patient_ids)}
    rows = list(db["patient_worklist"].find(
        query, {"_id": 0, "patient_id": 1, "risk_score": 1, "risk_band": 1,
                "driver_1": 1, "driver_2": 1, "driver_3": 1}))
    found = summaries(db, [r["patient_id"] for r in rows] if patient_ids is not None else None, today)
    ops = [UpdateOne({"patient_id": r["patient_id"], "batch_date": batch_date},
                     {"$set": fields_for(r, found.get(str(r["patient_id"])))}) for r in rows]
    for i in range(0, len(ops), 1000):
        db["patient_worklist"].bulk_write(ops[i:i + 1000], ordered=False)
    return len(ops)


def in_window(db, today=None) -> list:
    """Patients discharged within the monitoring window (plus the grace for a
    late contact): the only ones whose status can change with the calendar."""
    from datetime import timedelta
    from ingestion.scheduler import today as hospital_today
    from models.monitoring_rules import CONTACT_DUE_DAYS, MONITORING_DAYS
    today = today or hospital_today()
    since = (today - timedelta(days=MONITORING_DAYS + CONTACT_DUE_DAYS)).isoformat()
    return db[WEEKLY_COLLECTION].distinct("patient_id", {"week_number": 0, "week_date": {"$gte": since}})


def monitored_dates(today=None) -> dict:
    """The discharge_date condition for a patient still being monitored:
    discharged 0 to 30 days ago on the hospital's clock. The 30 days alone,
    for what the screens count and list; in_window above keeps the 9 grace days
    after them for alerts. discharge_date is stored as "YYYY-MM-DD", so blank
    and missing dates fall outside; "before tomorrow" keeps a value of today's
    with a time on it."""
    from datetime import timedelta
    from ingestion.scheduler import today as hospital_today
    from models.monitoring_rules import MONITORING_DAYS
    today = today or hospital_today()
    return {"$gte": (today - timedelta(days=MONITORING_DAYS)).isoformat(),
            "$lt": (today + timedelta(days=1)).isoformat()}


def is_monitored(discharge_date, today=None) -> bool:
    """monitored_dates applied to one row's value."""
    bounds = monitored_dates(today)
    return isinstance(discharge_date, str) and bounds["$gte"] <= discharge_date < bounds["$lt"]


def needs_attention_query(today=None) -> dict:
    """Worklist rows that need attention: a status in NEEDS_ATTENTION, on a
    patient still being monitored."""
    return {"monitoring_status": {"$in": list(NEEDS_ATTENTION)},
            "discharge_date": monitored_dates(today)}


def needs_attention(row: dict, today=None) -> bool:
    """needs_attention_query applied to one row."""
    return (row.get("monitoring_status") in NEEDS_ATTENTION
            and is_monitored(row.get("discharge_date"), today))


def refresh_by_calendar(db, today=None) -> int:
    """Re-summarise the patients still being monitored, so a patient who has
    gone quiet shows as needing contact on the worklist without waiting for new
    readings - silence is the one change that arrives with no data. Run by the
    worker's nightly sweep (ingestion/worker.py)."""
    from api.db_utils import get_latest_batch_date
    ids = in_window(db, today)
    batch = get_latest_batch_date(db, "patient_worklist")
    if not ids or not batch:
        return 0
    return refresh(db, batch, ids, today)
