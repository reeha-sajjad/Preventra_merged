"""GLP-1's half of the audit trail (core/activity_log.py): what staff do here is
written to the shared trail that Readmissions reads back for User Management.
Same accounts as test_isolation.py."""
import pytest

from core import activity_log
from core.config import settings
from tests.test_followups import ask
from tests.test_isolation import client, world  # noqa: F401


@pytest.fixture(autouse=True)
def _written_at_once(monkeypatch, world):
    monkeypatch.setenv("ACTIVITY_LOG_SYNC", "1")
    activity_log._recent_views.clear()
    world["store"][settings.shared_identity_db_name][activity_log.COLLECTION].delete_many({})
    yield
    world["store"][settings.shared_identity_db_name][activity_log.COLLECTION].delete_many({})
    world["db"]["followups"].delete_many({})


def _trail(world, **query):
    return list(world["store"][settings.shared_identity_db_name][activity_log.COLLECTION].find(query))


def test_a_case_managers_follow_up_work_is_recorded(world):
    f = ask(world, "nurse@a.test", idx=2).json()
    cm = client(world, "cm@a.test")
    assert cm.post(f"/api/followups/{f['id']}/take").status_code == 200
    # The nurse's request is recorded too; this test is about the case manager's part.
    assert [e["label"] for e in _trail(world, category="followups", email="nurse@a.test")] == ["Requested a follow-up"]
    (e,) = _trail(world, category="followups", email="cm@a.test")
    assert (e["app"], e["label"], e["email"], e["hospital_id"]) == ("glp1", "Took a follow-up", "cm@a.test", "hosp-a")


def test_pages_count_once_and_the_bell_not_at_all(world):
    cm = client(world, "cm@a.test")
    cm.get("/api/followups")
    cm.get("/api/followups")
    cm.get("/api/notifications")
    assert [e["label"] for e in _trail(world)] == ["Viewed follow-ups"]


def test_patients_are_not_recorded(world):
    client(world, "me@patient.test").get("/api/my-home")
    assert _trail(world) == []
