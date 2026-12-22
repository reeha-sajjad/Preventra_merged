"""
Tidy the demo logins and give the demo caretaker a patient.

WHAT IT DOES
------------
1. Changes four login emails, and only the email. The account's id, name, role,
   hospital, password and everything it is linked to stay exactly the same:

       123@123.com                                 -> admin@demo-hospital.test
       endocrinology@your-hospital-name.test       -> endocrinology@demo-hospital.test
       casemanager.refills1@your-hospital-name.test -> casemanager1@demo-hospital.test
       casemanager.cost@your-hospital-name.test     -> casemanager2@demo-hospital.test
       nurse1@your-hospital-name.test              -> nurse1@demo-hospital.test
       patient1@your-hospital-name.test            -> glp1.patient1@demo-hospital.test

   A change is skipped (and said so) if the old email isn't there or the new
   one already belongs to another account.

2. Finds a GLP-1 patient whose doctor is James Wilson and whose case manager is
   Jennifer Brookes, links them to caretaker@demo.test, and makes sure the
   patient has a login (an existing demo patient login is preferred). The
   patient login's password is set to the one you type.

WHAT IT WRITES - and nothing else
---------------------------------
  shared_identity.users           the email of the four accounts; the patient
                                  login's password (or a new patient login)
  glp1_analytics.patient_access   caretaker_ids (+ history) and, if a new login
                                  was made, patient_account_id - on one record

Run from GLP1/Backend (it reads .env itself and never prints it):
    .venv/bin/python -m scripts.demo_tidy --dry-run
    .venv/bin/python -m scripts.demo_tidy
"""
from __future__ import annotations

import argparse
import getpass
import re
import sys

from bson import ObjectId
from pymongo import MongoClient

from core.config import settings
from core.access import doctor_ids
from scripts.demo_patient_logins import DEMO_NAMES, MIN_PASSWORD_LENGTH, hash_password, now

CREATED_BY = "GLP1/Backend/scripts/demo_tidy.py"
EMAIL_CHANGES = [
    ("123@123.com", "admin@demo-hospital.test"),
    ("endocrinology@your-hospital-name.test", "endocrinology@demo-hospital.test"),
    ("casemanager.refills1@your-hospital-name.test", "casemanager1@demo-hospital.test"),
    ("casemanager.cost@your-hospital-name.test", "casemanager2@demo-hospital.test"),
    ("nurse1@your-hospital-name.test", "nurse1@demo-hospital.test"),
    ("patient1@your-hospital-name.test", "glp1.patient1@demo-hospital.test"),
]
CARETAKER_EMAIL = "caretaker@demo.test"
DOCTOR_NAME = r"james\s+wilson"
CASE_MANAGER_NAME = r"jennifer\s+brook"      # matches Brooks and Brookes


def by_name(users, pattern: str, role: str) -> list:
    return list(users.find({"role": role, "name": {"$regex": pattern, "$options": "i"}}))


def change_emails(users, dry: bool, password_hash, move_clashes: bool) -> None:
    print("\n1. Login emails" + (" and passwords" if password_hash or dry else ""))
    for old, new in EMAIL_CHANGES:
        account = users.find_one({"email": old})
        clash = users.find_one({"email": new, **({"_id": {"$ne": account["_id"]}} if account else {})})
        if not account and clash:
            # Already renamed by an earlier run: just make sure the password is right.
            account, clash, renamed = clash, None, False
        elif not account:
            print(f"   skipped  {old}: no such login")
            continue
        else:
            renamed = True
        if clash:
            if not move_clashes:
                print(f"   skipped  {old}: {new} already belongs to another {clash.get('role')} login "
                      f"({clash.get('name')}). Re-run with --move-clashes to rename that one out of the way.")
                continue
            local, domain = new.split("@", 1)
            n = 1
            while users.find_one({"email": f"{local}.old{n}@{domain}"}):
                n += 1
            spare = f"{local}.old{n}@{domain}"
            if not dry:
                users.update_one({"_id": clash["_id"]}, {"$set": {"email": spare, "updated_at": now()}})
            print(f"   {'would move' if dry else 'moved'}    {new} ({clash.get('name')}) -> {spare}")
        fields = {"updated_at": now()}
        if renamed:
            fields["email"] = new
        if password_hash:
            fields.update({"password_hash": password_hash, "status": "active", "must_change_password": False})
        if not dry:
            users.update_one({"_id": account["_id"]}, {"$set": fields})
        what = f"{old} -> {new}" if renamed else f"{new} (already renamed)"
        pw = ", password set" if password_hash else ""
        print(f"   {'would change' if dry else 'changed'}  {what}  ({account.get('name')}, {account.get('role')}{pw})")


def link_caretaker(client: MongoClient, dry: bool) -> None:
    print("\n2. Caretaker's patient")
    identity, glp1 = client[settings.shared_identity_db_name], client[settings.mongodb_db_name]
    users, access = identity["users"], glp1["patient_access"]

    carer = users.find_one({"email": CARETAKER_EMAIL})
    if not carer or carer.get("role") != "caretaker":
        sys.exit(f"   No caretaker login {CARETAKER_EMAIL}. Run Readmissions/scripts/seed_role_logins.py first.")
    doctors = by_name(users, DOCTOR_NAME, "doctor")
    cms = by_name(users, CASE_MANAGER_NAME, "case_manager")
    if not doctors or not cms:
        sys.exit(f"   Found {len(doctors)} doctor(s) named James Wilson and {len(cms)} case manager(s) "
                 "named Jennifer Brookes; need at least one of each. Nothing changed.")
    print("   James Wilson logins found:")
    for d in doctors:
        print(f"     {d.get('email')}  (hospital: {d.get('hospital_id')})")
    print("   Jennifer Brookes logins found:")
    for c in cms:
        print(f"     {c.get('email')}  (hospital: {c.get('hospital_id')})")

    # A doctor only sees patients in their own hospital that list them, so the
    # patient must be in the same hospital as the doctor and the case manager.
    matches = []
    for d in doctors:
        hid_d = d.get("hospital_id")
        cm_here = [str(c["_id"]) for c in cms if c.get("hospital_id") == hid_d]
        if not hid_d or not cm_here:
            continue
        for r in access.find({"hospital_id": hid_d, "case_manager_id": {"$in": cm_here}}):
            if str(d["_id"]) in doctor_ids(r):
                matches.append((d, r))
    if not matches:
        sys.exit("   No GLP-1 patient in the same hospital lists James Wilson as doctor and Jennifer Brookes "
                 "as case manager. Nothing changed.")
    # Prefer one the caretaker already has, then one with a patient login, then not patient 0.
    cid = str(carer["_id"])
    matches.sort(key=lambda m: (cid not in (m[1].get("caretaker_ids") or []),
                                not m[1].get("patient_account_id"), int(m[1]["patient_idx"]) == 0,
                                int(m[1]["patient_idx"])))
    doctor, record = matches[0]
    idx, hid = int(record["patient_idx"]), record.get("hospital_id")
    print(f"   doctor login that will see this patient: {doctor.get('email')}")
    print(f"   patient #{idx} in {hid} ({len(matches)} matching patients; picked the first)")

    password = "dry-run-password" if dry else getpass.getpass(f"   Password for patient #{idx}'s login (min 8): ")
    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit("   Password too short; nothing changed in step 2.")
    password_hash = None if dry else hash_password(password)

    login = None
    if record.get("patient_account_id"):
        try:
            login = users.find_one({"_id": ObjectId(record["patient_account_id"])})
        except Exception:
            login = None
    if login:
        if not dry:
            users.update_one({"_id": login["_id"]}, {"$set": {
                "password_hash": password_hash, "status": "active", "must_change_password": False,
                "updated_at": now()}})
        email, name, state = login["email"], login.get("name"), "existing login, password reset"
    else:
        taken = {u["email"] for u in users.find({"email": {"$regex": rf"^glp1\.patient\d+@{re.escape(hid)}\.test$"}})}
        n = next(i for i in range(1, 10_000) if f"glp1.patient{i}@{hid}.test" not in taken)
        email, name, state = f"glp1.patient{n}@{hid}.test", DEMO_NAMES[(n - 1) % len(DEMO_NAMES)], "new login"
        if not dry:
            uid = str(users.insert_one({
                "email": email, "password_hash": password_hash, "name": name, "role": "patient",
                "status": "active", "hospital_id": hid, "insurer_id": None, "must_change_password": False,
                "app_access": ["glp1"], "created_at": now(), "created_by": CREATED_BY}).inserted_id)
            access.update_one({"_id": record["_id"], "patient_account_id": {"$in": [None, ""]}},
                              {"$set": {"patient_account_id": uid}})

    if cid in (record.get("caretaker_ids") or []):
        linked = "already linked"
    else:
        linked = "would link" if dry else "linked"
        if not dry:
            access.update_one({"_id": record["_id"]}, {
                "$addToSet": {"caretaker_ids": cid},
                "$push": {"caretaker_history": {"action": "linked", "caretaker_id": cid,
                                                "by": {"id": None, "role": "script", "name": CREATED_BY},
                                                "at": now(), "agreement": "demo_seed"}}})

    print(f"   caretaker {CARETAKER_EMAIL}: {linked}")
    print(f"\n   Patient ID the doctor sees : #{idx}")
    print(f"   Patient login              : {email}  ({name}; {state})")
    print("   Patient password           : the one you just typed" if not dry else "   (dry run: nothing written)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.strip().split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="report without writing anything")
    parser.add_argument("--set-password", action="store_true",
                        help="also set one password (typed) on every login in the list")
    parser.add_argument("--move-clashes", action="store_true",
                        help="if a new email is already taken, rename that other login to <name>.oldN@...")
    parser.add_argument("--skip-caretaker", action="store_true", help="only do the emails and passwords")
    args = parser.parse_args()
    client = MongoClient(settings.mongodb_uri)
    users = client[settings.shared_identity_db_name]["users"]
    if args.dry_run:
        print("[dry run] nothing will be written")
    password_hash = None
    if args.set_password and not args.dry_run:
        pw = getpass.getpass("Password for these demo logins (min 8): ")
        if len(pw) < MIN_PASSWORD_LENGTH:
            sys.exit("Password too short; nothing changed.")
        password_hash = hash_password(pw)
    change_emails(users, args.dry_run, password_hash, args.move_clashes)
    if not args.skip_caretaker:
        link_caretaker(client, args.dry_run)


if __name__ == "__main__":
    main()
