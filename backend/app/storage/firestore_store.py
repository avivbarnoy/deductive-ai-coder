from __future__ import annotations

from datetime import datetime
from typing import Any

from app.storage.base import (
    BaseStore,
    InviteAlreadyExistsError,
    InviteInactiveError,
    InviteNotFoundError,
    InviteRecord,
    ProjectMetadata,
    QuotaExceededError,
    utc_now,
)


def _normalize_code(code: str) -> str:
    return code.strip()


def _parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


class FirestoreStore(BaseStore):
    """Google Cloud Firestore repository isolated by named database and collection prefix."""

    def __init__(
        self,
        project_id: str | None = None,
        database: str = "deductive-ai-coder",
        collection_prefix: str = "dac_v2_",
        client: Any | None = None,
    ) -> None:
        self._project_id = project_id
        self._database = database
        self._collection_prefix = collection_prefix
        self._client = client

    @property
    def project_id(self) -> str | None:
        return self._project_id

    @property
    def database(self) -> str:
        return self._database

    @property
    def collection_prefix(self) -> str:
        return self._collection_prefix

    @property
    def invites_collection_name(self) -> str:
        return f"{self._collection_prefix}invites"

    @property
    def projects_collection_name(self) -> str:
        return f"{self._collection_prefix}projects"

    def _get_client(self) -> Any:
        if self._client is None:
            from google.cloud import firestore  # Lazy import for local SQLite dev/tests

            self._client = firestore.Client(
                project=self._project_id,
                database=self._database,
            )
        return self._client

    def initialize(self) -> None:
        # Collections are created on first write in Firestore; ensure client can be instantiated.
        self._get_client()

    @staticmethod
    def _doc_to_invite(data: dict[str, Any]) -> InviteRecord:
        return InviteRecord(
            code=str(data["code"]),
            label=str(data.get("label", "")),
            row_quota=int(data["row_quota"]),
            rows_used=int(data.get("rows_used", 0)),
            is_active=bool(data.get("is_active", True)),
            created_at=_parse_datetime(data["created_at"]),
            updated_at=_parse_datetime(data["updated_at"]),
        )

    @staticmethod
    def _doc_to_project(data: dict[str, Any]) -> ProjectMetadata:
        return ProjectMetadata(
            project_id=str(data["project_id"]),
            title=str(data["title"]),
            owner_invite_code=str(data["owner_invite_code"]),
            current_stage=int(data.get("current_stage", 0)),
            protocol_version=data.get("protocol_version"),
            created_at=_parse_datetime(data["created_at"]),
            updated_at=_parse_datetime(data["updated_at"]),
        )

    def create_invite(
        self,
        code: str,
        row_quota: int,
        label: str = "",
        is_active: bool = True,
    ) -> InviteRecord:
        normalized = _normalize_code(code)
        if not normalized:
            raise ValueError("Invite code must not be empty.")
        if row_quota < 0:
            raise ValueError("row_quota must be non-negative.")

        now = utc_now()
        record = InviteRecord(
            code=normalized,
            label=label.strip(),
            row_quota=row_quota,
            rows_used=0,
            is_active=is_active,
            created_at=now,
            updated_at=now,
        )
        doc_ref = self._get_client().collection(self.invites_collection_name).document(normalized)
        payload = {
            "code": record.code,
            "label": record.label,
            "row_quota": record.row_quota,
            "rows_used": record.rows_used,
            "is_active": record.is_active,
            "created_at": record.created_at.isoformat(),
            "updated_at": record.updated_at.isoformat(),
        }
        try:
            doc_ref.create(payload)
        except Exception as exc:
            if "AlreadyExists" in type(exc).__name__ or "already exists" in str(exc).lower():
                raise InviteAlreadyExistsError(f"Invite code already exists: {normalized}") from exc
            raise
        return record

    def get_invite(self, code: str) -> InviteRecord | None:
        normalized = _normalize_code(code)
        if not normalized:
            return None
        snapshot = (
            self._get_client()
            .collection(self.invites_collection_name)
            .document(normalized)
            .get()
        )
        if not snapshot.exists:
            return None
        data = snapshot.to_dict() or {}
        return self._doc_to_invite(data)

    def verify_invite(self, code: str) -> InviteRecord | None:
        invite = self.get_invite(code)
        if invite is None or not invite.is_active:
            return None
        return invite

    def consume_quota(self, code: str, rows: int) -> InviteRecord:
        normalized = _normalize_code(code)
        if rows <= 0:
            raise ValueError("rows to consume must be a positive integer.")

        from google.cloud import firestore

        client = self._get_client()
        doc_ref = client.collection(self.invites_collection_name).document(normalized)
        transaction = client.transaction()

        @firestore.transactional
        def _update_in_transaction(txn: Any) -> InviteRecord:
            snapshot = doc_ref.get(transaction=txn)
            if not snapshot.exists:
                raise InviteNotFoundError(f"Invite code not found: {normalized}")
            record = self._doc_to_invite(snapshot.to_dict() or {})
            if not record.is_active:
                raise InviteInactiveError(f"Invite code is inactive: {normalized}")
            if record.remaining_rows < rows:
                raise QuotaExceededError(
                    f"Requested {rows} rows, but only {record.remaining_rows} remaining."
                )
            now = utc_now()
            new_rows_used = record.rows_used + rows
            txn.update(
                doc_ref,
                {
                    "rows_used": new_rows_used,
                    "updated_at": now.isoformat(),
                },
            )
            return record.model_copy(update={"rows_used": new_rows_used, "updated_at": now})

        return _update_in_transaction(transaction)

    def create_project(self, project: ProjectMetadata) -> ProjectMetadata:
        doc_ref = (
            self._get_client()
            .collection(self.projects_collection_name)
            .document(project.project_id)
        )
        doc_ref.set(
            {
                "project_id": project.project_id,
                "title": project.title,
                "owner_invite_code": _normalize_code(project.owner_invite_code),
                "current_stage": project.current_stage,
                "protocol_version": project.protocol_version,
                "created_at": project.created_at.isoformat(),
                "updated_at": project.updated_at.isoformat(),
            }
        )
        return project

    def get_project(self, project_id: str) -> ProjectMetadata | None:
        snapshot = (
            self._get_client()
            .collection(self.projects_collection_name)
            .document(project_id)
            .get()
        )
        if not snapshot.exists:
            return None
        return self._doc_to_project(snapshot.to_dict() or {})

    def list_projects(self, owner_invite_code: str | None = None) -> list[ProjectMetadata]:
        collection = self._get_client().collection(self.projects_collection_name)
        if owner_invite_code is not None:
            query = collection.where("owner_invite_code", "==", _normalize_code(owner_invite_code))
            docs = query.stream()
        else:
            docs = collection.stream()
        projects = [self._doc_to_project(doc.to_dict() or {}) for doc in docs]
        projects.sort(key=lambda item: item.created_at, reverse=True)
        return projects

    def close(self) -> None:
        if self._client is not None and hasattr(self._client, "close"):
            self._client.close()
        self._client = None
