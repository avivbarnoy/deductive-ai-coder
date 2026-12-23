from __future__ import annotations

from datetime import datetime
from typing import Any

from app.storage.base import (
    BaseStore,
    InviteAlreadyExistsError,
    InviteInactiveError,
    InviteNotFoundError,
    InviteRecord,
    ProjectAccessDeniedError,
    ProjectAlreadyExistsError,
    ProjectMetadata,
    ProjectNotFoundError,
    QuotaExceededError,
    normalize_invite_code,
    normalize_project_id,
    utc_now,
    validate_invite_code,
    validate_project_id,
    validate_row_quota,
    validate_rows_to_consume,
)


def _parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _is_conflict_error(exc: Exception) -> bool:
    """Detect Firestore create conflicts via exception types (never error message substrings)."""
    try:
        from google.api_core.exceptions import Conflict
    except ImportError:
        Conflict = None  # type: ignore[assignment]

    if Conflict is not None and isinstance(exc, Conflict):
        return True
    return any(cls.__name__ in {"Conflict", "AlreadyExists"} for cls in type(exc).__mro__)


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
            project_data=data.get("project_data"),
        )

    def create_invite(
        self,
        code: str,
        row_quota: int,
        label: str = "",
        is_active: bool = True,
    ) -> InviteRecord:
        normalized = validate_invite_code(code)
        validated_quota = validate_row_quota(row_quota)

        now = utc_now()
        record = InviteRecord(
            code=normalized,
            label=label.strip(),
            row_quota=validated_quota,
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
            if _is_conflict_error(exc):
                raise InviteAlreadyExistsError(f"Invite code already exists: {normalized}") from exc
            raise
        return record

    def get_invite(self, code: str) -> InviteRecord | None:
        normalized = normalize_invite_code(code)
        if normalized is None:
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
        validated_rows = validate_rows_to_consume(rows)
        normalized = normalize_invite_code(code)
        if normalized is None:
            raise InviteNotFoundError("Invite code not found.")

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
            if record.remaining_rows < validated_rows:
                raise QuotaExceededError(
                    f"Requested {validated_rows} rows, but only {record.remaining_rows} remaining."
                )
            now = utc_now()
            new_rows_used = record.rows_used + validated_rows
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
        normalized_project_id = validate_project_id(project.project_id)
        normalized_owner = validate_invite_code(project.owner_invite_code)
        stored_project = project.model_copy(
            update={
                "project_id": normalized_project_id,
                "owner_invite_code": normalized_owner,
            }
        )
        doc_ref = (
            self._get_client()
            .collection(self.projects_collection_name)
            .document(stored_project.project_id)
        )
        payload = {
            "project_id": stored_project.project_id,
            "title": stored_project.title,
            "owner_invite_code": stored_project.owner_invite_code,
            "current_stage": stored_project.current_stage,
            "protocol_version": stored_project.protocol_version,
            "created_at": stored_project.created_at.isoformat(),
            "updated_at": stored_project.updated_at.isoformat(),
            "project_data": stored_project.project_data,
        }
        try:
            doc_ref.create(payload)
        except Exception as exc:
            if _is_conflict_error(exc):
                raise ProjectAlreadyExistsError(
                    f"Project already exists: {stored_project.project_id}"
                ) from exc
            raise
        return stored_project

    def get_project(
        self,
        project_id: str,
        owner_invite_code: str | None = None,
    ) -> ProjectMetadata | None:
        normalized_project_id = normalize_project_id(project_id)
        if normalized_project_id is None:
            return None
        normalized_owner: str | None = None
        if owner_invite_code is not None:
            normalized_owner = normalize_invite_code(owner_invite_code)
            if normalized_owner is None:
                return None

        snapshot = (
            self._get_client()
            .collection(self.projects_collection_name)
            .document(normalized_project_id)
            .get()
        )
        if not snapshot.exists:
            return None
        project = self._doc_to_project(snapshot.to_dict() or {})
        if normalized_owner is not None and project.owner_invite_code != normalized_owner:
            return None
        return project

    def update_project(
        self,
        project: ProjectMetadata,
        owner_invite_code: str | None = None,
    ) -> ProjectMetadata:
        normalized_project_id = validate_project_id(project.project_id)
        normalized_project_owner = validate_invite_code(project.owner_invite_code)
        expected_owner = (
            validate_invite_code(owner_invite_code)
            if owner_invite_code is not None
            else normalized_project_owner
        )
        if normalized_project_owner != expected_owner:
            raise ProjectAccessDeniedError(
                f"Invite code '{expected_owner}' cannot modify project '{normalized_project_id}'."
            )

        from google.cloud import firestore

        client = self._get_client()
        doc_ref = client.collection(self.projects_collection_name).document(normalized_project_id)
        transaction = client.transaction()

        @firestore.transactional
        def _update_in_transaction(txn: Any) -> ProjectMetadata:
            snapshot = doc_ref.get(transaction=txn)
            if not snapshot.exists:
                raise ProjectNotFoundError(f"Project not found: {normalized_project_id}")
            existing = self._doc_to_project(snapshot.to_dict() or {})
            if existing.owner_invite_code != expected_owner:
                raise ProjectAccessDeniedError(
                    f"Invite code '{expected_owner}' does not own project '{normalized_project_id}'."
                )
            now = utc_now()
            updates = {
                "title": project.title,
                "current_stage": project.current_stage,
                "protocol_version": project.protocol_version,
                "updated_at": now.isoformat(),
                "project_data": project.project_data,
            }
            txn.update(doc_ref, updates)
            return existing.model_copy(
                update={
                    "title": project.title,
                    "current_stage": project.current_stage,
                    "protocol_version": project.protocol_version,
                    "updated_at": now,
                    "project_data": project.project_data,
                }
            )

        return _update_in_transaction(transaction)

    def list_projects(self, owner_invite_code: str | None = None) -> list[ProjectMetadata]:
        collection = self._get_client().collection(self.projects_collection_name)
        if owner_invite_code is not None:
            normalized_owner = normalize_invite_code(owner_invite_code)
            if normalized_owner is None:
                return []
            from google.cloud.firestore_v1.base_query import FieldFilter

            query = collection.where(
                filter=FieldFilter("owner_invite_code", "==", normalized_owner)
            )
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
