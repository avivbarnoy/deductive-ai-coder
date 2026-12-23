from __future__ import annotations

from app.core.config import Settings
from app.storage.base import (
    INVITE_CODE_PATTERN,
    PROJECT_ID_PATTERN,
    BaseStore,
    Coder2AssignmentExpiredError,
    Coder2AssignmentNotFoundError,
    Coder2AssignmentRecord,
    InviteAlreadyExistsError,
    InviteInactiveError,
    InviteNotFoundError,
    InviteRecord,
    ProjectAccessDeniedError,
    ProjectAlreadyExistsError,
    ProjectMetadata,
    ProjectNotFoundError,
    QuotaExceededError,
    StorageBackend,
    StorageError,
    normalize_invite_code,
    normalize_project_id,
    validate_invite_code,
    validate_project_id,
    validate_row_quota,
    validate_rows_to_consume,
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
    "INVITE_CODE_PATTERN",
    "PROJECT_ID_PATTERN",
    "BaseStore",
    "Coder2AssignmentExpiredError",
    "Coder2AssignmentNotFoundError",
    "Coder2AssignmentRecord",
    "FirestoreStore",
    "InviteAlreadyExistsError",
    "InviteInactiveError",
    "InviteNotFoundError",
    "InviteRecord",
    "ProjectAccessDeniedError",
    "ProjectAlreadyExistsError",
    "ProjectMetadata",
    "ProjectNotFoundError",
    "QuotaExceededError",
    "SQLiteStore",
    "StorageBackend",
    "StorageError",
    "create_store",
    "normalize_invite_code",
    "normalize_project_id",
    "validate_invite_code",
    "validate_project_id",
    "validate_row_quota",
    "validate_rows_to_consume",
]
