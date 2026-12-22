"""Signing out: POST /auth/logout ends one sign-in for both products.

The session id goes on the account (`ended_sessions`), which both backends
re-read on every request, so the same token is refused from then on. Runs the
real service against mongomock; nothing here reaches a cluster.
"""
import hashlib
import os
import time

import jwt
import mongomock
import pytest
from fastapi.testclient import TestClient

from api import access_log, auth, user_admin

SECRET = "test-secret-not-the-real-one"


@pytest.fixture(scope="module")
def main():
    os.environ.setdefault("MONGO_URI", "mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=100")
    from api import main as service
    return service


@pytest.fixture
def db(main, monkeypatch):
    fake = mongomock.MongoClient()["neuroshield"]
    monkeypatch.setattr(main, "db", fake)
    monkeypatch.setattr(main, "API_KEY", None)
    monkeypatch.setattr(auth, "SHARED_SECRET_KEY", SECRET)
    monkeypatch.setattr(auth, "BCRYPT_ROUNDS", 4)
    monkeypatch.setattr(auth, "DEFAULT_APP_ACCESS", ["glp1", "readmissions"])
    return fake


def make_user(db, email="a@b.com", role="doctor", status="active",
              hospital_id="demo-hospital-a", **extra):
    doc = {"email": email, "password_hash": auth.hash_password("correct-horse"),
           "role": role, "status": status, "hospital_id": hospital_id, **extra}
    doc["_id"] = auth.users(db).insert_one(doc).inserted_id
    return doc


def sign_in(db, email="a@b.com"):
    return auth.login(db, email, "correct-horse")["token"]


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def stored(db, doc):
    return auth.users(db).find_one({"_id": doc["_id"]})


def no_sid_token(doc, exp=None, secret=SECRET):
    return jwt.encode({"sub": str(doc["_id"]), "exp": exp or int(time.time()) + 3600},
                      secret, algorithm="HS256")


def test_logout_ends_that_token_everywhere(main, db):
    make_user(db)
    token = sign_in(db)
    client = TestClient(main.app)
    assert client.get("/auth/me", headers=bearer(token)).status_code == 200
    assert client.post("/auth/logout", headers=bearer(token)).status_code == 200
    ended = auth.SESSION_ENDED
    for r in (client.get("/auth/me", headers=bearer(token)),
              client.post("/auth/refresh", headers=bearer(token)),
              client.post("/auth/change-password", headers=bearer(token),
                          json={"current_password": "correct-horse", "new_password": "another-horse-1"}),
              client.get("/api/summary", headers=bearer(token))):
        assert r.status_code == 401
        assert r.json()["detail"] == ended


def test_another_sign_in_of_the_same_account_survives(main, db):
    make_user(db)
    first, second = sign_in(db), sign_in(db)
    client = TestClient(main.app)
    client.post("/auth/logout", headers=bearer(first))
    assert client.get("/auth/me", headers=bearer(first)).status_code == 401
    assert client.get("/auth/me", headers=bearer(second)).status_code == 200


def test_logging_out_twice_is_fine_and_records_one_entry(main, db):
    doc = make_user(db)
    token = sign_in(db)
    client = TestClient(main.app)
    assert client.post("/auth/logout", headers=bearer(token)).status_code == 200
    assert client.post("/auth/logout", headers=bearer(token)).status_code == 200
    assert len(stored(db, doc)["ended_sessions"]) == 1


def test_a_token_without_sid_is_named_by_its_hash(main, db):
    doc = make_user(db)
    old = no_sid_token(doc)
    other = no_sid_token(doc, exp=int(time.time()) + 3601)
    client = TestClient(main.app)
    assert client.get("/auth/me", headers=bearer(old)).status_code == 200
    assert client.post("/auth/logout", headers=bearer(old)).status_code == 200
    assert stored(db, doc)["ended_sessions"][0]["sid"] == hashlib.sha256(old.encode()).hexdigest()[:32]
    assert client.get("/auth/me", headers=bearer(old)).status_code == 401
    assert client.get("/auth/me", headers=bearer(other)).status_code == 200


def test_entries_past_their_expiry_are_pruned(main, db):
    now = int(time.time())
    doc = make_user(db, ended_sessions=[{"sid": "old", "until": now - 10},
                                        {"sid": "live", "until": now + 999}])
    TestClient(main.app).post("/auth/logout", headers=bearer(sign_in(db)))
    sids = [e["sid"] for e in stored(db, doc)["ended_sessions"]]
    assert "old" not in sids and "live" in sids and len(sids) == 2


def test_an_entry_lasts_exactly_as_long_as_the_token(main, db):
    doc = make_user(db)
    token = sign_in(db)
    TestClient(main.app).post("/auth/logout", headers=bearer(token))
    entry = stored(db, doc)["ended_sessions"][0]
    claims = jwt.decode(token, SECRET, algorithms=["HS256"])
    assert entry == {"sid": claims["sid"], "until": claims["exp"]}


def test_an_account_on_a_temporary_password_can_sign_out(main, db):
    make_user(db, must_change_password=True)
    token = sign_in(db)
    client = TestClient(main.app)
    assert client.post("/auth/logout", headers=bearer(token)).status_code == 200
    assert client.get("/auth/me", headers=bearer(token)).status_code == 401


def test_a_pending_account_can_sign_out_and_is_then_401_not_403(main, db):
    token = auth.signup(db, "new@test.com", "correct-horse")["token"]
    client = TestClient(main.app)
    assert client.post("/auth/logout", headers=bearer(token)).status_code == 200
    assert client.get("/auth/me", headers=bearer(token)).status_code == 401
    assert client.get("/api/summary", headers=bearer(token)).status_code == 401


def test_only_a_valid_token_can_sign_out(main, db):
    victim = make_user(db)
    client = TestClient(main.app)
    assert client.post("/auth/logout").status_code == 401
    assert client.post("/auth/logout", headers=bearer("garbage")).status_code == 401
    expired = jwt.encode({"sub": str(victim["_id"]), "exp": int(time.time()) - 5},
                         SECRET, algorithm="HS256")
    assert client.post("/auth/logout", headers=bearer(expired)).status_code == 401
    forged = no_sid_token(victim, secret="someone-elses-secret")
    assert client.post("/auth/logout", headers=bearer(forged)).status_code == 401
    assert "ended_sessions" not in stored(db, victim)


def test_it_needs_no_api_key(main, db, monkeypatch):
    make_user(db)
    token = sign_in(db)
    monkeypatch.setattr(main, "API_KEY", "k")
    assert main._skips_api_key("/auth/logout")
    assert TestClient(main.app).post("/auth/logout", headers=bearer(token)).status_code == 200


def test_the_list_never_leaves_the_service(main, db):
    doc = make_user(db)
    token = sign_in(db)
    client = TestClient(main.app)
    client.post("/auth/logout", headers=bearer(token))
    live = sign_in(db)
    assert "ended_sessions" not in client.get("/auth/me", headers=bearer(live)).json()
    assert "ended_sessions" not in user_admin.admin_view(stored(db, doc))


def test_authenticate_refuses_an_ended_sign_in_before_any_other_check(db):
    make_user(db, must_change_password=True)
    token = sign_in(db)
    auth.logout(db, token)
    with pytest.raises(Exception) as exc:
        auth.authenticate(db, token, allow_pending=True, allow_password_change=True)
    assert exc.value.status_code == 401 and exc.value.detail == auth.SESSION_ENDED


def test_session_of_is_unchanged(db):
    doc = make_user(db)
    with_sid = sign_in(db)
    assert access_log.session_of(with_sid) == jwt.decode(with_sid, SECRET, algorithms=["HS256"])["sid"]
    without = no_sid_token(doc)
    assert access_log.session_of(without) == hashlib.sha256(without.encode()).hexdigest()[:32]
    assert access_log.session_of("garbage") == hashlib.sha256(b"garbage").hexdigest()[:32]
