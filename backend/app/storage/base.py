from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone

from pydantic import BaseModel, Field, computed_field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class StorageError(Exception):
    """Base error for persistence layer failures."""


class InviteNotFoundError(StorageError):
    """Raised when an invite code does not exist."""


class InviteInactiveError(StorageError):
    """Raised when an invite code exists but has been deactivated."""


class InviteAlreadyExistsError(StorageError):
    """Raised when attempting to create a duplicate invite code."""


class QuotaExceededError(StorageError):
    """Raised when requested row consumption exceeds an invite's remaining quota."""


class InviteRecord(BaseModel):
    """Tester invite code and row quota record."""

    code: str = Field(..., min_length=1, max_length=128)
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
    owner_invite_code: str = Field(..., min_length=1, max_length=128)
    current_stage: int = Field(default=0, ge=0, le=4)
    protocol_version: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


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
    def get_project(self, project_id: str) -> ProjectMetadata | None:
        """Retrieve project metadata by project_id."""

    @abstractmethod
    def list_projects(self, owner_invite_code: str | None = None) -> list[ProjectMetadata]:
        """List stored projects, optionally filtered by owner invite code."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying storage resources."""
