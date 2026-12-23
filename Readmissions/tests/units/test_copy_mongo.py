"""scripts/copy_mongo.py: guards and pure pieces. The copy itself is checked
against the real servers by the script's own --verify."""
import bson
import pytest
from bson.raw_bson import RawBSONDocument
from bson.son import SON

from scripts import copy_mongo as cm

ATLAS = "mongodb+srv://reader:atlas-pw@cluster0.abc12.mongodb.net/?appName=Cluster0"
RAILWAY = "mongodb://mongo:rail-pw@shinkansen.proxy.rlwy.net:41234"


def _raw(i, size):
    return RawBSONDocument(bson.encode({"_id": i, "pad": "x" * size}))


def test_hosts_of_drops_credentials_path_and_options():
    assert cm.hosts_of(ATLAS) == ["cluster0.abc12.mongodb.net"]
    assert cm.hosts_of(RAILWAY) == ["shinkansen.proxy.rlwy.net:41234"]
    assert cm.hosts_of("mongodb://u:p@a:1,B:2/db?replicaSet=x") == ["a:1", "b:2"]


def test_atlas_can_never_be_the_target():
    with pytest.raises(cm.Refused, match="Atlas"):
        cm.check_pair(RAILWAY, ATLAS)
    with pytest.raises(cm.Refused, match="Atlas"):
        cm.check_pair(ATLAS, "mongodb://u:p@other.example.com:1,shard-00-01.abc12.mongodb.net:27017")


def test_source_and_target_must_differ():
    with pytest.raises(cm.Refused, match="same server"):
        cm.check_pair(RAILWAY, RAILWAY.replace("rail-pw", "other"))


def test_atlas_to_railway_is_allowed():
    cm.check_pair(ATLAS, RAILWAY)


def test_redact_hides_credentials():
    text = cm.redact(f"bad auth mongo:rail-pw at {RAILWAY}; atlas-pw", ATLAS, RAILWAY)
    assert "rail-pw" not in text and "atlas-pw" not in text


def test_indexes_keep_every_option_but_v_and_ns_and_skip_id_and_clustered():
    specs = [
        {"v": 2, "key": {"_id": 1}, "name": "_id_"},
        {"v": 2, "key": {"email": 1}, "name": "email_1", "unique": True, "ns": "x.users",
         "collation": {"locale": "en", "strength": 2}},
        {"v": 2, "key": {"at": 1}, "name": "at_1", "expireAfterSeconds": 3600,
         "partialFilterExpression": {"kind": "x"}},
        {"v": 2, "key": {"_id": 1}, "name": "cl", "unique": True, "clustered": True},
    ]
    assert cm.copyable_indexes(specs) == [
        {"key": {"email": 1}, "name": "email_1", "unique": True, "collation": {"locale": "en", "strength": 2}},
        {"key": {"at": 1}, "name": "at_1", "expireAfterSeconds": 3600, "partialFilterExpression": {"kind": "x"}},
    ]


def test_index_comparison_sees_key_order():
    a = cm.index_map([{"v": 2, "key": SON([("a", 1), ("b", 1)]), "name": "ab"}])
    b = cm.index_map([{"v": 2, "key": SON([("b", 1), ("a", 1)]), "name": "ab"}])
    assert a != b


def test_create_command_starts_with_create_and_carries_options():
    cmd = cm.create_command({"name": "users", "options": {"validator": {"$jsonSchema": {}},
                                                          "validationLevel": "strict"}})
    assert list(cmd.items()) == [("create", "users"), ("validator", {"$jsonSchema": {}}),
                                 ("validationLevel", "strict")]
    view = cm.create_command({"name": "v", "type": "view",
                              "options": {"viewOn": "users", "pipeline": [{"$match": {}}]}})
    assert list(view.keys()) == ["create", "viewOn", "pipeline"]
    clustered = cm.create_command({"name": "c", "options": {"clusteredIndex": {
        "v": 2, "key": {"_id": 1}, "unique": True, "name": "_id_"}}})
    assert clustered["clusteredIndex"] == {"key": {"_id": 1}, "unique": True, "name": "_id_"}


def test_batches_are_bounded_by_count_and_bytes():
    assert [len(b) for b in cm.batches([_raw(i, 10) for i in range(5)], max_docs=2)] == [2, 2, 1]
    big = [_raw(i, 300_000) for i in range(30)]          # GridFS-chunk sized
    out = list(cm.batches(big))
    assert sum(len(b) for b in out) == 30 and len(out) > 1
    assert all(sum(len(d.raw) for d in b) <= cm.BATCH_BYTES for b in out)


def test_fingerprint_follows_bytes_and_order():
    docs = [_raw(i, 5) for i in range(3)]
    assert cm.fingerprint(docs) == cm.fingerprint(list(docs))
    assert cm.fingerprint(docs)[0] == 3
    assert cm.fingerprint(docs)[1] != cm.fingerprint(docs[::-1])[1]


def test_major():
    assert cm.major("8.0.4") == 8 and cm.major("?") == -1


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(cm, "load_dotenv", lambda *a, **k: None)

    def no_connect(uri):
        raise AssertionError("must not connect")

    monkeypatch.setattr(cm, "get_mongo_client", no_connect)
    monkeypatch.delenv("TARGET_MONGO_URI", raising=False)
    monkeypatch.setenv("MONGO_URI", ATLAS)


def test_refuses_an_atlas_target_before_connecting(offline, monkeypatch, capsys):
    monkeypatch.setenv("TARGET_MONGO_URI", ATLAS.replace("cluster0", "cluster1"))
    assert cm.main(["--write"]) == 1
    out = capsys.readouterr().out
    assert "Atlas" in out and "atlas-pw" not in out


def test_needs_the_target_variable(offline, capsys):
    assert cm.main([]) == 1
    assert "TARGET_MONGO_URI is not set" in capsys.readouterr().out


def test_flags_that_cannot_go_together(offline):
    with pytest.raises(SystemExit):
        cm.main(["--replace"])
    with pytest.raises(SystemExit):
        cm.main(["--write", "--verify"])


def test_only_the_three_databases(offline):
    with pytest.raises(SystemExit):
        cm.main(["--db", "readmissions"])
