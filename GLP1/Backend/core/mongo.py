"""
Motor (async MongoDB) client factory.

A single AsyncIOMotorClient is created on first call to get_client() and
reused for the application lifetime. Routers obtain the database handle
via get_db() and issue async queries directly.
"""

from typing import Optional

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from core.config import settings

_client: Optional[AsyncIOMotorClient] = None


def get_client() -> AsyncIOMotorClient:
    global _client
    if _client is None:
        _client = AsyncIOMotorClient(settings.mongodb_uri)
    return _client


def get_db() -> AsyncIOMotorDatabase:
    return get_client()[settings.mongodb_db_name]

def get_shared_identity_db() -> AsyncIOMotorDatabase:
    return get_client()[settings.shared_identity_db_name]

async def ping() -> None:
    await get_client().admin.command("ping")


def close_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


# Every request finds the caller's patients in patient_access by one of these
# fields (core/access.patient_scope), and the lists look patients up by number.
# create_index does nothing when the index already exists, so this is safe on
# every start.
_ACCESS_INDEXES = ("patient_idx", "hospital_id", "case_manager_id", "insurer_id", "pharmacy_id",
                   "patient_account_id", "caretaker_ids", "assigned_nurse_ids", "assigned_doctor_ids",
                   "assigned_doctor_id")


async def ensure_indexes() -> None:
    db = get_db()
    try:
        for field in _ACCESS_INDEXES:
            await db.patient_access.create_index(field)
        await db.followups.create_index([("hospital_id", 1), ("status", 1), ("done_at", -1)])
        await db.followups.create_index("patient_idx")
        await db.followups.create_index("next_try_at")
    except Exception as exc:                 # never stop the app starting over an index
        print(f"  index setup skipped: {exc}")
