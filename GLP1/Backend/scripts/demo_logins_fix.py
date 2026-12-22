"""
Make every demo login use @demo-hospital.test and the password 123123123.

1. Specific renames first:
     123@123.com                                   -> admin@demo-hospital.test
     casemanager.refills1@your-hospital-name.test  -> casemanager1@demo-hospital.test
     casemanager.cost@your-hospital-name.test      -> casemanager2@demo-hospital.test
     patient1@your-hospital-name.test              -> glp1.patient1@demo-hospital.test
2. Then every other ...@your-hospital-name.test -> ...@demo-hospital.test
   (skipped, and said so, if that email is already taken).
3. Every demo login (email ending .test) gets the password 123123123, is set
   active, and is not asked to change its password.

Only the email, password and status change; names, roles, hospitals and
patients stay the same.

Run from GLP1/Backend (reads .env itself, never prints it):
    .venv/bin/python -m scripts.demo_logins_fix
"""
from __future__ import annotations

from pymongo import MongoClient

from core.config import settings
from scripts.demo_patient_logins import hash_password, now

PASSWORD = "123123123"
OLD, NEW = "@your-hospital-name.test", "@demo-hospital.test"
SPECIFIC = [
    ("123@123.com", "admin@demo-hospital.test"),
    ("casemanager.refills1@your-hospital-name.test", "casemanager1@demo-hospital.test"),
    ("casemanager.cost@your-hospital-name.test", "casemanager2@demo-hospital.test"),
    ("patient1@your-hospital-name.test", "glp1.patient1@demo-hospital.test"),
]


def rename(users, old: str, new: str) -> None:
    account = users.find_one({"email": old})
    if not account:
        return
    if users.find_one({"email": new, "_id": {"$ne": account["_id"]}}):
        print(f"  SKIPPED {old} -> {new}: {new} is already taken")
        return
    users.update_one({"_id": account["_id"]}, {"$set": {"email": new, "updated_at": now()}})
    print(f"  renamed {old} -> {new}")


def main() -> None:
    users = MongoClient(settings.mongodb_uri)[settings.shared_identity_db_name]["users"]
    print("Renaming:")
    for old, new in SPECIFIC:
        rename(users, old, new)
    for u in list(users.find({"email": {"$regex": f"{OLD.replace('.', '[.]')}$"}}, {"email": 1})):
        rename(users, u["email"], u["email"][: -len(OLD)] + NEW)

    print("\nSetting password 123123123 on every demo login:")
    pw = hash_password(PASSWORD)
    demo = {"email": {"$regex": r"\.test$"}, "role": {"$ne": "superadmin"}}
    users.update_many(demo, {"$set": {"password_hash": pw, "status": "active",
                                      "must_change_password": False, "updated_at": now()}})
    for u in users.find(demo, {"email": 1, "role": 1, "name": 1}).sort("email", 1):
        print(f"  {u['email']:<48} {u.get('role', ''):<14} {u.get('name', '')}")


if __name__ == "__main__":
    main()
