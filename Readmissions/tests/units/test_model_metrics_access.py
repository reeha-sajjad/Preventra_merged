"""Who sees the model card - what the serving model is, what it was trained on,
and its measured performance: the superadmin only (api/access.py
ACTIONS["view_model_metrics"]). Everyone else is refused with a 403 on the
server - hiding the About page section is a courtesy, the response is the control.
"""
import json

import pytest

from api import access, auth
from tests.units.test_isolation import ACCOUNTS, as_user, main, world  # noqa: F401

PERFORMANCE = {"auc_roc", "auc_pr", "brier", "precision", "recall", "threshold", "prevalence"}
DESCRIPTIVE = {"architecture", "dataset", "trained_at", "cohort", "notes"}

# Shaped like data/mimic/model/results/model_card_phase1.json. No descriptive
# field carries a decimal figure, so "0." in a response can only be a metric.
CARD = {
    "architecture": "Test architecture",
    "dataset": "A test dataset",
    "trained_at": "2026-01-01",
    "cohort": {"index_stays": 10, "patients": 5, "exclusions": "none", "label": "test"},
    "prevalence": 0.2,
    "metrics": {"auc_roc": 0.7, "auc_pr": 0.4, "brier": 0.14, "threshold": 0.22,
                "precision_readmit": 0.34, "recall_readmit": 0.6},
    "notes": ["a note"],
}


@pytest.fixture
def card(main, monkeypatch, tmp_path):
    path = tmp_path / "card.json"
    path.write_text(json.dumps(CARD))
    monkeypatch.setattr(main, "MODEL_CARD_PATH", str(path))


def metrics(main, world, email, **headers):
    return as_user(main, world, email).get("/api/model/metrics", headers=headers)


def test_the_superadmin_gets_the_performance_figures(main, world, card):
    response = metrics(main, world, "ops@team.test")
    assert response.status_code == 200
    body = response.json()
    assert PERFORMANCE | DESCRIPTIVE <= set(body)
    assert body["auc_roc"] == 0.7
    assert body["precision"] == 0.34
    assert body["recall"] == 0.6
    assert body["threshold"] == 0.22
    assert body["prevalence"] == 0.2
    assert body["architecture"] == "Test architecture"
    assert body["dataset"] == main.MODEL_DATASET
    assert body["trained_at"] == "2026-01-01"
    assert body["cohort"]["patients"] == 5
    assert body["notes"] == ["a note"]


def test_a_superadmin_acting_as_one_hospital_still_gets_them(main, world, card):
    response = metrics(main, world, "ops@team.test", **{"X-Hospital-Id": "hosp-a"})
    assert response.status_code == 200
    assert response.json()["auc_roc"] == 0.7


@pytest.mark.parametrize(
    "email", sorted(e for e, (role, *_) in ACCOUNTS.items() if role != "superadmin"))
def test_every_other_role_is_refused_the_card(main, world, card, email):
    response = metrics(main, world, email)
    assert response.status_code == 403
    assert set(response.json()) == {"detail"}
    for leaked in ("Test architecture", "A test dataset", main.MODEL_DATASET,
                   "2026-01-01", "a note", "0."):
        assert leaked not in response.text, leaked


@pytest.mark.parametrize("email", ["ops@team.test"])
def test_the_source_database_is_never_named(main, world, monkeypatch, tmp_path, email):
    """The card names the research database it was trained on; the product does not."""
    path = tmp_path / "card.json"
    path.write_text(json.dumps({**CARD, "dataset": "MIMIC-IV hosp"}))
    monkeypatch.setattr(main, "MODEL_CARD_PATH", str(path))
    response = metrics(main, world, email)
    assert response.status_code == 200
    assert response.json()["dataset"] == main.MODEL_DATASET
    assert "MIMIC" not in response.text


def test_a_missing_card_is_a_503_for_the_superadmin_and_a_403_for_others(main, world, monkeypatch, tmp_path):
    """The refusal comes first, so nobody else learns whether the card exists."""
    monkeypatch.setattr(main, "MODEL_CARD_PATH", str(tmp_path / "missing.json"))
    assert metrics(main, world, "ops@team.test").status_code == 503
    assert metrics(main, world, "doc.a@a.test").status_code == 403


def test_the_rule_is_superadmin_only():
    assert access.ACTIONS["view_model_metrics"] == ("superadmin",)
    assert access.sees_model_metrics({"role": "superadmin", "acting_hospital_id": "hosp-a"})
    for role in auth.ROLES:
        if role != "superadmin":
            assert not access.sees_model_metrics({"role": role}), role
