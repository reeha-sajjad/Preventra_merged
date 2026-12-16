"""The audit trail (api/activity_log.py): what staff do is recorded, a hospital
admin reads only their own hospital, the flags to review, and the CSV.

Accounts from test_isolation.py: cm@a.test, nurse@a.test and admin@a.test are
hospital A's; admin@b.test is hospital B's."""
from datetime import datetime, timezone

import pytest

from api import access_log, activity_log, auth, followups
from tests.units.test_isolation import A1, A2, as_user, main, world  # noqa: F401


@pytest.fixture(autouse=True)
def _written_at_once(monkeypatch):
    monkeypatch.setenv("ACTIVITY_LOG_SYNC", "1")
    activity_log._recent_views.clear()


def _events(world, **query):
    return list(activity_log.collection(world["db"]).find(query))


def _user(world, email):
    return auth.users(world["db"]).find_one({"email": email})


def test_a_failed_sign_in_is_recorded(main, world):
    r = as_user(main, world, "cm@a.test").post("/auth/login", json={"email": "cm@a.test", "password": "wrong"})
    assert r.status_code == 401
    (e,) = _events(world, action="sign_in_failed")
    assert e["email"] == "cm@a.test" and e["user_hospital_id"] == "hosp-a" and e["category"] == "sign_in"


def test_what_a_case_manager_does_is_recorded(main, world):
    f = followups.request(world["db"], _user(world, "nurse@a.test"), None, A1, "routine", "Please call")
    cm = as_user(main, world, "cm@a.test")
    assert cm.post(f"/api/followups/{f['id']}/take").status_code == 200
    (e,) = _events(world, category="followups")
    assert e["label"] == "Took a follow-up" and e["email"] == "cm@a.test" and e["hospital_id"] == "hosp-a"
    # A page viewed counts once in ten minutes, however often it reloads.
    cm.get("/api/followups")
    cm.get("/api/followups")
    assert len(_events(world, label="Viewed follow-ups")) == 1
    # The bell checking itself is not recorded.
    cm.get("/api/followups/bell")
    assert not _events(world, label={"$regex": "bell"})


def test_a_hospital_admin_reads_only_their_own_hospital(main, world):
    activity_log.sign_in(world["db"], "cm@a.test", False, _user(world, "cm@a.test"))
    mine = as_user(main, world, "admin@a.test").get("/auth/admin/audit-trail").json()
    assert any(e["email"] == "cm@a.test" for e in mine["events"])
    other = as_user(main, world, "admin@b.test").get("/auth/admin/audit-trail").json()
    assert not any(e["email"] == "cm@a.test" for e in other["events"])
    assert as_user(main, world, "cm@a.test").get("/auth/admin/audit-trail").status_code == 403


def test_repeated_failed_sign_ins_are_flagged_and_reviewed(main, world):
    for _ in range(activity_log.FAILED_SIGN_INS):
        activity_log.sign_in(world["db"], "nurse@a.test", False, _user(world, "nurse@a.test"))
    admin = as_user(main, world, "admin@a.test")
    (flag,) = [f for f in admin.get("/auth/admin/audit-trail").json()["flags"]["items"] if f["kind"] == "sign_in"]
    assert flag["review"] is None
    no_note = admin.post("/auth/admin/audit-trail/review", json={"flag_id": flag["id"], "outcome": "follow_up"})
    assert no_note.status_code == 422
    ok = admin.post("/auth/admin/audit-trail/review", json={"flag_id": flag["id"], "outcome": "ok",
                                                            "note": "Forgot their password"})
    assert ok.status_code == 200
    (again,) = [f for f in admin.get("/auth/admin/audit-trail").json()["flags"]["items"] if f["kind"] == "sign_in"]
    assert again["review"]["outcome"] == "ok" and again["review"]["by"]["email"] == "admin@a.test"


def test_a_big_download_is_flagged(main, world):
    r = as_user(main, world, "cm@a.test").post("/api/activity/download",
                                               json={"what": "the patient worklist", "count": 150})
    assert r.status_code == 200
    kinds = [f["kind"] for f in as_user(main, world, "admin@a.test").get("/auth/admin/audit-trail").json()["flags"]["items"]]
    assert "export" in kinds


def test_opening_many_of_another_case_managers_patients_is_flagged(main, world):
    cm = _user(world, "cm@a.test")
    now = datetime.now(timezone.utc)
    access_log.collection(world["db"]).insert_many([
        {"user_id": str(cm["_id"]), "email": "cm@a.test", "role": "case_manager", "user_hospital_id": "hosp-a",
         "app": "readmissions", "patient_id": f"P{i}", "hospital_id": "hosp-a", "reason": "x",
         "reason_label": "Care coordination", "session": "s", "at": now, "others_patient": True}
        for i in range(activity_log.OTHERS_THRESHOLD)])
    flags = as_user(main, world, "admin@a.test").get("/auth/admin/audit-trail").json()["flags"]["items"]
    assert [f["kind"] for f in flags] == ["others"]


def test_the_csv_download_is_itself_recorded(main, world):
    activity_log.sign_in(world["db"], "cm@a.test", False, _user(world, "cm@a.test"))
    r = as_user(main, world, "admin@a.test").get("/auth/admin/audit-trail/download")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.text.splitlines()[0].startswith("When (UTC),Name,Email")
    assert "cm@a.test" in r.text
    assert _events(world, action="audit_exported")
