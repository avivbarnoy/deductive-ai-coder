from __future__ import annotations

from app.core.config import Settings
from app.storage.base import (
    BaseStore,
    InviteAlreadyExistsError,
    InviteInactiveError,
    InviteNotFoundError,
    InviteRecord,
    ProjectMetadata,
    QuotaExceededError,
    StorageError,
)
from app.storage.firestore_store import FirestoreStore
from app.storage.sqlite_store import SQLiteStore


def create_store(settings: Settings) -> BaseStore:
    if settings.STORAGE_BACKEND == "firestore":
        return FirestoreStore(
            project_id=settings.GCP_PROJECT_ID,
            database=settings.FIRESTORE_DATABASE,
            collection_prefix=settings.FIRESTORE_COLLECTION_PREFIX,
        )
    return SQLiteStore(db_path=settings.SQLITE_DB_PATH)


__all__ = [
    "BaseStore",
    "FirestoreStore",
    "InviteAlreadyExistsError",
    "InviteInactiveError",
    "InviteNotFoundError",
    "InviteRecord",
    "ProjectMetadata",
    "QuotaExceededError",
    "SQLiteStore",
    "StorageError",
    "create_store",
]
