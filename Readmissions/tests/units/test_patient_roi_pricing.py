"""A patient's ROI panel prices its dollars by the body system of the principal
diagnosis (api/roi_model.readmission_cost_for_code), for a caller who may see the
patient's clinical layer - and never changes the verdict, which stays on the
national break-even.

Same two hospitals and accounts as test_isolation.py.
"""
from types import SimpleNamespace

import pytest

from api import roi_model
from tests.units.test_isolation import A1, as_user, main, world  # noqa: F401

PRIOR = "2026-04-22"


def _fake_insights(main, monkeypatch):
    """Stand-in for the model that records what it was given."""
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        return {"roi_rationale": ["x"], "counterfactual_explanation": ["y"]}

    monkeypatch.setattr(main, "generate_roi_and_counterfactual", fake)
    return calls


def set_code(world, code, batch=None):
    world["db"]["patient_worklist"].update_many(
        {"patient_id": A1, **({"batch_date": batch} if batch else {})}, {"$set": {"primary_icd_code": code}})


def insights(client, score=50, band="High"):
    return client.post("/api/ai-insights", json={
        "patient_id": A1, "risk_score": score, "risk_band": band, "trend_status": "stable"})


def test_a_doctor_gets_the_diagnosis_price_and_so_does_the_narration(main, world, monkeypatch):
    calls = _fake_insights(main, monkeypatch)
    r = insights(as_user(main, world, "doc.a@a.test"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["estimated_readmission_cost_usd"] == 17700
    assert body["readmission_cost_source"]["system"] == "CIR"
    assert (body["break_even_risk_pct"], body["diagnosis_break_even_risk_pct"]) == (8.6, 7.9)
    sent = calls[0]["roi"]
    assert sent["estimated_readmission_cost_usd"] == 17700
    assert sum(i["amount"] for i in sent["readmission_cost_items"]) == 17700


@pytest.mark.parametrize("code, cost, label, national", [
    ("F200", 8800, "Mental/behavioral disorders", False),
    ("R079", 16300, "National average", True),
    ("", 16300, "National average", True),
])
def test_each_code_is_priced(main, world, monkeypatch, code, cost, label, national):
    _fake_insights(main, monkeypatch)
    set_code(world, code)
    body = insights(as_user(main, world, "doc.a@a.test")).json()
    assert body["estimated_readmission_cost_usd"] == cost
    assert body["readmission_cost_source"]["label"] == label
    assert body["readmission_cost_source"]["national"] is national


def test_the_latest_batch_wins(main, world, monkeypatch):
    _fake_insights(main, monkeypatch)
    set_code(world, "F200", PRIOR)
    body = insights(as_user(main, world, "doc.a@a.test")).json()
    assert body["estimated_readmission_cost_usd"] == 17700


def test_the_verdict_is_identical_across_diagnoses_and_only_the_dollars_differ(main, world, monkeypatch):
    _fake_insights(main, monkeypatch)
    db = world["db"]
    db["patient_worklist"].update_many({"patient_id": A1, "batch_date": {"$ne": PRIOR}}, {"$set": {
        "current_score": 12, "monitoring_status": "stable"}})
    db["weekly_monitoring"].update_many({"patient_id": A1}, {"$set": {"risk_score": 12}})
    doctor = as_user(main, world, "doc.a@a.test")
    seen = {}
    for code in ("F200", "I509"):
        set_code(world, code)
        plan = doctor.get(f"/api/patients/{A1}").json()["care_plan"]
        trend = doctor.get(f"/api/patients/{A1}/trend").json()["roi_case"]
        case = insights(doctor, score=12, band="Low").json()
        seen[code] = (plan, trend, case)
    f200, i509 = seen["F200"], seen["I509"]
    assert f200[0] == i509[0] and f200[1] == i509[1]
    assert f200[0]["decision"] == "intervene"
    assert f200[2]["case"] == i509[2]["case"] and f200[2]["case"]["decision"] == "intervene"
    assert (f200[2]["net_roi_usd"], i509[2]["net_roi_usd"]) == (-86.0, 181.0)


@pytest.mark.parametrize("email, reason", [("admin@a.test", "audit"), ("claims@acme.test", "claim_review")])
def test_a_reason_role_is_priced_only_after_it_gives_a_reason(main, world, monkeypatch, email, reason):
    _fake_insights(main, monkeypatch)
    set_code(world, "F200")
    client = as_user(main, world, email)
    for r in (insights(client, 12, "Low"), client.get(f"/api/patients/{A1}/trend"),
              client.get(f"/api/patients/{A1}")):
        assert r.status_code == 403 and r.json()["detail"]["code"] == "reason_required"
        assert not any(t in r.text for t in ("8800", "8,800", "Mental", "15.9"))
    assert client.post(f"/api/patients/{A1}/open", json={"reason": reason}).status_code == 200
    body = insights(client, 12, "Low").json()
    assert body["estimated_readmission_cost_usd"] == 8800
    assert body["readmission_cost_source"]["label"] == "Mental/behavioral disorders"
    assert (body["diagnosis_break_even_risk_pct"], body["break_even_risk_pct"]) == (15.9, 8.6)
    assert body["case"]["decision"] == "intervene"
    trend = client.get(f"/api/patients/{A1}/trend").json()["roi_case"]
    assert "8.6%" in trend["reason"] and "15.9" not in trend["reason"] and "Mental" not in trend["reason"]


@pytest.mark.parametrize("role, opened, expected", [
    ("hospital_admin", set(), {"system": None, "cost": 16300.0, "sourced": False}),
    ("insurer", set(), {"system": None, "cost": 16300.0, "sourced": False}),
    ("pharmacy", {A1}, {"system": None, "cost": 16300.0, "sourced": False}),
    ("hospital_admin", {A1}, {"system": "MBD", "cost": 8800.0, "sourced": True}),
    ("doctor", set(), {"system": "MBD", "cost": 8800.0, "sourced": True}),
])
def test_the_price_helper_falls_back_to_national_without_the_clinical_layer(main, role, opened, expected):
    request = SimpleNamespace(state=SimpleNamespace(user={"role": role}, opened=set(opened)))
    assert main._readmission_price(request, A1, code="F200") == expected


def test_a_case_manager_still_gets_no_money(main, world, monkeypatch):
    calls = _fake_insights(main, monkeypatch)
    set_code(world, "F200")
    client = as_user(main, world, "cm@a.test")
    assert insights(client).json() == {"counterfactual_explanation": ["y"], "costs_hidden": True}
    assert calls[0]["roi"] is None
    assert client.get(f"/api/patients/{A1}/trend").json()["roi_case"] is None


def _prompt_for(monkeypatch, roi):
    from api import ai_insights
    seen = {}
    monkeypatch.setattr(ai_insights.llm, "complete_json",
                        lambda feature, **kw: seen.update(kw) or {"roi_rationale": [], "counterfactual_explanation": []})
    ai_insights.generate_roi_and_counterfactual(patient_id="P", risk_score=12, risk_band="Low", drivers=[], roi=roi)
    return seen


def test_the_prompt_carries_the_source_and_both_break_evens(monkeypatch):
    roi = roi_model.compute_roi(12, trend_status="stable", priced=roi_model.readmission_cost_for_code("F200"))
    seen = _prompt_for(monkeypatch, roi)
    for text in ("$8,800", '"Mental/behavioral disorders" body system',
                 "used for the recommendation (national): 8.6%", "15.9%"):
        assert text in seen["prompt"]
    assert "programme" not in seen["prompt"] and "programme" not in seen["system"]
    assert "national break-even" in seen["system"]


def test_the_prompt_says_the_why_line_is_at_the_national_cost_only_when_priced(monkeypatch):
    note = "The Why line is worked out at the national average cost of $16,300 per readmission"
    for code in ("F200", "I509"):
        for score, status in ((12, "stable"), (8, "deteriorating"), (50, "stable")):
            roi = roi_model.compute_roi(score, trend_status=status, priced=roi_model.readmission_cost_for_code(code))
            prompt = _prompt_for(monkeypatch, roi)["prompt"]
            assert note in prompt and prompt.index("Why:") < prompt.index(note)
    for code in (None, "R079"):
        roi = roi_model.compute_roi(12, priced=roi_model.readmission_cost_for_code(code))
        assert note not in _prompt_for(monkeypatch, roi)["prompt"]


def test_the_system_text_follows_the_decision_not_the_sign_of_the_net(monkeypatch):
    system = _prompt_for(monkeypatch, None)["system"]
    assert "then NEGATIVE" not in system and "is then negative" not in system.lower()
    assert "Follow the decision line, never the sign of the net benefit" in system
    assert "national average cost of a readmission" in system
