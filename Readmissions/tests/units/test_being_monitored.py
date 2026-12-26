"""The "Being monitored" filter and the "Needs attention" counts, against the
real service: both mean discharged 0 to 30 days ago on the hospital's clock
(api/worklist_summary.py), and each count matches the list it links to.

Same hospitals and accounts as test_isolation.py, on a patched clock.
"""
import datetime as dt

import pytest

from api import access, auth, worklist_summary
from ingestion import scheduler
from tests.units.test_isolation import (A1, A2, A3, A4, ACCOUNTS, B1, B2, LATEST,  # noqa: F401
                                        PRIOR, as_user, main, patient_row, world)

TODAY = dt.date(2027, 1, 19)
STATUSES = ("action_required", "deteriorating", "stable", "improving", "insufficient_data")


def ago(days: int) -> str:
    return (TODAY - dt.timedelta(days=days)).isoformat()


# The six patients of test_isolation: three inside their 30 days, three not.
DISCHARGED = {A1: ago(5), A2: ago(30), A3: ago(31), A4: ago(60), B1: ago(0), B2: ""}
MONITORED = {A1, A2, B1}


@pytest.fixture
def clocked(main, world, monkeypatch):
    monkeypatch.setattr(scheduler, "today", lambda: TODAY)
    main._cache.clear()                       # the 60 s count cache outlives a test's database
    for pid, day in DISCHARGED.items():
        world["db"]["patient_worklist"].update_many({"patient_id": pid}, {"$set": {"discharge_date": day}})
    yield world
    main._cache.clear()


def listed(client, **params) -> dict:
    r = client.get("/api/patients", params={"limit": 100, **params})
    assert r.status_code == 200, r.text
    return r.json()


def order(body) -> list:
    return [r["id"] for r in body["data"]]


# ------------------------------------------------------------- the boundaries
MISSING = object()
BOUNDARIES = {
    "today": (ago(0), True),
    "today-with-a-time": (ago(0) + "T23:59:00", True),
    "day-30": (ago(30), True),
    "day-31": (ago(31), False),
    "tomorrow": (ago(-1), False),
    "blank": ("", False),
    "none": (None, False),
    "missing": (MISSING, False),
}


def test_the_query_and_the_row_rule_agree_at_every_boundary(main, clocked):
    rows = clocked["db"]["patient_worklist"]
    rows.delete_many({})
    for name, (value, _) in BOUNDARIES.items():
        row = {**patient_row(name, LATEST, 70), "monitoring_status": "deteriorating"}
        if value is MISSING:
            del row["discharge_date"]
        else:
            row["discharge_date"] = value
        rows.insert_one(row)
    expected = {name for name, (_, inside) in BOUNDARIES.items() if inside}

    matched = {r["patient_id"] for r in rows.find({"discharge_date": worklist_summary.monitored_dates()})}
    by_row = {r["patient_id"] for r in rows.find({}) if worklist_summary.is_monitored(r.get("discharge_date"))}
    assert matched == by_row == expected
    assert {r["patient_id"] for r in rows.find(worklist_summary.needs_attention_query())} == expected
    assert {r["patient_id"] for r in rows.find({}) if worklist_summary.needs_attention(r)} == expected

    ops = as_user(main, clocked, "ops@team.test")
    for params in ({"monitored": "true"}, {"status": "NeedsAttention"},
                   {"monitored": "true", "status": "NeedsAttention"}):
        assert set(order(listed(ops, **params))) == expected, params


def test_the_window_moves_with_the_hospital_clock(main, clocked, monkeypatch):
    ops = as_user(main, clocked, "ops@team.test")
    assert set(order(listed(ops, monitored="true"))) == MONITORED
    monkeypatch.setattr(scheduler, "today", lambda: TODAY + dt.timedelta(days=1))
    assert set(order(listed(ops, monitored="true"))) == MONITORED - {A2}       # now day 31


# ------------------------------------------------- with the other parameters
@pytest.mark.parametrize("params", [
    {}, {"band": "High"}, {"band": "Low"}, {"q": "diabetes"}, {"q": "MIMIC-11"}, {"group": "heart_failure"},
    {"case_manager": "me"}, {"sort": "score-asc"}, {"sort": "date-desc"}, {"status": "stable"},
    {"status": "NeedsAttention"},
])
def test_monitored_combines_with_the_other_filters_and_pages(main, clocked, params):
    db = clocked["db"]
    db["patient_worklist"].update_many({"patient_id": A1}, {"$set": {
        "clinical_groups": ["diabetes"], "primary_diagnosis": "Diabetes"}})
    db["patient_worklist"].update_many({"patient_id": {"$in": [A2, A3]}},
                                       {"$set": {"monitoring_status": "deteriorating"}})
    email = "cm@a.test" if "case_manager" in params else "ops@team.test"
    db["care_actions"].update_many({"patient_id": {"$in": [A2, A3]}},
                                   {"$set": {"assigned_case_manager_id": clocked["ids"]["cm@a.test"]}})
    client = as_user(main, clocked, email)

    plain = order(listed(client, **params))
    body = listed(client, monitored="true", **params)
    wanted = [p for p in plain if p in MONITORED]
    assert order(body) == wanted and body["total"] == len(wanted)

    for size in (1, 2):
        pages = []
        for page in range(1, 5):
            part = listed(client, monitored="true", page=page, limit=size, **params)
            assert part["total"] == len(wanted)
            pages += order(part)
        assert pages == wanted


def test_without_the_parameter_the_list_is_unchanged(main, clocked):
    ops = as_user(main, clocked, "ops@team.test")
    assert set(order(listed(ops))) == set(order(listed(ops, monitored="false"))) == set(DISCHARGED)


@pytest.mark.parametrize("email", ACCOUNTS)
def test_the_filter_keeps_to_the_accounts_own_patients(main, clocked, email):
    r = as_user(main, clocked, email).get("/api/patients", params={"limit": 100, "monitored": "true"})
    shown = {row["id"] for row in r.json().get("data", [])}
    assert shown == ACCOUNTS[email][3] & MONITORED


@pytest.mark.parametrize("email", ["admin@a.test", "claims@acme.test"])
def test_the_filter_leaves_reason_roles_on_the_overview_layer(main, clocked, email):
    client = as_user(main, clocked, email)
    body = listed(client, monitored="true")
    assert body["redacted"] is True and body["data"]
    assert all(not access.CLINICAL_FIELDS & row.keys() for row in body["data"])
    assert order(listed(client, monitored="true", group="diabetes")) == order(body)


# -------------------------------------------- each count matches its list
@pytest.fixture
def mixed(clocked):
    """Every trend status both inside and past the 30 days, for DR-A, the nurse
    and the insurer, plus a row from an older batch that must never count."""
    db = clocked["db"]
    nurse = clocked["ids"]["nurse@a.test"]
    for status in STATUSES:
        for name, day in (("in", ago(10)), ("past", ago(45))):
            pid = f"MX-{status}-{name}"
            db["patient_worklist"].insert_one({**patient_row(pid, LATEST, 70),
                                               "monitoring_status": status, "discharge_date": day})
            db["care_actions"].insert_one({"patient_id": pid, "hospital_id": "hosp-a", "insurer_id": "acme",
                                           "assigned_doctor_id": "DR-A", "assigned_nurse_ids": [nurse]})
    db["patient_worklist"].insert_one({**patient_row("MX-older", PRIOR, 70),
                                       "monitoring_status": "deteriorating", "discharge_date": ago(10)})
    db["care_actions"].insert_one({"patient_id": "MX-older", "hospital_id": "hosp-a", "insurer_id": "acme",
                                   "assigned_doctor_id": "DR-A", "assigned_nurse_ids": [nurse]})
    return clocked


ATTENTION = {"MX-action_required-in", "MX-deteriorating-in"}


@pytest.mark.parametrize("email", ["ops@team.test", "admin@a.test", "cm@a.test"])
def test_the_overview_tile_matches_the_list_it_links_to(main, mixed, email):
    client = as_user(main, mixed, email)
    body = listed(client, status="NeedsAttention")
    assert set(order(body)) == ATTENTION
    assert client.get("/api/overview").json()["needs_attention"] == body["total"] == 2


@pytest.mark.parametrize("email", ["doc.a@a.test", "nurse@a.test"])
def test_my_patients_matches_the_list_it_links_to(main, mixed, email):
    client = as_user(main, mixed, email)
    home = client.get("/api/my-patients").json()
    assert home["needs_attention"] == listed(client, status="NeedsAttention")["total"] == 2
    monitored = listed(client, monitored="true")["data"]
    wanted = {r["id"] for r in monitored
              if r["monitoring_status"] in worklist_summary.NEEDS_ATTENTION or r["risk_band"] == "High"}
    assert home["attention_total"] == len(wanted)
    assert {a["id"] for a in home["attention"]} <= wanted


def test_the_insurers_rising_count_matches_the_list(main, mixed):
    client = as_user(main, mixed, "claims@acme.test")
    home = client.get("/api/insurer/home").json()
    assert home["rising"] == listed(client, status="NeedsAttention")["total"] == 2


# ------------------------------------------------------- past the 30 days
def test_a_day_35_red_flag_leaves_the_count_but_keeps_its_status(main, clocked):
    rows = clocked["db"]["patient_worklist"]
    rows.update_many({"patient_id": A3}, {"$set": {"monitoring_status": "action_required",
                                                   "discharge_date": ago(35)}})
    ops = as_user(main, clocked, "ops@team.test")
    assert A3 not in order(listed(ops, status="NeedsAttention"))
    assert A3 not in order(listed(ops, monitored="true"))
    assert ops.get("/api/overview").json()["needs_attention"] == 0
    row = next(r for r in listed(ops)["data"] if r["id"] == A3)
    assert row["monitoring_status"] == "action_required"
    assert rows.find_one({"patient_id": A3, "batch_date": LATEST})["monitoring_status"] == "action_required"


def test_a_past_window_high_patient_is_counted_in_bands_but_not_listed(main, clocked):
    doctor = as_user(main, clocked, "doc.a@a.test")
    clocked["db"]["patient_worklist"].update_many(
        {"patient_id": {"$in": [A1, A2]}}, {"$set": {"current_band": "High"}})
    clocked["db"]["patient_worklist"].update_many({"patient_id": A2}, {"$set": {"discharge_date": ago(45)}})
    home = doctor.get("/api/my-patients").json()
    assert home["bands"]["High"] == 2 and home["total"] == 2
    assert [a["id"] for a in home["attention"]] == [A1] and home["attention_total"] == 1


# ------------------------------------------------------------------ chatbot
def test_the_chatbot_counts_what_the_list_shows(main, mixed):
    from api import chatbot_service
    db = mixed["db"]
    for email in ("ops@team.test", "admin@a.test", "claims@acme.test", "doc.a@a.test"):
        client = as_user(main, mixed, email)
        view = access.scoped(db, auth.effective(auth.users(db).find_one({"email": email})))
        for field, params in (("needs_attention", {"status": "NeedsAttention"}),
                              ("being_monitored", {"monitored": "true"})):
            filters = [{"field": field, "op": "eq", "value": "Yes"}]
            shown = listed(client, **params)["total"]
            assert chatbot_service._dispatch("count_patients", {"filters": filters}, view)["count"] == shown
            assert chatbot_service._dispatch("list_patients", {"filters": filters}, view)[
                "count_matching"] == shown
