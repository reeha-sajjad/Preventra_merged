#!/usr/bin/env python3
"""
Rename the dataset patients' ids in the stored data: MIMIC-<n> -> PT-<n>.

The app builds new ids as PT-<n> (models/patient_ids.py) and reads both forms. This rewrites
what is already stored, in every collection of the two databases that hold patient ids:

    MONGO_DB (neuroshield)   patient_worklist, risk_registry, weekly_monitoring, care_actions,
                             clinical_alerts, notifications, alerts, checkins, followups
                             (incl. active_patient), discharge_plans, readmission_outcomes,
                             patient_medicines, medicines_given, model_inputs, rescore_log,
                             risk_watch_seen, caretaker_seen, insurer_*, executive_summary,
                             care_team_history, demo_prep (incl. the nested set_aside[],
                             alerts_aside[], rows_before[], weeks_before[]), the
                             mimic_calendar and mimic_calendar_journal collections,
                             studio_jobs, studio_models
    shared_identity          access_log (the Readmissions rows; GLP-1 rows hold GLP-1 ids and
                             cannot match), emergency_access

Every string value that is exactly an id is renamed, as is an id inside a longer text ("Patient
MIMIC-12 missed week 2"), a key that holds an id, and a string _id (that document is copied under
the new _id, then the old one is deleted). Nothing else changes: ids of other patients (MAN-AB12,
HA-P-1, 1101), dates, numbers, the values listed in INTERNAL, and anything in GridFS. Two
visible texts are replaced too: the built-in model's old name in Model Studio records, and the
medicine loader's name. The date shift's journal and marker are rewritten so that
scripts/shift_mimic_dates.py --undo still lines up. Whatever else still mentions MIMIC is listed
under "review" and left alone.

    .venv/bin/python scripts/rename_patient_ids.py                 # what it would do
    .venv/bin/python scripts/rename_patient_ids.py --yes           # do it
    .venv/bin/python scripts/rename_patient_ids.py --undo --yes    # put the old ids back
    .venv/bin/python scripts/rename_patient_ids.py --check-glp1    # read-only: any old id in GLP-1's database?

A record of the rename (`id_renames` in MONGO_DB) is written before the first change and says
which subjects were renamed: --undo puts back those and only those (a hospital's own PT-99
stays), and a run that stopped part-way finishes when run again. It refuses, and writes nothing,
when a PT-<n> already exists for a patient that would become PT-<n>.

Run order, once, from either repo (the standalone Readmissions repo and this one share the
database):
  1. Take an Atlas snapshot.
  2. Deploy BOTH the monorepo and the standalone app (both must read either form).
  3. Preview (no flag) and read it.
  4. Run with --yes in a quiet window.
  5. Run it again: it must find nothing.
  6. Then scripts/prepare_demo.py.
Links and bookmarks that carry an old id stop working.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
from pymongo import UpdateOne
from pymongo.errors import BulkWriteError, DuplicateKeyError

from api import auth
from api.db_utils import get_db_name, get_mongo_client
from models import patient_ids

OLD, NEW = patient_ids.LEGACY_PREFIX, patient_ids.PREFIX
ID_EXACT = re.compile(rf"^{re.escape(OLD)}(\d+)$", re.ASCII)
ID_TEXT = re.compile(rf"\b{re.escape(OLD)}(\d+)(?!\d)", re.ASCII)
NEW_EXACT = re.compile(rf"^{re.escape(NEW)}(\d+)$", re.ASCII)
NEW_TEXT = re.compile(rf"\b{re.escape(NEW)}(\d+)(?!\d)", re.ASCII)

RECORD = "id_renames"                     # in MONGO_DB: what was renamed, so --undo and a resume know
RECORD_ID = "dataset-prefix"
# The built-in model's old name, replaced inside texts (old Studio jobs and models quote it).
MODEL_NAME = ("Preventra Phase 1 (MIMIC-IV)", "Preventra Phase 1 discharge model")
TEXT_VALUES = {"mimic loader": "hospital orders loader"}      # whole-string values only
# Internal names: never changed, reported as "left as is".
INTERNAL = {"mimic", "mimic_matrix", "builtin-mimic-phase1", "mimic-hgb-calibrated-v1"}
# Collections whose MIMIC text is internal bookkeeping: rewritten, but never listed under "review".
REVIEW_SKIP = {"mimic_calendar", "mimic_calendar_journal", RECORD}
MIMIC_WORD = re.compile("mimic", re.I)
BATCH = 500
SAMPLES = 3


class KeyCollision(Exception):
    """Renaming a key would land on one the same dict already has: a value would be lost."""


class _Mapper:
    """Which ids change, and to what. Forward: every MIMIC-<n>. Undo: PT-<n> only for a subject
    the rename record lists."""

    def __init__(self, undo: bool = False, subjects=()):
        self.undo = undo
        self.subjects = {int(s) for s in subjects}
        self.marker = NEW if undo else OLD
        self._exact = NEW_EXACT if undo else ID_EXACT
        self._text = NEW_TEXT if undo else ID_TEXT
        self._to = OLD if undo else NEW

    def _ok(self, digits: str) -> bool:
        return not self.undo or int(digits) in self.subjects

    def exact(self, text: str):
        """(new text, digits) when the whole string is an id this run changes."""
        m = self._exact.match(text)
        return (self._to + m.group(1), m.group(1)) if m and self._ok(m.group(1)) else None

    def text(self, text: str) -> tuple:
        """(text with every such id replaced, [digits replaced])."""
        found = []

        def swap(m):
            if self._ok(m.group(1)):
                found.append(m.group(1))
                return self._to + m.group(1)
            return m.group(0)

        return self._text.sub(swap, text), found


def _note(text: str, path: str, notes: list, renamed: bool) -> None:
    """What a string, as it is after the rewrite, tells the report. A PT-<n> value counts as
    already there only when this run did not just make it."""
    if text in INTERNAL:
        notes.append(("left", path, text))
    elif MIMIC_WORD.search(text):
        notes.append(("review", path, text))
    if not renamed and "PT-" in text:
        m = NEW_EXACT.match(text)
        if m:
            notes.append(("pt", path, int(m.group(1))))


def _rewrite_str(text: str, mapper: _Mapper, path: str, notes) -> tuple:
    hits = []
    if mapper.marker in text or (not mapper.undo and text in TEXT_VALUES):
        found = mapper.exact(text)
        if found:
            text = found[0]
            hits.append((path, "id", found[1]))
        else:
            text, digits = mapper.text(text)
            hits += [(path, "text", d) for d in digits]
            if not mapper.undo:
                if MODEL_NAME[0] in text:
                    text = text.replace(MODEL_NAME[0], MODEL_NAME[1])
                    hits.append((path, "model name", None))
                if text in TEXT_VALUES:
                    text = TEXT_VALUES[text]
                    hits.append((path, "loader name", None))
    if notes is not None:
        _note(text, path, notes, bool(hits))
    return text, hits


def _same(a, b) -> bool:
    """a == b, except that a NaN equals a NaN (anywhere inside)."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, float) and isinstance(b, float) and a != a and b != b:
        return True
    return a == b


def _rename_key(key, mapper: _Mapper, path: str) -> tuple:
    """(key, hits) with an id inside a dict key replaced."""
    if isinstance(key, str) and mapper.marker in key:
        new, digits = mapper.text(key)
        if digits:
            return new, [(f"{path}.<id>" if path else "<id>", "key", d) for d in digits]
    return key, []


def _child(path: str, key) -> str:
    return f"{path}.{key}" if path else str(key)


def _rewrite(value, mapper: _Mapper, path: str = "", notes=None) -> tuple:
    """(new value, hits). A hit is (path, kind, digits) with kind "id" (the whole string),
    "text" (inside one), "key", "model name" or "loader name". The value comes back as it was
    when nothing changed. Everything but strings, dicts and lists (dates, ObjectIds, numbers, NaN)
    is left alone. `notes`, when given, collects what the report needs from the strings left."""
    if isinstance(value, str):
        return _rewrite_str(value, mapper, path, notes)
    if isinstance(value, dict):
        out, hits = {}, []
        for key, item in value.items():
            new_key, key_hits = _rename_key(key, mapper, path)
            if new_key != key and (new_key in value or new_key in out):
                raise KeyCollision(f"{path or '<document>'}: the key {key!r} would become {new_key!r}, "
                                   "which is already there")
            new_item, item_hits = _rewrite(item, mapper, _child(path, "<id>" if key_hits else key), notes)
            hits += key_hits + item_hits
            out[new_key] = new_item
        return (out, hits) if hits else (value, hits)
    if isinstance(value, list):
        out, hits = [], []
        for item in value:
            new_item, item_hits = _rewrite(item, mapper, f"{path}[]", notes)
            hits += item_hits
            out.append(new_item)
        return (out, hits) if hits else (value, hits)
    return value, []


def _rewrite_doc(doc: dict, mapper: _Mapper, notes=None) -> tuple:
    """(new document, hits, $set, $unset, moved): the top-level changes to make in place, and
    whether the _id itself changes (the document then has to be copied under the new _id)."""
    out, hits, sets, unsets, moved = {}, [], {}, {}, False
    for key, value in doc.items():
        new_key, key_hits = _rename_key(key, mapper, "")
        if new_key != key and (new_key in doc or new_key in out):
            raise KeyCollision(f"the key {key!r} would become {new_key!r}, which is already there")
        new_value, value_hits = _rewrite(value, mapper, "<id>" if key_hits else str(key), notes)
        out[new_key] = new_value
        if not (key_hits or value_hits):
            continue
        hits += key_hits + value_hits
        if key == "_id":
            moved = True
            continue
        sets[new_key] = new_value
        if new_key != key:
            unsets[key] = ""
    return out, hits, sets, unsets, moved


def _collection_names(database) -> list:
    """The real collections of a database, in name order: not its views or time-series buckets."""
    try:
        return sorted(database.list_collection_names(filter={"type": "collection"}))
    except NotImplementedError:                       # mongomock: no filter on type, and no views
        return sorted(database.list_collection_names())


def _collections(db, identity):
    """(database name, collection) for every collection that is read or rewritten, in name order."""
    for database in (db, identity):
        for name in _collection_names(database):
            if name.startswith("system.") or name.endswith((".files", ".chunks")):
                continue
            if database is db and name == RECORD:
                continue
            yield database.name, database[name]


def _record(db):
    return db[RECORD].find_one({"_id": RECORD_ID})


# ------------------------------------------------------------ the plan (reads only)
def plan(db, identity, undo: bool = False) -> dict:
    """What a run would change, and what stops it. Reads only."""
    record = _record(db)
    rep = {"undo": undo, "no_record": undo and not record, "fields": Counter(), "docs": Counter(),
           "id_moves": Counter(), "subjects": set(), "left": Counter(), "review": {}, "pt_prefix": 0,
           "mimic_prefix": [], "conflicts": []}
    if rep["no_record"]:
        return rep
    mapper = _Mapper(True, record.get("subjects") or []) if undo else _Mapper()
    pt_seen = {}
    for label, coll in _collections(db, identity):
        for doc in coll.find({}):
            notes = [] if not undo else None
            try:
                new, hits, _, _, moved = _rewrite_doc(doc, mapper, notes)
            except KeyCollision as why:
                rep["conflicts"].append(f"{label}.{coll.name} {doc['_id']!r}: {why}")
                continue
            for kind, path, what in notes or ():
                if kind == "left":
                    rep["left"][(label, coll.name, path, what)] += 1
                elif kind == "review" and coll.name not in REVIEW_SKIP:
                    entry = rep["review"].setdefault((label, coll.name, path), {"count": 0, "samples": []})
                    entry["count"] += 1
                    if len(entry["samples"]) < SAMPLES and len(what) <= 80 and what not in entry["samples"]:
                        entry["samples"].append(what)
                elif kind == "pt":
                    pt_seen.setdefault(what, (label, coll.name, path))
            if not hits:
                continue
            rep["docs"][(label, coll.name)] += 1
            for path, kind, digits in hits:
                rep["fields"][(label, coll.name, path, kind)] += 1
                if digits is not None:
                    rep["subjects"].add(int(digits))
            if moved:
                rep["id_moves"][(label, coll.name)] += 1
                if not undo:
                    other = coll.find_one({"_id": new["_id"]})
                    if other is not None and not _same(other, new):
                        rep["conflicts"].append(f"{label}.{coll.name}: the document {new['_id']!r} already exists "
                                                f"and differs from {doc['_id']!r} renamed")
    if not undo:
        recorded = {int(s) for s in (record or {}).get("subjects") or []}
        for subject in sorted(set(pt_seen) & rep["subjects"] - recorded):
            label, name, path = pt_seen[subject]
            rep["conflicts"].append(f"{NEW}{subject} already exists ({label}.{name}.{path}) and "
                                    f"{OLD}{subject} would become the same id")
    for name in ("ingest_clients", "ingest_mappings"):
        for doc in db[name].find({"patient_prefix": {"$exists": True}}, {"patient_prefix": 1, "hospital_id": 1}):
            prefix = str(doc.get("patient_prefix") or "").strip().upper()
            if prefix == NEW.rstrip("-"):
                rep["pt_prefix"] += 1
            elif prefix == OLD.rstrip("-"):
                hospital = doc.get("hospital_id") or doc["_id"]       # a mapping is keyed by its hospital
                if hospital not in rep["mimic_prefix"]:
                    rep["mimic_prefix"].append(hospital)
    if not undo:
        for hospital in rep["mimic_prefix"]:
            rep["conflicts"].append(
                f"hospital {hospital!r} sends patients under the ingest prefix {OLD.rstrip('-')}, so its ids "
                f"({OLD}<id>) would be renamed as dataset patients; give it another prefix first")
    return rep


# ------------------------------------------------------------ writing
def _move(coll, old_id, new_doc: dict) -> None:
    """Copy a document under its new _id, then delete the old one. Only the delete when an
    identical new document is already there (the leftover of a run that stopped part-way)."""
    other = coll.find_one({"_id": new_doc["_id"]})
    if other is None:
        coll.insert_one(new_doc)
    elif not _same(other, new_doc):
        raise DuplicateKeyError(f"{new_doc['_id']!r} already exists in {coll.name} and differs")
    coll.delete_one({"_id": old_id})


def _apply(db, identity, mapper: _Mapper) -> list:
    """Rewrite every collection in place; [(database, collection, documents changed)]."""
    done = []
    for label, coll in _collections(db, identity):
        ops, moves, changed = [], [], 0
        for doc in coll.find({}):
            new, hits, sets, unsets, moved = _rewrite_doc(doc, mapper)
            if not hits:
                continue
            changed += 1
            if moved:
                moves.append((doc["_id"], new))
                continue
            update = {}
            if sets:
                update["$set"] = sets
            if unsets:
                update["$unset"] = unsets
            ops.append(UpdateOne({"_id": doc["_id"]}, update))
            if len(ops) >= BATCH:
                coll.bulk_write(ops, ordered=False)
                ops = []
        if ops:
            coll.bulk_write(ops, ordered=False)
        for old_id, new_doc in moves:
            _move(coll, old_id, new_doc)
        if changed:
            done.append((label, coll.name, changed))
    return done


def run(db, identity, write: bool = False, undo: bool = False) -> dict:
    """plan(), and with `write` the rename itself. The report says whether it was refused
    (a conflict: nothing written), whether it stopped on an error, and what was written."""
    rep = plan(db, identity, undo)
    rep.update(refused=bool(rep["conflicts"]), error=None, written=None)
    if rep["refused"] or rep["no_record"] or not write:
        return rep
    now = datetime.now(timezone.utc)
    record = _record(db)
    if not undo and not rep["docs"]:
        if record and not record.get("finished_at"):
            db[RECORD].update_one({"_id": RECORD_ID}, {"$set": {"finished_at": now}})
        rep["written"] = []
        return rep
    if undo:
        mapper = _Mapper(True, record.get("subjects") or [])
    else:
        mapper = _Mapper()
        subjects = sorted(rep["subjects"] | {int(s) for s in (record or {}).get("subjects") or []})
        db[RECORD].update_one(
            {"_id": RECORD_ID},
            {"$set": {"from": OLD, "to": NEW, "subjects": subjects},
             "$setOnInsert": {"started_at": now}, "$inc": {"runs": 1}, "$unset": {"finished_at": ""}},
            upsert=True)
    try:
        rep["written"] = _apply(db, identity, mapper)
    except (BulkWriteError, DuplicateKeyError, KeyCollision) as stop:
        rep["error"] = str(stop)[:300]
        return rep
    if undo:
        db[RECORD].delete_one({"_id": RECORD_ID})
    else:
        db[RECORD].update_one({"_id": RECORD_ID}, {"$set": {
            "finished_at": datetime.now(timezone.utc),
            "counts": [{"database": d, "collection": c, "documents": n} for d, c, n in rep["written"]]}})
    return rep


def check_glp1(client, name: str) -> Counter:
    """{(collection, path): count} of old-form ids in GLP-1's database. Reads only."""
    found = Counter()
    mapper = _Mapper()
    database = client[name]
    for coll_name in _collection_names(database):
        if coll_name.startswith("system.") or coll_name.endswith((".files", ".chunks")):
            continue
        for doc in database[coll_name].find({}):
            try:
                hits = _rewrite_doc(doc, mapper)[1]
            except KeyCollision:
                found[(coll_name, "<key collision>")] += 1
                continue
            for path, _, _ in hits:
                found[(coll_name, path)] += 1
    return found


# ------------------------------------------------------------ the text
def describe(rep: dict, write: bool) -> list:
    tag = "" if write else "[dry run] "
    src, dst = (NEW, OLD) if rep["undo"] else (OLD, NEW)
    lines = [f"{tag}{len(rep['subjects']):,} patient ids {src}<n> -> {dst}<n>"]
    if rep["fields"]:
        lines.append("")
    for (database, coll, path, kind), n in sorted(rep["fields"].items()):
        lines.append(f"  {database}.{coll}.{path} ({kind})  {n:,}")
    if rep["id_moves"]:
        lines.append("")
        lines.append("  documents whose _id holds an id (copied under the new _id, the old one deleted):")
        for (database, coll), n in sorted(rep["id_moves"].items()):
            lines.append(f"    {database}.{coll}  {n:,}")
    if rep["left"]:
        lines.append("")
        lines.append("  left as is (internal values):")
        for (database, coll, path, value), n in sorted(rep["left"].items()):
            lines.append(f"    {database}.{coll}.{path} = {value!r}  {n:,}")
    if rep["review"]:
        lines.append("")
        lines.append("  other text mentioning MIMIC - review:")
        for (database, coll, path), entry in sorted(rep["review"].items()):
            samples = "; ".join(repr(s) for s in entry["samples"])
            lines.append(f"    {database}.{coll}.{path}  {entry['count']:,}  e.g. {samples}")
    for hospital in rep["mimic_prefix"]:
        lines.append("")
        lines.append(f"  PROBLEM: hospital {hospital!r} uses the ingest prefix {OLD.rstrip('-')}; its patients' ids "
                     "look like dataset ids and would be renamed. It must be given another prefix first.")
    if rep["pt_prefix"]:
        lines.append("")
        lines.append(f"  WARNING: {rep['pt_prefix']} hospital ingest record(s) use the patient prefix PT; their "
                     "patients' ids would be mistaken for the dataset patients'. Give that hospital another prefix.")
    return lines


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n\n")[0])
    ap.add_argument("--yes", action="store_true", help="write; without it, only show what would change")
    ap.add_argument("--undo", action="store_true", help="put the old ids back")
    ap.add_argument("--check-glp1", action="store_true",
                    help="read-only: look for old-form ids in the GLP-1 database; nothing else runs")
    a = ap.parse_args()
    if a.check_glp1 and (a.yes or a.undo):
        ap.error("--check-glp1 only reads; use it on its own")
    load_dotenv()
    name = get_db_name()
    not_ours = {os.environ.get("SHARED_IDENTITY_DB", "shared_identity"), "shared_identity", "glp1_analytics",
                os.environ.get("GLP1_DB")} - {None, ""}
    if name in not_ours:
        print(f"{name} is not the product database; nothing was touched")
        sys.exit(1)
    client = get_mongo_client(os.environ.get("MONGO_URI", "mongodb://localhost:27017"))
    db, identity = client[name], client[auth.IDENTITY_DB]
    print(f"database: {name} and {auth.IDENTITY_DB}")
    if a.check_glp1:
        glp1 = os.environ.get("GLP1_DB", "glp1_analytics")
        found = check_glp1(client, glp1)
        print(f"{glp1}: " + ("no old-form ids found" if not found else f"{sum(found.values()):,} old-form ids"))
        for (coll, path), n in sorted(found.items()):
            print(f"  {coll}.{path}  {n:,}")
        return
    rep = run(db, identity, write=a.yes, undo=a.undo)
    if rep["no_record"]:
        print("\n  Nothing to put back: no rename on record.")
        return
    print()
    for line in describe(rep, a.yes):
        print(f"  {line}" if line else "")
    if rep["refused"]:
        print(f"\n  REFUSED - nothing was written. {len(rep['conflicts'])} conflict(s):")
        for why in rep["conflicts"][:20]:
            print(f"    {why}")
        sys.exit(2)
    if rep["error"]:
        print(f"\n  STOPPED on an error: {rep['error']}")
        print("  Run it again to finish (nothing is changed twice), or --undo --yes to put the ids back.")
        sys.exit(1)
    if not a.yes:
        print("\n  Dry run: nothing written. Add --yes to write.")
    elif a.undo:
        print("\n  Done. The old ids are back.")
    else:
        print("\n  Done. Run it again: it should find nothing. Links and bookmarks with old ids stop working.")


if __name__ == "__main__":
    main()
