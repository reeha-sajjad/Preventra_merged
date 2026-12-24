"""Who an alert sweep covers: patients still being monitored (30 days plus 9 of
grace), the same for the nightly job and the superadmin's button. Patients named
by the caller are checked whatever their window."""
import datetime as dt

import pytest

from api import doctor_service as ds, forecasting, ingest
from ingestion import scheduler, worker
from tests.units.test_isolation import LATEST, as_user, main, patient_row, world  # noqa: F401

CURRENT, LAST_DAY, JUST_OUT, ENDED = "PT-CURRENT", "PT-DAY39", "PT-DAY40", "PT-ENDED"
DAYS_SINCE_DISCHARGE = {CURRENT: 10, LAST_DAY: 39, JUST_OUT: 40, ENDED: 200}


@pytest.fixture
def db(world, monkeypatch):
    """Four patients whose latest week is equally alarming; only the discharge
    date differs. ENDED already has an open alert for that week."""
    today = scheduler.today()
    monkeypatch.setattr(scheduler, "today", lambda: today)      # steady across midnight
    db = world["db"]
    db["weekly_monitoring"].delete_many({})
    db[ds.CLINICAL_ALERTS].delete_many({})
    for pid, days in DAYS_SINCE_DISCHARGE.items():
        left = today - dt.timedelta(days=days)
        db["weekly_monitoring"].insert_many([
            {"patient_id": pid, "week_number": 0, "risk_score": 40.0, "monitoring": {},
             "week_date": left.isoformat()},
            {"patient_id": pid, "week_number": 1, "risk_score": 42.0, "monitoring": {"spo2": 85},
             "week_date": (left + dt.timedelta(days=7)).isoformat()}])
    db[ds.CLINICAL_ALERTS].insert_one({
        "alert_id": "AL-OPEN", "patient_id": ENDED, "week_number": 1, "severity": "high",
        "status": "pending", "created_at": "2026-01-01 00:00:00", "forecast": {"severity": "high"}})
    return db


def open_alert(db):
    return db[ds.CLINICAL_ALERTS].find_one({"alert_id": "AL-OPEN"})


def newly_alerted(db):
    return sorted(a["patient_id"] for a in db[ds.CLINICAL_ALERTS].find({"alert_id": {"$ne": "AL-OPEN"}}))


def test_a_sweep_covers_only_patients_still_monitored(db):
    done = forecasting.raise_alerts(db)
    assert (done["scanned"], done["alerts_created"], done["alerts_updated"]) == (2, 2, 0)
    assert newly_alerted(db) == [CURRENT, LAST_DAY]


def test_a_sweep_leaves_an_ended_patients_open_alert_alone(db):
    before = open_alert(db)
    forecasting.raise_alerts(db)
    assert open_alert(db) == before
    assert db[ds.NOTIFICATIONS].count_documents({"patient_id": ENDED}) == 0


def test_a_sweep_with_nobody_in_the_window_does_nothing(db):
    db["weekly_monitoring"].delete_many({"patient_id": {"$in": [CURRENT, LAST_DAY]}})
    done = forecasting.raise_alerts(db)
    assert (done["scanned"], done["alerts_created"], done["alerts_updated"]) == (0, 0, 0)
    assert newly_alerted(db) == []


def test_a_named_patient_is_checked_even_after_monitoring_ended(db):
    done = forecasting.raise_alerts(db, [JUST_OUT])
    assert (done["scanned"], done["alerts_created"]) == (1, 1)
    assert newly_alerted(db) == [JUST_OUT]


def test_an_empty_list_means_nobody(db):
    assert forecasting.raise_alerts(db, [])["scanned"] == 0
    assert newly_alerted(db) == []


@pytest.mark.parametrize("limit, scanned", [(None, 2), (1, 1)])
def test_the_superadmins_scan_covers_the_same_patients(main, world, db, monkeypatch, limit, scanned):
    before = open_alert(db)
    monkeypatch.setattr(main, "_forecast_scans", [
        {"id": "SCAN-T", "status": "Running", "current_step": "queued", "scanned": 0, "total": None}])
    main._run_forecast_scan_task("SCAN-T", limit)               # what the button's thread runs
    run = as_user(main, world, "ops@team.test").get("/api/forecast/scan/SCAN-T").json()
    assert (run["status"], run["current_step"]) == ("Completed", "done"), run
    assert (run["cohort"], run["total"], run["scanned"], run["alerts_created"]) == \
        (2, scanned, scanned, scanned)
    assert set(newly_alerted(db)) <= {CURRENT, LAST_DAY} and open_alert(db) == before


def test_the_nightly_job_covers_the_same_patients(db):
    before = open_alert(db)
    job_id, = ingest._queue(db, "alerts", "", ["all"], "")
    assert worker.run(db, once=True) == 1
    job = db[ingest.JOBS].find_one({"_id": job_id})
    assert job["status"] == "done", job["error"]
    assert (job["result"]["scored"], job["result"]["alerts_created"]) == (2, 2)
    assert newly_alerted(db) == [CURRENT, LAST_DAY] and open_alert(db) == before


def test_a_sweep_without_a_patient_list_is_refused(db):
    with pytest.raises(TypeError):
        ds.scan_cohort(db, lambda pid: None)


def with_a_second_condition(db):
    """CURRENT is on the heart-failure plan and also had surgery; its wound is discharging."""
    db["patient_worklist"].insert_one({**patient_row(CURRENT, LATEST, 42),
                                       "clinical_groups": ["heart_failure", "surgical_injury"]})
    db["weekly_monitoring"].update_one({"patient_id": CURRENT, "week_number": 1},
                                       {"$set": {"monitoring": {"wound_status": "discharge"}}})


def sweep_twice(db):
    """CURRENT's alerts and the notifications two sweeps raised for them."""
    forecasting.raise_alerts(db)
    second = forecasting.raise_alerts(db)
    assert second["alerts_created"] == 0
    return (list(db[ds.CLINICAL_ALERTS].find({"patient_id": CURRENT})),
            list(db[ds.NOTIFICATIONS].find({"patient_id": CURRENT})))


def earlier_alert(db, severity):
    db[ds.CLINICAL_ALERTS].insert_one({
        "alert_id": "AL-OLD", "patient_id": CURRENT, "week_number": 1, "severity": severity,
        "status": "acknowledged", "created_at": "2026-01-01 00:00:00", "forecast": {"severity": severity}})


def test_a_second_conditions_finding_raises_one_alert_routed_by_the_plan(db):
    with_a_second_condition(db)
    (alert,), notes = sweep_twice(db)
    assert (alert["severity"], alert["forecast"]["clinical_group"]) == ("critical", "heart_failure")
    assert "surg_wound" in [t["code"] for t in alert["forecast"]["triggers"]]
    assert len(notes) == 1


def test_a_second_conditions_finding_reopens_an_acknowledged_high_alert_once(db):
    with_a_second_condition(db)
    earlier_alert(db, "high")
    (alert,), notes = sweep_twice(db)
    assert (alert["alert_id"], alert["severity"], alert["status"]) == ("AL-OLD", "critical", "pending")
    assert len(notes) == 1


def test_an_acknowledged_critical_alert_gains_the_finding_and_stays_acknowledged(db):
    with_a_second_condition(db)
    earlier_alert(db, "critical")
    (alert,), notes = sweep_twice(db)
    assert (alert["alert_id"], alert["status"]) == ("AL-OLD", "acknowledged")
    assert "surg_wound" in [t["code"] for t in alert["forecast"]["triggers"]]
    assert notes == []
