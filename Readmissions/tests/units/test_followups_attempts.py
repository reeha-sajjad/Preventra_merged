"""Reaching the patient, whose list a request is on, and moving work
(api/followups.py: log_try, visible, hand_over, move_work). The same rules as
GLP-1's GLP1/Backend/tests/test_followups.py and test_caseload.py.

Accounts from test_isolation.py; a second case manager of hospital A is added
here (cm2@a.test)."""
from datetime import timedelta

from api import auth, followups
from tests.units.test_isolation import A1, A2, A3, as_user, main, world  # noqa: F401


def _user(db, email):
    return auth.users(db).find_one({"email": email})


def _second_cm(db):
    auth.users(db).insert_one({"email": "cm2@a.test", "name": "Casey Second", "role": "case_manager",
                               "status": "active", "hospital_id": "hosp-a"})
    return _user(db, "cm2@a.test")


def _assign(db, pid, cm):
    db["care_actions"].update_one({"patient_id": pid},
                                  {"$set": {"assigned_case_manager_id": str(cm["_id"]) if cm else None}})


def _ask(db, pid, note="Please call"):
    return followups.request(db, _user(db, "nurse@a.test"), None, pid, "routine", note)


# ------------------------------------------------------ reaching the patient
def test_unable_to_reach_needs_attempts_on_three_days(main, world):
    db = world["db"]
    fid = _ask(db, A1)["id"]
    cm = as_user(main, world, "cm@a.test")
    tried = cm.post(f"/api/followups/{fid}/try", json={"result": "no_answer"})
    assert tried.status_code == 200, tried.text
    body = tried.json()
    assert body["status"] == "in_progress" and body["try_days"] == 1 and body["next_try_at"]
    assert [a["action"] for a in body["activity"]][-2:] == ["taken", "try"]
    early = cm.post(f"/api/followups/{fid}/done", json={"outcome": "unreachable"})
    assert early.status_code == 409 and early.json()["detail"]["code"] == "more_tries"
    # The admin may close it sooner, but must say why.
    admin = as_user(main, world, "admin@a.test")
    assert admin.post(f"/api/followups/{fid}/done", json={"outcome": "unreachable"}).status_code == 422
    # Attempts on three different days: now the case manager can close it.
    doc = db[followups.COLLECTION].find_one({})
    first = doc["tries"][0]
    db[followups.COLLECTION].update_one({"_id": doc["_id"]}, {"$set": {"tries": [
        {**first, "at": first["at"] - timedelta(days=2)}, {**first, "at": first["at"] - timedelta(days=1)}, first]}})
    done = cm.post(f"/api/followups/{fid}/done", json={"outcome": "unreachable"})
    assert done.status_code == 200 and done.json()["outcome_label"] == "Unable to reach patient"
    assert done.json()["next_try_at"] is None


def test_an_attempt_that_is_due_rings_the_bell(main, world):
    db = world["db"]
    fid = _ask(db, A1)["id"]
    cm = _user(db, "cm@a.test")
    followups.log_try(db, cm, None, fid, "voicemail", None)
    assert not [i for i in followups.bell(db, cm) if i["kind"] == "followup_due"]      # due tomorrow
    db[followups.COLLECTION].update_one({}, {"$set": {"next_try_at": followups._now() - timedelta(minutes=1)}})
    due = [i for i in followups.bell(db, cm) if i["kind"] == "followup_due"]
    assert len(due) == 1 and due[0]["try_days"] == 1 and due[0]["tries_needed"] == 3
    listed = followups.listing(db, cm)
    assert listed["items"][0]["call_due"] and listed["counts"]["calls_due"] == 1


def test_the_new_outcomes(main, world):
    db = world["db"]
    fid = _ask(db, A1)["id"]
    done = as_user(main, world, "cm@a.test").post(f"/api/followups/{fid}/done",
                                                  json={"outcome": "resolved", "note": "Refill sorted"})
    assert done.status_code == 200 and done.json()["outcome_label"] == "Resolved with the patient"
    assert followups.listing(db, _user(db, "cm@a.test"), "done")["counts"]["done"] == 1


# ------------------------------------------------------ whose list
def test_a_case_manager_sees_their_own_and_unowned_patients_not_a_colleagues(main, world):
    db = world["db"]
    cm, cm2 = _user(db, "cm@a.test"), _second_cm(db)
    _assign(db, A1, cm2)                      # the colleague's patient
    _assign(db, A2, None)                     # nobody's
    try:
        first = _ask(db, A1)
        _ask(db, A2)
        assert [i["patient_id"] for i in followups.listing(db, cm)["items"]] == [A2]
        assert {i["patient_id"] for i in followups.listing(db, cm2)["items"]} == {A1, A2}
        assert as_user(main, world, "cm@a.test").post(f"/api/followups/{first['id']}/take").status_code == 404
        # The patient page still shows any case manager the request.
        page = as_user(main, world, "cm@a.test").get(f"/api/patients/{A1}/followup").json()
        assert page["active"]["id"] == first["id"]
        # The admin sees the whole hospital's.
        assert len(followups.listing(db, _user(db, "admin@a.test"))["items"]) == 2
    finally:
        _assign(db, A1, None)


def test_completed_counts_every_closed_request_not_just_the_first_500(main, world):
    db = world["db"]
    cm2 = _second_cm(db)
    _assign(db, A3, cm2)                                  # a colleague's patient: not on cm@a.test's list
    at = followups._now()
    done = {"hospital_id": "hosp-a", "status": "done", "outcome": "resolved", "urgency": "routine",
            "requested_by": {"name": "N", "role": "nurse"}, "requested_at": at, "done_at": at}
    try:
        db[followups.COLLECTION].insert_many([{**done, "patient_id": (A1, A2)[i % 2]} for i in range(501)]
                                             + [{**done, "patient_id": A3}])
        # The rows stop at the newest 500 of the hospital (a case manager's are filtered after that cut);
        # the count does not.
        for email, headers, total, rows in (("admin@a.test", {}, 502, 500), ("cm@a.test", {}, 501, 500),
                                            ("ops@team.test", {}, 502, 500)):
            client = as_user(main, world, email)
            assert client.get("/api/followups", headers=headers).json()["counts"]["done"] == total, email
            listed = client.get("/api/followups?status=done", headers=headers).json()
            assert listed["counts"]["done"] == total and len(listed["items"]) <= rows, email
        assert len(as_user(main, world, "admin@a.test").get("/api/followups?status=done").json()["items"]) == 500
    finally:
        _assign(db, A3, None)


def test_hand_over_rings_the_colleagues_bell(main, world):
    db = world["db"]
    cm, cm2 = _user(db, "cm@a.test"), _second_cm(db)
    fid = _ask(db, A2)["id"]
    followups.take(db, cm, None, fid)
    handed = followups.hand_over(db, cm, None, fid, str(cm2["_id"]))
    assert handed["taken_by"]["email"] == "cm2@a.test" and handed["activity"][-1]["action"] == "handed_over"
    assert [i["kind"] for i in followups.bell(db, cm2)] == ["followup_handed"]
    followups.seen_reports(db, cm2)
    assert followups.bell(db, cm2) == []


def test_the_admin_moves_a_case_managers_work(main, world):
    db = world["db"]
    cm, cm2, admin = _user(db, "cm@a.test"), _second_cm(db), _user(db, "admin@a.test")
    _assign(db, A1, cm2)
    _assign(db, A3, cm2)
    try:
        fid = _ask(db, A1)["id"]
        assert as_user(main, world, "cm@a.test").post(
            "/api/followups/move", json={"from_id": str(cm2["_id"]), "to_id": str(cm["_id"]),
                                         "mode": "cover"}).status_code == 403
        cover = followups.move_work(db, admin, str(cm2["_id"]), str(cm["_id"]), "cover")
        assert cover["moved_requests"] == 1 and cover["moved_patients"] == 0
        doc = db[followups.COLLECTION].find_one({})
        assert doc["taken_by"]["email"] == "cm@a.test" and doc["history"][-1]["mode"] == "cover"
        assert db["care_actions"].find_one({"patient_id": A1})["assigned_case_manager_id"] == str(cm2["_id"])
        for_good = followups.move_work(db, admin, str(cm2["_id"]), str(cm["_id"]), "permanent")
        assert for_good["moved_patients"] == 2
        assert db["care_actions"].find_one({"patient_id": A3})["assigned_case_manager_id"] == str(cm["_id"])
        assert fid
    finally:
        _assign(db, A1, None)
        _assign(db, A3, None)
