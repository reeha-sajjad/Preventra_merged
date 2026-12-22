import pytest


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
    raw = roi_model.projected_savings(1, 0.601, 0.345, rounded=False)
    assert raw[1]["gross_usd"] == pytest.approx(245.1034, abs=1e-3)


def test_every_figure_on_the_page_has_a_source():
    from api import roi_model
    for src in roi_model.SAVINGS_SOURCES:
        assert {"figure", "what", "source", "url", "money", "key"} <= set(src)
    by = {s["key"]: s for s in roi_model.SAVINGS_SOURCES}
    assert by["hcup_cost"]["figure"] == "$16,300" and by["delivery"]["figure"] == "$350"
    assert {k for k, s in by.items() if s["money"]} == {"hcup_cost", "hcup_body_system", "delivery"}
    assert by["hcup_cost"]["url"] == roi_model.HCUP_SB304_URL == by["hcup_body_system"]["url"]
    assert "adult" not in by["hcup_cost"]["what"]                # SB #304 covers patients aged 1 and older
    assert by["hcup_body_system"]["figure"] == "$7,700-$26,300"
    assert "circulatory $17,700" in by["hcup_body_system"]["what"]


def test_the_footnote_year_is_the_data_year_only():
    from api import roi_model
    by = {s["key"]: s for s in roi_model.SAVINGS_SOURCES}
    assert by["hcup_cost"]["year"] == "2020" and by["hcup_rate"]["year"] == "2016-2020"
    assert by["leppin"]["year"] is None and by["project_red"]["year"] is None      # their citation has the year
    cautious = next(s for s in roi_model.EFFECT_SCENARIOS if s["key"] == "cautious")
    assert cautious["effect"] == 0.10 and cautious["basis"].startswith("Near the cautious end")
    assert "programme" not in str(roi_model.EFFECT_SCENARIOS + roi_model.SAVINGS_SOURCES)


BODY_SYSTEM_COSTS = {
    "MAL": ("Congenital malformations", 26300), "NEO": ("Neoplasms", 20200),
    "INF": ("Infectious/parasitic diseases", 18800), "INJ": ("Injury, poisoning, external causes", 18400),
    "CIR": ("Circulatory system diseases", 17700), "MUS": ("Musculoskeletal system diseases", 17500),
    "NVS": ("Nervous system diseases", 17100), "BLD": ("Blood diseases", 16900),
    "DIG": ("Digestive system diseases", 16400), "RSP": ("Respiratory system diseases", 16400),
    "EYE": ("Eye/adnexa diseases", 15800), "EAR": ("Ear/mastoid process diseases", 15500),
    "END": ("Endocrine/metabolic diseases", 15200), "GEN": ("Genitourinary system diseases", 15200),
    "SKN": ("Skin diseases", 15000), "PNL": ("Perinatal period conditions", 12800),
    "MBD": ("Mental/behavioral disorders", 8800), "PRG": ("Pregnancy/childbirth", 7700),
}


def test_body_system_costs_are_the_published_figures():
    from api import roi_model
    table = roi_model.READMISSION_COST_BY_BODY_SYSTEM
    assert list(table) == list(BODY_SYSTEM_COSTS)                      # HCUP SB #304 Figure 2, in its order
    assert {k: (v["label"], v["cost"]) for k, v in table.items()} == BODY_SYSTEM_COSTS


@pytest.mark.parametrize("code,system", [
    ("I509", "CIR"), ("I50.9", "CIR"), ("i50.9", "CIR"), ("A419", "INF"), ("U071", "INF"),
    ("C3490", "NEO"), ("D3A00", "NEO"), ("D630", "BLD"), ("E119", "END"), ("F200", "MBD"),
    ("G4730", "NVS"), ("H2510", "EYE"), ("H6690", "EAR"), ("J441", "RSP"), ("K922", "DIG"),
    ("L03115", "SKN"), ("M170", "MUS"), ("N179", "GEN"), ("O9989", "PRG"), ("P0730", "PNL"),
    ("Q211", "MAL"), ("S72001A", "INJ"), ("T814XXA", "INJ"), ("R079", None), ("Z9981", None),
    ("U099", None),
    ("4280", "CIR"), ("0389", "INF"), ("25000", "END"), ("5849", "GEN"), ("29690", "MBD"),
    ("1629", "NEO"), ("82000", "INJ"), ("2859", "BLD"), ("3659", "EYE"), ("3829", "EAR"),
    ("3459", "NVS"), ("486", "RSP"), ("5789", "DIG"), ("6826", "SKN"), ("7159", "MUS"),
    ("6500", "PRG"), ("7700", "PNL"), ("7469", "MAL"), ("7865", None), ("V5789", None),
    ("E8889", "END"), ("E860", "END"), ("E871", "END"), ("E9289", None), ("", None), (None, None)])
def test_body_system_of_codes(code, system):
    from api import roi_model
    assert roi_model.body_system_of(code) == system


def test_readmission_cost_for_code():
    from api import roi_model
    assert roi_model.readmission_cost_for_code("I509") == {"system": "CIR", "cost": 17700.0, "sourced": True}
    for code in ("R079", None):
        assert roi_model.readmission_cost_for_code(code) == {"system": None, "cost": 16300.0, "sourced": False}


GROUPS = [{"key": "a", "high_share_of_readmissions": 0.4, "cost_usd": 16300.0},
          {"key": "b", "high_share_of_readmissions": 0.201, "cost_usd": 16300.0}]


def test_the_projection_by_group_matches_the_flat_one_while_costs_are_flat():
    from api import roi_model
    by = roi_model.projected_by_group(10000, 0.18, GROUPS, 0.345)
    flat = roi_model.projected_savings(10000, 0.601, 0.345)[1]
    assert by["gross_usd"] == pytest.approx(flat["gross_usd"], abs=1)
    assert by["delivery_usd"] == pytest.approx(flat["delivery_usd"], abs=1)
    assert by["net_usd"] == pytest.approx(flat["net_usd"], abs=1)
    assert by["readmissions_avoided"] == pytest.approx(flat["readmissions_avoided"], abs=0.1)
    assert [g["key"] for g in by["groups"]] == ["a", "b"]


def test_break_even_is_where_net_is_zero():
    from api import roi_model
    e = roi_model.break_even_effect(GROUPS, 0.345, 350)
    assert e == pytest.approx(0.0887, abs=1e-4)
    assert roi_model.projected_by_group(10000, e, GROUPS, 0.345, 350)["net_usd"] == pytest.approx(0, abs=1e-6)
    assert roi_model.break_even_effect([{**g, "cost_usd": 0} for g in GROUPS], 0.345, 350) is None
    assert roi_model.break_even_effect(GROUPS, 0.345, 0) == 0.0


def test_slider_bounds():
    from api import roi_model
    assert roi_model.EFFECT_RANGE["default"] == roi_model.BASE_EFFECT
    low, high = roi_model.DELIVERY_COST_RANGE_USD["min"], roi_model.DELIVERY_COST_RANGE_USD["max"]
    assert low <= roi_model.INTERVENTION_COST_TOTAL <= high
    assert roi_model.ANNUAL_RANGE["min"] <= roi_model.DEFAULT_ANNUAL_DISCHARGES <= roi_model.ANNUAL_RANGE["max"]
    assert roi_model.ANNUAL_RANGE["max"] <= roi_model.ANNUAL_RANGE["input_max"]
    assert all(roi_model.EFFECT_RANGE["min"] <= sc["effect"] <= roi_model.EFFECT_RANGE["max"]
               for sc in roi_model.EFFECT_SCENARIOS)


# ---------------------------------------------- per-diagnosis dollars, national verdict
def test_break_even_at_a_cost():
    from api import roi_model
    assert roi_model.break_even_risk_pct() == roi_model.BREAK_EVEN_RISK_PCT == 8.6
    assert [roi_model.break_even_risk_pct(c) for c in (17700, 8800, 7700, 26300)] == [7.9, 15.9, 18.2, 5.3]
    assert roi_model.break_even_risk_pct(0) is None


def test_the_line_items_scale_to_the_episode_cost_and_sum_exactly():
    from api import roi_model
    names = [i["item"] for i in roi_model.READMISSION_COST_ITEMS]
    costs = [v["cost"] for v in roi_model.READMISSION_COST_BY_BODY_SYSTEM.values()] + [16300.0]
    for cost in costs:
        items = roi_model.scaled_readmission_cost_items(cost)
        assert [i["item"] for i in items] == names and len(items) == 5
        assert sum(i["amount"] for i in items) == cost
        assert all(i["amount"] > 0 for i in items)
        if cost != 16300.0:
            assert all("scaled" in i["basis"] and "5.2 days" not in i["basis"] for i in items)
    assert roi_model.scaled_readmission_cost_items(16300) == roi_model.READMISSION_COST_ITEMS
    assert [i["amount"] for i in roi_model.scaled_readmission_cost_items(17700)] == [1433, 12706, 1281, 1683, 597]
    assert [i["amount"] for i in roi_model.scaled_readmission_cost_items(8800)] == [713, 6316, 637, 837, 297]
    assert roi_model.scaled_readmission_cost_items(17700)[1]["basis"] == \
        "71.8% of the episode, scaled from the national $16,300 split"


def test_compute_roi_without_a_price_is_the_national_figure_as_before():
    from api import roi_model
    roi = roi_model.compute_roi(50)
    assert roi["estimated_readmission_cost_usd"] == 16300.0
    assert roi["break_even_risk_pct"] == roi["diagnosis_break_even_risk_pct"] == 8.6
    assert roi["readmission_cost_items"] == roi_model.READMISSION_COST_ITEMS
    assert roi["readmission_cost_source"]["key"] == "hcup_cost" and roi["readmission_cost_source"]["national"] is True
    assert roi["case"] == roi_model.roi_case(50)
    # a caller-supplied cost has no published source, and the items follow it
    own = roi_model.compute_roi(50, readmission_cost=20000)
    assert own["estimated_readmission_cost_usd"] == 20000.0
    assert sum(i["amount"] for i in own["readmission_cost_items"]) == 20000
    assert own["readmission_cost_source"] is None and own["case"] == roi_model.roi_case(50)


def test_the_dollars_follow_the_diagnosis_and_the_verdict_does_not():
    from api import roi_model
    roi = roi_model.compute_roi(50, priced=roi_model.readmission_cost_for_code("I509"))
    assert [roi[k] for k in ("estimated_readmission_cost_usd", "gross_exposure_usd", "expected_cost_avoided_usd",
                             "net_roi_usd", "roi_ratio")] == [17700.0, 8850.0, 2212.5, 1862.5, 6.32]
    assert (roi["break_even_risk_pct"], roi["diagnosis_break_even_risk_pct"]) == (8.6, 7.9)
    src = roi["readmission_cost_source"]
    assert src["system"] == "CIR" and src["url"] == roi_model.HCUP_SB304_URL and src["scaled"] is True
    assert src["source"] == next(s["source"] for s in roi_model.SAVINGS_SOURCES if s["key"] == "hcup_body_system")
    assert any('"Circulatory system diseases" body system' in a and "scaled to it" in a for a in roi["assumptions"])
    assert len(roi["assumptions"]) == 4
    assert roi["case"] == roi_model.roi_case(50)

    # F200 at 12%: a loss at this diagnosis's cost, yet the verdict (national) is still "intervene"
    mbd = roi_model.compute_roi(12, trend_status="stable", priced=roi_model.readmission_cost_for_code("F200"))
    assert (mbd["estimated_readmission_cost_usd"], mbd["net_roi_usd"], mbd["roi_ratio"]) == (8800.0, -86.0, 0.75)
    assert mbd["case"]["decision"] == "intervene"
    assert (mbd["break_even_risk_pct"], mbd["diagnosis_break_even_risk_pct"]) == (8.6, 15.9)
    # and the reverse: I509 at 8% pays for itself, yet the verdict is routine monitoring
    cir = roi_model.compute_roi(8.0, priced=roi_model.readmission_cost_for_code("I509"))
    assert cir["net_roi_usd"] == 4.0 and cir["case"]["decision"] == "monitor_only"
    # the shared constants were never mutated
    assert sum(i["amount"] for i in roi_model.READMISSION_COST_ITEMS) == 16300
    assert roi_model.READMISSION_COST_ITEMS[1]["basis"] == "5.2 days at 2,250 per day"


def test_the_verdict_never_depends_on_the_diagnosis():
    import inspect
    from api import roi_model
    for score in (5, 8, 8.7, 12, 16, 41.1, 70):
        for status in ("improving", "deteriorating", "stable", None):
            expected = roi_model.roi_case(score, status)
            plan = roi_model.suggested_actions(score, status)
            assert (plan["decision"], plan["label"]) == (expected["decision"], expected["label"])
            for code in (None, "F200", "I509", "O800", "Q211", "R079"):
                priced = roi_model.readmission_cost_for_code(code)
                assert roi_model.compute_roi(score, trend_status=status, priced=priced)["case"] == expected
    assert list(inspect.signature(roi_model.roi_case).parameters) == ["risk_score", "trend_status"]
    assert list(inspect.signature(roi_model.suggested_actions).parameters) == ["risk_score", "trend_status"]


def test_the_model_uses_us_spelling():
    import pathlib
    from api import roi_model
    assert "programme" not in pathlib.Path(roi_model.__file__).read_text()


def test_a_cost_a_hair_off_the_national_one_still_scales_and_sums():
    from api import roi_model
    items = roi_model.scaled_readmission_cost_items(16299.6)
    assert all("scaled" in i["basis"] for i in items)
    assert sum(i["amount"] for i in items) == pytest.approx(16299.6, abs=1e-9)


def test_every_body_system_label_is_quoted_in_the_cost_source():
    from api import roi_model
    for key, entry in roi_model.READMISSION_COST_BY_BODY_SYSTEM.items():
        src = roi_model.readmission_cost_source(roi_model.readmission_cost_for_code({
            "MAL": "Q211", "NEO": "C349", "INF": "A419", "INJ": "S72001A", "CIR": "I509", "MUS": "M170",
            "NVS": "G20", "BLD": "D649", "DIG": "K359", "RSP": "J449", "EYE": "H269", "EAR": "H669",
            "END": "E119", "GEN": "N390", "SKN": "L039", "PNL": "P220", "MBD": "F200", "PRG": "O800"}[key]))
        assert src["system"] == key
        # the label keeps its own capitals and sits in quotes, so a comma inside it
        # (Injury, poisoning, external causes) cannot run into the ", all payers" after it
        assert f'in the "{entry["label"]}" body system, all payers, 2020' in src["what"]
