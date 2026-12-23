from __future__ import annotations

import re
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, computed_field

# Firestore-safe, URL-safe invite code: 3-64 ASCII chars starting with alphanumeric.
# Blocks "/", ".", "..", "__.*__", spaces, and control characters.
INVITE_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")
PROJECT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_invite_code(code: str) -> str | None:
    """Trim surrounding whitespace and validate invite-code format; return None if invalid."""
    if not isinstance(code, str):
        return None
    # Reject non-whitespace ASCII control characters (including \x0b, \x0c, \x1c-\x1f).
    if any((ord(ch) < 32 and ch not in ("\t", "\n", "\r")) or ord(ch) == 127 for ch in code):
        return None
    trimmed = code.strip(" \t\r\n")
    if not trimmed or INVITE_CODE_PATTERN.fullmatch(trimmed) is None:
        return None
    return trimmed


def validate_invite_code(code: str) -> str:
    """Validate and normalize an invite code for creation; raise ValueError if invalid."""
    normalized = normalize_invite_code(code)
    if normalized is None:
        raise ValueError(
            "Invite code must be 3-64 characters, start with an ASCII letter or digit, "
            "and contain only ASCII letters, digits, hyphens, or underscores."
        )
    return normalized


def normalize_project_id(project_id: str) -> str | None:
    """Trim surrounding whitespace and validate Firestore-safe project_id; return None if invalid."""
    if not isinstance(project_id, str):
        return None
    if any((ord(ch) < 32 and ch not in ("\t", "\n", "\r")) or ord(ch) == 127 for ch in project_id):
        return None
    trimmed = project_id.strip(" \t\r\n")
    if not trimmed or PROJECT_ID_PATTERN.fullmatch(trimmed) is None:
        return None
    return trimmed


def validate_project_id(project_id: str) -> str:
    """Validate and normalize a project_id; raise ValueError if invalid."""
    normalized = normalize_project_id(project_id)
    if normalized is None:
        raise ValueError(
            "project_id must be 1-128 characters, start with an ASCII letter or digit, "
            "and contain only ASCII letters, digits, hyphens, or underscores."
        )
    return normalized


def validate_row_quota(row_quota: int) -> int:
    """Strictly enforce non-negative int (rejecting bools, floats, and negatives)."""
    if isinstance(row_quota, bool) or not isinstance(row_quota, int) or row_quota < 0:
        raise ValueError("row_quota must be a non-negative integer.")
    return row_quota


def validate_rows_to_consume(rows: int) -> int:
    """Strictly enforce positive int (rejecting bools, floats, zero, and negatives)."""
    if isinstance(rows, bool) or not isinstance(rows, int) or rows <= 0:
        raise ValueError("rows to consume must be a positive integer.")
    return rows


class StorageError(Exception):
    """Base error for persistence layer failures."""


class InviteNotFoundError(StorageError):
    """Raised when an invite code does not exist."""


class InviteInactiveError(StorageError):
    """Raised when an invite code exists but has been deactivated."""


class InviteAlreadyExistsError(StorageError, ValueError):
    """Raised when attempting to create a duplicate invite code."""


class ProjectAlreadyExistsError(StorageError):
    """Raised when attempting to create a project with an existing project_id."""


class ProjectNotFoundError(StorageError, KeyError):
    """Raised when attempting to update or access a non-existent project_id."""


class ProjectAccessDeniedError(StorageError, PermissionError):
    """Raised when an invite code attempts to overwrite or access another owner's project."""


class QuotaExceededError(StorageError):
    """Raised when requested row consumption exceeds an invite's remaining quota."""


class Coder2AssignmentNotFoundError(StorageError, KeyError):
    """Raised when a Coder-2 shareable link token does not exist."""


class Coder2AssignmentExpiredError(StorageError):
    """Raised when a Coder-2 shareable link has expired or been purged."""


class Coder2AssignmentRecord(BaseModel):
    """Transient PII-free Coder-2 calibration link assignment (no_pii_direct_upload ONLY)."""

    token: str = Field(..., min_length=16, max_length=128)
    project_id: str = Field(..., min_length=1, max_length=128)
    owner_invite_code: str = Field(..., min_length=3, max_length=64)
    protocol_version_id: str = Field(..., min_length=1, max_length=64)
    frozen_snapshot_json: dict[str, Any]
    cases_json: list[dict[str, Any]] = Field(default_factory=list)
    submitted_codes_json: dict[str, list[str]] | None = None
    coder_label: str = ""
    submitted_at_utc: datetime | None = None
    created_at_utc: datetime = Field(default_factory=utc_now)
    expires_at_utc: datetime
    purged_at_utc: datetime | None = None


class InviteRecord(BaseModel):
    """Tester invite code and row quota record."""

    code: str = Field(..., min_length=3, max_length=64)
    label: str = ""
    row_quota: int = Field(..., ge=0)
    rows_used: int = Field(default=0, ge=0)
    is_active: bool = True
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def remaining_rows(self) -> int:
        return max(0, self.row_quota - self.rows_used)


class ProjectMetadata(BaseModel):
    """High-level project metadata persisted across workflow stages."""

    project_id: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=256)
    owner_invite_code: str = Field(..., min_length=3, max_length=64)
    current_stage: int = Field(default=0, ge=0, le=4)
    protocol_version: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    project_data: dict[str, Any] | None = None


class BaseStore(ABC):
    """Repository interface for tester invite codes, row quotas, and project metadata."""

    @abstractmethod
    def initialize(self) -> None:
        """Initialize backing storage schema or connections."""

    @abstractmethod
    def create_invite(
        self,
        code: str,
        row_quota: int,
        label: str = "",
        is_active: bool = True,
    ) -> InviteRecord:
        """Create a new tester invite code with a configured row quota."""

    @abstractmethod
    def get_invite(self, code: str) -> InviteRecord | None:
        """Retrieve an invite record regardless of active status."""

    @abstractmethod
    def verify_invite(self, code: str) -> InviteRecord | None:
        """Return the invite record if it exists and is active, otherwise None."""

    @abstractmethod
    def consume_quota(self, code: str, rows: int) -> InviteRecord:
        """Atomically deduct `rows` from an active invite's remaining row quota."""

    @abstractmethod
    def create_project(self, project: ProjectMetadata) -> ProjectMetadata:
        """Persist metadata for a research coding project."""

    @abstractmethod
    def get_project(
        self,
        project_id: str,
        owner_invite_code: str | None = None,
    ) -> ProjectMetadata | None:
        """Retrieve project metadata by project_id, optionally enforcing owner_invite_code."""

    @abstractmethod
    def update_project(
        self,
        project: ProjectMetadata,
        owner_invite_code: str | None = None,
    ) -> ProjectMetadata:
        """Update an existing project, enforcing strict owner invite code isolation."""

    @abstractmethod
    def list_projects(self, owner_invite_code: str | None = None) -> list[ProjectMetadata]:
        """List stored projects, optionally filtered by owner invite code."""

    @abstractmethod
    def create_coder2_assignment(
        self,
        assignment: Coder2AssignmentRecord,
    ) -> Coder2AssignmentRecord:
        """Persist a transient PII-free Coder-2 web link assignment."""

    @abstractmethod
    def get_coder2_assignment(self, token: str) -> Coder2AssignmentRecord | None:
        """Retrieve a Coder-2 assignment by secret token."""

    @abstractmethod
    def submit_coder2_codes(
        self,
        token: str,
        submitted_codes: dict[str, list[str]],
        coder_label: str = "",
    ) -> Coder2AssignmentRecord:
        """Record Coder-2 code selections for an active, non-expired assignment."""

    @abstractmethod
    def purge_coder2_assignment(
        self,
        token: str,
        owner_invite_code: str,
    ) -> Coder2AssignmentRecord:
        """Immediately purge cases_json and deactivate a Coder-2 assignment (owner-only)."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying storage resources."""


StorageBackend = BaseStore
