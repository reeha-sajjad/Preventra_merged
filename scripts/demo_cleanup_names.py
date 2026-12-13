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
  3. Any other account at the hospital whose name is still a filler ("Demo Patient 3", "Demo Caretaker",
     "Test", "Doc", an empty name...) gets a made-up English name from NAME_POOLS below, one not
     already used at the hospital. Pharmacy and insurer accounts keep their organisation's name.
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
    "caretaker@demo.test":  ("Claire Matthews",   "caretaker.matthews@riversidegeneral.test"),
}
# old name (as typed anywhere) -> new name
NAME_CHANGES = {
    "Karen Ellis": "Victoria Ellis",
    # The GLP-1 case manager seed (GLP1/Backend/scripts/seed_case_managers.py) used these until Dec 2026.
    "Hina Qureshi": "Megan Doyle",
    "Usman Tariq": "Samuel Porter",
    "Mariam Javed": "Isabel Wade",
    "Saad Rehman": "Nathan Holt",
    # The preview lists every name at the hospital. Add others here if they should change, for example:
    # "Sara Malik": "Sarah Mitchell",
}

# A name that is still a placeholder. Checked after TEST_ACCOUNTS and NAME_CHANGES.
FILLER = re.compile(r"\b(demo|test|testing|dummy|sample|user|placeholder|doc|tbd|unknown)\b|\bpatient\s*\d+\b|^\s*$",
                    re.I)
_PEOPLE = ["Emma Richardson", "James Whitmore", "Sophie Bennett", "Thomas Gallagher", "Charlotte Hayward",
           "William Ashford", "Lucy Pemberton", "George Harrington", "Hannah Kingsley", "Oliver Prescott",
           "Amelia Lawrence", "Henry Caldwell", "Isla Montgomery", "Jack Thornton", "Grace Fairfax",
           "Daniel Whitaker", "Ruby Sinclair", "Samuel Radcliffe", "Evie Marshall", "Benjamin Holloway",
           "Florence Ainsworth", "Edward Linton", "Matilda Rowe", "Arthur Kendall", "Alice Thorne",
           "Frederick Mason", "Poppy Clifford", "Harry Beaumont", "Eleanor Stanton", "Joseph Wakefield",
           "Imogen Hartwell", "Charles Penrose", "Phoebe Langford", "Thomas Ellwood", "Harriet Lyndon",
           "Leo Cartwright", "Rosalind Fenton", "Max Aldridge", "Beatrice Colville", "Theodore Ramsay",
           "Clara Whitcombe", "Hugo Stratton", "Violet Ashby", "Edmund Clarke", "Martha Dunmore",
           "Felix Harcourt", "Iris Tennant", "Oscar Bramwell", "Elsie Hollins", "Albert Fairley"]
NAME_POOLS = {
    "patient": _PEOPLE,
    "caretaker": ["Claire Matthews", "David Ellison", "Sarah Lockwood", "Michael Ferris", "Rachel Barnes",
                  "Stephen Hartley", "Julie Fenwick", "Paul Davenport", "Karen Whitfield", "Mark Ellery"],
    "doctor": ["Dr " + n for n in ("Catherine Hale", "Jonathan Pierce", "Elizabeth Rowan", "Christopher Lane",
                                   "Margaret Ellis", "Nicholas Grey", "Victoria Ashby", "Philip Norris")],
    "nurse": ["Abigail Stone", "Bethany Cross", "Jasmine Hart", "Natasha Lowe", "Rosie Fielding", "Zoe Carver"],
    "case_manager": ["Megan Doyle", "Samuel Porter", "Isabel Wade", "Nathan Holt", "Fiona Marsh", "Gemma Lyle"],
    "hospital_admin": ["Richard Ashworth", "Laura Kemp", "Martin Shaw", "Diane Fowler"],
    "superadmin": ["Rachel Morgan"],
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
used = {u.get("name") for u in users.find({"hospital_id": hid}, {"name": 1})}
used |= {n for n, _ in TEST_ACCOUNTS.values()} | set(NAME_CHANGES.values())
replace = {}                                 # old string -> new string, for copies inside other records
def _natural(u):                     # patient2 before patient10, so names follow the login numbers
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", u.get("email", ""))]


for u in sorted(users.find({"$or": [{"hospital_id": hid}, {"email": {"$in": list(TEST_ACCOUNTS)}}]}), key=_natural):
    old_e, old_n = u.get("email", ""), u.get("name", "") or ""
    new_e, new_n = old_e, old_n
    if old_e in TEST_ACCOUNTS:
        new_n = TEST_ACCOUNTS[old_e][0]
        if EMAILS:
            new_e = TEST_ACCOUNTS[old_e][1]
    for a, b in NAME_CHANGES.items():
        new_n = new_n.replace(a, b)
    pool = NAME_POOLS.get(u.get("role"))
    if pool and old_e not in TEST_ACCOUNTS and FILLER.search(new_n):
        pick = next((n for n in pool if n not in used), None)
        if pick:
            new_n = pick; used.add(pick)
        else:
            print(f"  (no unused name left for {u.get('role')} {old_e}; add more to NAME_POOLS)")
    ch = {}
    if new_e != old_e: ch["email"] = new_e; replace[old_e] = new_e
    # Copies elsewhere are only rewritten for a full name (two words or more): a bare "Doc" or
    # "Test" would also match inside ordinary words.
    if new_n != old_n: ch["name"] = new_n; replace[old_n] = new_n if len(old_n.split()) >= 2 else None
    if ch: plan[u["_id"]] = (u, ch)
replace = {a: b for a, b in replace.items() if a and b}
for a, b in NAME_CHANGES.items():
    replace.setdefault(a, b)
# Whole words only, longest first: "Demo Patient 1" must not match inside "Demo Patient 10".
_swaps = [(re.compile(r"(?<![\w@.])" + re.escape(a) + r"(?![\w@])"), b)
          for a, b in sorted(replace.items(), key=lambda kv: -len(kv[0]))]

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
        for rx, b in _swaps:
            s = rx.sub(b, s)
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
