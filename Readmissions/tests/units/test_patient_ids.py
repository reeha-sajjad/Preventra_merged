"""models/patient_ids.py: the dataset patients' ids are PT-<n> (MIMIC-<n> before the rename), every
reader accepts both, and the stable per-patient hashes are taken over the old spelling so a renamed
patient looks exactly as before."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

from models import discharge_baseline, monitoring_rules, patient_ids
from tests.units.test_isolation import main  # noqa: F401  - imports the service with a dead MONGO_URI

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import prepare_demo  # noqa: E402


def test_dataset_id_is_the_new_form():
    assert patient_ids.dataset_id(7) == "PT-7"
    assert patient_ids.dataset_id("7") == "PT-7"
    assert patient_ids.dataset_id(7.0) == "PT-7"


@pytest.mark.parametrize("pid, subject", [("PT-7", 7), ("MIMIC-7", 7), ("PT-12431768", 12431768)])
def test_either_form_names_a_subject(pid, subject):
    assert patient_ids.subject_of(pid) == subject
    assert patient_ids.is_dataset_id(pid)


@pytest.mark.parametrize("pid", ["MAN-AB12", "HA-P-1", 1101, "PT-", "MIMIC-", "PT-12a", "PT--1", "PT-1 ", "PT-٣",
                                 "pt-7", None])
def test_anything_else_is_not_a_dataset_id(pid):
    assert patient_ids.subject_of(pid) is None
    assert not patient_ids.is_dataset_id(pid)


def test_canonical_is_the_new_form_for_either_and_leaves_the_rest():
    assert patient_ids.canonical("MIMIC-7") == "PT-7"
    assert patient_ids.canonical("PT-7") == "PT-7"
    assert patient_ids.canonical("HA-P-1") == "HA-P-1"
    assert patient_ids.canonical(1101) == "1101"


def test_hash_key_is_the_old_spelling():
    assert patient_ids.hash_key("PT-7") == "MIMIC-7"
    assert patient_ids.hash_key("MIMIC-7") == "MIMIC-7"
    assert patient_ids.hash_key(1101) == "1101"
    assert patient_ids.hash_key("HA-P-1") == "HA-P-1"
    assert patient_ids.hash_key("PT-") == "PT-"


def test_the_mongo_pattern_matches_both_forms_only():
    for pid in ("PT-7", "MIMIC-7"):
        assert patient_ids.ANY_FORM.match(pid)
    for pid in ("PTX-7", "PT-7a", "XPT-7", "MIMIC-", "HA-P-1"):
        assert not patient_ids.ANY_FORM.match(pid)


def test_the_stable_hashes_do_not_move_with_the_rename():
    for week in (0, 3):
        assert monitoring_rules.variant_for("PT-5", week) == monitoring_rules.variant_for("MIMIC-5", week)
    # and they are the numbers the old spelling gave
    assert monitoring_rules.variant_for("PT-5", 3) == int(hashlib.md5(b"MIMIC-5|3").hexdigest()[:8], 16)
    for key in ("refill_status", "weight_gain"):
        assert monitoring_rules.source_for(key, "PT-5") == monitoring_rules.source_for(key, "MIMIC-5")
    assert (discharge_baseline.derive_baseline("PT-5", "heart_failure")
            == discharge_baseline.derive_baseline("MIMIC-5", "heart_failure"))
    assert prepare_demo._rank("PT-5") == prepare_demo._rank("MIMIC-5")
    assert prepare_demo._rank("PT-5", "x") == hashlib.sha256(b"x:MIMIC-5").hexdigest()
    assert prepare_demo._rank("HA-P-1") == hashlib.sha256(b"bulk:HA-P-1").hexdigest()


def test_the_worklist_driver_does_not_move_with_the_rename(main):  # noqa: F811
    row = {"driver_1": "Age", "driver_2": "Prior admissions", "driver_3": "Length of stay"}
    picks = [(main._worklist_driver(f"PT-{n}", row), main._worklist_driver(f"MIMIC-{n}", row)) for n in range(1, 40)]
    assert all(new == old for new, old in picks)
    assert len({new for new, _ in picks}) == 3           # all three drivers still get shown


def test_the_public_api_description_names_no_dataset(main):  # noqa: F811
    assert "mimic" not in json.dumps(main.app.openapi()).lower()
