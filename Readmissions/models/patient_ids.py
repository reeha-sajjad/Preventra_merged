"""
Patient ids of the built-in dataset patients.

They are "PT-<subject number>". They were "MIMIC-<n>" until scripts/rename_patient_ids.py
renamed what is stored. Code that builds an id uses `dataset_id`. Code that reads one uses
`subject_of`, `is_dataset_id` and `canonical`, which accept both forms, so a script behaves the
same before and after the rename.

`hash_key` is the string every per-patient stable hash is taken over. Those hashes were taken
over the old id, so a renamed patient hashes exactly as before and nothing on screen moves.
"""
from __future__ import annotations

import re

PREFIX = "PT-"
LEGACY_PREFIX = "MIMIC-"
# For a Mongo {"$regex": ...} filter: either form of a dataset patient's id.
MONGO_PATTERN = r"^(?:PT|MIMIC)-\d+$"
ANY_FORM = re.compile(MONGO_PATTERN)


def _split(pid) -> tuple:
    """(prefix, digits) of a dataset patient's id in either form, else (None, None)."""
    text = str(pid)
    for prefix in (PREFIX, LEGACY_PREFIX):
        if text.startswith(prefix):
            rest = text[len(prefix):]
            if rest and rest.isascii() and rest.isdigit():
                return prefix, rest
    return None, None


def dataset_id(subject_id) -> str:
    return f"{PREFIX}{int(subject_id)}"


def subject_of(pid):
    """The subject number of a dataset patient's id, in either form; None for any other id."""
    _, digits = _split(pid)
    return int(digits) if digits is not None else None


def is_dataset_id(pid) -> bool:
    return _split(pid)[0] is not None


def canonical(pid) -> str:
    """PT-<n> for either form of a dataset patient's id; any other id unchanged."""
    _, digits = _split(pid)
    return f"{PREFIX}{digits}" if digits is not None else str(pid)


def hash_key(pid) -> str:
    """The id as it was spelled when the stable hashes were fixed: MIMIC-<n> for a dataset patient."""
    prefix, digits = _split(pid)
    return f"{LEGACY_PREFIX}{digits}" if prefix == PREFIX else str(pid)
