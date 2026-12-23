#!/usr/bin/env python3
"""
Copy the merged app's three MongoDB databases (shared_identity, neuroshield,
glp1_analytics) from one server to another, and check the copy. Built for
moving off Atlas onto the MongoDB service in the Railway project: run once to
fill the new server while the app stays on Atlas, and again at switchover.

    .venv/bin/python scripts/copy_mongo.py                    # dry run: what would be copied
    .venv/bin/python scripts/copy_mongo.py --write            # copy into EMPTY target databases
    .venv/bin/python scripts/copy_mongo.py --write --replace  # drop the TARGET's copies first, then copy
    .venv/bin/python scripts/copy_mongo.py --verify           # read both sides, compare every collection
    ... --db shared_identity                                  # only this database (repeatable)

Addresses come from environment variables, never the command line: the source
from MONGO_URI (Readmissions/.env is loaded), the target from TARGET_MONGO_URI
(--source-env / --target-env name others). Only host names are printed.
The source is only read (listCollections, listIndexes, find, count, buildInfo).
Refuses a target under mongodb.net (Atlas) or on the source's own host, any
database but the three, and a target database that already holds collections
unless --replace, which drops that database on the TARGET only.
Documents travel as raw BSON, never decoded, so _id, types, dates, Decimal128,
UUIDs and binary subtypes arrive byte for byte; --verify hashes those bytes in
_id order on both sides. Collections whose rows the live app writes during the
copy will show as count/content mismatches - copy again for those.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import time
from urllib.parse import unquote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from bson.codec_options import CodecOptions
from bson.raw_bson import RawBSONDocument
from bson.son import SON
from dotenv import load_dotenv

from api.db_utils import get_mongo_client

DATABASES = ("shared_identity", "neuroshield", "glp1_analytics")
RAW = CodecOptions(document_class=RawBSONDocument)   # documents are never decoded
BATCH_DOCS = 1000
BATCH_BYTES = 4 * 1024 * 1024     # bounded by size too: GridFS chunks are up to 255 KB, and an
                                  # 8 MB insert on a slow uplink could outlast socketTimeoutMS (45 s)
COPYABLE_TYPES = ("collection", "view")
INDEX_DROP_KEYS = ("v", "ns")


class Refused(Exception):
    """A guard said no. Nothing was written."""


def hosts_of(uri: str) -> list:
    rest = uri.split("://", 1)[-1].split("?", 1)[0]
    rest = rest.rsplit("@", 1)[-1].split("/", 1)[0]
    return [h.strip().lower() for h in rest.split(",") if h.strip()]


def redact(text: str, *uris: str) -> str:
    for uri in uris:
        if not uri:
            continue
        text = text.replace(uri, "<uri>")
        rest = uri.split("://", 1)[-1].split("?", 1)[0]
        if "@" not in rest:
            continue
        userinfo = rest.rsplit("@", 1)[0]
        text = text.replace(userinfo, "<credentials>")
        password = userinfo.split(":", 1)[1] if ":" in userinfo else ""
        for secret in {password, unquote(password)}:
            if secret:
                text = text.replace(secret, "<password>")
    return text


def check_pair(source_uri: str, target_uri: str) -> None:
    src, tgt = hosts_of(source_uri), hosts_of(target_uri)
    if not tgt:
        raise Refused("  Refusing: no host in the target address.")
    if any("mongodb.net" in h for h in tgt):
        raise Refused("  Refusing: the target is an Atlas host (mongodb.net). Atlas is only ever the source.")
    if source_uri == target_uri or set(src) & set(tgt):
        raise Refused("  Refusing: source and target are the same server.")


def clean_index(spec) -> dict:
    return {k: v for k, v in spec.items() if k not in INDEX_DROP_KEYS}


def copyable_indexes(specs) -> list:
    """Every option survives (unique, sparse, TTL, partial, collation, text weights,
    2dsphere version, hidden); only v/ns go. _id_ and a clustered index come with the collection."""
    return [clean_index(s) for s in specs if s.get("name") != "_id_" and not s.get("clustered")]


def index_map(specs) -> dict:
    out = {}
    for s in specs:
        c = clean_index(s)
        c["key"] = list(c["key"].items())       # key order matters for a compound index
        out[c["name"]] = c
    return out


def create_command(info) -> SON:
    options = dict(info.get("options") or {})
    if isinstance(options.get("clusteredIndex"), dict):
        options["clusteredIndex"] = {k: v for k, v in options["clusteredIndex"].items() if k != "v"}
    return SON([("create", info["name"])] + list(options.items()))


def batches(docs, max_docs=BATCH_DOCS, max_bytes=BATCH_BYTES):
    batch, size = [], 0
    for doc in docs:
        n = len(doc.raw)
        if batch and (len(batch) >= max_docs or size + n > max_bytes):
            yield batch
            batch, size = [], 0
        batch.append(doc)
        size += n
    if batch:
        yield batch


def fingerprint(docs) -> tuple:
    h, n = hashlib.sha256(), 0
    for doc in docs:
        h.update(doc.raw)          # each raw document carries its own length, so the stream is unambiguous
        n += 1
    return n, h.hexdigest()


def major(version: str) -> int:
    try:
        return int(str(version).split(".", 1)[0])
    except ValueError:
        return -1


class ReadOnlySource:
    """Every way this script touches the source. Reads only: there is deliberately no
    method here that writes, so nothing further down can change the source by mistake."""

    def __init__(self, client):
        self._client = client

    def version(self) -> str:
        return str(self._client.server_info().get("version", "?"))       # buildInfo

    def collections(self, db: str) -> list:
        infos = self._client[db].list_collections()                       # listCollections
        return sorted((i for i in infos if not i["name"].startswith("system.")), key=lambda i: i["name"])

    def indexes(self, db: str, coll: str) -> list:
        return list(self._client[db][coll].list_indexes())               # listIndexes

    def estimated_count(self, db: str, coll: str) -> int:
        return self._client[db][coll].estimated_document_count()         # count (metadata)

    def raw_documents(self, db: str, coll: str):
        return ordered_raw(self._client[db], coll)                       # find


def ordered_raw(database, coll: str):
    """Every document as undecoded BSON, in _id order - the same call on both sides."""
    return database.get_collection(coll, codec_options=RAW).find({}, sort=[("_id", 1)], batch_size=BATCH_DOCS)


def kind(info) -> str:
    return info.get("type", "collection")


def dry_run(src, target, dbs) -> tuple:
    unsupported, occupied = [], []
    for db in dbs:
        infos = src.collections(db)
        total = 0
        print(f"\n  {db}: {len(infos)} collections/views on the source")
        for info in infos:
            name, t = info["name"], kind(info)
            if t not in COPYABLE_TYPES:
                unsupported.append(f"{db}.{name} ({t})")
                print(f"    UNSUPPORTED {name} ({t})")
                continue
            if t == "view":
                print(f"    view   {name:<42} on {info['options'].get('viewOn')}")
                continue
            n = src.estimated_count(db, name)
            total += n
            specs = src.indexes(db, name)
            opts = info.get("options") or {}
            notes = [k for k in ("validator", "collation", "capped", "clusteredIndex", "expireAfterSeconds") if k in opts]
            notes += [f"TTL index {s['name']}" for s in specs if "expireAfterSeconds" in s]
            print(f"    {name:<49} ~{n:>8} docs {len(specs):>3} indexes  {', '.join(notes)}")
        print(f"    total ~{total} documents")
        existing = [n for n in target[db].list_collection_names() if not n.startswith("system.")]
        if existing:
            occupied.append(db)
            print(f"  target {db}: already has {len(existing)} collections - writing needs --replace")
        else:
            print(f"  target {db}: empty")
    return unsupported, occupied


def copy_database(src, target, db: str) -> None:
    tgt = target[db]
    infos = src.collections(db)
    for info in [i for i in infos if kind(i) == "collection"]:
        name, started = info["name"], time.monotonic()
        tgt.command(create_command(info))
        coll, docs, size = tgt[name], 0, 0
        for batch in batches(src.raw_documents(db, name)):
            coll.insert_many(batch, ordered=True, bypass_document_validation=True)
            docs += len(batch)
            size += sum(len(d.raw) for d in batch)
        specs = copyable_indexes(src.indexes(db, name))
        if specs:                                   # after the data: one build, not one per insert
            tgt.command(SON([("createIndexes", name), ("indexes", specs)]))
        print(f"  copied {db}.{name:<45} {docs:>8} docs {size / 1e6:8.1f} MB "
              f"{len(specs):>3} indexes {time.monotonic() - started:6.1f}s")
    for info in [i for i in infos if kind(i) == "view"]:        # after the collections they read
        tgt.command(create_command(info))
        print(f"  view   {db}.{info['name']} on {info['options'].get('viewOn')}")


def verify(src, target, dbs) -> bool:
    ok = True
    for db in dbs:
        tgt = target[db]
        s_infos = {i["name"]: i for i in src.collections(db)}
        t_infos = {i["name"]: i for i in tgt.list_collections() if not i["name"].startswith("system.")}
        s_total = t_total = 0
        for name in sorted(set(s_infos) | set(t_infos)):
            s, t = s_infos.get(name), t_infos.get(name)
            problems, shown = [], ""
            if t is None:
                problems.append("missing on target")
            elif s is None:
                problems.append("only on target")
            else:
                if kind(s) != kind(t):
                    problems.append(f"type {kind(s)} vs {kind(t)}")
                if (s.get("options") or {}) != (t.get("options") or {}):
                    problems.append("collection options differ")
                if kind(s) == "collection":
                    if index_map(src.indexes(db, name)) != index_map(tgt[name].list_indexes()):
                        problems.append("indexes differ")
                    sn, sh = fingerprint(src.raw_documents(db, name))
                    tn, th = fingerprint(ordered_raw(tgt, name))
                    s_total, t_total = s_total + sn, t_total + tn
                    shown = f"{sn:>8} docs  {sh[:12]}"
                    if sn != tn:
                        problems.append(f"count {sn} on source vs {tn} on target")
                    elif sh != th:
                        problems.append("content differs")
                else:
                    shown = f"{'view':>13}"
            ok = ok and not problems
            print(f"  {'ok  ' if not problems else 'FAIL'} {db}.{name:<45} {shown}  {'; '.join(problems)}")
        print(f"  {db}: {s_total} documents on the source, {t_total} on the target\n")
    print("  PASS: every collection matches." if ok else "  FAIL: see the FAIL lines above.")
    return ok


def run(a, dbs, source_uri, target_uri) -> int:
    source_client, target = get_mongo_client(source_uri), get_mongo_client(target_uri)
    try:
        src = ReadOnlySource(source_client)
        hello = target.admin.command("hello")
        set_name = str(hello.get("setName") or "")
        if set_name.startswith("atlas-"):
            raise Refused("  Refusing: the target answers as an Atlas replica set.")
        s_ver, t_ver = src.version(), str(target.server_info().get("version", "?"))
        print(f"  source : {', '.join(hosts_of(source_uri))}   MongoDB {s_ver}")
        print(f"  target : {', '.join(hosts_of(target_uri))}   MongoDB {t_ver}   "
              f"{'replica set ' + set_name if set_name else 'standalone'}")
        print(f"  databases: {', '.join(dbs)}")
        if a.verify:
            return 0 if verify(src, target, dbs) else 1
        unsupported, occupied = dry_run(src, target, dbs)
        if not a.write:
            print("\n  Dry run: nothing written. --write copies.")
            return 0
        if major(t_ver) < major(s_ver):
            raise Refused(f"  Refusing: target MongoDB {t_ver} is older than the source's {s_ver}.")
        if unsupported:
            raise Refused("  Refusing: cannot copy " + ", ".join(unsupported) + ". Nothing written.")
        if occupied and not a.replace:
            raise Refused("  Refusing: the target already has " + ", ".join(occupied)
                          + ". Nothing written. --replace drops those on the TARGET first.")
        for db in dbs:
            if db not in DATABASES:
                raise Refused(f"  Refusing: {db} is not one of {DATABASES}.")
            if db in occupied:
                print(f"\n  dropping {db} on the target ({', '.join(hosts_of(target_uri))})")
                target.drop_database(db)
            print(f"\n  copying {db}")
            copy_database(src, target, db)
        print("\n  Copy finished. Run --verify next.")
        return 0
    finally:
        source_client.close()
        target.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Copy the app's MongoDB databases to another server, and check the copy.")
    ap.add_argument("--source-env", default="MONGO_URI", help="name of the variable holding the source address")
    ap.add_argument("--target-env", default="TARGET_MONGO_URI", help="name of the variable holding the target address")
    ap.add_argument("--db", action="append", choices=DATABASES, help="only this database (repeatable); default all three")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="copy (without it: dry run)")
    mode.add_argument("--verify", action="store_true", help="read both sides and compare every collection")
    ap.add_argument("--replace", action="store_true", help="with --write: drop a target database that already has data")
    a = ap.parse_args(argv)
    if a.replace and not a.write:
        ap.error("--replace only goes with --write")
    dbs = list(dict.fromkeys(a.db or DATABASES))

    load_dotenv(os.path.join(ROOT, ".env"))
    source_uri = os.environ.get(a.source_env, "").strip()
    target_uri = os.environ.get(a.target_env, "").strip()
    for var, value in ((a.source_env, source_uri), (a.target_env, target_uri)):
        if not value:
            print(f"  {var} is not set. Nothing done.")
            return 1
    try:
        check_pair(source_uri, target_uri)
        return run(a, dbs, source_uri, target_uri)
    except Refused as exc:
        print(exc)
        return 1
    except Exception as exc:                  # never let a driver message carry the password out
        print("  Stopped: " + redact(f"{type(exc).__name__}: {exc}", source_uri, target_uri))
        return 1


if __name__ == "__main__":
    sys.exit(main())
