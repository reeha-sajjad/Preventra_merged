"""Model Studio is hidden from hospital admins for now (2026-12-17): superadmin
only, refused on the server; the menu item is hidden to match.
"""
import pytest

from api import access, model_studio
from tests.units.test_isolation import as_user, main, world  # noqa: F401

CSV = ("a.csv", b"a,b\n1,2\n", "text/csv")

# Every route that checks manage_models, each shaped so FastAPI reaches the handler.
ROUTES = [
    ("get", "/api/studio/overview", {}),
    ("get", "/api/studio/models", {}),
    ("get", "/api/studio/models/m-x", {}),
    ("post", "/api/studio/models/m-x/deploy", {}),
    ("delete", "/api/studio/models/m-x", {}),
    ("post", "/api/studio/jobs", {"data": {"target": "discharge"}, "files": {"file": CSV}}),
    ("get", "/api/studio/jobs/JOB-X", {}),
    ("post", "/api/studio/jobs/JOB-X/confirm", {"json": {}}),
    ("post", "/api/studio/jobs/JOB-X/save", {"json": {}}),
    ("delete", "/api/studio/jobs/JOB-X", {}),
    ("post", "/api/studio/score", {"data": {"target": "discharge"}, "files": {"file": CSV}}),
    ("post", "/api/ingest/train", {"json": {}}),
    ("get", "/api/ingest/training", {}),
]


def test_only_the_superadmin_manages_models():
    assert access.ACTIONS["manage_models"] == ("superadmin",)


@pytest.mark.parametrize("email", ["admin@a.test", "admin@b.test"])
@pytest.mark.parametrize("method,path,kwargs", ROUTES, ids=[f"{m} {p}" for m, p, _ in ROUTES])
def test_a_hospital_admin_is_refused_on_the_server(main, world, email, method, path, kwargs):
    response = getattr(as_user(main, world, email), method)(path, **kwargs)
    assert response.status_code == 403, response.text


def test_a_hospital_admin_keeps_its_data_connections(main, world):
    assert as_user(main, world, "admin@a.test").get("/api/ingest/scoring").status_code == 200


def test_the_superadmin_still_gets_in(main, world):
    ops = as_user(main, world, "ops@team.test")
    picked = {"X-Hospital-Id": "hosp-a"}
    for headers in ({}, picked):
        r = ops.get("/api/studio/models", headers=headers)
        assert r.status_code == 200, r.text
        assert model_studio.BUILTIN_MIMIC in [m["model_id"] for m in r.json()]
    r = ops.get("/api/ingest/training", headers=picked)
    assert r.status_code == 200 and r.json()["discharges"] == 0
    r = ops.post("/api/ingest/train", json={}, headers=picked)
    assert r.status_code == 422 and "Not enough to train on yet" in r.json()["detail"]
