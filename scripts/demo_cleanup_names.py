"""
Demo clean-up for Riverside General Hospital: professional names and emails.

    GLP1/Backend/.venv/bin/python scripts/demo_cleanup_names.py            # PREVIEW only, changes nothing
    GLP1/Backend/.venv/bin/python scripts/demo_cleanup_names.py --apply    # make the changes
    add --also-emails to ALSO give the test accounts the new emails in TEST_ACCOUNTS (changes their logins)

Run from the Preventra_merged folder. It reads the database address from GLP1/Backend/.env itself and
never prints it. Passwords are NOT changed: everyone signs in with their new email and their old password.

What it changes (by default NAMES ONLY - every email, and so every login, stays exactly as it is)
  1. The test accounts get a proper name (TEST_ACCOUNTS below); with --also-emails, their new email too.
  2. Names (NAME_CHANGES below), e.g. Karen Ellis -> Victoria Ellis.
  Accounts keep their id, so everything they have done (follow-ups, notes, assignments) stays linked to them.
  Old copies of a changed name or email inside GLP-1 records (follow-up history, billing flags, insurer
  alerts...) are updated too, so the screens agree. It does NOT touch: passwords, any access or audit log
  (rewriting an audit trail is not allowed), or the Readmissions database (unless --include-readmissions).
"""
import re
import sys
from pathlib import Path

from pymongo import MongoClient

OLD_DOMAIN, NEW_DOMAIN = "@your-hospital-name.test", "@riversidegeneral.test"
HOSPITAL_NAME = "Riverside General Hospital"

# old email -> (new name, new email). Edit freely before --apply.
TEST_ACCOUNTS = {
    "123@123.com":          ("Rachel Morgan",     "admin@riversidegeneral.test"),
    "hospadmin@test.com":   ("Andrew Collins",    "admin.collins@riversidegeneral.test"),
    "casemanager@test.com": ("Natalie Hughes",    "casemanager.hughes@riversidegeneral.test"),
    "doctor@test.com":      ("Dr Daniel Foster",  "doctor.foster@riversidegeneral.test"),
    "doctor@doc.com":       ("Dr Robert Hayes",   "doctor.hayes@riversidegeneral.test"),
    "4567@4567.com":        ("Thomas Reed",       "patient.reed@riversidegeneral.test"),
}
# old name (as typed anywhere) -> new name
NAME_CHANGES = {
    "Karen Ellis": "Victoria Ellis",
    # The preview lists every name at the hospital. Add others here if they should change, for example:
    # "Sara Malik": "Sarah Mitchell",
}

APPLY = "--apply" in sys.argv
WITH_RM = "--include-readmissions" in sys.argv
EMAILS = "--also-emails" in sys.argv


def env(path, key, default=None):
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if line.startswith(f"{key}="):
            v = line.split("=", 1)[1].strip()
            return v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"" else v
    return default


ENV = "GLP1/Backend/.env"
client = MongoClient(env(ENV, "MONGODB_URI"), serverSelectionTimeoutMS=30000)
ident = client[env(ENV, "SHARED_IDENTITY_DB_NAME", "shared_identity")]
glp1 = client[env(ENV, "MONGODB_DB_NAME", "glp1_analytics")]
users = ident["users"]

hosp = ident["hospitals"].find_one({"name": HOSPITAL_NAME})
if not hosp:
    sys.exit(f"No hospital called {HOSPITAL_NAME!r} found - nothing changed.")
hid = hosp["_id"]

# ------------------------------------------------------------------ plan the account changes
plan = {}                                    # _id -> {"email":..., "name":...} (only fields that change)
replace = {}                                 # old string -> new string, for copies inside other records
for u in users.find({"$or": [{"hospital_id": hid}, {"email": {"$in": list(TEST_ACCOUNTS)}}]}):
    old_e, old_n = u.get("email", ""), u.get("name", "") or ""
    new_e, new_n = old_e, old_n
    if old_e in TEST_ACCOUNTS:
        new_n = TEST_ACCOUNTS[old_e][0]
        if EMAILS:
            new_e = TEST_ACCOUNTS[old_e][1]
    for a, b in NAME_CHANGES.items():
        new_n = new_n.replace(a, b)
    ch = {}
    if new_e != old_e: ch["email"] = new_e; replace[old_e] = new_e
    if new_n != old_n: ch["name"] = new_n; replace[old_n] = new_n if old_n else None
    if ch: plan[u["_id"]] = (u, ch)
replace = {a: b for a, b in replace.items() if a and b}
for a, b in NAME_CHANGES.items():
    replace.setdefault(a, b)

print(f"\n{HOSPITAL_NAME}: accounts now")
for u in users.find({"hospital_id": hid}).sort("role", 1):
    print(f"  {u.get('role',''):<15} {u.get('name','') or '-':<28} {u.get('email','')}")

print(f"\nPlanned account changes ({len(plan)}):")
taken = {u["email"] for u in users.find({}, {"email": 1})}
clash = False
for _id, (u, ch) in plan.items():
    e = ch.get("email")
    if e and e in taken and e != u["email"]:
        clash = True; print(f"  !! {e} is already used by another account")
    print(f"  {u.get('email'):<45} -> {e or u.get('email'):<45} name: {(u.get('name') or '-')!s} -> {ch.get('name', u.get('name') or '-')}")
if clash:
    sys.exit("\nStopped: an email clash. Change TEST_ACCOUNTS and run again. Nothing changed.")


# ------------------------------------------------------------------ copies of names/emails inside other records
def swap(v):
    if isinstance(v, str):
        s = v
        for a, b in replace.items():
            s = s.replace(a, b)
        return s, s != v
    if isinstance(v, list):
        out, ch = [], False
        for x in v:
            y, c = swap(x); out.append(y); ch |= c
        return out, ch
    if isinstance(v, dict):
        out, ch = {}, False
        for k, x in v.items():
            y, c = swap(x); out[k] = y; ch |= c
        return out, ch
    return v, False


SKIP = re.compile(r"(access|audit|log|users$)", re.I)       # never rewrite audit trails; users handled above
dbs = [glp1, ident] + ([client[env("Readmissions/.env", "MONGO_DB", "neuroshield")]] if WITH_RM else [])
pending = []
print("\nOther records that mention a changed name or email:")
for db in dbs:
    for coll in db.list_collection_names():
        if SKIP.search(coll):
            continue
        n = 0
        for doc in db[coll].find({}):
            new, ch = swap({k: v for k, v in doc.items() if k != "_id"})
            if ch:
                n += 1; pending.append((db[coll], doc["_id"], new))
        if n:
            print(f"  {db.name}.{coll}: {n} record(s)")

if not APPLY:
    print("\nPREVIEW ONLY - nothing was changed. Check the lists above, then run again with --apply.\n")
    sys.exit()

for _id, (u, ch) in plan.items():
    users.update_one({"_id": _id}, {"$set": ch})
for coll, _id, new in pending:
    coll.update_one({"_id": _id}, {"$set": new})
print(f"\nDone: {len(plan)} account(s) and {len(pending)} other record(s) updated.")
print("New sign-in emails (passwords unchanged):")
for _id, (u, ch) in plan.items():
    if "email" in ch:
        print(f"  {u['email']:<45} -> {ch['email']}")
