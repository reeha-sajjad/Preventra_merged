"""
Which patient record each patient login is linked to. READ ONLY - changes nothing.

    GLP1/Backend/.venv/bin/python scripts/demo_patient_lookup.py              # every patient login
    GLP1/Backend/.venv/bin/python scripts/demo_patient_lookup.py florence     # search by name or email

Run from the Preventra_merged folder. It reads the database address from GLP1/Backend/.env itself
and never prints it.

    GLP-1 patient     the number in the GLP-1 app ("Patient #4518", /patients/4518), from
                      glp1_analytics.patient_access.patient_account_id
    Readmissions      the patient ID in the Readmissions app, from neuroshield.care_actions
                      (read only; nothing in Readmissions is changed)
"""
import sys
from pathlib import Path

from pymongo import MongoClient


def env(path, key, default=None):
    p = Path(path)
    if not p.exists():
        return default
    for line in p.read_text().splitlines():
        line = line.strip()
        if line.startswith(f"{key}="):
            v = line.split("=", 1)[1].strip()
            return v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"" else v
    return default


ENV = "GLP1/Backend/.env"
client = MongoClient(env(ENV, "MONGODB_URI"), serverSelectionTimeoutMS=30000)
ident = client[env(ENV, "SHARED_IDENTITY_DB_NAME", "shared_identity")]
glp1 = client[env(ENV, "MONGODB_DB_NAME", "glp1_analytics")]
readm = client[env("Readmissions/.env", "MONGO_DB", "neuroshield")]

wanted = " ".join(sys.argv[1:]).strip().lower()
people = [u for u in ident.users.find({"role": "patient"}, {"email": 1, "name": 1})
          if not wanted or wanted in (u.get("email", "") + " " + (u.get("name") or "")).lower()]
ids = [str(u["_id"]) for u in people]
glp = {d["patient_account_id"]: d["patient_idx"] for d in glp1.patient_access.find(
    {"patient_account_id": {"$in": ids}}, {"patient_account_id": 1, "patient_idx": 1})}
rm = {d["patient_account_id"]: d.get("patient_id") for d in readm.care_actions.find(
    {"patient_account_id": {"$in": ids}}, {"patient_account_id": 1, "patient_id": 1})}

print(f"\n{'Name':<24} {'Email':<44} {'GLP-1 patient':<15} Readmissions patient")
for u in sorted(people, key=lambda u: u.get("email", "")):
    uid = str(u["_id"])
    g = f"#{glp[uid]}" if uid in glp else "-"
    print(f"{(u.get('name') or '-'):<24} {u.get('email', ''):<44} {g:<15} {rm.get(uid) or '-'}")
print(f"\n{len(people)} patient login(s). '-' = not linked to a record in that app.\n")
