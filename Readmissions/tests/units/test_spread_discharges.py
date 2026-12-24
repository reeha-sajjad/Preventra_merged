"""scripts/spread_discharges.py: the dataset patients' discharges spread over the year before a
demo, the old alerts set aside and the batch date brought up, all taken back by --undo.
Mongomock only - never a real database."""
import datetime as dt
import sys
from pathlib import Path

import mongomock
import pytest
from bson import json_util

from tests.units.test_prepare_demo import HID, TODAY, db, main  # noqa: F401  - the demo's own fixtures
from tests.units.test_prepare_demo import as_written_before, every_stop, run_cli as demo_cli

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import prepare_demo  # noqa: E402
import spread_discharges as spread  # noqa: E402

RUN = TODAY                                   # 2026-10-27
AS_OF = TODAY + dt.timedelta(days=1)
OLD_BATCH, BATCH = "2026-04-22", "2026-04-29"
COUNT = 60
BANDS = ("High", "Medium", "Low")
UTC = dt.timezone.utc
# Each of these keeps its dates, for the reason beside it.
OWN_RECORDS = {
    "MIMIC-7001": "a patient login or caretaker", "MIMIC-7002": "care-team notes", "MIMIC-7003": "a follow-up request",
    "MIMIC-7004": "a check-in", "MIMIC-7005": "a discharge plan", "MIMIC-7006": "a recorded 30-day outcome",
    "MIMIC-7007": "medicines marked as given", "MIMIC-7008": "an insurer flag", "MIMIC-7009": "a re-score on record",
    "MIMIC-7010": "a week they reported themselves", "MIMIC-7011": "an alert someone has acted on",
    "MIMIC-7012": "an alert someone has acted on", "MIMIC-7013": "model inputs edited by hand",
}


def d(value):
    return dt.date.fromisoformat(str(value)[:10])


def patient(db, pid, band, disch, stays=1):
    """A dataset patient as the loader leaves one: the list row, the registry's stays, weeks 0-4 and
    the stored model inputs."""
    db["patient_worklist"].insert_one({
        "patient_id": pid, "batch_date": BATCH, "risk_score": 40.0, "risk_band": band, "clinical_group": "general",
        "clinical_groups": ["general"], "discharge_date": disch.isoformat(),
        "admit_date": (disch - dt.timedelta(days=5)).isoformat()})
    db["care_actions"].insert_one({"patient_id": pid, "hospital_id": HID, "assigned_doctor_id": "DR-1", "notes": []})
    for k in range(stays):
        left = disch - dt.timedelta(days=200 * k)
        db["risk_registry"].insert_one({"patient_id": pid, "admit_date": (left - dt.timedelta(days=5)).isoformat(),
                                        "discharge_date": left.isoformat(), "batch_date": left.isoformat()})
    for wk in range(5):
        db["weekly_monitoring"].insert_one({
            "patient_id": pid, "week_number": wk, "week_date": (disch + dt.timedelta(days=7 * wk)).isoformat(),
            "risk_score": 40.0, "risk_band": band, "observed": True, "red_flags": [], "clinical_group": "general"})
    db["model_inputs"].insert_one({"patient_id": pid, "discharge_date": disch.isoformat(), "current": True})


def alert(db, alert_id, pid, status="pending", disch="2014-07-01", **more):
    db["clinical_alerts"].insert_one({"alert_id": alert_id, "patient_id": pid, "status": status,
                                      "created_at": "2014-07-08 10:00:00", "patient": {"discharge_date": disch},
                                      **more})
    db["notifications"].insert_one({"alert_id": alert_id, "patient_id": pid, "created_at": "2014-07-08 10:00:00"})


@pytest.fixture
def world(db):  # noqa: F811
    for i in range(90):
        disch = dt.date(2014, 7, 1) + dt.timedelta(days=i)
        patient(db, f"MIMIC-{6000 + i}", BANDS[i % 3], disch, stays=1 + (i % 4 == 0))
        if i % 3 == 0:
            alert(db, f"AL-{i}", f"MIMIC-{6000 + i}", "unrouted" if i % 2 else "pending", disch.isoformat())
    # An older batch's row and a summary for each batch.
    db["patient_worklist"].insert_one({"patient_id": "MIMIC-6001", "batch_date": OLD_BATCH,
                                       "discharge_date": "2014-07-02", "admit_date": "2014-06-27"})
    for batch in (OLD_BATCH, BATCH):
        db["executive_summary"].insert_one({"batch_date": batch, "total_patients": 1})
    day = dt.date(2014, 8, 1)
    for pid in OWN_RECORDS:
        patient(db, pid, "Low", day)
    db["care_actions"].update_one({"patient_id": "MIMIC-7001"}, {"$set": {"caretaker_ids": ["c1"]}})
    db["care_actions"].update_one({"patient_id": "MIMIC-7002"}, {"$set": {"notes": [{"text": "rang"}]}})
    db["followups"].insert_one({"patient_id": "MIMIC-7003", "requested_at": dt.datetime(2026, 9, 1)})
    db["checkins"].insert_one({"patient_id": "MIMIC-7004", "discharge_date": day.isoformat(),
                               "at": dt.datetime(2026, 9, 1)})
    db["discharge_plans"].insert_one({"patient_id": "MIMIC-7005", "discharge_date": day.isoformat()})
    db["readmission_outcomes"].insert_one({"patient_id": "MIMIC-7006", "discharge_date": day.isoformat(),
                                           "readmitted": False})
    for coll, pid in (("medicines_given", "MIMIC-7007"), ("insurer_flags", "MIMIC-7008"),
                      ("rescore_log", "MIMIC-7009")):
        db[coll].insert_one({"patient_id": pid})
    db["weekly_monitoring"].update_one({"patient_id": "MIMIC-7010", "week_number": 2},
                                       {"$set": {"reported_by": "patient"}})
    alert(db, "DONE", "MIMIC-7011", "responded", response={"responded_at": "2014-07-09 10:00:00"})
    alert(db, "SEEN", "MIMIC-7012", "pending", acknowledged_at="2014-07-09 10:00:00")
    db["model_inputs"].update_one({"patient_id": "MIMIC-7013"}, {"$set": {"edited_at": "2026-09-01"}})
    # Uploaded patients: not the dataset's, so they keep their dates. One left long ago, one just now.
    for pid, disch in (("HA-P-1", dt.date(2016, 1, 1)), ("HA-P-2", RUN - dt.timedelta(days=10))):
        db["patient_worklist"].insert_one({"patient_id": pid, "batch_date": BATCH, "risk_band": "High",
                                           "discharge_date": disch.isoformat()})
        alert(db, f"AL-{pid}", pid, "pending", disch.isoformat())
    return db


def clone(db):
    copy = mongomock.MongoClient()["neuroshield"]
    for name in db.list_collection_names():
        docs = list(db[name].find())
        if docs:
            copy[name].insert_many(docs)
    return copy


def snap(db, drop=()):
    """Every collection but the spread's own, in a stable order."""
    out = {}
    for name in db.list_collection_names():
        if not name.startswith("discharge_spread"):
            docs = [{k: v for k, v in doc.items() if k not in drop} for doc in db[name].find()]
            if docs:
                out[name] = sorted(docs, key=lambda doc: json_util.dumps(doc, sort_keys=True))
    return out


def apply(db, as_of=AS_OF, count=COUNT, run=RUN):
    return spread.apply(db, HID, as_of, count, run)


def picks(db, as_of=AS_OF):
    scenes = prepare_demo.choose(db, HID)
    bulk, _ = prepare_demo.choose_bulk(db, HID, COUNT, {p for _, p in scenes}, as_of)
    return scenes, {p for _, p in scenes} | {e["patient_id"] for e in bulk}


def dates_of(db, pid):
    """Every date the spread may move, by document and field."""
    out = {}
    for coll, fields, base, _ in spread.TARGETS:
        for doc in db[coll].find({**base, "patient_id": pid}):
            for path in fields:
                value = spread.mimic._get(doc, path)
                if value is not None:
                    out[(coll, str(doc["_id"]), path)] = d(value)
    return out


def test_a_preview_writes_nothing(world):
    before = snap(world)
    p = spread.plan(spread.mimic._ReadOnly(world), HID, AS_OF, COUNT, RUN)
    text = spread.describe(p)
    assert snap(world) == before and not world.list_collection_names(filter={"name": {"$regex": "^discharge_spread"}})
    assert p["movers"] == len(p["shifts"]) and p["entries"] and len(p["curve"]) == 12
    for words in ("keep their dates", "care-team notes", "will move:", "weekly_monitoring.week_date", "set aside:",
                  f"batch date: {BATCH} -> {RUN.isoformat()}", "projected High-risk trend", "High "):
        assert words in text


def test_one_shift_per_patient_keeps_every_interval_and_the_latest_stay_is_the_anchor(world):
    before = {pid: dates_of(world, pid) for pid in ("MIMIC-6000", "MIMIC-6004", "MIMIC-6005")}
    apply(world)
    for pid, old in before.items():
        new = dates_of(world, pid)
        aside = {k for k in old if k[0] == "clinical_alerts"}
        assert set(new) == set(old) - aside
        deltas = {(new[k] - old[k]).days for k in new}
        assert len(deltas) == 1 and deltas != {0}
        latest = max(v for (coll, _, path), v in new.items() if coll == "risk_registry" and path == "discharge_date")
        row = world["patient_worklist"].find_one({"patient_id": pid, "batch_date": RUN.isoformat()})
        assert d(row["discharge_date"]) == latest <= AS_OF - dt.timedelta(days=61)
    # MIMIC-6000 has two stays, still 200 days apart.
    stays = sorted(d(r["discharge_date"]) for r in world["risk_registry"].find({"patient_id": "MIMIC-6000"}))
    assert len(stays) == 2 and (stays[1] - stays[0]).days == 200


def test_a_registry_stay_later_than_the_list_row_is_the_anchor(world):
    world["risk_registry"].insert_one({"patient_id": "MIMIC-6005", "discharge_date": "2015-01-01"})
    p = spread.plan(world, HID, AS_OF, COUNT, RUN)
    apply(world)
    stays = [d(r["discharge_date"]) for r in world["risk_registry"].find({"patient_id": "MIMIC-6005"})]
    assert max(stays) == AS_OF - dt.timedelta(days=p["days"]["MIMIC-6005"])
    row = world["patient_worklist"].find_one({"patient_id": "MIMIC-6005"})
    assert d(row["discharge_date"]) == min(stays)


def test_every_patient_with_a_record_of_their_own_keeps_their_dates(world):
    before = {pid: dates_of(world, pid) for pid in (*OWN_RECORDS, "MIMIC-1", "HA-P-1")}
    p = spread.plan(world, HID, AS_OF, COUNT, RUN)
    assert p["kept"]["a patient login or caretaker"] == 2            # MIMIC-7001 and the demo's own MIMIC-1
    assert p["kept"]["an alert someone has acted on"] == 3           # and MIMIC-1, whose alert has no status
    for reason in set(OWN_RECORDS.values()) - {"a patient login or caretaker", "an alert someone has acted on"}:
        assert p["kept"][reason] == 1, reason
    assert not set(before) & set(p["shifts"])
    apply(world)
    for pid, old in before.items():
        new = dates_of(world, pid)
        assert all(new[k] == old[k] for k in new), pid


def test_nobody_lands_inside_61_days_and_high_stays_inside_the_graphs_weeks(world):
    scenes, picked = picks(world)
    p = spread.plan(world, HID, AS_OF, COUNT, RUN)
    apply(world)
    movers = set(p["shifts"])
    ages = {r["patient_id"]: (AS_OF - d(r["discharge_date"])).days
            for r in world["patient_worklist"].find({"batch_date": RUN.isoformat()}) if r["patient_id"] in movers}
    assert set(ages) == movers and min(ages.values()) >= 61 and max(ages.values()) <= 365
    high = [age for pid, age in ages.items()
            if pid not in picked and world["patient_worklist"].find_one({"patient_id": pid})["risk_band"] == "High"]
    assert high and max(high) <= spread.SPAN_DAYS == 107
    others = [age for pid, age in ages.items()
              if pid not in picked and world["patient_worklist"].find_one({"patient_id": pid})["risk_band"] != "High"]
    assert max(others) > 300
    for pid in movers:
        assert max(dates_of(world, pid).values()) < AS_OF - dt.timedelta(days=30), pid


def test_times_that_really_happened_are_not_touched(world):
    def real():
        return (sorted((a["alert_id"], a["created_at"], a.get("acknowledged_at"),
                        (a.get("response") or {}).get("responded_at")) for a in world["clinical_alerts"].find(
                            {"alert_id": {"$in": ["DONE", "SEEN", "AL-HA-P-2"]}})),
                list(world["followups"].find()), [c["at"] for c in world["checkins"].find()],
                sorted(n["created_at"] for n in world["notifications"].find({"alert_id": "DONE"})))
    before = real()
    apply(world)
    assert real() == before


def test_the_old_alerts_are_set_aside_and_come_back_as_they_were(world):
    before = snap(world)
    apply(world)
    left = {a["alert_id"] for a in world["clinical_alerts"].find()}
    # Never acted on and long home: gone, the uploaded patient's too. Acted on, recent or unmarked: stays.
    assert left == {"DONE", "SEEN", "AL-HA-P-2", "OLD"}
    assert {n["alert_id"] for n in world["notifications"].find()} == {"DONE", "SEEN", "AL-HA-P-2"}
    assert world["discharge_spread_aside"].count_documents({"coll": "clinical_alerts"}) == 31
    spread.undo(world)
    assert snap(world) == before
    assert world["discharge_spread_aside"].count_documents({}) == 0
    assert world["discharge_spread_journal"].count_documents({}) == 0
    assert world["discharge_spread"].find_one({"_id": "spread"})["status"] == "undone"


def batches(db):
    return sorted((coll, r["batch_date"]) for coll in ("patient_worklist", "executive_summary") for r in db[coll].find())


def test_the_batch_date_moves_to_the_run_date_and_comes_back_with_rows_added_since(world):
    before = batches(world)
    apply(world)
    assert world["patient_worklist"].count_documents({"batch_date": BATCH}) == 0
    assert world["patient_worklist"].count_documents({"batch_date": OLD_BATCH}) == 1
    assert world["executive_summary"].find_one({"batch_date": RUN.isoformat()})
    world["patient_worklist"].insert_one({"patient_id": "HA-P-3", "batch_date": RUN.isoformat()})
    # A later day, twice: the date undo returns to is still the first one.
    for later in (RUN + dt.timedelta(days=1), RUN + dt.timedelta(days=2)):
        rows, _, new = spread.move_batch_date(world, later)
        assert new == later.isoformat() and rows > 90
        marker = world["discharge_spread"].find_one({"_id": "spread"})
        assert marker["batch"]["from"] == BATCH and marker["batch"]["to"] == later.isoformat()
    spread.undo(world)
    assert batches(world) == sorted(before + [("patient_worklist", BATCH)])


def test_a_batch_loaded_since_is_not_moved(world):
    apply(world)
    world["patient_worklist"].insert_one({"patient_id": "HA-P-4", "batch_date": "2027-03-01"})
    with pytest.raises(spread.Refused, match="loaded since"):
        spread.move_batch_date(world, RUN + dt.timedelta(days=1))


def fail_on(monkeypatch, name, call):
    """Make the `call`-th run of a function in the script (or in shift_mimic_dates) stop the program."""
    owner = spread.mimic if hasattr(spread.mimic, name) else spread
    real, calls = getattr(owner, name), [0]

    def stops(*a, **k):
        calls[0] += 1
        if calls[0] == call:
            raise RuntimeError("stopped")
        return real(*a, **k)
    monkeypatch.setattr(owner, name, stops)


@pytest.mark.parametrize("step, call", [("_bulk", 2), ("_move_batch", 1)])
def test_a_spread_that_stops_part_way_finishes_the_same(world, monkeypatch, step, call):
    start = snap(world)
    clean = clone(world)
    apply(clean)
    with monkeypatch.context() as m:
        fail_on(m, step, call)
        with pytest.raises(RuntimeError, match="stopped"):
            apply(world)
    assert world["discharge_spread"].find_one({"_id": "spread"})["status"] == "applying"
    with pytest.raises(spread.Refused, match="finish it with the same two"):
        apply(world, count=COUNT + 1)
    with pytest.raises(spread.Refused, match="finish it with the same two"):
        apply(world, as_of=AS_OF + dt.timedelta(days=1))
    back = clone(world)                                   # the other way out: take it back from here
    spread.undo(back)
    assert snap(back) == start
    apply(world, run=RUN + dt.timedelta(days=1))          # resumed a day later: the stored plan, not a new one
    assert snap(world) == snap(clean)


@pytest.mark.parametrize("step, call", [("_bulk", 2), ("_move_batch", 1)])
def test_an_undo_that_stops_part_way_finishes_the_same(world, monkeypatch, step, call):
    before = snap(world)
    apply(world)
    world["discharge_plans"].insert_one({"_id": "new", "patient_id": "MIMIC-6002",
                                         "discharge_date": world["patient_worklist"].find_one(
                                             {"patient_id": "MIMIC-6002"})["discharge_date"]})
    with monkeypatch.context() as m:
        fail_on(m, step, call)
        with pytest.raises(RuntimeError, match="stopped"):
            spread.undo(world)
    assert world["discharge_spread"].find_one({"_id": "spread"})["status"] == "undoing"
    with pytest.raises(spread.Refused, match="stopped part-way"):
        apply(world)
    spread.undo(world)
    after = snap(world)
    stray = after["discharge_plans"].pop(next(i for i, x in enumerate(after["discharge_plans"]) if x["_id"] == "new"))
    assert stray["discharge_date"] == "2014-07-03" and after == before


def test_a_second_spread_and_an_undo_of_nothing_are_refused(world):
    with pytest.raises(spread.Refused, match="nothing to undo"):
        spread.undo(world)
    apply(world)
    once = snap(world)
    with pytest.raises(spread.Refused, match="already spread"):
        apply(world)
    assert snap(world) == once


def test_neither_way_runs_while_a_demo_is_set_up(world):
    prepare_demo.prepare(world, HID, RUN, write=True)
    before = snap(world)
    with pytest.raises(spread.Refused, match="prepare_demo.py --undo --yes first"):
        apply(world)
    assert "BLOCKED" in spread.describe(spread.plan(world, HID, AS_OF, COUNT, RUN)) and snap(world) == before
    prepare_demo.undo(world, HID)
    apply(world)
    prepare_demo.prepare(world, HID, RUN, write=True)
    with pytest.raises(spread.Refused, match="put the demo back first"):
        spread.undo(world)
    assert "BLOCKED" in spread.describe_undo(world)
    assert world["discharge_spread"].find_one({"_id": "spread"})["status"] == "applied"


def test_what_was_made_since_goes_back_by_the_same_days(world):
    original = dates_of(world, "MIMIC-6002")
    apply(world)
    moved = d(world["patient_worklist"].find_one({"patient_id": "MIMIC-6002"})["discharge_date"])
    by = (moved - dt.date(2014, 7, 3)).days
    assert by != 0
    world["readmission_outcomes"].insert_one({"_id": "new", "patient_id": "MIMIC-6002", "readmitted": True,
                                              "discharge_date": moved.isoformat(),
                                              "readmit_date": (moved + dt.timedelta(days=9)).isoformat(),
                                              "recorded_at": dt.datetime(2026, 10, 27, 9)})
    spread.undo(world)
    stray = world["readmission_outcomes"].find_one({"_id": "new"})
    assert stray["discharge_date"] == "2014-07-03" and stray["readmit_date"] == "2014-07-12"
    assert stray["recorded_at"] == dt.datetime(2026, 10, 27, 9)
    assert dates_of(world, "MIMIC-6002").items() >= original.items()


def set_up(db):
    scenes = prepare_demo.prepare(db, HID, AS_OF, write=True, run=RUN)
    prepare_demo.prepare_bulk(db, HID, COUNT, AS_OF, True, {p for _, p, _, _ in scenes}, run=RUN)


def test_spread_prepare_and_both_undos_give_back_what_was_there(world):
    start = spread.fingerprint(world)
    owners = snap(world)["care_actions"]
    apply(world)
    assert spread.fingerprint(world) != start
    set_up(world)
    set_up(world)                                                       # a re-run, as the rehearsal does
    prepare_demo.undo(world, HID)
    spread.undo(world)
    assert spread.fingerprint(spread.mimic._ReadOnly(world)) == start
    assert snap(world)["care_actions"] == owners


def test_the_demo_takes_the_same_patients_before_and_after(world):
    scenes, picked = picks(world)
    p = spread.plan(world, HID, AS_OF, COUNT, RUN)
    apply(world)
    assert picks(world) == (scenes, picked)
    # And the curve the preview promised is what the graph then counts.
    set_up(world)
    from api import access, risk_history
    view = access.ScopedDB(world, {"_id": "cm", "role": "case_manager", "hospital_id": HID},
                           access.patient_scope(world, {"_id": "cm", "role": "case_manager", "hospital_id": HID}))
    assert risk_history.history(view, AS_OF) == p["curve"]


def test_the_fingerprint_leaves_out_only_what_the_worklist_summary_writes(world, monkeypatch):
    from api import worklist_summary
    monkeypatch.setattr("api.main._worklist_driver", lambda pid, row: "")
    written = worklist_summary.fields_for({"patient_id": "x", "risk_score": 1, "risk_band": "Low"}, None)
    assert set(written) == set(spread.DERIVED)
    start = spread.fingerprint(world)
    world["patient_worklist"].update_many({}, {"$set": written})
    assert spread.fingerprint(world) == start
    world["weekly_monitoring"].update_one({}, {"$set": {"week_date": "2015-01-01"}})
    assert spread.fingerprint(world)["weekly_monitoring"] != start["weekly_monitoring"]
    assert set(start) == {t[0] for t in spread.TARGETS} | {"notifications", "followups", "executive_summary"}


def run_cli(monkeypatch, capsys, db, *args, today=RUN):
    """spread_discharges.main() against the test database (never the .env one)."""
    import dotenv
    from api import db_utils
    from ingestion import scheduler
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("MONGO_DB", "neuroshield")
    monkeypatch.setattr(db_utils, "get_mongo_client", lambda uri: {"neuroshield": db})
    monkeypatch.setattr(scheduler, "today", lambda: today)
    monkeypatch.setattr(sys, "argv", ["spread_discharges.py", "--hospital", HID, *args])
    capsys.readouterr()
    try:
        spread.main()
    except SystemExit as stop:
        return f"exit {stop.code}\n" + capsys.readouterr().out
    return capsys.readouterr().out


def test_the_command_line_previews_and_writes_only_with_yes(world, monkeypatch, capsys):
    day = lambda n: (RUN + dt.timedelta(days=n)).isoformat()  # noqa: E731
    before = snap(world)
    for bad in ([], ["--as-of", day(-1)], ["--as-of", day(31)]):
        assert "is needed" in run_cli(monkeypatch, capsys, world, *bad)
    out = run_cli(monkeypatch, capsys, world, "--as-of", day(1), "--count", str(COUNT))
    assert out.startswith("database: neuroshield   host: ") and "nothing written" in out and snap(world) == before
    assert "nothing to undo" in run_cli(monkeypatch, capsys, world, "--undo")
    first = run_cli(monkeypatch, capsys, world, "--fingerprint")
    out = run_cli(monkeypatch, capsys, world, "--as-of", day(1), "--count", str(COUNT), "--yes")
    assert "moved" in out and "done" in out
    assert "already spread" in run_cli(monkeypatch, capsys, world, "--as-of", day(1))
    assert run_cli(monkeypatch, capsys, world, "--as-of", day(1), "--yes").startswith("exit 1")
    applied = snap(world)
    assert "documents to put back" in run_cli(monkeypatch, capsys, world, "--undo")
    assert "batch date:" in run_cli(monkeypatch, capsys, world, "--batch-date") and snap(world) == applied
    out = run_cli(monkeypatch, capsys, world, "--undo", "--yes")
    assert "back" in out and snap(world) == before
    assert run_cli(monkeypatch, capsys, world, "--fingerprint") == first
    assert run_cli(monkeypatch, capsys, world, "--batch-date", "--yes").startswith("exit 1")


@pytest.mark.parametrize("name", ["shared_identity", "glp1_analytics"])
def test_only_the_product_database(monkeypatch, capsys, name):
    import dotenv
    from api import db_utils
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("MONGO_DB", name)
    monkeypatch.setattr(sys, "argv", ["spread_discharges.py", "--fingerprint"])
    monkeypatch.setattr(db_utils, "get_mongo_client", lambda uri: pytest.fail("connected to the wrong database"))
    with pytest.raises(SystemExit):
        spread.main()
    assert "nothing was touched" in capsys.readouterr().out


# ------------------------------------------------------------ stopping part-way, from the command line
def marker_of(db):
    return (db["discharge_spread"].find_one({"_id": "spread"}) or {}).get("status")


@pytest.mark.parametrize("days_later", [0, 3])
def test_a_spread_stopped_after_any_write_can_be_finished_or_taken_back(world, monkeypatch, capsys, days_later):
    """days_later 3: by then the --as-of it was started with has passed."""
    cli = lambda d, *a, **k: run_cli(monkeypatch, capsys, d, *a, **k)  # noqa: E731
    later = RUN + dt.timedelta(days=days_later)
    start, clean = snap(world), clone(world)
    apply(clean)
    done, seen = snap(clean), set()
    args = ("--as-of", AS_OF.isoformat(), "--count", str(COUNT), "--yes")
    for half in every_stop(monkeypatch, world, lambda d: cli(d, *args)):
        seen.add(marker_of(half))
        if marker_of(half) == "applying":
            back = clone(half)
            preview = cli(half, today=later)
            assert "--yes finishes it, --undo --yes takes it back" in preview
            assert "finishing the spread" in cli(half, "--yes", today=later) and snap(half) == done
            assert "documents to put back" in cli(back, "--undo", today=later)
            assert "done" in cli(back, "--undo", "--yes", today=later) and snap(back) == start
        elif marker_of(half) == "applied":
            assert snap(half) == done
            cli(half, "--undo", "--yes", today=later)
            assert snap(half) == start
        else:                                                   # stopped before anything moved
            assert snap(half) == start
            fresh = (later + dt.timedelta(days=1)).isoformat()
            assert "done" in cli(half, "--as-of", fresh, "--count", str(COUNT), "--yes", today=later)
    assert seen >= {None, "applying", "applied"}


@pytest.mark.parametrize("part_way", [False, True])
def test_an_undo_stopped_after_any_write_finishes(world, monkeypatch, capsys, part_way):
    cli = lambda d, *a: run_cli(monkeypatch, capsys, d, *a)  # noqa: E731
    start = snap(world)
    if part_way:                                     # undoing a spread that itself stopped part-way
        with monkeypatch.context() as m:
            fail_on(m, "_bulk", 2)
            with pytest.raises(RuntimeError, match="stopped"):
                apply(world)
    else:
        apply(world)
    stops = 0
    for half in every_stop(monkeypatch, world, lambda d: cli(d, "--undo", "--yes")):
        cli(half, "--undo", "--yes")
        stops += 1
        assert snap(half) == start, stops
    assert stops > 5


@pytest.mark.parametrize("step, call, list_moved", [("_bulk", 2, True), ("_write", 1, False)])
def test_what_was_made_since_a_stop_goes_back_only_if_the_list_had_moved(world, monkeypatch, step, call, list_moved):
    start = snap(world)
    with monkeypatch.context() as m:
        fail_on(m, step, call)
        with pytest.raises(RuntimeError, match="stopped"):
            apply(world)
    listed = world["patient_worklist"].find_one({"patient_id": "MIMIC-6002"})["discharge_date"]
    assert (listed != "2014-07-03") is list_moved
    world["discharge_plans"].insert_one({"_id": "new", "patient_id": "MIMIC-6002", "discharge_date": listed})
    spread.undo(world)
    assert world["discharge_plans"].find_one({"_id": "new"})["discharge_date"] == "2014-07-03"
    world["discharge_plans"].delete_one({"_id": "new"})
    assert snap(world) == start


@pytest.mark.parametrize("older_record", [False, True])
def test_a_demo_set_up_over_a_half_done_spread_can_still_be_put_back(world, monkeypatch, capsys, older_record):
    """An older prepare_demo.py has no guard against this; neither script may then refuse the other."""
    derived = spread.DERIVED
    start = snap(world, derived)
    with monkeypatch.context() as m:
        fail_on(m, "_bulk", 2)
        with pytest.raises(RuntimeError, match="stopped"):
            apply(world)
    half = snap(world, derived)
    prepare_demo.prepare(world, HID, RUN, write=True)
    if older_record:
        as_written_before(world)
    with pytest.raises(spread.Refused, match=f"hospital: {HID}"):
        apply(world)
    with pytest.raises(spread.Refused, match=f"hospital: {HID}"):
        spread.undo(world)
    refused = demo_cli(monkeypatch, capsys, world, "--yes")
    assert refused.startswith("exit 1") and f"a demo is set up in {HID}" in refused
    other = demo_cli(monkeypatch, capsys, world, "--undo", "--yes", "--hospital", "other")
    assert other.startswith("exit 1") and f"a demo is set up in {HID}" in other
    assert "put back 6 patient(s)" in demo_cli(monkeypatch, capsys, world, "--undo", "--yes")
    assert snap(world, derived) == half
    # Nothing set up: an --undo has nothing to do and the spread is still to be finished.
    assert demo_cli(monkeypatch, capsys, world, "--undo", "--yes").startswith("exit 1")
    spread.undo(world)
    assert snap(world, derived) == start


def test_an_alert_acted_on_during_a_spread_stays_and_is_not_overwritten(world, monkeypatch):
    real = spread._remove_aside

    def acted_first(db):
        db["clinical_alerts"].update_one({"alert_id": "AL-0"}, {"$set": {
            "status": "responded", "acknowledged_at": "2026-10-27 09:00:00"}})
        real(db)
    monkeypatch.setattr(spread, "_remove_aside", acted_first)
    apply(world)
    assert world["clinical_alerts"].find_one({"alert_id": "AL-0"})["status"] == "responded"
    assert world["notifications"].count_documents({"alert_id": "AL-0"}) == 1
    assert world["clinical_alerts"].count_documents({"alert_id": "AL-6"}) == 0           # the untouched ones went
    spread.undo(world)
    kept = list(world["clinical_alerts"].find({"alert_id": "AL-0"}))
    assert len(kept) == 1 and kept[0]["status"] == "responded" and kept[0]["patient"]["discharge_date"] == "2014-07-01"
    assert world["notifications"].count_documents({"alert_id": "AL-0"}) == 1
    assert world["clinical_alerts"].count_documents({"alert_id": "AL-6"}) == 1


def test_emergency_access_and_medicines_a_doctor_changed_keep_their_dates(world):
    loaded = [{"id": "a", "source": "demo", "changed_by": {"role": "script"}}]
    world["patient_medicines"].insert_one({"patient_id": "MIMIC-6000", "items": loaded, "changes": []})
    world["patient_medicines"].insert_one({"patient_id": "MIMIC-6001", "items": loaded,
                                           "changes": [{"action": "stopped"}]})
    grants = world.client["shared_identity"]["emergency_access"]
    grants.insert_one({"app": "readmissions", "patient_id": "MIMIC-6002"})
    grants.insert_one({"app": "glp1", "patient_id": "MIMIC-6003"})
    p = spread.plan(spread.mimic._ReadOnly(world), HID, AS_OF, COUNT, RUN)
    assert p["kept"]["medicines a doctor has changed"] == 1 and p["kept"]["emergency access on record"] == 1
    assert not {"MIMIC-6001", "MIMIC-6002"} & set(p["shifts"])
    assert {"MIMIC-6000", "MIMIC-6003"} <= set(p["shifts"])


def test_the_preview_projects_the_graph_for_a_demo_prepared_the_day_before(world):
    from api import access, risk_history
    as_of = RUN + dt.timedelta(days=10)
    p = spread.plan(world, HID, as_of, COUNT, RUN)
    assert p["prepared"] == as_of - dt.timedelta(days=1)
    assert f"the demo prepared on {p['prepared']}" in spread.describe(p)
    apply(world, as_of=as_of)
    scenes = prepare_demo.prepare(world, HID, as_of, write=True, run=p["prepared"])
    prepare_demo.prepare_bulk(world, HID, COUNT, as_of, True, {p for _, p, _, _ in scenes}, run=p["prepared"])
    user = {"_id": "cm", "role": "case_manager", "hospital_id": HID}
    view = access.ScopedDB(world, user, access.patient_scope(world, user))
    assert risk_history.history(view, as_of) == p["curve"]
