

def test_suggested_actions_share_the_roi_verdict():
    from api.roi_model import roi_case, suggested_actions
    for score, status in [(41.1, "improving"), (70, "deteriorating"), (70, "stable"),
                          (5, "improving"), (5, "deteriorating"), (5, "stable")]:
        plan = suggested_actions(score, status)
        case = roi_case(score, status)
        assert (plan["decision"], plan["label"]) == (case["decision"], case["label"])
        assert plan["actions"]


def test_the_readmission_cost_is_the_hcup_figure_and_the_break_even_follows_it():
    from api import roi_model
    assert roi_model.READMISSION_COST_TOTAL == 16300.0 == sum(i["amount"] for i in roi_model.READMISSION_COST_ITEMS)
    assert roi_model.INTERVENTION_COST_TOTAL == 350.0 and roi_model.INTERVENTION_EFFECTIVENESS == 0.25
    assert roi_model.BREAK_EVEN_RISK_PCT == 8.6
    assert roi_model.roi_case(8.5)["decision"] == "monitor_only"
    assert roi_model.roi_case(8.7)["decision"] == "intervene"


def test_a_programme_saves_what_the_published_figures_say():
    from api import roi_model
    assert roi_model.BASE_EFFECT == 0.18
    p = roi_model.projected_savings(10000, 0.601, 0.345)
    # 10,000 discharges, 13.9% readmitted, the High band 60.1% of those, $16,300 each. The pitch
    # deck's $4.08M for the strong case matches a 60.0% share; at 60.1% it is $4.09M.
    assert [s["gross_usd"] for s in p] == [1361686, 2451034, 4085057]
    assert [round(s["gross_usd"] / 1e6, 2) for s in p] == [1.36, 2.45, 4.09]
    assert [s["effect"] for s in p] == [0.10, 0.18, 0.30]
    assert [s["base"] for s in p] == [False, True, False]
    assert all(s["delivery_usd"] == 1207500 for s in p)                  # 10,000 x 34.5% x $350
    assert all(s["net_usd"] == s["gross_usd"] - s["delivery_usd"] for s in p)
    assert [s["readmissions_avoided"] for s in p] == [83.5, 150.4, 250.6]
    import pytest
    raw = roi_model.projected_savings(1, 0.601, 0.345, rounded=False)
    assert raw[1]["gross_usd"] == pytest.approx(245.1034, abs=1e-3)


def test_every_figure_on_the_page_has_a_source():
    from api import roi_model
    for src in roi_model.SAVINGS_SOURCES:
        assert {"figure", "what", "source", "url", "money", "key"} <= set(src)
    by = {s["key"]: s for s in roi_model.SAVINGS_SOURCES}
    assert by["hcup_cost"]["figure"] == "$16,300" and by["delivery"]["figure"] == "$350"
    assert {k for k, s in by.items() if s["money"]} == {"hcup_cost", "delivery"}
    assert by["hcup_cost"]["url"] == roi_model.HCUP_SB304_URL


def test_the_footnote_year_is_the_data_year_only():
    from api import roi_model
    by = {s["key"]: s for s in roi_model.SAVINGS_SOURCES}
    assert by["hcup_cost"]["year"] == "2020" and by["hcup_rate"]["year"] == "2016-2020"
    assert by["leppin"]["year"] is None and by["project_red"]["year"] is None      # their citation has the year
    cautious = next(s for s in roi_model.EFFECT_SCENARIOS if s["key"] == "cautious")
    assert cautious["effect"] == 0.10 and cautious["basis"].startswith("Near the cautious end")
    assert "programme" not in str(roi_model.EFFECT_SCENARIOS + roi_model.SAVINGS_SOURCES)
