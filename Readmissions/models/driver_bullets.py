"""
Short bullets for a driving factor on the weekly cards.

The stored driver string keeps its full sentence (models/monitoring_rules.py,
models/mimic_drivers.py): the AI prompt and other screens read it. These bullets
say the same thing in a few words. They are worked out when a card is read, so
weeks already stored get them without a database write.

Wording rules (tests/units/test_driver_bullets.py): two or three bullets, ten
words at most, no dashes. What the reading means comes first; what to do, if
anything, is one bullet and always the last. A same-day instruction appears
exactly when monitoring_rules.reading_is_urgent says so, until monitoring is
over (past_bullets).
"""
from __future__ import annotations

import re

from models.monitoring_rules import (profile_for, reading_is_urgent, red_flags,
                                     signals_for, weights_for)

SAME_DAY = "Assess the same day"

# signal -> branch (as named by the rule in monitoring_rules) -> bullets
SHARED = {
    "weight_change_kg": {
        "gain_major": ("Likely fluid retention rather than tissue gain", "Ask about swelling and breathlessness"),  # >= +2.0 kg
        "gain_mild": ("Early upward trend rather than normal variation", "Check in to see whether it continues"),  # +1.0 to under +2.0
        "loss": ("Common in the first weeks at home", "Not a concern on its own"),  # <= -1.0
        "stable": ("Stable since discharge", "No fluid signal either way"),
    },
    "adherence_pct": {
        "very_low": ("Under half of doses covered, so most benefit is lost", "Ask about cost, side effects or confusion"),  # < 50
        "below_threshold": ("Below the 80% threshold, so only partly protective", "A pharmacist can check for a skipped medicine"),  # 50 to under 80
        "adequate": ("Above the 80% adherence threshold", "Occasional missed doses are common"),  # 80 to under 95
        "excellent": ("Taken almost exactly as prescribed", "Missed doses are unlikely to explain other changes"),  # >= 95
    },
    "refill_status": {
        "missed": ("Prescription due this week was not collected", "Confirmed treatment gap from the pharmacy record"),
        "late": ("Collected several days late", "Short gap in treatment before collection"),
        "collected": ("Collected on time", "Supply is continuous"),
        "not_due": ("No refill was due this week", "Current supply still has days left"),
    },
    "followup_status": {
        "missed": ("Not attended, so no clinician has reassessed the patient", "Rebooking is the first action"),
        "attended": ("Discharge plan reviewed by a clinician", "Linked to lower readmission risk"),
        "not_due": ("No appointment was due this week", "Not a signal either way"),
    },
    "sbp": {
        "extreme": ("Outside the safe range, indicating haemodynamic instability", "Contact the patient the same day and confirm the reading"),  # < 90 or >= 180, red flag
        "high": ("Above target, adding strain during recovery", "Usually a question of medication dose"),  # 160 to 179
        "borderline": ("Slightly above target", "Watch the next two readings"),  # 140 to 159
        "target": ("Within the target range", "Consistent with the discharge plan"),  # 90 to 139
    },
    "heart_rate": {
        "tachy_high": ("Sustained fast rate, a sign of physiological stress", "May indicate infection, anaemia or dehydration"),  # >= 110, red flag from 130
        "tachy_mild": ("Above the normal range, an early sign of strain", "Review alongside weight and temperature"),  # 100 to 109
        "brady": ("Unusually slow, often from rate control medicines", "Review medicines, especially if the patient is dizzy"),  # < 50
        "normal": ("Within the normal range", "No sign of strain this week"),
    },
    "spo2": {
        "very_low": ("Below 90%, indicating impaired gas exchange", "Assess the same day to find the cause"),  # < 90, red flag
        "low": ("Below the 92% threshold, suggesting respiratory compromise", "More concerning with rising weight or heart rate"),  # 90 to 91
        "marginal": ("Borderline but acceptable", "Little headroom if anything else worsens"),  # 92 to 94
        "normal": ("Within the normal range", "No respiratory signal this week"),  # >= 95
    },
    "orthopnoea_pillows": {
        "severe": ("Suggests fluid in the lungs when lying flat", "An early sign that patients often report late"),  # >= 3
        "moderate": ("Fluid may be starting to build up", "Often appears days before clearer symptoms"),  # 2
        "none": ("Sleeping flat without difficulty", "Argues against fluid overload"),
    },
    "ankle_swelling": {
        "marked": ("Swelling up the shins shows fluid retention", "With rising weight, strong evidence of congestion"),
        "mild": ("Early fluid retention since discharge", "More significant alongside any weight gain"),
        "none": ("No ankle swelling", "Consistent with fluid staying under control"),
    },
    "walk_distance_pct": {
        "collapsed": ("Less than half of their usual distance", "Early sign that recovery is going backwards"),  # < 40
        "reduced": ("Noticeably below their own usual distance", "Ask about it even if other readings look acceptable"),  # 40 to under 70
        "near_usual": ("Close to their usual distance", "Within normal weekly variation"),  # 70 to under 95
        "restored": ("Back to their usual distance", "A meaningful sign of recovery"),  # >= 95
    },
    "rescue_inhaler_uses": {
        "very_high": ("Daily or more, so maintenance treatment is not holding", "Usually an exacerbation already under way"),  # >= 14 a week
        "high": ("Above twice a week, the threshold for poor control", "Review inhaler technique and maintenance dose"),  # 3 to 13
        "controlled": ("Within the well controlled range", "Maintenance treatment appears to be working"),  # 0 to 2
    },
    "sputum_change": {
        "both": ("Meets two of the three exacerbation criteria", "Usual trigger for antibiotics and steroids", "Early treatment helps avoid a hospital stay"),
        "purulent": ("Suggests bacterial infection", "One of the three exacerbation criteria", "Worth a call to the patient"),
        "volume": ("One of the three exacerbation criteria", "Watch over the next few days"),
        "none": ("No change in sputum", "Argues against an exacerbation"),
    },
    "temperature_c": {
        "fever": ("At or above the 38 °C fever threshold", SAME_DAY),  # >= 38.0, red flag from 39.0
        "raised": ("Above normal but below the fever threshold", "Repeat in a few hours"),  # 37.5 to 37.9
        "low": ("Can accompany serious infection, especially in older patients", "Not reassuring after surgery or infection"),  # < 36.0
        "normal": ("Within the normal range", "No fever"),
    },
    "wound_status": {
        "opening": ("Will not close on its own", "Risk of deeper infection rises quickly"),  # red flag
        "discharge": ("Suggests wound infection, treatable if caught early", "A common, preventable cause of readmission", SAME_DAY),
        "red": ("Spreading redness suggests early infection", "Responds to oral antibiotics at this stage", "Request a photo and call the same day"),
        "clean": ("Clean and dry, a reassuring sign", "Removes a common cause of readmission"),
    },
    "pain_trend": {
        "worse": ("Pain should be falling week on week", "Usually points to the wound or a clot"),
        "unchanged": ("Slower progress than expected", "Raise it at the next review"),
        "improving": ("Expected course of recovery", "Suggests the wound is healing"),
    },
    "antibiotic_course": {
        "stopped_early": ("Infection may return and be harder to treat", "Highest priority on this card", "Follow up the same day"),
        "ongoing": ("Still being taken as prescribed", "Expected at this stage"),
        "completed": ("Full course finished as prescribed", "Removes a common route back to hospital"),
        "not_prescribed": ("None prescribed at discharge", "Not a signal either way"),
    },
    "new_confusion": {
        "yes": ("May mean the infection has returned", "Can be the only sign in older patients"),  # red flag
        "no": ("No new confusion reported", "Argues against the infection returning"),
    },
}

# group -> (signal, branch) -> bullets, for the conditions whose profile words or
# scores a reading differently. The thresholds are the shared ones unless noted.
BY_GROUP = {
    "heart_failure": {
        ("weight_change_kg", "gain_major"): ("Key early warning of fluid retention in heart failure", "Usually responds to a diuretic review"),
        ("weight_change_kg", "gain_mild"): ("Can be the start of a heart failure admission", "Call about diuretic dose and salt intake"),
        ("weight_change_kg", "loss"): ("Congestion is clearing", "The diuretic is working as planned"),
        ("spo2", "low"): ("Usually fluid in the lungs, not a chest infection", "Review alongside the weight change"),
    },
    "renal": {
        # sbp "extreme" is always a red flag, which uses the shared wording.
        ("weight_change_kg", "gain_major"): ("Fluid is not being cleared in kidney disease", "Check ankle swelling and blood pressure"),
        ("sbp", "high"): ("Blood pressure control protects remaining kidney function", "Repeated high readings need a dose review"),
    },
    "respiratory": {
        ("spo2", "very_low"): ("Low even for chronic lung disease", "The drop matters more than the number"),  # < 85
        ("spo2", "low"): ("Below the 88 to 92% target range", "Suggests an exacerbation, not a bad reading"),  # 85 to 87
        ("spo2", "marginal"): ("Within the 88 to 92% target range", "Expected in chronic lung disease"),  # 88 to 91
        ("spo2", "normal"): ("At or above the 88 to 92% target range", "Comfortable level for chronic lung disease"),  # >= 92
        ("weight_change_kg", "gain_major"): ("May mean fluid if the heart is also involved", "Oxygen saturation and walking distance are better guides"),
        ("weight_change_kg", "gain_mild"): ("Weight counts for little in chronic lung disease", "Focus on oxygen saturation and walking distance"),
        ("heart_rate", "tachy_mild"): ("Often rises a day or two before breathlessness", "Worth taking seriously early"),
    },
    "sepsis_infection": {
        ("weight_change_kg", "gain_major"): ("Weight counts for little after a serious infection", "Focus on temperature, pulse and the antibiotic course"),
        ("adherence_pct", "below_threshold"): ("Missed doses leave the patient less protected", "The antibiotic course is tracked separately"),
        ("adherence_pct", "very_low"): ("Most of the discharge regimen is not being taken", "Follow up the same day after a serious infection"),
        ("heart_rate", "tachy_high"): ("Fast resting pulse after a serious infection", "Classic first sign it has not cleared"),
    },
    "oncology": {
        ("weight_change_kg", "loss_major"): ("Rapid loss, suggesting poor intake or cachexia", "Nutrition support is the intervention"),  # <= -2.0
        ("weight_change_kg", "loss_mild"): ("Suggests intake is not keeping up with treatment", "Address early, before the loss compounds"),  # -1.0 to -1.9
        ("weight_change_kg", "gain"): ("More likely fluid from steroids than nutrition", "Ask about ankle swelling and breathing"),  # >= +2.0
        ("weight_change_kg", "stable"): ("Holding steady, a good result during treatment", "Intake is keeping up with demand"),
        ("followup_status", "missed"): ("Can delay the next treatment cycle", "Effects can last beyond this monitoring window"),
        ("heart_rate", "tachy_high"): ("Possible neutropenic infection between chemotherapy cycles", "Treat as urgent, not routine"),
    },
    "diabetes": {
        ("adherence_pct", "very_low"): ("Can cause problems within days, not months", "Ask about cost, supply or fear of hypoglycaemia"),
    },
    "cardiac_other": {
        ("heart_rate", "brady"): ("Usually points to the beta blocker dose", "Straightforward to review"),
    },
    "neuro_stroke": {
        ("weight_change_kg", "gain_major"): ("Weight counts for little after a stroke", "Focus on blood pressure and the anticoagulant"),
        ("adherence_pct", "below_threshold"): ("Missed doses directly raise second stroke risk", "Applies to anticoagulants and antiplatelets"),
        ("refill_status", "missed"): ("Uncollected anticoagulant leaves the patient unprotected", "The gap starts the day the pack runs out"),
    },
    "surgical_injury": {
        ("weight_change_kg", "gain_major"): ("Usually appetite returning rather than fluid", "Focus on the wound and temperature"),
        ("weight_change_kg", "gain_mild"): ("Normal variation after surgery", "Not a useful signal during surgical recovery"),
        ("followup_status", "missed"): ("Wound check and stitch removal were missed", "A wound infection could go unnoticed"),
        ("heart_rate", "tachy_mild"): ("Possible wound infection or clot", "Both are treatable early and serious late"),
    },
    "mental_health": {
        ("weight_change_kg", "gain_major"): ("More often a medication effect than a warning", "Weight counts for little in mental health recovery"),
        ("weight_change_kg", "gain_mild"): ("Common side effect of psychiatric medication", "Worth raising, as some patients stop because of it"),
        ("followup_status", "missed"): ("Often the first sign of disengagement", "Direct contact matters more than any reading"),
        ("followup_status", "attended"): ("Still engaged with the service", "The most protective factor in mental health recovery"),
        ("adherence_pct", "below_threshold"): ("A common route back to hospital", "Side effects are usually the reason, not intent"),
        ("adherence_pct", "very_low"): ("Medication has effectively stopped", "Usually due to side effects or the patient's decision", "Have a conversation rather than sending a reminder"),
    },
}

# 88 or 89% in chronic lung disease is both a red flag and inside the target range.
# "Expected" beside a red flag would contradict it, so this pair has its own words.
FLAGGED = {
    ("respiratory", "spo2", "marginal"): ("Below 90%, a red flag for every patient", "Also within the 88 to 92% lung disease target"),
}


def reading_bullets(signal: str, reading, group: str = "general", explanation: str = "",
                    flagged: bool = False, groups=None) -> list:
    """
    The bullets for one weekly reading, or [] when there are none to give (the
    card then shows the stored sentence).

    `explanation` is the stored sentence and `groups` the week's stored
    `monitoring_groups`, when it has them. They decide between a condition's own
    wording and the shared one, as score_week did: wording that plays a signal
    down is dropped when another of the patient's conditions raises its weight.
    """
    if not explanation:
        return []
    if re.match(r"(raises|lowers) this patient's risk by about", explanation):
        return model_bullets(explanation)       # a Model Studio weekly model
    entry = signals_for(group).get(signal)
    if entry is None or reading is None:
        return []
    if signal in ("refill_status", "followup_status"):
        reading = str(reading).replace("_", " ")    # reading_from_text gives "not_due"
    profile = profile_for(group)
    rule = profile["rules"].get(signal, entry[2])
    try:
        _, branch, phrasings = rule(reading)
    except (KeyError, TypeError, ValueError):
        return []
    phrasings = (phrasings,) if isinstance(phrasings, str) else phrasings

    shared = SHARED[signal].get(branch, ())
    own = BY_GROUP.get(group, {}).get((signal, branch))
    flagged = flagged or bool(red_flags({signal: reading}))
    if signal in profile["rules"]:
        chosen = own or ()
    elif own is None or flagged:
        chosen = shared
    elif reading_is_urgent(signal, reading, group):
        chosen = own                            # never lose the same-day advice
    else:
        if groups:
            raised = weights_for(groups).get(signal, 1.0) > profile["weights"].get(signal, 1.0)
        else:
            raised = explanation in phrasings
        chosen = shared if raised else own
    if not chosen:
        return []
    if flagged:
        chosen = FLAGGED.get((group, signal, branch), chosen)
        if not any("same day" in b for b in chosen):
            chosen = (*chosen, SAME_DAY)
    return list(chosen)


def past_bullets(bullets: list) -> list:
    """A reading's bullets once it is only a record: nothing telling the reader
    to act the same day. Never empties a list."""
    kept = [b for b in bullets if "same day" not in b and b != "Treat as urgent, not routine"]
    return kept or bullets


# The risk model's sentences (models/mimic_drivers.py, models/studio_drivers.py)
# are short already: most only need a capital. These are the ones that need more.
_MODEL_REWORDED = {
    "insulin requires careful titration; dosing error is a common readmission trigger":
        "dosing error is a common readmission trigger; insulin requires careful titration",
    "a younger patient carrying this much risk usually reflects chronic disease or frequent use of care rather than age itself":
        "usually reflects chronic disease or frequent use of care; age itself is not the likely reason",
    "this admission began soon after the previous discharge, which indicates unresolved illness":
        "began soon after the previous discharge; indicates unresolved illness",
    "the previous stay was well before this admission; the model weighted the fact of a prior admission rather than its recency":
        "previous stay was well before this admission; the prior admission counted, not how recent it was",
    "a short stay, which can leave problems unresolved at discharge":
        "short stay; can leave problems unresolved at discharge",
    "a typical-length stay, weighted alongside the patient's other factors":
        "typical length of stay; weighted alongside the patient's other factors",
    "repeatedly out of range during the stay, indicating a persistent abnormality":
        "repeatedly out of range during the stay; indicates a persistent abnormality",
}
_MODEL_PARTS = (    # in this order: the general ", indicating " comes after its exceptions
    (", indicating low values usually reflect reduced muscle mass rather than better kidney function",
     "; usually reflects reduced muscle mass, not better kidney function"),
    (", indicating low values may reflect malnutrition or liver disease", "; may reflect malnutrition or liver disease"),
    (", indicating below the expected range for a patient on anticoagulation", "; low for a patient on anticoagulation"),
    (", indicating ", "; indicates "),
    ("the model weighted this value in combination with the patient's other factors",
     "weighted alongside the patient's other factors"),
    (", weighted alongside", "; weighted alongside"),
    (" compared with a typical patient in the training data", "; compared with a typical patient in the training data"),
)


def model_bullets(explanation: str) -> list:
    """The bullets for one of the risk model's own drivers."""
    text = _MODEL_REWORDED.get(explanation, explanation or "")
    for old, new in _MODEL_PARTS:
        text = text.replace(old, new)
    text = re.sub(r"(?<=\d)-(?=\d)", " to ", text)      # "12-16 g/dL"
    return [p[:1].upper() + p[1:] for p in (part.strip() for part in text.split(";")) if p]
