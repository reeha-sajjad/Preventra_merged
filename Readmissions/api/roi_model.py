"""
Itemised ROI model for a post-discharge care-coordination intervention.

WHY THIS EXISTS
---------------
The ROI figures used to be produced entirely by Gemini: it invented a lump-sum
readmission cost and a lump-sum intervention cost, did the arithmetic itself,
and returned five numbers with no breakdown. Nothing could be audited, nothing
was reproducible between two runs on the same patient, and nothing checked that
the five numbers were even consistent with each other.

Every figure below is now an explicit, named line item, the arithmetic is done
here in Python, and Gemini is left to write the narrative around numbers it did
not choose.

THESE ARE DEFAULTS, NOT FACTS ABOUT YOUR HOSPITAL
-------------------------------------------------
The line items are anchored on published US averages so the totals land in a
defensible range, but a health system should replace them with its own finance
figures. That is the point of itemising: every number is visible and separately
editable rather than buried in a prompt.

Public anchors used for the defaults:
  - AHRQ HCUP Statistical Brief #304 (Jiang & Hensche, Sept 2023): the mean
    hospital cost of a 30-day all-cause readmission in 2020 (patients aged 1 and
    older) was 16,300 USD, all payers, 12.4% above the 14,500 USD index stay.
    READMISSION_COST_TOTAL equals it exactly; the five line items are an
    illustrative split of that figure, not separately sourced.
  - AHRQ HCUP Statistical Brief #304, Figure 2: the mean cost of a readmission
    by the body system of the index stay's principal diagnosis (circulatory
    17,700, neoplasms 20,200, mental/behavioral 8,800 ...), used by the
    Outcomes page's "What it saves" section and to price the DOLLARS on each
    patient's ROI panel (READMISSION_COST_BY_BODY_SYSTEM).
  - Mean readmission length of stay is approximately 5.2 days.
  - Meta-analyses of transitional-care and post-discharge follow-up programs
    report a relative reduction in 30-day readmission of roughly 20-30%.

THE EFFECTIVENESS TERM
----------------------
The previous formula was:

    expected_cost_avoided = P(readmit) * readmission_cost

which silently assumes the intervention prevents EVERY readmission it is
applied to. It does not. Multiplying by an explicit effectiveness factor is the
difference between a ratio of about 32x and about 8x for the same patient, and
only the second survives a finance review.

NOT EVERY PATIENT HAS AN ROI CASE
---------------------------------
The arithmetic runs for any score, but below a certain risk it returns a
NEGATIVE net benefit: the coordinator hours cost more than the readmission they
are expected to avert. That break-even point falls straight out of the line
items above and is computed as BREAK_EVEN_RISK_PCT, currently about 8.6%. That
national figure drives every verdict (roi_case, suggested_actions); the break-even
at one diagnosis's cost (5.3% for congenital malformations to 18.2% for pregnancy
and childbirth) is shown on the ROI panel for information only.

Presenting "expected savings" for a low-risk, improving patient is worse than
useless - it implies enrolling them is free money when the model's own numbers
say the opposite. `roi_case` therefore returns a verdict alongside the figures,
and the UI leads with the verdict rather than the dollar amounts.

Trajectory matters as well as level. A patient at 55% whose risk is falling
week over week still clears break-even comfortably, so the case is to CONTINUE,
not to escalate; a patient below break-even whose risk is falling should be
stepped down. Level alone cannot express that, which is why the trend status
from the monitoring series is an input here.
"""

from __future__ import annotations

import re
from typing import Optional

# ---------------------------------------------------------------------------
# What one avoided readmission is worth
# ---------------------------------------------------------------------------
# Line items sum to the episode cost. Amounts are USD per readmission episode.
READMISSION_COST_ITEMS = [
    {
        "item": "Emergency department presentation and triage",
        "basis": "1 ED visit before admission",
        "amount": 1320.0,
    },
    {
        "item": "Inpatient bed-days",
        "basis": "5.2 days at 2,250 per day",
        "amount": 11700.0,
    },
    {
        "item": "Laboratory and diagnostic imaging",
        "basis": "per readmission episode",
        "amount": 1180.0,
    },
    {
        "item": "Pharmacy and procedures",
        "basis": "per readmission episode",
        "amount": 1550.0,
    },
    {
        "item": "Discharge planning for the return stay",
        "basis": "per readmission episode",
        "amount": 550.0,
    },
]

# ---------------------------------------------------------------------------
# What the intervention costs to deliver
# ---------------------------------------------------------------------------
# One patient, across the 30-day post-discharge monitoring window. Staff rates
# are fully loaded, i.e. salary plus employer costs and overhead.
INTERVENTION_COST_ITEMS = [
    {
        "item": "Care coordinator time",
        "basis": "3.5 hours at 48 per hour loaded",
        "amount": 168.0,
    },
    {
        "item": "Pharmacist medication reconciliation",
        "basis": "0.75 hours at 76 per hour loaded",
        "amount": 57.0,
    },
    {
        "item": "Remote monitoring device and data plan",
        "basis": "30 days amortized",
        "amount": 65.0,
    },
    {
        "item": "Appointment scheduling and transport support",
        "basis": "per enrolled patient",
        "amount": 40.0,
    },
    {
        "item": "Platform license per monitored patient",
        "basis": "per enrolled patient per month",
        "amount": 20.0,
    },
]

# Relative reduction in 30-day readmission attributable to the intervention.
# Deliberately conservative within the 20-30% range reported for transitional
# care programs; the whole ROI scales linearly with it.
INTERVENTION_EFFECTIVENESS = 0.25

READMISSION_COST_TOTAL = sum(i["amount"] for i in READMISSION_COST_ITEMS)
INTERVENTION_COST_TOTAL = sum(i["amount"] for i in INTERVENTION_COST_ITEMS)

# The risk at which expected avoided cost exactly equals delivery cost:
#
#   p x readmission_cost x effectiveness = intervention_cost
#
# Everything below this line is money lost, however well-intentioned. It is
# derived, not chosen, so editing any line item above moves it automatically.
def break_even_risk_pct(readmission_cost=None, effectiveness=None, intervention_cost=None):
    """The risk (%) at which p x readmission_cost x effectiveness = intervention_cost,
    to 0.1. Defaults are the national figures; None when no risk breaks even."""
    rc = READMISSION_COST_TOTAL if readmission_cost is None else float(readmission_cost)
    eff = INTERVENTION_EFFECTIVENESS if effectiveness is None else float(effectiveness)
    ic = INTERVENTION_COST_TOTAL if intervention_cost is None else float(intervention_cost)
    if rc * eff <= 0:
        return None
    return round(ic / (rc * eff) * 100, 1)


# The NATIONAL break-even, 8.6. Every verdict (roi_case, suggested_actions) uses
# it, so care advice never depends on what a diagnosis costs. break_even_risk_pct()
# at a diagnosis's cost is informational only.
BREAK_EVEN_RISK_PCT = break_even_risk_pct()


def scaled_readmission_cost_items(cost) -> list:
    """
    READMISSION_COST_ITEMS scaled to an episode cost, as fresh copies. At the
    national cost they are the originals; otherwise each amount keeps its share of
    the national split, the rounding remainder goes on the bed-days line so the
    lines sum to the cost exactly, and the basis says the figure is scaled.
    """
    cost = float(cost)
    if cost == READMISSION_COST_TOTAL:
        return [dict(i) for i in READMISSION_COST_ITEMS]
    out = []
    for i in READMISSION_COST_ITEMS:
        share = i["amount"] / READMISSION_COST_TOTAL
        out.append({
            "item": i["item"],
            "basis": (f"{share * 100:.1f}% of the episode, scaled from the national "
                      f"${READMISSION_COST_TOTAL:,.0f} split"),
            "amount": float(round(i["amount"] * cost / READMISSION_COST_TOTAL)),
        })
    out[1]["amount"] += cost - sum(o["amount"] for o in out)
    return out


# ---------------------------------------------------------------------------
# What a program saves across a hospital
# ---------------------------------------------------------------------------
# The single source of truth for the Outcomes page's "What it saves" section
# (api/outcomes.py) and for the demo outcomes (scripts/prepare_demo.py).
#
# Each readmission is priced by the diagnosis of the stay it followed (see "What
# one readmission costs, by diagnosis" below). The page lets the reader move
# three sliders - the reduction in readmissions, discharges a year and the
# delivery cost per patient - and does the arithmetic of projected_by_group and
# break_even_effect in the browser as they move; the bounds are the *_RANGE
# constants here. projected_savings is kept for the flat $16,300 case.
HCUP_SB304_URL = "https://hcup-us.ahrq.gov/reports/statbriefs/sb304-readmissions-2016-2020.jsp"

# 30-day all-cause readmissions per index admission, all payers, HCUP SB #304.
NATIONAL_READMISSION_RATE = 0.139
# The index stay the readmission cost is compared with. Shown in text only.
INDEX_STAY_COST = 14500.0
# The dollar year of READMISSION_COST_TOTAL.
PRICE_YEAR = 2020

# Relative reduction in readmissions used as the base case: Leppin 2014.
BASE_EFFECT = 0.18

# Used only while a hospital has no scored discharges of its own: the High
# band's share of expected readmissions and of discharges.
FALLBACK_HIGH_SHARE_OF_READMISSIONS = 0.601
FALLBACK_HIGH_SHARE_OF_DISCHARGES = 0.345
FALLBACK_BASIS = "Preventra internal testing on historical hospital records"

DEFAULT_ANNUAL_DISCHARGES = 10_000

# The bounds of the Outcomes page's three sliders, sent to the page so it holds
# no magic numbers. `input_max` is how far the typed discharge count may go
# beyond the slider's own end.
EFFECT_RANGE = {"min": 0.0, "max": 0.40, "step": 0.01, "default": BASE_EFFECT}
ANNUAL_RANGE = {"min": 0, "max": 50_000, "step": 500, "input_max": 1_000_000}
DELIVERY_COST_RANGE_USD = {"min": 0, "max": 1_000, "step": 10}

EFFECT_SCENARIOS = (
    {"key": "cautious", "label": "Cautious", "effect": 0.10,
     "basis": "Near the cautious end of Leppin 2014's 95% interval (RR 0.73-0.91)",
     "source": "leppin"},
    {"key": "base", "label": "Base case", "effect": BASE_EFFECT,
     "basis": "Leppin 2014: pooled RR 0.82 over 42 randomized trials",
     "source": "leppin"},
    {"key": "strong", "label": "Strong program", "effect": 0.30,
     "basis": "Project RED: IRR 0.695 for 30-day hospital use",
     "source": "project_red"},
)

# ---------------------------------------------------------------------------
# What one readmission costs, by diagnosis
# ---------------------------------------------------------------------------
# AHRQ HCUP Statistical Brief #304, "Characteristics of 30-Day All-Cause
# Hospital Readmissions, 2016-2020" (Jiang & Hensche, September 2023), Figure 2:
# the average cost of a 30-day all-cause readmission by the CCSR body system of
# the INDEX stay's principal diagnosis, all payers, patients aged 1 and over,
# Nationwide Readmissions Database 2020; cost = charges x HCUP cost-to-charge
# ratios, to the nearest $100. Its "overall" bar is $16,300, which is
# READMISSION_COST_TOTAL. Figures are exactly as printed.
#
# Statistical Brief #307 (adults, 2020) was also checked and is NOT used: it
# prints all-payer condition costs only for the 20 dearest conditions (rare ones
# such as arterial dissection) and the top five per payer, so it cannot price
# heart failure, sepsis, COPD or diabetes.
#
# PRICING RULE: a discharge is priced by the body system of its principal
# diagnosis code. One with no code, or whose code has no body-system figure
# (symptoms, health-services and external-cause codes, anything unrecognised),
# is priced at READMISSION_COST_TOTAL and counted as "national average" - the
# page says how much of each row was priced that way.
READMISSION_COST_BY_BODY_SYSTEM = {
    "MAL": {"label": "Congenital malformations", "cost": 26300.0},
    "NEO": {"label": "Neoplasms", "cost": 20200.0},
    "INF": {"label": "Infectious/parasitic diseases", "cost": 18800.0},
    "INJ": {"label": "Injury, poisoning, external causes", "cost": 18400.0},
    "CIR": {"label": "Circulatory system diseases", "cost": 17700.0},
    "MUS": {"label": "Musculoskeletal system diseases", "cost": 17500.0},
    "NVS": {"label": "Nervous system diseases", "cost": 17100.0},
    "BLD": {"label": "Blood diseases", "cost": 16900.0},
    "DIG": {"label": "Digestive system diseases", "cost": 16400.0},
    "RSP": {"label": "Respiratory system diseases", "cost": 16400.0},
    "EYE": {"label": "Eye/adnexa diseases", "cost": 15800.0},
    "EAR": {"label": "Ear/mastoid process diseases", "cost": 15500.0},
    "END": {"label": "Endocrine/metabolic diseases", "cost": 15200.0},
    "GEN": {"label": "Genitourinary system diseases", "cost": 15200.0},
    "SKN": {"label": "Skin diseases", "cost": 15000.0},
    "PNL": {"label": "Perinatal period conditions", "cost": 12800.0},
    "MBD": {"label": "Mental/behavioral disorders", "cost": 8800.0},
    "PRG": {"label": "Pregnancy/childbirth", "cost": 7700.0},
}

# ICD-10 first letter -> body system. CCSR body systems are built from ICD-10-CM
# chapters; CCSR moves a few codes between systems, so a handful of discharges
# may be priced under a neighbouring system's figure. MIMIC's ICD-9 codes are
# mapped by the equivalent ICD-9 chapters (_ICD9_CHAPTERS).
_ICD10_LETTER = {"A": "INF", "B": "INF", "C": "NEO", "E": "END", "F": "MBD", "G": "NVS",
                 "I": "CIR", "J": "RSP", "K": "DIG", "L": "SKN", "M": "MUS", "N": "GEN",
                 "O": "PRG", "P": "PNL", "Q": "MAL", "S": "INJ", "T": "INJ"}
# (first three digits up to and including, body system); 780-799 are symptoms.
_ICD9_CHAPTERS = ((139, "INF"), (239, "NEO"), (279, "END"), (289, "BLD"), (319, "MBD"),
                  (359, "NVS"), (379, "EYE"), (389, "EAR"), (459, "CIR"), (519, "RSP"),
                  (579, "DIG"), (629, "GEN"), (679, "PRG"), (709, "SKN"), (739, "MUS"),
                  (759, "MAL"), (779, "PNL"), (799, None), (999, "INJ"))


def body_system_of(code) -> Optional[str]:
    """
    The HCUP body-system key of a principal diagnosis code, or None when the code
    is missing or belongs to no body system (symptoms, health-services and
    external-cause codes, anything unrecognised). Codes are stored without dots;
    dots, spaces and case are tolerated.
    """
    from models.icd_groups import infer_version
    c = str(code or "").replace(".", "").strip().upper()
    if not c:
        return None
    if re.match(r"^E8\d", c):
        return "END"        # ICD-10-CM E80-E89; infer_version reads E8xx as an ICD-9 external cause, never a principal diagnosis
    if infer_version(c) == 9:
        if not c[:3].isdigit():
            return None                      # ICD-9 V and E codes
        n = int(c[:3])
        return next((system for upper, system in _ICD9_CHAPTERS if n <= upper), None) if n >= 1 else None
    n = int(c[1:3]) if c[1:3].isdigit() else None
    letter = c[0]
    if letter == "D":
        return "NEO" if n is None or n <= 49 else "BLD"
    if letter == "H":
        return None if n is None else "EYE" if n <= 59 else "EAR"
    if letter == "U":
        return "INF" if c.startswith("U071") else None          # COVID-19
    return _ICD10_LETTER.get(letter)


def readmission_cost_for_code(code) -> dict:
    """
    What a readmission after a stay with this principal diagnosis costs:
    {"system": key or None, "cost": USD, "sourced": whether the cost is the
    body system's own figure}. Falls back to READMISSION_COST_TOTAL.
    """
    system = body_system_of(code)
    entry = READMISSION_COST_BY_BODY_SYSTEM.get(system) if system else None
    if entry is None:
        return {"system": None, "cost": READMISSION_COST_TOTAL, "sourced": False}
    return {"system": system, "cost": entry["cost"], "sourced": True}


# Where each figure on the page comes from. `money` marks the entries that quote
# a dollar amount: the server leaves those out for roles that cannot see costs.
# `year` is the year of the DATA, where the source has one; a citation that
# carries its own year (Leppin 2014, Project RED 2009) leaves it None.
SAVINGS_SOURCES = (
    {"key": "hcup_cost", "money": True,
     "figure": f"${READMISSION_COST_TOTAL:,.0f}",
     "what": ("Mean hospital cost of a 30-day all-cause readmission, all payers, "
              "patients aged 1 and older, 2020 - 12.4% above the $14,500 index stay; used for a "
              "discharge whose principal diagnosis has no body-system figure (no "
              "code, or a symptom or health-services code)"),
     "source": "AHRQ HCUP Statistical Brief #304 (2023)",
     "year": "2020", "url": HCUP_SB304_URL},
    {"key": "hcup_body_system", "money": True,
     "figure": (f"${min(v['cost'] for v in READMISSION_COST_BY_BODY_SYSTEM.values()):,.0f}-"
                f"${max(v['cost'] for v in READMISSION_COST_BY_BODY_SYSTEM.values()):,.0f}"),
     "what": ("Mean cost of a 30-day all-cause readmission by the body system of "
              "the index stay's principal diagnosis, all payers - for example "
              f"circulatory ${READMISSION_COST_BY_BODY_SYSTEM['CIR']['cost']:,.0f}, "
              f"infectious ${READMISSION_COST_BY_BODY_SYSTEM['INF']['cost']:,.0f}, "
              f"neoplasms ${READMISSION_COST_BY_BODY_SYSTEM['NEO']['cost']:,.0f}, "
              f"genitourinary ${READMISSION_COST_BY_BODY_SYSTEM['GEN']['cost']:,.0f}, "
              f"mental/behavioral ${READMISSION_COST_BY_BODY_SYSTEM['MBD']['cost']:,.0f}. "
              "Each discharge is priced by the body system of its principal "
              "diagnosis code"),
     "source": "AHRQ HCUP Statistical Brief #304 (2023), Figure 2",
     "year": "2020", "url": HCUP_SB304_URL},
    {"key": "hcup_rate", "money": False,
     "figure": "13.9 per 100",
     "what": "30-day all-cause readmissions per 100 index admissions, all payers",
     "source": "AHRQ HCUP Statistical Brief #304 (2023)",
     "year": "2016-2020", "url": HCUP_SB304_URL},
    {"key": "leppin", "money": False,
     "figure": "RR 0.82 (95% CI 0.73-0.91)",
     "what": ("Pooled effect of interventions to prevent 30-day readmission, "
              "42 randomized trials"),
     "source": "Leppin et al., JAMA Intern Med 2014;174(7):1095-1107",
     "year": None, "url": "https://doi.org/10.1001/jamainternmed.2014.1608"},
    {"key": "project_red", "money": False,
     "figure": "IRR 0.695",
     "what": ("Re-engineered hospital discharge: 30-day hospital use (emergency "
              "visits and readmissions), randomized trial"),
     "source": "Jack et al., Ann Intern Med 2009;150(3):178-187 (Project RED)",
     "year": None,
     "url": ("https://psnet.ahrq.gov/issue/reengineered-hospital-discharge-"
             "program-decrease-rehospitalization-randomized-trial")},
    {"key": "delivery", "money": True,
     "figure": f"${INTERVENTION_COST_TOTAL:,.0f}",
     "what": ("Cost of delivering the follow-up program to one patient for 30 "
              "days: coordinator, pharmacist, monitoring, scheduling and platform "
              "- to be replaced by the hospital's own figures - change it with the "
              "Delivery cost slider on the Outcomes page"),
     "source": "Preventra's itemized default", "year": None, "url": None},
    {"key": "high_share", "money": False,
     "figure": "60.1% of readmissions, 34.5% of discharges",
     "what": ("The High band's share, used only when this hospital has no scored "
              "discharges yet"),
     "source": FALLBACK_BASIS, "year": None, "url": None},
)


def readmission_cost_source(priced=None) -> dict:
    """
    Where a patient's episode cost comes from, for the ROI panel. `priced` is the
    output of readmission_cost_for_code; None means the national figure.
    """
    by = {s["key"]: s for s in SAVINGS_SOURCES}
    priced = priced or {}
    entry = READMISSION_COST_BY_BODY_SYSTEM.get(priced.get("system")) if priced.get("sourced") else None
    if entry is not None:
        src = by["hcup_body_system"]
        return {"key": "hcup_body_system", "national": False, "system": priced["system"],
                "label": entry["label"], "cost_usd": entry["cost"],
                "figure": f"${entry['cost']:,.0f}",
                "what": (f"Mean cost of a 30-day all-cause readmission after a stay in the "
                         f"\"{entry['label']}\" body system, all payers, {src['year']}"),
                "source": src["source"], "year": src["year"], "url": src["url"],
                "scaled": abs(entry["cost"] - READMISSION_COST_TOTAL) >= 0.5,
                "national_cost_usd": READMISSION_COST_TOTAL}
    src = by["hcup_cost"]
    return {"key": "hcup_cost", "national": True, "system": None, "label": "National average",
            "cost_usd": READMISSION_COST_TOTAL, "figure": src["figure"],
            "what": ("Mean hospital cost of a 30-day all-cause readmission, all payers, "
                     "patients aged 1 and older, 2020 - the national average, used when a "
                     "principal diagnosis has no body-system figure"),
            "source": src["source"], "year": src["year"], "url": src["url"],
            "scaled": False, "national_cost_usd": READMISSION_COST_TOTAL}


def projected_savings(annual_discharges, high_share_of_readmissions,
                      high_share_of_discharges, rounded=True) -> list:
    """
    What a follow-up program would save in a year, one row per effect scenario.

        readmissions_avoided = annual x NATIONAL_READMISSION_RATE
                               x high_share_of_readmissions x effect
        gross_usd            = readmissions_avoided x READMISSION_COST_TOTAL
        delivery_usd         = annual x high_share_of_discharges x INTERVENTION_COST_TOTAL
        net_usd              = gross_usd - delivery_usd

    Only the High band is followed up, so delivery is paid for that band's share
    of discharges and the avoided readmissions are that band's share of the
    expected ones. This is an ESTIMATE from national all-payer averages in 2020
    dollars, not this hospital's finance figures.
    """
    out = []
    for sc in EFFECT_SCENARIOS:
        avoided = (annual_discharges * NATIONAL_READMISSION_RATE
                   * high_share_of_readmissions * sc["effect"])
        gross = avoided * READMISSION_COST_TOTAL
        delivery = annual_discharges * high_share_of_discharges * INTERVENTION_COST_TOTAL
        net = gross - delivery
        if rounded:
            avoided, gross, delivery, net = (
                round(avoided, 1), round(gross), round(delivery), round(net))
        out.append({
            "key": sc["key"], "label": sc["label"], "effect": sc["effect"],
            "basis": sc["basis"], "source": sc["source"],
            "base": sc["key"] == "base",
            "readmissions_avoided": avoided, "gross_usd": gross,
            "delivery_usd": delivery, "net_usd": net,
        })
    return out


def projected_by_group(annual_discharges, effect, groups, high_share_of_discharges,
                       delivery_cost=INTERVENTION_COST_TOTAL) -> dict:
    """
    projected_savings with each diagnosis group priced at its own cost per
    readmission, for one effect and one delivery cost (the Outcomes page's sliders).
    `groups` items carry `key`, `high_share_of_readmissions` and `cost_usd`. Per group:

        expected  = annual x NATIONAL_READMISSION_RATE x high_share_of_readmissions
        avoided   = expected x effect
        gross_usd = avoided x cost_usd

    delivery_usd = annual x high_share_of_discharges x delivery_cost, and
    net_usd = gross_usd - delivery_usd. Unrounded. The page (Outcomes.jsx, Savings)
    does this same arithmetic as the sliders move; change them together.
    """
    rows = []
    for g in groups:
        expected = annual_discharges * NATIONAL_READMISSION_RATE * g["high_share_of_readmissions"]
        avoided = expected * effect
        rows.append({"key": g["key"], "expected": expected, "avoided": avoided,
                     "gross_usd": avoided * g["cost_usd"]})
    gross = sum(r["gross_usd"] for r in rows)
    delivery = annual_discharges * high_share_of_discharges * delivery_cost
    return {"groups": rows, "readmissions_avoided": sum(r["avoided"] for r in rows),
            "gross_usd": gross, "delivery_usd": delivery, "net_usd": gross - delivery}


def break_even_effect(groups, high_share_of_discharges, delivery_cost) -> Optional[float]:
    """
    The reduction in readmissions at which net_usd is zero, or None when the
    groups carry no cost. The annual discharge count cancels:

        effect = high_share_of_discharges x delivery_cost
                 / (NATIONAL_READMISSION_RATE x sum(share_g x cost_usd_g))
    """
    weighted = sum(g["high_share_of_readmissions"] * g["cost_usd"] for g in groups)
    if weighted <= 0:
        return None
    return high_share_of_discharges * delivery_cost / (NATIONAL_READMISSION_RATE * weighted)


# Trend statuses from the monitoring series that mean "getting better".
_IMPROVING = {"improving"}
_WORSENING = {"deteriorating", "action_required"}


def roi_case(risk_score: float, trend_status: Optional[str] = None) -> dict:
    """
    Whether there is a case for intervening at all, and what to do instead.

    Returns a verdict the UI leads with, so a patient who is low-risk or
    recovering is never shown a savings figure as though enrolling them were
    free money. `show_roi` is the flag for that: when it is false the dollar
    amounts are still computed and still available behind a disclosure, they
    just stop being the headline.

    It deliberately uses the NATIONAL cost and break-even, so the recommendation
    never depends on what a diagnosis costs; compute_roi's per-diagnosis dollars
    are informational.
    """
    p = max(0.0, min(1.0, float(risk_score) / 100.0))
    avoidable = p * READMISSION_COST_TOTAL * INTERVENTION_EFFECTIVENESS
    net = avoidable - INTERVENTION_COST_TOTAL
    improving = trend_status in _IMPROVING
    worsening = trend_status in _WORSENING

    if net < 0:
        shortfall = abs(round(net))
        if improving:
            return {
                "decision": "step_down",
                "label": "No intervention case - step monitoring down",
                "reason": (
                    f"Risk is falling and now sits below the {BREAK_EVEN_RISK_PCT}% "
                    f"break-even point for this program. Enrolling this patient would "
                    f"cost about ${shortfall:,} more than the readmission it would be "
                    f"expected to avert, so the value here is in reducing check-in "
                    f"frequency, not in adding a coordinator."),
                "show_roi": False,
            }
        if worsening:
            # Rising but still cheap to leave alone. Saying only "no case"
            # would hide the direction, and enrolling now would spend money the
            # arithmetic does not yet support - so the action is to re-check.
            return {
                "decision": "watch",
                "label": "Below break-even, but the trend is upward",
                "reason": (
                    f"At {risk_score:.1f}% the intervention would still cost about "
                    f"${abs(round(net)):,} more than it is expected to save, so enrolling "
                    f"now is not justified. Risk is rising though, and it becomes "
                    f"cost-effective at {BREAK_EVEN_RISK_PCT}%. Keep monitoring weekly "
                    f"and re-assess at the next score."),
                "show_roi": False,
            }
        return {
            "decision": "monitor_only",
            "label": "No intervention case - routine monitoring",
            "reason": (
                f"At {risk_score:.1f}% this patient is below the "
                f"{BREAK_EVEN_RISK_PCT}% break-even point, where the expected cost of "
                f"a readmission stops covering the ${INTERVENTION_COST_TOTAL:,.0f} it "
                f"costs to deliver the intervention. Continue routine monitoring and "
                f"re-assess if the score rises."),
            "show_roi": False,
        }

    if improving:
        return {
            "decision": "continue",
            "label": "Continue current plan - do not escalate",
            "reason": (
                f"The intervention still pays for itself at {risk_score:.1f}%, but risk "
                f"is falling week over week, so the plan already in place is working. "
                f"The case is to keep going and re-check next week, not to add "
                f"intensity. Value below assumes the trend does not continue."),
            "show_roi": True,
        }

    if worsening:
        return {
            "decision": "escalate",
            "label": "Intervene now - risk is rising",
            "reason": (
                f"At {risk_score:.1f}% the expected avoided cost is well clear of the "
                f"${INTERVENTION_COST_TOTAL:,.0f} delivery cost, and the trajectory is "
                f"upward rather than flat. This is the point in the window where "
                f"contact is worth most."),
            "show_roi": True,
        }

    return {
        "decision": "intervene",
        "label": "Intervention is cost-effective",
        "reason": (
            f"At {risk_score:.1f}% this patient is above the "
            f"{BREAK_EVEN_RISK_PCT}% break-even point, so the expected avoided cost "
            f"exceeds what the intervention costs to deliver."),
        "show_roi": True,
    }


def suggested_actions(risk_score: float, trend_status: Optional[str] = None) -> dict:
    """
    The checklist on a patient's page, from the SAME verdict the trend page and
    the ROI panel lead with (roi_case), so the three can never disagree.

    It used to be three fixed lines per risk band, which told a recovering
    patient at 41% to "arrange immediate clinical evaluation" one card below a
    verdict of "do not escalate". Level and direction both decide the action.
    """
    case = roi_case(risk_score, trend_status)
    decision = case["decision"]
    actions = {
        "escalate": [
            "Contact the patient within 48 hours.",
            "Review medication adherence and current symptoms.",
            "Bring the follow-up appointment forward.",
        ],
        "intervene": [
            "Confirm a follow-up call or visit within the next 7 days.",
            "Review medication adherence and the discharge plan.",
            "Check the follow-up appointment is booked and the patient can attend.",
        ],
        "continue": [
            "Keep the current care plan going - it is working.",
            "Re-check the score at the next weekly monitoring.",
            "Do not add intensity unless the score turns upward.",
        ],
        "step_down": [
            "Reduce check-in frequency.",
            "Keep the weekly score running in the background.",
            "Re-assess if the score rises again.",
        ],
        "watch": [
            "Keep weekly monitoring going.",
            f"Re-assess at the next score; intervening becomes worthwhile at {BREAK_EVEN_RISK_PCT}%.",
            "Contact the patient sooner if the rise continues.",
        ],
        "monitor_only": [
            "Continue routine weekly monitoring.",
            "Re-assess if the score rises.",
        ],
    }[decision]
    return {"decision": decision, "label": case["label"], "actions": actions}


def compute_roi(risk_score: float,
                effectiveness: Optional[float] = None,
                readmission_cost: Optional[float] = None,
                intervention_cost: Optional[float] = None,
                trend_status: Optional[str] = None,
                priced: Optional[dict] = None) -> dict:
    """
    Turn a risk score into an itemised ROI breakdown.

        gross_exposure = P(readmit) x readmission_cost
        avoidable      = gross_exposure x effectiveness
        net_benefit    = avoidable - intervention_cost
        roi_ratio      = avoidable / intervention_cost

    roi_ratio is expected cost avoided ÷ intervention cost (before the cost is
    taken off), not net ÷ cost.

    `risk_score` is a percentage, matching what the dashboard displays.

    Returns every intermediate figure plus the line items behind the two cost
    totals, so the UI can show exactly what was added and what was subtracted.

    `priced` (readmission_cost_for_code's output) prices the dollars by diagnosis;
    it is what THIS caller may be shown, which api/main._readmission_price
    decides. Without it, or with an explicit `readmission_cost`, nothing changes.
    The verdict (`case`, `break_even_risk_pct`) is always national, so it never
    moves with the diagnosis; `diagnosis_break_even_risk_pct` is the break-even at
    this cost, for information. The effectiveness and intervention_cost overrides
    are not reflected in the verdict either (no caller passes them).

    `national_expected_cost_avoided_usd` and `national_net_roi_usd` are the
    verdict's own figures (at the national cost, as roi_case works them out), so
    the narration can back the decision with what it was made on. They are not
    shown in the UI.
    """
    p = max(0.0, min(1.0, float(risk_score) / 100.0))
    eff = INTERVENTION_EFFECTIVENESS if effectiveness is None else float(effectiveness)
    ic = INTERVENTION_COST_TOTAL if intervention_cost is None else float(intervention_cost)
    if readmission_cost is not None:
        rc = float(readmission_cost)
        cost_source = None        # a caller-supplied figure has no published source
    else:
        rc = (priced or readmission_cost_for_code(None))["cost"]
        cost_source = readmission_cost_source(priced)

    gross_exposure = p * rc
    avoidable = gross_exposure * eff
    net_benefit = avoidable - ic
    ratio = (avoidable / ic) if ic else 0.0
    national_avoidable = p * READMISSION_COST_TOTAL * INTERVENTION_EFFECTIVENESS

    assumptions = [
        f"Only {eff:.0%} of the expected readmission cost is treated as avoidable, "
        "which is the relative reduction reported for transitional care programs. "
        "The remaining risk is assumed to materialize regardless.",
        "Costs are gross episode costs, not net of reimbursement, and exclude any "
        "readmissions-reduction penalty exposure.",
        "Line items are published-average defaults and should be replaced with the "
        "organization's own finance figures before the number is used to plan.",
    ]
    if cost_source and cost_source["scaled"]:
        assumptions.append(
            f"The episode cost is the published mean for a readmission after a stay in the "
            f"\"{cost_source['label']}\" body system (AHRQ HCUP, 2020); the five line items are "
            f"the national split scaled to it, not separately sourced.")

    return {
        "risk_probability": round(p, 4),
        "intervention_effectiveness": eff,

        "readmission_cost_items": scaled_readmission_cost_items(rc),
        "estimated_readmission_cost_usd": round(rc, 2),
        "readmission_cost_source": cost_source,

        "intervention_cost_items": INTERVENTION_COST_ITEMS,
        "estimated_intervention_cost_usd": round(ic, 2),

        # The three steps, each shown so the arithmetic can be followed.
        "gross_exposure_usd": round(gross_exposure, 2),
        "expected_cost_avoided_usd": round(avoidable, 2),
        "net_roi_usd": round(net_benefit, 2),
        "roi_ratio": round(ratio, 2),

        # The national break-even and the verdict that follows from where this
        # patient sits relative to it; the break-even at this cost is for information.
        "break_even_risk_pct": BREAK_EVEN_RISK_PCT,
        "diagnosis_break_even_risk_pct": break_even_risk_pct(rc, eff, ic),
        "case": roi_case(risk_score, trend_status),
        # The verdict's own arithmetic, at the national cost (roi_case), so the
        # narration can back the decision with the figures it was made on.
        "national_expected_cost_avoided_usd": round(national_avoidable, 2),
        "national_net_roi_usd": round(national_avoidable - INTERVENTION_COST_TOTAL, 2),

        "calculation_steps": [
            {
                "step": "Exposure",
                "formula": f"{p:.3f} readmission probability x ${rc:,.0f} episode cost",
                "amount": round(gross_exposure, 2),
            },
            {
                "step": "Avoidable share",
                "formula": f"${gross_exposure:,.0f} x {eff:.0%} intervention effectiveness",
                "amount": round(avoidable, 2),
            },
            {
                "step": "Less intervention cost",
                "formula": f"${avoidable:,.0f} minus ${ic:,.0f} delivery cost",
                "amount": round(net_benefit, 2),
            },
        ],

        "assumptions": assumptions,
    }
