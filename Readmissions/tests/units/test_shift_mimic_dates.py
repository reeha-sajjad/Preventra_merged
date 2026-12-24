"""scripts/shift_mimic_dates.py: every MIMIC date moved by the same days so the newest discharge is
in May 2026, with times that really happened left alone. Mongomock only - never a real database."""
import datetime as dt
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import mongomock
import pandas as pd
import pytest

from models import mimic_calendar
from tests.units.test_prepare_demo import HID, TODAY, db, main  # noqa: F401  - fixtures for the demo tests
from scripts import rename_patient_ids  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import prepare_demo  # noqa: E402
import shift_mimic_dates as shift  # noqa: E402

D = mimic_calendar.SHIFT_DAYS
AFTER = date(2026, 12, 15)
UTC = timezone.utc


def plus(value, days=D):
    return mimic_calendar.shift(value, days)


def build():
    """A small database: every kind of row the script moves, and every kind it must not."""
    db = mongomock.MongoClient()["neuroshield"]
    n = [0]

    def put(coll, **doc):
        n[0] += 1
        db[coll].insert_one({"_id": f"{coll}-{n[0]}", **doc})

    put("patient_worklist", patient_id="MIMIC-1", batch_date="2026-09-08", admit_date="2015-03-01",
        discharge_date="2015-03-05", summary_refreshed="2026-12-01 10:00:00", source="mimic", risk_score=41.0)
    put("patient_worklist", patient_id="MIMIC-2", batch_date="2026-09-08", admit_date="2024-01-10",
        discharge_date="2024-01-15", source="mimic")
    put("patient_worklist", patient_id="HA-P-1", batch_date="2026-09-08", discharge_date="2016-01-01", source="ingest")
    put("patient_worklist", patient_id=4242, batch_date="2026-09-08", discharge_date="2026-04-22")
    put("patient_worklist", patient_id="MANUAL-1", batch_date="2026-09-08", discharge_date="2012-02-02",
        source="manual")
    for wk in range(5):
        put("weekly_monitoring", patient_id="MIMIC-1", week_number=wk, week_date=f"2015-03-{5 + 7 * wk:02d}")
    put("weekly_monitoring", patient_id="MIMIC-1", week_number=5, reported_by="patient", week_date="2026-11-26")
    put("weekly_monitoring", patient_id="MIMIC-2", week_number=0, week_date="2024-01-15")
    put("weekly_monitoring", patient_id="HA-P-1", week_number=0, week_date="2016-01-01")
    put("risk_registry", patient_id="MIMIC-1", admit_date="2012-12-28 08:00:00", discharge_date=datetime(2013, 1, 1),
        batch_date="2013-01-01", risk_score=30.0)
    put("risk_registry", patient_id="MIMIC-1", admit_date="2015-03-01", discharge_date="2015-03-05",
        batch_date="2015-03-05", risk_score=41.0)
    put("risk_registry", patient_id=17, admit_date="2011-01-01", discharge_date="2011-01-05", batch_date="2011-01-05")
    put("clinical_alerts", alert_id="A1", patient_id="MIMIC-1", created_at="2026-11-27 02:00:22",
        updated_at="2026-11-27 02:00:22", patient={"name": "x", "discharge_date": "2015-03-05"})
    put("clinical_alerts", alert_id="A2", patient_id="MIMIC-2", created_at="2026-10-24 09:00:00",
        patient={"name": "y", "discharge_date": "2026-10-24"})
    put("discharge_plans", patient_id="MIMIC-1", discharge_date="2015-03-05", items=[])
    put("checkins", patient_id="MIMIC-1", discharge_date="2015-03-05", week_number=1, week_date="2026-11-26",
        at=datetime(2026, 11, 26, 12, tzinfo=UTC))
    put("checkins", patient_id="MIMIC-1", discharge_date="2015-03-05", week_number=2, simulated=True,
        week_date="2015-03-12", at=datetime(2015, 3, 12, 12, tzinfo=UTC))
    put("readmission_outcomes", patient_id="MIMIC-1", discharge_date="2015-03-05", readmit_date="2015-03-20",
        readmitted=True, recorded_at=datetime(2026, 11, 27, 10, 0))
    put("readmission_outcomes", patient_id="MIMIC-2", discharge_date="2026-11-01", demo=True, readmitted=False,
        recorded_at=datetime(2026, 11, 28, 10, 0))
    put("model_inputs", patient_id="MIMIC-1", hadm_id=11, discharge_date="2015-03-05",
        loaded_at="2026-12-01T10:00:00+00:00", current=True)
    put("notifications", patient_id="MIMIC-1", alert_id="A1", created_at="2026-11-27 02:00:22")
    put("followups", patient_id="MIMIC-1", requested_at=datetime(2026, 11, 20), appointment={"date": "2026-12-20"})
    put("care_actions", patient_id="MIMIC-1", hospital_id="h", notes=[{"at": "2026-11-20 10:00:00", "text": "t"}])
    put("executive_summary", batch_date="2026-09-08", total_patients=2)
    return db


@pytest.fixture
def plain():
    return build()


def snap(db, skip_marker=True):
    return {n: sorted(db[n].find(), key=lambda d: str(d["_id"])) for n in db.list_collection_names()
            if not (skip_marker and n.startswith("mimic_calendar"))}


def one(db, coll, **match):
    return db[coll].find_one(match)


def test_the_constant_puts_the_newest_discharge_in_may_2026(plain):
    assert D % 7 == 0
    p = shift.plan(plain, D)
    assert p["latest_before"] == date(2024, 1, 15) and p["latest_after"] == date(2026, 5, 25)
    assert p["latest_after"].weekday() == p["latest_before"].weekday()
    assert shift.check(p, AFTER) == []


def test_shift_keeps_each_value_s_type_and_format(plain):
    assert plus("2015-03-05") == (date(2015, 3, 5) + dt.timedelta(days=D)).isoformat()
    assert plus("2012-12-28 08:00:00").endswith(" 08:00:00")
    assert plus("2026-10-21T08:18:22.37321") == (date(2026, 10, 21) + dt.timedelta(days=D)).isoformat() + "T08:18:22.37321"
    naive, aware = datetime(2013, 1, 1, 5), datetime(2013, 1, 1, 5, tzinfo=UTC)
    assert plus(naive) == datetime(2013, 1, 1, 5) + dt.timedelta(days=D) and plus(naive).tzinfo is None
    assert plus(aware) == aware + dt.timedelta(days=D) and plus(aware).tzinfo is UTC
    assert type(plus(date(2013, 1, 1))) is date
    for value in (None, "", "n/a", float("nan"), "2026-13-45"):
        out = plus(value)
        assert out is value or (value != value and out != out)
    shift.apply(plain, D, AFTER)
    row = one(plain, "risk_registry", patient_id="MIMIC-1", batch_date=plus("2013-01-01"))
    assert isinstance(row["discharge_date"], datetime) and row["discharge_date"] == datetime(2013, 1, 1) + dt.timedelta(days=D)
    assert row["admit_date"] == plus("2012-12-28 08:00:00") and row["admit_date"].endswith(" 08:00:00")


def test_a_preview_writes_nothing(plain):
    before = snap(plain, skip_marker=False)
    view = shift._ReadOnly(plain)
    p = shift.plan(view, D)
    text = shift.describe(p, view["mimic_calendar"].find_one({"_id": "shift"}))
    assert "patient_worklist.discharge_date" in text and "+861 days" in text
    assert snap(plain, skip_marker=False) == before
    for name in ("update_one", "insert_one", "delete_many", "bulk_write", "drop"):
        with pytest.raises(PermissionError):
            getattr(view["patient_worklist"], name)
    with pytest.raises(PermissionError):
        view.drop_collection
    # Nothing the preview can reach hands back the real collection or database.
    raw = plain["patient_worklist"]
    leaks = [lambda: view["patient_worklist"].aggregate([{"$out": "x"}]),
             lambda: view["patient_worklist"].find().collection,
             lambda: view["patient_worklist"].find().database,
             lambda: view["patient_worklist"].find().sort("_id", 1).limit(1).collection,
             lambda: view["patient_worklist"]._raw, lambda: view._raw, lambda: view._db,
             lambda: view.get_collection("patient_worklist"), lambda: view.client]
    for leak in leaks:
        with pytest.raises(PermissionError):
            leak()
    with pytest.raises(AttributeError):                           # a lambda: no `.__self__` to the real database
        view.list_collection_names.__self__
    assert snap(plain, skip_marker=False) == before
    # What the code needs still works: iteration, ordering, paging, counts.
    docs = list(view["patient_worklist"].find({"patient_id": shift.MIMIC}, projection={"patient_id": 1})
                .sort("patient_id", 1).skip(0).limit(5).batch_size(2))
    assert [d["patient_id"] for d in docs] == ["MIMIC-1", "MIMIC-2"]
    assert view["patient_worklist"].count_documents({}) == raw.count_documents({})
    assert "patient_worklist" in view.list_collection_names()


def test_mimic_dates_move_and_real_times_do_not(plain):
    before = snap(plain)
    shift.apply(plain, D, AFTER)
    for coll, field, pid in (("patient_worklist", "admit_date", "MIMIC-1"), ("patient_worklist", "discharge_date", "MIMIC-1"),
                             ("patient_worklist", "discharge_date", "MIMIC-2"), ("discharge_plans", "discharge_date", "MIMIC-1"),
                             ("checkins", "discharge_date", "MIMIC-1"), ("model_inputs", "discharge_date", "MIMIC-1"),
                             ("readmission_outcomes", "discharge_date", "MIMIC-1"),
                             ("readmission_outcomes", "readmit_date", "MIMIC-1")):
        old = next(d for d in before[coll] if d["patient_id"] == pid and d.get(field) and not d.get("simulated")
                   and not d.get("demo"))
        assert plain[coll].find_one({"_id": old["_id"]})[field] == plus(old[field]), (coll, field)
    weeks = {w["week_number"]: w["week_date"] for w in plain["weekly_monitoring"].find({"patient_id": "MIMIC-1",
                                                                                         "reported_by": {"$exists": False}})}
    assert weeks == {wk: plus(f"2015-03-{5 + 7 * wk:02d}") for wk in range(5)}
    assert [r["discharge_date"] for r in plain["risk_registry"].find({"patient_id": "MIMIC-1", "batch_date": plus("2015-03-05")})] \
        == [plus("2015-03-05")]
    assert one(plain, "clinical_alerts", alert_id="A1")["patient"]["discharge_date"] == plus("2015-03-05")
    # Times that really happened, load dates, and the demo's placed dates stay as they were.
    for coll in ("notifications", "followups", "care_actions", "executive_summary"):
        assert plain[coll].find_one() == before[coll][0]
    row = one(plain, "patient_worklist", patient_id="MIMIC-1")
    assert (row["batch_date"], row["summary_refreshed"]) == ("2026-09-08", "2026-12-01 10:00:00")
    a1, a2 = one(plain, "clinical_alerts", alert_id="A1"), one(plain, "clinical_alerts", alert_id="A2")
    assert (a1["created_at"], a1["updated_at"]) == ("2026-11-27 02:00:22", "2026-11-27 02:00:22")
    assert a2["patient"]["discharge_date"] == "2026-10-24"
    real = one(plain, "checkins", week_number=1)
    assert real["week_date"] == "2026-11-26" and real["at"] == before["checkins"][0]["at"]
    assert one(plain, "weekly_monitoring", reported_by="patient")["week_date"] == "2026-11-26"
    assert one(plain, "readmission_outcomes", patient_id="MIMIC-1")["recorded_at"] == datetime(2026, 11, 27, 10, 0)
    assert one(plain, "model_inputs")["loaded_at"] == "2026-12-01T10:00:00+00:00"


def test_rows_that_are_not_mimic_are_untouched(plain):
    before = snap(plain)
    shift.apply(plain, D, AFTER)
    after = snap(plain)
    for coll, pid in (("patient_worklist", "HA-P-1"), ("patient_worklist", 4242), ("patient_worklist", "MANUAL-1"),
                      ("risk_registry", 17), ("weekly_monitoring", "HA-P-1")):
        assert [d for d in after[coll] if d["patient_id"] == pid] == [d for d in before[coll] if d["patient_id"] == pid]
    # The simulated check-in and the demo outcome carry dates that are not on the old calendar either way.
    assert [d for d in after["checkins"] if d.get("simulated")] == [d for d in before["checkins"] if d.get("simulated")]
    assert [d for d in after["readmission_outcomes"] if d.get("demo")] == [d for d in before["readmission_outcomes"] if d.get("demo")]


def test_a_second_run_is_refused_and_moves_nothing(plain):
    shift.apply(plain, D, AFTER)
    done = snap(plain, skip_marker=False)
    with pytest.raises(shift.Refused, match="already moved"):
        shift.apply(plain, D, AFTER)
    assert snap(plain, skip_marker=False) == done
    assert plain["mimic_calendar"].find_one({"_id": "shift"})["status"] == "applied"


def test_a_run_that_stops_part_way_finishes_on_the_next(plain, monkeypatch):
    reference = build()
    shift.apply(reference, D, AFTER)
    real_bulk, calls = shift._bulk, []

    def fails_second(db, coll, ops):
        calls.append(coll)
        if len(calls) == 2:
            raise RuntimeError("the connection dropped")
        return real_bulk(db, coll, ops)

    monkeypatch.setattr(shift, "_bulk", fails_second)
    with pytest.raises(RuntimeError):
        shift.apply(plain, D, AFTER)
    assert plain["mimic_calendar"].find_one({"_id": "shift"})["status"] == "applying"
    with pytest.raises(shift.Refused, match="same days"):
        shift.apply(plain, D + 7, AFTER)
    monkeypatch.setattr(shift, "_bulk", real_bulk)
    shift.apply(plain, D, AFTER)
    assert plain["mimic_calendar"].find_one({"_id": "shift"})["status"] == "applied"
    assert snap(plain) == snap(reference)


def test_a_value_someone_changed_while_the_move_was_stopped_is_left_as_it_is(plain, monkeypatch):
    real_bulk, calls = shift._bulk, []

    def fails_second(db, coll, ops):
        calls.append(coll)
        if len(calls) == 2:
            raise RuntimeError("the connection dropped")
        return real_bulk(db, coll, ops)

    monkeypatch.setattr(shift, "_bulk", fails_second)
    with pytest.raises(RuntimeError):
        shift.apply(plain, D, AFTER)
    plain["discharge_plans"].update_one({"patient_id": "MIMIC-1"}, {"$set": {"discharge_date": "2015-03-07"}})
    monkeypatch.setattr(shift, "_bulk", real_bulk)
    summary = shift.apply(plain, D, AFTER)
    assert one(plain, "discharge_plans", patient_id="MIMIC-1")["discharge_date"] == "2015-03-07"
    assert summary["discharge_plans"] == {"at_target": 0, "changed": 1}
    assert summary["patient_worklist"]["changed"] == 0


def test_undo_puts_every_date_back(plain):
    before = snap(plain)
    shift.apply(plain, D, AFTER)
    moved = plus("2024-01-15")
    plain["discharge_plans"].insert_one({"_id": "new-plan", "patient_id": "MIMIC-2", "discharge_date": moved})
    plain["clinical_alerts"].insert_one({"_id": "new-alert", "patient_id": "MIMIC-2", "created_at": "2026-12-01 09:00:00",
                                         "patient": {"discharge_date": moved}})
    shift.undo(plain, AFTER)
    after = snap(plain)
    assert {n: [d for d in docs if not str(d["_id"]).startswith("new-")] for n, docs in after.items()} == before
    assert one(plain, "discharge_plans", _id="new-plan")["discharge_date"] == "2024-01-15"
    assert one(plain, "clinical_alerts", _id="new-alert")["patient"]["discharge_date"] == "2024-01-15"
    assert plain["mimic_calendar"].find_one({"_id": "shift"})["status"] == "undone"
    assert plain["mimic_calendar_journal"].count_documents({}) == 0
    with pytest.raises(shift.Refused, match="nothing to undo"):
        shift.undo(plain, AFTER)
    shift.apply(plain, D, AFTER)                                 # and it can be moved again
    assert plain["mimic_calendar"].find_one({"_id": "shift"})["status"] == "applied"
    assert one(plain, "patient_worklist", patient_id="MIMIC-2")["discharge_date"] == moved


def test_undo_takes_a_whole_document_made_since_back(plain):
    before = snap(plain)
    shift.apply(plain, D, AFTER)
    top = plus("2024-01-15")                                      # the moved latest day, 2026-05-25
    assert top == "2026-05-25"
    plain["readmission_outcomes"].insert_many([
        # a readmission 30 days past the last moved day: the range alone would split the pair
        {"_id": "new-1", "patient_id": "MIMIC-2", "discharge_date": top, "readmit_date": "2026-06-24",
         "readmitted": True, "recorded_at": datetime(2026, 12, 1, 9, 0), "seen_on": "2026-06-01"},
        # a readmit date that is not on the moved calendar (months later, a real event): left as it is
        {"_id": "new-2", "patient_id": "MIMIC-2", "discharge_date": top, "readmit_date": "2026-12-01"}])
    shift.undo(plain, AFTER)
    first, second = one(plain, "readmission_outcomes", _id="new-1"), one(plain, "readmission_outcomes", _id="new-2")
    assert (first["discharge_date"], first["readmit_date"]) == ("2024-01-15", "2024-02-14")
    assert first["recorded_at"] == datetime(2026, 12, 1, 9, 0) and first["seen_on"] == "2026-06-01"
    assert (second["discharge_date"], second["readmit_date"]) == ("2024-01-15", "2026-12-01")
    assert {n: [d for d in docs if not str(d["_id"]).startswith("new-")] for n, docs in snap(plain).items()} == before


def test_a_newest_discharge_outside_may_is_refused(plain):
    plain["patient_worklist"].insert_one({"patient_id": "MIMIC-3", "discharge_date": "2024-08-30", "source": "mimic"})
    before = snap(plain, skip_marker=False)
    with pytest.raises(shift.Refused, match="not in May 2026"):
        shift.apply(plain, D, date(2030, 1, 1))
    assert snap(plain, skip_marker=False) == before
    assert "mimic_calendar" not in plain.list_collection_names()


def test_a_date_that_would_land_in_the_future_is_refused(plain):
    with pytest.raises(shift.Refused, match="future"):
        shift.apply(plain, D, date(2026, 5, 25))


def test_the_product_database_only(monkeypatch):
    import dotenv
    from api import db_utils
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("MONGO_DB", "shared_identity")
    monkeypatch.setattr(sys, "argv", ["shift_mimic_dates.py"])

    def never(*a, **k):
        raise AssertionError("connected to the wrong database")

    monkeypatch.setattr(db_utils, "get_mongo_client", never)
    with pytest.raises(SystemExit):
        shift.main()
    monkeypatch.setenv("MONGO_DB", "glp1_analytics")
    with pytest.raises(SystemExit):
        shift.main()
    monkeypatch.setenv("MONGO_DB", "glp1_custom_name")           # the name GLP1_DB gives the product database
    monkeypatch.setenv("GLP1_DB", "glp1_custom_name")
    with pytest.raises(SystemExit):
        shift.main()


def test_an_unset_or_empty_glp1_db_refuses_nothing(plain, monkeypatch, capsys):
    import dotenv
    from api import db_utils
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("MONGO_DB", "neuroshield")
    monkeypatch.setattr(db_utils, "get_mongo_client", lambda uri: {"neuroshield": plain})
    monkeypatch.setattr(sys, "argv", ["shift_mimic_dates.py"])
    for value in (None, ""):
        if value is None:
            monkeypatch.delenv("GLP1_DB", raising=False)
        else:
            monkeypatch.setenv("GLP1_DB", value)
        shift.main()
        assert "nothing written" in capsys.readouterr().out


def test_the_command_line_previews_and_moves_only_with_yes(plain, monkeypatch, capsys):
    import dotenv
    from api import db_utils
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("MONGO_DB", "neuroshield")
    monkeypatch.setattr(db_utils, "get_mongo_client", lambda uri: {"neuroshield": plain})
    before = snap(plain, skip_marker=False)
    monkeypatch.setattr(sys, "argv", ["shift_mimic_dates.py"])
    shift.main()
    out = capsys.readouterr().out
    assert "database: neuroshield" in out and "nothing written - add --yes" in out
    assert snap(plain, skip_marker=False) == before
    monkeypatch.setattr(sys, "argv", ["shift_mimic_dates.py", "--undo"])
    shift.main()
    assert "nothing to undo" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["shift_mimic_dates.py", "--yes"])
    monkeypatch.setattr(shift, "date", type("D", (date,), {"today": staticmethod(lambda: AFTER)}))
    shift.main()
    assert one(plain, "patient_worklist", patient_id="MIMIC-2")["discharge_date"] == plus("2024-01-15")
    with pytest.raises(SystemExit):
        shift.main()
    assert "refused: already moved" in capsys.readouterr().out


def test_the_preview_after_a_move_says_it_is_done(plain, monkeypatch, capsys):
    import dotenv
    from api import db_utils
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("MONGO_DB", "neuroshield")
    monkeypatch.delenv("GLP1_DB", raising=False)
    monkeypatch.setattr(db_utils, "get_mongo_client", lambda uri: {"neuroshield": plain})
    shift.apply(plain, D, AFTER)
    done = snap(plain, skip_marker=False)
    monkeypatch.setattr(sys, "argv", ["shift_mimic_dates.py"])
    shift.main()                                                  # returns: exit 0
    out = capsys.readouterr().out
    assert f"already moved +{D} days on " in out
    assert "latest discharge 2024-01-15 -> 2026-05-25" in out and "nothing to do (--undo puts it back)" in out
    assert "will move" not in out and "add --yes" not in out
    assert snap(plain, skip_marker=False) == done


# ------------------------------------------------------------ the demo
def demo_db(db):
    """The prepare_demo test database plus another hospital's MIMIC-8 and some registry rows."""
    db["patient_worklist"].insert_one({"patient_id": "MIMIC-8", "batch_date": "2026-04-29", "risk_band": "High",
                                       "discharge_date": "2024-01-15", "admit_date": "2024-01-10",
                                       "clinical_group": "general"})
    db["care_actions"].insert_one({"patient_id": "MIMIC-8", "hospital_id": "other"})
    db["weekly_monitoring"].insert_one({"patient_id": "MIMIC-8", "week_number": 0, "risk_band": "High",
                                        "week_date": "2024-01-15"})
    for pid, disch in (("MIMIC-1", "2014-03-01"), ("MIMIC-1", "2013-06-01"), ("MIMIC-8", "2024-01-15")):
        db["risk_registry"].insert_one({"patient_id": pid, "admit_date": disch, "discharge_date": disch,
                                        "batch_date": disch, "risk_score": 40.0})
    return db


def dates(db):
    return {r["patient_id"]: (
        r.get("admit_date"), r["discharge_date"],
        sorted((w["week_number"], w["week_date"]) for w in db["weekly_monitoring"].find({"patient_id": r["patient_id"]})),
        sorted(x["discharge_date"] for x in db["risk_registry"].find({"patient_id": r["patient_id"]})))
        for r in db["patient_worklist"].find()}


def moved(before):
    return {pid: (plus(a), plus(d), [(n, plus(w)) for n, w in weeks], [plus(x) for x in registry])
            for pid, (a, d, weeks, registry) in before.items()}


def test_a_demo_set_up_before_the_move_resets_onto_the_moved_calendar(db):
    from api import patient_rescore
    demo_db(db)
    before = dates(db)
    scenes = prepare_demo.prepare(db, HID, TODAY, write=True)
    bulk, _ = prepare_demo.prepare_bulk(db, HID, 1, TODAY, True, {p for _, p, _, _ in scenes})
    assert bulk
    demo = {p for _, p, _, _ in scenes} | {e["patient_id"] for e in bulk}
    during = dates(db)
    assert during != before
    shift.apply(db, D, AFTER)
    after = dates(db)
    for pid, (admit, disch, weeks, registry) in after.items():
        if pid in demo:                       # where the demo placed them, and only the registry moves
            assert (admit, disch, weeks) == during[pid][:3]
            assert registry == [plus(x) for x in during[pid][3]]
        else:
            assert after[pid] == moved(during)[pid]
    # A re-evaluate finds the registry row of the admission the demo patient is really on.
    row = db["patient_worklist"].find_one({"patient_id": "MIMIC-1"})
    ctx = {"row": row, "variants": ["MIMIC-1"]}
    assert patient_rescore.registry_discharge_date(db, ctx) == plus("2014-03-01")
    assert plus("2014-03-01") in after["MIMIC-1"][3]
    prepare_demo.undo(db, HID)
    assert dates(db) == moved(before)
    assert db[prepare_demo.STATE].count_documents({}) == 0


def test_the_move_is_undone_only_after_the_demo_is_put_back(db):
    demo_db(db)
    before = dates(db)
    scenes = prepare_demo.prepare(db, HID, TODAY, write=True)
    prepare_demo.prepare_bulk(db, HID, 1, TODAY, True, {p for _, p, _, _ in scenes})
    shift.apply(db, D, AFTER)
    with pytest.raises(shift.Refused, match=rf"put the demo back first \(hospital: {HID}\)"):
        shift.undo(db, AFTER)
    assert f"(hospital: {HID})" in shift.describe_undo(db)
    assert db["mimic_calendar"].find_one({"_id": "shift"})["status"] == "applied"
    prepare_demo.undo(db, HID)
    shift.undo(db, AFTER)
    assert dates(db) == before


def test_preparing_the_demo_after_the_move_picks_the_same_patients(db):
    demo_db(db)
    chosen = prepare_demo.choose(db, HID)
    shift.apply(db, D, AFTER)
    assert prepare_demo.choose(db, HID) == chosen
    plan = prepare_demo.prepare(db, HID, TODAY, write=True)
    assert [(s, p) for s, p, _, _ in plan] == chosen
    prepare_demo.undo(db, HID)
    shift.undo(db, AFTER)


# ------------------------------------------------------------ under scripts/spread_discharges.py
@pytest.mark.parametrize("status", ["applying", "applied", "undoing"])
def test_the_calendar_is_neither_moved_nor_put_back_while_the_discharges_are_spread(plain, status):
    before = snap(plain)
    plain["discharge_spread"].insert_one({"_id": "spread", "status": status})
    with pytest.raises(shift.Refused, match="spread_discharges.py --undo --yes"):
        shift.apply(plain, D, AFTER)
    plain["discharge_spread"].delete_many({})
    shift.apply(plain, D, AFTER)
    plain["discharge_spread"].insert_one({"_id": "spread", "status": status})
    with pytest.raises(shift.Refused, match="spread_discharges.py --undo --yes"):
        shift.undo(plain, AFTER)
    assert plain["mimic_calendar"].find_one({"_id": "shift"})["status"] == "applied"
    plain["discharge_spread"].update_one({"_id": "spread"}, {"$set": {"status": "undone"}})
    shift.undo(plain, AFTER)
    plain["discharge_spread"].delete_many({})
    assert snap(plain) == before


def test_the_loader_writes_nothing_while_the_discharges_are_spread():
    import load_mimic_to_mongo as loader
    db = mongomock.MongoClient()["neuroshield"]
    loader.refuse_when_spread(db)
    db["discharge_spread"].insert_one({"_id": "spread", "status": "undone"})
    loader.refuse_when_spread(db)
    for status in ("applying", "applied", "undoing"):
        db["discharge_spread"].update_one({"_id": "spread"}, {"$set": {"status": status}})
        with pytest.raises(SystemExit, match="nothing written"):
            loader.refuse_when_spread(db)
    # And main() asks before its first write.
    source = Path(loader.__file__).read_text()
    assert source.index("refuse_when_spread(db)\n\n    print") < source.index('db["patient_worklist"].delete_many')


# ------------------------------------------------------------ the loader
def test_the_loader_moves_its_dates_and_leaves_out_patients_past_may(tmp_path):
    import load_mimic_to_mongo as loader
    timeline = tmp_path / "timeline.parquet"
    pd.DataFrame({"hadm_id": [1, 2], "admit_real": pd.to_datetime(["2015-03-01", "2024-08-26"]),
                  "disch_real": pd.to_datetime(["2015-03-05", "2024-08-30"]), "shift_years": [0, 0]}).to_parquet(timeline)
    frame = pd.DataFrame({"hadm_id": [1, 2, 3], "subject_id": [10, 20, 30]})
    out = loader.attach_real_dates(frame, str(timeline))
    assert out.loc[0, "discharge_date"] == plus("2015-03-05") == out.loc[0, "batch_date"]
    assert out.loc[0, "admit_date"] == plus("2015-03-01")
    assert pd.isna(out.loc[2, "discharge_dt"])                    # no timeline row: still no date
    assert loader.attach_real_dates(frame, str(timeline), shift_days=0).loc[0, "discharge_date"] == "2015-03-05"
    assert loader.too_recent(out) == {20}
    assert loader.too_recent(out, latest=date(2030, 1, 1)) == set()
    newest = pd.DataFrame({"subject_id": [1], "discharge_dt": pd.to_datetime(["2024-01-15"]) + pd.Timedelta(days=D)})
    assert loader.too_recent(newest) == set()


# ------------------------------------------------------------ after the ids were renamed (MIMIC-<n> -> PT-<n>)
def rename_ids(db):
    return rename_patient_ids.run(db, db.client["shared_identity"], write=True)


def as_pt(snapshot):
    """The snapshot as text with the old ids spelled the new way."""
    return {n: [repr(d).replace("MIMIC-", "PT-") for d in docs] for n, docs in snapshot.items()}


def test_the_move_can_be_undone_after_the_ids_were_renamed(plain):
    before = snap(plain)
    shift.apply(plain, D, AFTER)
    moved_day = plus("2024-01-15")
    rep = rename_ids(plain)
    assert not rep["refused"] and rep["error"] is None
    assert plain["patient_worklist"].count_documents({"patient_id": {"$regex": "^MIMIC-"}}) == 0
    # a document made since on the moved calendar, under the new id
    plain["discharge_plans"].insert_one({"_id": "new-plan", "patient_id": "PT-2", "discharge_date": moved_day})
    shift.undo(plain, AFTER)
    after = snap(plain)
    assert as_pt({n: [d for d in docs if not str(d["_id"]).startswith("new-")]
                  for n, docs in after.items() if n != "id_renames"}) == as_pt(before)
    assert one(plain, "discharge_plans", _id="new-plan")["discharge_date"] == "2024-01-15"
    assert plain["mimic_calendar"].find_one({"_id": "shift"})["status"] == "undone"
    assert plain["mimic_calendar_journal"].count_documents({}) == 0


def test_the_move_applies_to_ids_that_were_already_renamed(plain):
    rename_ids(plain)
    p = shift.plan(plain, D)
    assert p["latest_before"] == date(2024, 1, 15) and p["latest_after"] == date(2026, 5, 25)
    shift.apply(plain, D, AFTER)
    assert one(plain, "patient_worklist", patient_id="PT-2")["discharge_date"] == plus("2024-01-15")
    assert one(plain, "weekly_monitoring", patient_id="PT-1", week_number=0)["week_date"] == plus("2015-03-05")
    assert one(plain, "patient_worklist", patient_id="HA-P-1")["discharge_date"] == "2016-01-01"
    assert one(plain, "weekly_monitoring", patient_id="PT-1", week_number=5)["week_date"] == "2026-11-26"
    assert plain["mimic_calendar"].find_one({"_id": "shift"})["status"] == "applied"
    shift.undo(plain, AFTER)
    assert one(plain, "patient_worklist", patient_id="PT-2")["discharge_date"] == "2024-01-15"


def test_the_preview_counts_the_other_patients_the_same_before_and_after_the_rename(plain):
    first = shift.plan(plain, D)
    rename_ids(plain)
    second = shift.plan(plain, D)
    assert first["not_mimic_worklist"] == second["not_mimic_worklist"] == 3      # HA-P-1, 4242, MANUAL-1
    assert first["counts"] == second["counts"] and first["moved_max"] == second["moved_max"]
