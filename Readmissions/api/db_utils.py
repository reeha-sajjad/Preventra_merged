import os
from urllib.parse import parse_qsl

import certifi
from pymongo import MongoClient, DESCENDING


def get_db_name() -> str:
    """The product database. Lives here rather than as a literal in each entry
    point: the API and the loader scripts must agree, and a name set for one but
    not the others means the dashboard reads an empty database and says nothing
    about why."""
    return os.environ.get("MONGO_DB", "neuroshield")


def uses_tls(uri: str) -> bool:
    """Whether pymongo will speak TLS to this address, decided the way pymongo
    decides it. A tls= or ssl= option in the query string (name in any case) set
    to exactly 'true' or 'false' wins - any other value pymongo ignores with a
    warning, so it is ignored here too. Otherwise mongodb+srv:// (Atlas) means
    TLS and plain mongodb:// (Railway's private or TCP-proxy address) does not."""
    query = uri.split("?", 1)[1] if "?" in uri else ""
    for key, value in parse_qsl(query, keep_blank_values=True):
        if key.lower() in ("tls", "ssl") and value in ("true", "false"):
            return value == "true"
    return uri.lower().startswith("mongodb+srv://")


def get_mongo_client(uri: str) -> MongoClient:
    """
    A local/dev Mongo (localhost, 127.0.0.1) gets a plain client.

    Every other address gets the timeouts and retries below, and certifi's CA
    bundle only when the connection is TLS (uses_tls). Atlas (mongodb+srv://)
    keeps exactly the client it always had; a server without TLS - the MongoDB
    service on Railway, at mongodb.railway.internal or its TCP proxy - connects
    plain. Passing tlsCAFile switches TLS on in pymongo, so handing it to a
    non-TLS server fails the handshake, and adding tls=false to the URI then
    raises ConfigurationError instead.
    """
    if "localhost" in uri or "127.0.0.1" in uri:
        return MongoClient(uri)

    # Atlas here intermittently fails the TLS handshake on a single replica-set
    # node, which pymongo surfaces as AutoReconnect rather than routing around
    # it. The explicit options below give server selection room to find a
    # healthy node and let a failed read or write be retried once by the driver
    # instead of reaching the caller as a 500. (On a standalone server, such as
    # Railway's single-node MongoDB, pymongo silently skips retryable writes.)
    options = dict(
        serverSelectionTimeoutMS=30000,
        connectTimeoutMS=20000,
        socketTimeoutMS=45000,
        retryReads=True,
        retryWrites=True,
    )
    if uses_tls(uri):
        options["tlsCAFile"] = certifi.where()
    return MongoClient(uri, **options)


def get_latest_batch_date(db, collection_name: str):
    """Returns the most recent batch_date string in the given collection, or None."""
    doc = db[collection_name].find_one(sort=[("batch_date", DESCENDING)])
    if not doc:
        return None
    return doc["batch_date"]
