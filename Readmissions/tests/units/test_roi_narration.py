"""What the written ROI explanation is given, and what it may say.

The decision is made at the national cost of a readmission; the dollars on the
panel can be priced by the body system of the diagnosis. The narration has to
back the decision with the figures it was made on (the national_* fields), and
the ratio is expected savings over cost, not a net return. The counterfactual is
gone: the model writes roi_rationale only.

No database; the model is a stand-in that records the prompt.
"""
import math

import pytest

from api import ai_insights, roi_model

CODES = (None, "F200", "I509", "S72001A")


def _run(monkeypatch, roi, reply=None, score=25.1):
    """Call the narration with a fake model; return (what the model saw, the result)."""
    seen = {}
    monkeypatch.setattr(
        ai_insights.llm, "complete_json",
        lambda feature, **kw: seen.update(kw) or (reply if reply is not None else {"roi_rationale": []}))
    result = ai_insights.generate_roi_rationale(
        patient_id="P", risk_score=score, risk_band="Medium", drivers=[], roi=roi)
    return seen, result


def _roi(code, score=25.1):
    return roi_model.compute_roi(score, priced=roi_model.readmission_cost_for_code(code))


@pytest.mark.parametrize("code", CODES)
def test_the_verdicts_own_arithmetic_is_carried_whatever_the_price(code):
    roi = _roi(code)
    assert roi["national_expected_cost_avoided_usd"] == pytest.approx(1022.825, abs=0.01)
    assert roi["national_net_roi_usd"] == pytest.approx(672.825, abs=0.01)
    if code is None:
        assert roi["national_expected_cost_avoided_usd"] == roi["expected_cost_avoided_usd"]
        assert roi["national_net_roi_usd"] == roi["net_roi_usd"]
    assert roi["case"] == roi_model.roi_case(25.1, None)


def test_an_injury_prompt_marks_the_diagnosis_dollars_and_gives_the_national_ones(monkeypatch):
    seen, _ = _run(monkeypatch, _roi("S72001A"))
    for text in ("Expected cost avoided at this diagnosis's cost: $1,155",
                 "Net benefit after intervention cost at this diagnosis's cost: $805",
                 "the expected cost avoided is $1,023 and the net benefit is $673",
                 "use only these two"):
        assert text in seen["prompt"]


@pytest.mark.parametrize("code", (None, "R079"))
def test_a_nationally_priced_prompt_has_no_diagnosis_marking(monkeypatch, code):
    seen, _ = _run(monkeypatch, _roi(code))
    assert "at this diagnosis's cost" not in seen["prompt"]
    assert "use only these two" not in seen["prompt"]


def test_the_ratio_is_labelled_as_savings_per_dollar_not_as_a_net_return(monkeypatch):
    seen, _ = _run(monkeypatch, _roi("S72001A"))
    assert "Expected cost avoided divided by intervention cost" in seen["prompt"]
    assert "it is not the net benefit" in seen["prompt"]
    assert "Return ratio" not in seen["prompt"]
    assert "Never call it a net return or a net ROI" in seen["system"]
    assert "Justify the decision with the patient's risk against the national break-even" in seen["system"]


def test_only_the_rationale_is_asked_for_and_a_stray_counterfactual_is_dropped(monkeypatch):
    assert set(ai_insights._INSIGHTS_SCHEMA["properties"]) == {"roi_rationale"}
    assert ai_insights._INSIGHTS_SCHEMA["required"] == ["roi_rationale"]
    assert "counterfactual" not in ai_insights._INSIGHTS_SYSTEM_INSTRUCTION.lower()
    _, result = _run(monkeypatch, _roi(None),
                     reply={"roi_rationale": ["a"], "counterfactual_explanation": ["b"]})
    assert result == {"roi_rationale": ["a"]}


@pytest.mark.parametrize("amount,text", [
    (804.6, "$805"), (672.83, "$673"), (1234.6, "$1,235"), (0, "$0"), (0.45, "$0"),
    (-0.4, "$0"), (-0.5, "$0"), (-0.0, "$0"),
    (-24.0, "a shortfall of $24 (the intervention costs $24 more than it is expected to save)"),
    (-1234.6, "a shortfall of $1,235 (the intervention costs $1,235 more than it is expected to save)"),
])
def test_a_net_figure_never_prints_a_minus_sign(amount, text):
    assert ai_insights._net_text(amount) == text
    if math.copysign(1, amount) > 0:    # -0.0 is the one non-negative that f-string prints with a sign
        assert ai_insights._net_text(amount) == f"${amount:,.0f}"   # unchanged from before


def test_an_injury_below_break_even_reads_the_national_net_as_a_shortfall(monkeypatch):
    seen, _ = _run(monkeypatch, _roi("S72001A", 8.0), score=8.0)
    p = seen["prompt"]
    assert "Net benefit after intervention cost at this diagnosis's cost: $18\n" in p
    assert ("the expected cost avoided is $326 and the net benefit is a shortfall of $24 "
            "(the intervention costs $24 more than it is expected to save). ") in p
    assert "use only these two" in p
    assert "$-" not in p and "-$" not in p


def test_mental_health_at_12_reads_the_diagnosis_net_as_a_shortfall(monkeypatch):
    seen, _ = _run(monkeypatch, _roi("F200", 12.0), score=12.0)
    p = seen["prompt"]
    assert ("Net benefit after intervention cost at this diagnosis's cost: a shortfall of $86 "
            "(the intervention costs $86 more than it is expected to save)\n") in p
    assert "the expected cost avoided is $489 and the net benefit is $139. " in p
    assert "$-" not in p and "-$" not in p


def test_a_nationally_priced_shortfall_has_no_diagnosis_marking(monkeypatch):
    seen, _ = _run(monkeypatch, _roi(None, 8.0), score=8.0)
    assert ("Net benefit after intervention cost: a shortfall of $24 "
            "(the intervention costs $24 more than it is expected to save)\n") in seen["prompt"]
    assert "use only these two" not in seen["prompt"]


@pytest.mark.parametrize("code", CODES + ("R079",))
@pytest.mark.parametrize("score", (0, 1, 5, 8.0, 8.6, 12, 25.1, 60, 100))
def test_no_prompt_ever_carries_a_signed_dollar(monkeypatch, code, score):
    seen, _ = _run(monkeypatch, _roi(code, score), score=score)
    assert "$-" not in seen["prompt"] and "-$" not in seen["prompt"]


def test_the_system_text_says_how_to_word_a_shortfall(monkeypatch):
    seen, _ = _run(monkeypatch, _roi("F200", 12.0), score=12.0)
    s = seen["system"]
    assert "never write a dollar amount with a minus sign" in s
    assert "then NEGATIVE" not in s and "is then negative" not in s.lower()
    assert "programme" not in s and "programme" not in seen["prompt"]
