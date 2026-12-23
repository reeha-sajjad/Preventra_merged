"""api/db_utils.get_mongo_client: certifi's CA bundle (which turns TLS on in
pymongo) only where the address is TLS. Atlas keeps exactly the client it had;
the MongoDB service on Railway (mongodb://, no TLS) connects plain instead of
failing the handshake. No network: SRV addresses are only recorded (building a
real client looks them up in DNS); plain ones are built with connect=False."""
import certifi
import pymongo
import pytest

from api import db_utils

NON_LOCAL = dict(serverSelectionTimeoutMS=30000, connectTimeoutMS=20000,
                 socketTimeoutMS=45000, retryReads=True, retryWrites=True)


@pytest.fixture
def recorded(monkeypatch):
    """What get_mongo_client passes to MongoClient; nothing is built."""
    calls = []
    monkeypatch.setattr(db_utils, "MongoClient", lambda uri, **kw: calls.append((uri, kw)) or "client")
    return calls


@pytest.fixture
def built(monkeypatch):
    """The real client pymongo builds (its option checks included), never connected."""
    made = []

    def make(uri, **kw):
        client = pymongo.MongoClient(uri, connect=False, **kw)
        made.append((client, kw))
        return client

    monkeypatch.setattr(db_utils, "MongoClient", make)
    yield made
    for client, _ in made:
        client.close()


def tls_on(client) -> bool:
    # pymongo 4.10 (pinned in requirements-api.txt) keeps the TLS context here; None is plain TCP.
    return client.options.pool_options._ssl_context is not None


def test_atlas_srv_address_keeps_exactly_todays_client(recorded):
    uri = "mongodb+srv://u:p@cluster0.example.mongodb.net/?appName=Cluster0"
    db_utils.get_mongo_client(uri)
    assert recorded == [(uri, {**NON_LOCAL, "tlsCAFile": certifi.where()})]


def test_srv_address_with_tls_switched_off_gets_no_ca_bundle(recorded):
    db_utils.get_mongo_client("mongodb+srv://u:p@cluster0.example.mongodb.net/?tls=false")
    assert recorded[0][1] == NON_LOCAL


@pytest.mark.parametrize("uri", [
    "mongodb://mongo:pw@mongodb.railway.internal:27017",
    "mongodb://mongo:pw@roundhouse.proxy.rlwy.net:41234",
    "mongodb://mongo:pw@mongodb.railway.internal:27017/?tls=false",
    "mongodb://mongo:pw@mongodb.railway.internal:27017/?ssl=false&authSource=admin",
])
def test_railway_address_connects_without_tls(built, uri):
    client = db_utils.get_mongo_client(uri)   # before the fix: TLS forced on, or ConfigurationError
    assert not tls_on(client)
    assert "tlsCAFile" not in built[0][1]
    assert client.options.retry_writes and client.options.retry_reads
    assert client.options.pool_options.socket_timeout == 45
    assert client.options.pool_options.connect_timeout == 20


@pytest.mark.parametrize("uri", [
    "mongodb://u:p@db.example.com:27017/?tls=true",
    "mongodb://u:p@db.example.com:27017/?SSL=true&authSource=admin",
])
def test_explicit_tls_gets_the_ca_bundle(built, uri):
    client = db_utils.get_mongo_client(uri)
    assert tls_on(client)
    assert built[0][1]["tlsCAFile"] == certifi.where()


@pytest.mark.parametrize("uri", ["mongodb://localhost:27017", "mongodb://127.0.0.1:27017/neuroshield"])
def test_local_address_gets_a_plain_client(recorded, uri):
    db_utils.get_mongo_client(uri)
    assert recorded == [(uri, {})]


@pytest.mark.parametrize("uri, expected", [
    ("mongodb+srv://u:p@c.mongodb.net/", True),
    ("MONGODB+SRV://u:p@c.mongodb.net/", True),
    ("mongodb+srv://u:p@c.mongodb.net/?tls=false", False),
    ("mongodb://u:p@h:1", False),
    ("mongodb://u:p@h:1/?TLS=true", True),
    ("mongodb://u:p@h:1/?ssl=true", True),
    ("mongodb://u:p@h:1/?tls=True", False),   # pymongo ignores 'True' (warning), so no TLS
])
def test_uses_tls_mirrors_pymongo(uri, expected):
    assert db_utils.uses_tls(uri) is expected
