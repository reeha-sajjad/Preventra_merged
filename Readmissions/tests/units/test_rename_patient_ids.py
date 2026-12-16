"""scripts/rename_patient_ids.py: the stored dataset ids MIMIC-<n> become PT-<n> in both databases,
everything else is left alone, a preview writes nothing, a second run finds nothing, a conflict
refuses, a run that stopped part-way finishes, and --undo puts the ids back. Mongomock only -
never a real database."""
import sys
from datetime import datetime, timezone

import mongomock
import pytest

from api import auth, model_studio
from scripts import rename_patient_ids as rename

D = datetime(2026, 5, 4, tzinfo=timezone.utc)
SHIFT = "scripts/shift_mimic_dates.py"
OLD_MODEL = "Preventra Phase 1 (MIMIC-IV)"


@pytest.fixture
def client():
    c = mongomock.MongoClient()
    db, identity = c["neuroshield"], c[auth.IDENTITY_DB]
    db["patient_worklist"].insert_many([
        {"_id": "w1", "patient_id": "MIMIC-12", "source": "mimic", "discharge_date": D, "risk": float("nan"),
         "model_version": "mimic-hgb-calibrated-v1"},
        {"_id": "w2", "patient_id": "MIMIC-13", "source": "mimic", "discharge_date": D, "n": 5},
        {"_id": "w3", "patient_id": "MAN-AB12", "source": "manual"},
        {"_id": "w4", "patient_id": "HA-P-1", "source": "ingest"},
        {"_id": "w5", "patient_id": 1101},
    ])
    db["care_actions"].insert_one({
        "patient_id": "MIMIC-12", "linked": ["MIMIC-12", "MIMIC-13", "HA-P-1"],
        "notes": [{"author": "Nurse", "text": "Patient MIMIC-12 missed week 2"}, {"text": "all well"}]})
    db["demo_prep"].insert_one({
        "_id": "d1", "patient_id": "MIMIC-12", "scene": "quiet", "source": "mimic",
        "set_aside": [{"patient_id": "MIMIC-12", "week_date": "2026-01-01"}]})
    db["followups"].insert_one({"patient_id": "MIMIC-13", "seen": {"MIMIC-13": True, "HA-P-1": False}})
    db["risk_watch_seen"].insert_one({"_id": "u1:MIMIC-12", "user": "u1", "at": D})
    db["weekly_monitoring"].insert_one({"patient_id": "MIMIC-12", "week_number": 1, "source": "mimic_matrix"})
    db["patient_medicines"].insert_one({
        "patient_id": "MIMIC-12", "items": [{"source": "mimic", "drug": "Metoprolol"}],
        "changes": [{"changed_by": {"id": "script", "name": "mimic loader", "role": "script"}}]})
    db["studio_models"].insert_one({"_id": "m1", "name": "Mine", "description": "trained on MIMIC-IV",
                                    "base_model_id": "builtin-mimic-phase1"})
    db["studio_jobs"].insert_one({"_id": "j1", "verdict": f"Better than {OLD_MODEL} on AUROC",
                                  "comparison": {"text": f"vs {OLD_MODEL}"}})
    db["mimic_calendar"].insert_one({"_id": "shift", "by": SHIFT, "status": "applied",
                                     "left_alone": {"care_actions": ["MIMIC-12"], "patient_worklist": ["w3"]}})
    db["mimic_calendar_journal"].insert_many([
        {"_id": "e1", "coll": "patient_worklist", "doc_id": "w1", "pid": "MIMIC-12",
         "fields": [["discharge_date", D, D]]},
        {"_id": "e2", "coll": "demo_prep", "doc_id": "d1", "pid": "MIMIC-12", "fields": [
            ["set_aside", [{"patient_id": "MIMIC-12", "week_date": "2026-01-01"}],
             [{"patient_id": "MIMIC-12", "week_date": "2026-02-01"}]]]},
    ])
    identity["access_log"].insert_many([
        {"_id": "a1", "app": "readmissions", "patient_id": "MIMIC-12", "user_id": "u1"},
        {"_id": "a2", "app": "glp1", "patient_id": "1968", "user_id": "u1"},
    ])
    identity["emergency_access"].insert_one({"_id": "x1", "patient_id": "MIMIC-13", "reason": "unconscious"})
    identity["users"].insert_one({"_id": "u1", "email": "a@b.test", "name": "Someone"})
    return c


def dbs(client):
    return client["neuroshield"], client[auth.IDENTITY_DB]


def snapshot(client, names=("neuroshield", auth.IDENTITY_DB, "glp1_analytics")):
    """Every document of every collection, as text (a NaN does not equal itself)."""
    return {(n, coll): sorted(repr(d) for d in client[n][coll].find({}))
            for n in names for coll in client[n].list_collection_names()}


def go(client, **kw):
    return rename.run(*dbs(client), **kw)


def get(client, name, coll, _id):
    return client[name][coll].find_one({"_id": _id})


def test_a_preview_writes_nothing_and_counts_right(client):
    before = snapshot(client)
    rep = go(client)
    assert snapshot(client) == before
    assert "id_renames" not in client["neuroshield"].list_collection_names()
    assert rep["subjects"] == {12, 13} and not rep["refused"] and rep["written"] is None
    f = rep["fields"]
    assert f[("neuroshield", "patient_worklist", "patient_id", "id")] == 2
    assert f[("neuroshield", "care_actions", "linked[]", "id")] == 2
    assert f[("neuroshield", "care_actions", "notes[].text", "text")] == 1
    assert f[("neuroshield", "demo_prep", "set_aside[].patient_id", "id")] == 1
    assert f[("neuroshield", "followups", "seen.<id>", "key")] == 1
    assert f[("neuroshield", "risk_watch_seen", "_id", "text")] == 1
    assert f[("neuroshield", "studio_jobs", "verdict", "model name")] == 1
    assert f[("neuroshield", "studio_jobs", "comparison.text", "model name")] == 1
    assert f[("neuroshield", "patient_medicines", "changes[].changed_by.name", "loader name")] == 1
    assert f[("neuroshield", "mimic_calendar_journal", "pid", "id")] == 2
    assert f[("neuroshield", "mimic_calendar", "left_alone.care_actions[]", "id")] == 1
    assert f[(auth.IDENTITY_DB, "access_log", "patient_id", "id")] == 1
    assert f[(auth.IDENTITY_DB, "emergency_access", "patient_id", "id")] == 1
    assert rep["id_moves"] == {("neuroshield", "risk_watch_seen"): 1}
    assert not any(k[1] in ("users",) for k in f)


def test_the_preview_lists_what_is_left_and_what_to_review(client):
    rep = go(client)
    left = {(k[1], k[3]) for k in rep["left"]}
    assert {("patient_worklist", "mimic"), ("patient_worklist", "mimic-hgb-calibrated-v1"),
            ("weekly_monitoring", "mimic_matrix"), ("studio_models", "builtin-mimic-phase1")} <= left
    review = {(k[1], k[2]): v for k, v in rep["review"].items()}
    assert review[("studio_models", "description")]["samples"] == ["trained on MIMIC-IV"]
    assert not any(coll in ("mimic_calendar", "mimic_calendar_journal") for coll, _ in review)
    assert not any("Metoprolol" in str(v) for v in review.values())
    text = "\n".join(rename.describe(rep, False))
    assert "[dry run] 2 patient ids MIMIC-<n> -> PT-<n>" in text
    assert "left as is" in text and "review" in text and "trained on MIMIC-IV" in text


def test_yes_renames_everything_listed_and_nothing_else(client):
    db, identity = dbs(client)
    rep = go(client, write=True)
    assert rep["error"] is None and not rep["refused"]
    assert [x["patient_id"] for x in db["patient_worklist"].find({}).sort("_id")] == [
        "PT-12", "PT-13", "MAN-AB12", "HA-P-1", 1101]
    care = db["care_actions"].find_one({})
    assert care["patient_id"] == "PT-12" and care["linked"] == ["PT-12", "PT-13", "HA-P-1"]
    assert [n["text"] for n in care["notes"]] == ["Patient PT-12 missed week 2", "all well"]
    demo = db["demo_prep"].find_one({"_id": "d1"})
    assert demo["patient_id"] == "PT-12" and demo["set_aside"][0]["patient_id"] == "PT-12"
    assert demo["source"] == "mimic" and demo["scene"] == "quiet"
    assert db["followups"].find_one({})["seen"] == {"PT-13": True, "HA-P-1": False}
    # a string _id: the document moved
    assert db["risk_watch_seen"].find_one({"_id": "u1:MIMIC-12"}) is None
    assert db["risk_watch_seen"].find_one({"_id": "u1:PT-12"}) == {"_id": "u1:PT-12", "user": "u1", "at": D.replace(tzinfo=None)}
    # internal values, other people's ids, dates and numbers
    w1 = db["patient_worklist"].find_one({"_id": "w1"})
    assert w1["source"] == "mimic" and w1["model_version"] == "mimic-hgb-calibrated-v1"
    assert w1["discharge_date"] == D.replace(tzinfo=None) and w1["risk"] != w1["risk"]
    assert db["patient_worklist"].find_one({"_id": "w2"})["n"] == 5
    assert db["weekly_monitoring"].find_one({})["source"] == "mimic_matrix"
    assert db["studio_models"].find_one({})["base_model_id"] == "builtin-mimic-phase1"
    assert db["studio_models"].find_one({})["description"] == "trained on MIMIC-IV"      # for review, not changed
    # visible names
    job = db["studio_jobs"].find_one({})
    assert job["verdict"] == "Better than Preventra Phase 1 discharge model on AUROC"
    assert job["comparison"]["text"] == "vs Preventra Phase 1 discharge model"
    meds = db["patient_medicines"].find_one({})
    assert meds["changes"][0]["changed_by"]["name"] == "hospital orders loader"
    assert meds["items"][0]["source"] == "mimic"
    # the shared database: Readmissions rows only
    log = {r["_id"]: r["patient_id"] for r in identity["access_log"].find({})}
    assert log == {"a1": "PT-12", "a2": "1968"}
    assert identity["emergency_access"].find_one({})["patient_id"] == "PT-13"
    assert identity["users"].find_one({})["name"] == "Someone"
    # the date shift's records line up
    assert db["mimic_calendar"].find_one({})["left_alone"]["care_actions"] == ["PT-12"]
    assert db["mimic_calendar"].find_one({})["by"] == SHIFT
    assert {e["pid"] for e in db["mimic_calendar_journal"].find({})} == {"PT-12"}
    assert db["mimic_calendar_journal"].find_one({"_id": "e2"})["fields"][0][1][0]["patient_id"] == "PT-12"
    # the record of it
    record = db["id_renames"].find_one({"_id": "dataset-prefix"})
    assert record["subjects"] == [12, 13] and record["finished_at"] and record["runs"] == 1
    assert record["from"] == "MIMIC-" and record["to"] == "PT-"
    # nothing in either database still holds an old id
    assert not any("MIMIC-1" in text for rows in snapshot(client).values() for text in rows)


def test_a_second_run_finds_nothing(client):
    go(client, write=True)
    before = snapshot(client)
    rep = go(client)
    assert not rep["fields"] and not rep["subjects"] and not rep["docs"] and not rep["id_moves"]
    again = go(client, write=True)
    assert again["written"] == [] and snapshot(client) == before
    assert client["neuroshield"]["id_renames"].find_one({})["runs"] == 1


def test_a_clash_refuses_and_writes_nothing(client):
    db, _ = dbs(client)
    db["checkins"].insert_one({"patient_id": "PT-12", "note": "someone else's"})         # PT-12 taken
    before = snapshot(client)
    rep = go(client, write=True)
    assert rep["refused"] and any("PT-12" in c for c in rep["conflicts"])
    assert snapshot(client) == before


def test_a_document_that_would_land_on_a_different_one_refuses(client):
    db, _ = dbs(client)
    db["risk_watch_seen"].insert_one({"_id": "u1:PT-12", "user": "somebody else"})
    before = snapshot(client)
    rep = go(client, write=True)
    assert rep["refused"] and any("u1:PT-12" in c for c in rep["conflicts"])
    assert snapshot(client) == before


def test_a_hospitals_own_pt_ids_that_collide_with_nothing_are_not_a_clash(client):
    db, _ = dbs(client)
    db["checkins"].insert_one({"patient_id": "PT-99"})
    rep = go(client, write=True)
    assert not rep["refused"] and db["checkins"].find_one({})["patient_id"] == "PT-99"


def test_a_run_that_stopped_part_way_finishes(client):
    db, identity = dbs(client)
    go(client, write=True)
    # what a stop leaves: an old document still there beside its renamed copy, and an old id in a row
    db["risk_watch_seen"].update_one({"_id": "u1:PT-12"}, {"$set": {"score": float("nan"), "marks": [{"v": float("nan")}]}})
    db["risk_watch_seen"].insert_one({"_id": "u1:MIMIC-12", "user": "u1", "at": D, "score": float("nan"),
                                      "marks": [{"v": float("nan")}]})        # a NaN never equals itself
    db["patient_worklist"].insert_one({"_id": "w6", "patient_id": "MIMIC-13", "source": "mimic"})
    db["id_renames"].update_one({"_id": "dataset-prefix"}, {"$unset": {"finished_at": ""}})
    rep = go(client)
    assert not rep["refused"] and rep["id_moves"] == {("neuroshield", "risk_watch_seen"): 1}
    go(client, write=True)
    assert db["risk_watch_seen"].count_documents({}) == 1
    assert db["risk_watch_seen"].find_one({})["_id"] == "u1:PT-12"
    assert db["patient_worklist"].find_one({"_id": "w6"})["patient_id"] == "PT-13"
    record = db["id_renames"].find_one({})
    assert record["finished_at"] and record["runs"] == 2


def test_a_nan_inside_a_document_does_not_make_a_leftover_a_clash(client):
    db, _ = dbs(client)
    db["risk_watch_seen"].update_one({"_id": "u1:MIMIC-12"}, {"$set": {"score": float("nan")}})
    go(client, write=True)
    db["risk_watch_seen"].insert_one({"_id": "u1:MIMIC-12", "user": "u1", "at": D, "score": float("nan")})
    rep = go(client)
    assert not rep["refused"] and rep["id_moves"] == {("neuroshield", "risk_watch_seen"): 1}
    go(client, write=True)
    assert db["risk_watch_seen"].count_documents({}) == 1


def test_the_same_helper_treats_nan_as_equal_and_nothing_else_as_equal():
    nan = float("nan")
    assert rename._same({"a": [1, {"b": nan}]}, {"a": [1, {"b": nan}]})
    assert not rename._same({"a": nan}, {"a": 1.0})
    assert not rename._same({"a": 1}, {"a": 1, "b": 2})
    assert not rename._same([1, 2], [1])


@pytest.mark.parametrize("name", ["ingest_clients", "ingest_mappings"])
def test_a_hospital_whose_ingest_prefix_is_mimic_stops_the_rename(client, name):
    db, _ = dbs(client)
    doc = {"_id": "ic_9", "hospital_id": "H9"} if name == "ingest_clients" else {"_id": "H9"}
    db[name].insert_one({**doc, "patient_prefix": "mimic"})
    db["patient_worklist"].insert_one({"_id": "w9", "patient_id": "MIMIC-5551234", "source": "ingest"})
    before = snapshot(client)
    rep = go(client, write=True)
    assert rep["refused"] and rep["mimic_prefix"] == ["H9"]
    assert any("H9" in c and "another prefix" in c for c in rep["conflicts"])
    assert snapshot(client) == before
    assert "PROBLEM" in "\n".join(rename.describe(rep, False)) and "H9" in "\n".join(rename.describe(rep, False))
    # undo is not held up by it
    assert not go(client, undo=True)["refused"]


def test_a_key_that_would_land_on_another_refuses(client):
    db, _ = dbs(client)
    db["followups"].insert_one({"_id": "f2", "patient_id": "MIMIC-13", "seen": {"MIMIC-14": 1, "PT-14": 2}})
    db["followups"].insert_one({"_id": "f3", "MIMIC-14": 1, "PT-14": 2})
    before = snapshot(client)
    rep = go(client, write=True)
    assert rep["refused"] and len([c for c in rep["conflicts"] if "already there" in c]) == 2
    assert snapshot(client) == before


def test_only_real_collections_are_listed():
    class Fake:
        name = "fake"

        def list_collection_names(self, filter=None):
            return ["b", "a"] if filter == {"type": "collection"} else ["a", "b", "a_view"]

    assert rename._collection_names(Fake()) == ["a", "b"]
    c = mongomock.MongoClient()["m"]                                   # mongomock cannot filter on type
    c["x"].insert_one({})
    assert rename._collection_names(c) == ["x"]


def test_an_id_followed_by_an_underscore_is_renamed_and_the_exact_rule_is_unchanged(client):
    db, _ = dbs(client)
    db["care_actions"].insert_one({"_id": "k", "ref": "MIMIC-12_w3", "ref2": "MIMIC-12", "ref3": "MIMIC-12_",
                                   "other": "MIMIC-123", "not": "xMIMIC-12", "digits": "MIMIC-12x"})
    go(client, write=True)
    doc = db["care_actions"].find_one({"_id": "k"})
    assert doc["ref"] == "PT-12_w3" and doc["ref2"] == "PT-12" and doc["ref3"] == "PT-12_"
    assert doc["other"] == "PT-123" and doc["not"] == "xMIMIC-12"
    assert rename.ID_EXACT.match("MIMIC-12") and not rename.ID_EXACT.match("MIMIC-12_w3")
    go(client, write=True, undo=True)
    assert db["care_actions"].find_one({"_id": "k"})["ref"] == "MIMIC-12_w3"


def test_undo_puts_the_ids_back_and_leaves_a_hospitals_own_alone(client):
    db, identity = dbs(client)
    original = snapshot(client)
    go(client, write=True)
    db["checkins"].insert_one({"_id": "c1", "patient_id": "PT-99", "text": "PT-99 is mine"})
    rep = go(client, write=True, undo=True)
    assert rep["error"] is None and rep["subjects"] == {12, 13}
    after = snapshot(client)
    assert db["checkins"].find_one({})["patient_id"] == "PT-99"
    assert db["checkins"].find_one({})["text"] == "PT-99 is mine"
    assert "id_renames" not in db.list_collection_names()
    for key in set(original) | set(after):
        if key[1] in ("checkins", "studio_jobs", "patient_medicines"):
            continue                                              # the visible names stay as they were made
        assert after.get(key) == original.get(key), key
    assert db["patient_medicines"].find_one({})["patient_id"] == "MIMIC-12"
    assert db["studio_jobs"].find_one({})["verdict"] == "Better than Preventra Phase 1 discharge model on AUROC"


def test_undo_with_no_record_has_nothing_to_do(client):
    before = snapshot(client)
    rep = go(client, write=True, undo=True)
    assert rep["no_record"] and snapshot(client) == before


def test_a_pt_ingest_prefix_is_reported(client):
    db, _ = dbs(client)
    db["ingest_clients"].insert_one({"_id": "ic_1", "hospital_id": "H1", "patient_prefix": "PT"})
    db["ingest_mappings"].insert_one({"_id": "H1", "patient_prefix": "PT"})
    db["ingest_mappings"].insert_one({"_id": "H2", "patient_prefix": "CGH"})
    rep = go(client)
    assert rep["pt_prefix"] == 2
    assert "WARNING" in "\n".join(rename.describe(rep, False))


def test_the_new_model_name_is_the_one_the_studio_shows():
    assert rename.MODEL_NAME[1] == model_studio._builtins()[model_studio.BUILTIN_MIMIC]["name"]
    assert "MIMIC" not in rename.MODEL_NAME[1]


# ------------------------------------------------------------ the command line
@pytest.fixture
def cli(client, monkeypatch, capsys):
    monkeypatch.setattr(rename, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(rename, "get_mongo_client", lambda *a, **k: client)
    monkeypatch.setenv("MONGO_DB", "neuroshield")
    monkeypatch.delenv("GLP1_DB", raising=False)

    def run_cli(*args):
        monkeypatch.setattr(sys, "argv", ["rename_patient_ids.py", *args])
        capsys.readouterr()
        try:
            rename.main()
        except SystemExit as stop:
            return f"exit {stop.code}\n" + capsys.readouterr().out
        return capsys.readouterr().out
    return run_cli


def test_the_command_line_previews_then_writes(client, cli):
    before = snapshot(client)
    out = cli()
    assert "database: neuroshield and shared_identity" in out
    assert "[dry run] 2 patient ids MIMIC-<n> -> PT-<n>" in out
    assert "Dry run: nothing written. Add --yes to write." in out
    assert snapshot(client) == before
    out = cli("--yes")
    assert "2 patient ids" in out and "Done. Run it again: it should find nothing." in out
    assert "Links and bookmarks with old ids stop working." in out
    out = cli("--yes")
    assert "0 patient ids" in out and "exit" not in out
    out = cli("--undo")
    assert "[dry run] 2 patient ids PT-<n> -> MIMIC-<n>" in out and "Dry run" in out
    out = cli("--undo", "--yes")
    assert "2 patient ids PT-<n> -> MIMIC-<n>" in out and "exit" not in out
    assert "Nothing to put back" in cli("--undo", "--yes")


def test_the_command_line_exits_2_on_a_clash(client, cli):
    client["neuroshield"]["checkins"].insert_one({"patient_id": "PT-13"})
    before = snapshot(client)
    out = cli("--yes")
    assert out.startswith("exit 2") and "REFUSED" in out and "PT-13" in out
    assert snapshot(client) == before


def test_the_command_line_refuses_a_database_that_is_not_the_products(client, cli, monkeypatch):
    for name in ("shared_identity", "glp1_analytics"):
        monkeypatch.setenv("MONGO_DB", name)
        out = cli("--yes")
        assert out.startswith("exit 1") and "not the product database" in out
    monkeypatch.setenv("MONGO_DB", "neuroshield")
    assert "MIMIC-12" in "".join(snapshot(client)["neuroshield", "patient_worklist"])


def test_check_glp1_only_reads(client, cli):
    glp1 = client["glp1_analytics"]
    glp1["notes"].insert_one({"_id": "n1", "text": "see MIMIC-5"})
    glp1["patients"].insert_one({"_id": "p1", "patient_id": "1968"})
    before = snapshot(client)
    out = cli("--check-glp1")
    assert "glp1_analytics: 1 old-form ids" in out and "notes.text" in out
    assert snapshot(client) == before
    assert cli("--check-glp1", "--yes").startswith("exit 2")
    glp1["notes"].delete_many({})
    assert "no old-form ids found" in cli("--check-glp1")
