from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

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


class SQLiteStore(BaseStore):
    """Local SQLite repository implementation for development and automated tests."""

    def __init__(self, db_path: str | Path = "./data/deductive_ai_coder.sqlite3") -> None:
        self._db_path = str(db_path)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    @property
    def db_path(self) -> str:
        return self._db_path

    def _get_connection(self) -> sqlite3.Connection:
        if self._conn is None:
            if self._db_path != ":memory:":
                path_obj = Path(self._db_path)
                path_obj.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON;")
        return self._conn

    def initialize(self) -> None:
        with self._lock:
            conn = self._get_connection()
            with conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS invites (
                        code TEXT PRIMARY KEY,
                        label TEXT NOT NULL DEFAULT '',
                        row_quota INTEGER NOT NULL CHECK(row_quota >= 0),
                        rows_used INTEGER NOT NULL DEFAULT 0 CHECK(rows_used >= 0),
                        is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        CHECK(rows_used <= row_quota)
                    );

                    CREATE TABLE IF NOT EXISTS projects (
                        project_id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        owner_invite_code TEXT NOT NULL,
                        current_stage INTEGER NOT NULL DEFAULT 0 CHECK(current_stage BETWEEN 0 AND 4),
                        protocol_version TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        project_data TEXT
                    );

                    CREATE INDEX IF NOT EXISTS idx_projects_owner
                        ON projects (owner_invite_code);
                    """
                )
                existing_columns = {
                    str(row["name"])
                    for row in conn.execute("PRAGMA table_info(projects)").fetchall()
                }
                if "project_data" not in existing_columns:
                    conn.execute("ALTER TABLE projects ADD COLUMN project_data TEXT")

    @staticmethod
    def _row_to_invite(row: sqlite3.Row) -> InviteRecord:
        return InviteRecord(
            code=row["code"],
            label=row["label"],
            row_quota=int(row["row_quota"]),
            rows_used=int(row["rows_used"]),
            is_active=bool(row["is_active"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> ProjectMetadata:
        raw_project_data = row["project_data"]
        parsed_data = json.loads(raw_project_data) if raw_project_data is not None else None
        return ProjectMetadata(
            project_id=row["project_id"],
            title=row["title"],
            owner_invite_code=row["owner_invite_code"],
            current_stage=int(row["current_stage"]),
            protocol_version=row["protocol_version"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            project_data=parsed_data,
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
        with self._lock:
            conn = self._get_connection()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO invites (
                            code, label, row_quota, rows_used, is_active, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            record.code,
                            record.label,
                            record.row_quota,
                            record.rows_used,
                            1 if record.is_active else 0,
                            record.created_at.isoformat(),
                            record.updated_at.isoformat(),
                        ),
                    )
            except sqlite3.IntegrityError as exc:
                raise InviteAlreadyExistsError(f"Invite code already exists: {normalized}") from exc
        return record

    def get_invite(self, code: str) -> InviteRecord | None:
        normalized = normalize_invite_code(code)
        if normalized is None:
            return None
        with self._lock:
            conn = self._get_connection()
            row = conn.execute(
                "SELECT * FROM invites WHERE code = ?",
                (normalized,),
            ).fetchone()
            return self._row_to_invite(row) if row is not None else None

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

        with self._lock:
            conn = self._get_connection()
            now_iso = utc_now().isoformat()
            with conn:
                cursor = conn.execute(
                    """
                    UPDATE invites
                    SET rows_used = rows_used + ?, updated_at = ?
                    WHERE code = ? AND is_active = 1 AND (row_quota - rows_used) >= ?
                    """,
                    (validated_rows, now_iso, normalized, validated_rows),
                )
                if cursor.rowcount == 1:
                    updated = conn.execute(
                        "SELECT * FROM invites WHERE code = ?",
                        (normalized,),
                    ).fetchone()
                    assert updated is not None
                    return self._row_to_invite(updated)

            existing = self.get_invite(normalized)
            if existing is None:
                raise InviteNotFoundError(f"Invite code not found: {normalized}")
            if not existing.is_active:
                raise InviteInactiveError(f"Invite code is inactive: {normalized}")
            raise QuotaExceededError(
                f"Requested {validated_rows} rows, but only {existing.remaining_rows} remaining."
            )

    def create_project(self, project: ProjectMetadata) -> ProjectMetadata:
        normalized_project_id = validate_project_id(project.project_id)
        normalized_owner = validate_invite_code(project.owner_invite_code)
        stored_project = project.model_copy(
            update={
                "project_id": normalized_project_id,
                "owner_invite_code": normalized_owner,
            }
        )
        serialized_data = (
            json.dumps(stored_project.project_data, ensure_ascii=False)
            if stored_project.project_data is not None
            else None
        )
        with self._lock:
            conn = self._get_connection()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO projects (
                            project_id, title, owner_invite_code, current_stage,
                            protocol_version, created_at, updated_at, project_data
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            stored_project.project_id,
                            stored_project.title,
                            stored_project.owner_invite_code,
                            stored_project.current_stage,
                            stored_project.protocol_version,
                            stored_project.created_at.isoformat(),
                            stored_project.updated_at.isoformat(),
                            serialized_data,
                        ),
                    )
            except sqlite3.IntegrityError as exc:
                raise ProjectAlreadyExistsError(
                    f"Project already exists: {stored_project.project_id}"
                ) from exc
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
        with self._lock:
            conn = self._get_connection()
            if normalized_owner is not None:
                row = conn.execute(
                    "SELECT * FROM projects WHERE project_id = ? AND owner_invite_code = ?",
                    (normalized_project_id, normalized_owner),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM projects WHERE project_id = ?",
                    (normalized_project_id,),
                ).fetchone()
            return self._row_to_project(row) if row is not None else None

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

        now = utc_now()
        serialized_data = (
            json.dumps(project.project_data, ensure_ascii=False)
            if project.project_data is not None
            else None
        )
        with self._lock:
            conn = self._get_connection()
            with conn:
                existing = conn.execute(
                    "SELECT * FROM projects WHERE project_id = ?",
                    (normalized_project_id,),
                ).fetchone()
                if existing is None:
                    raise ProjectNotFoundError(f"Project not found: {normalized_project_id}")
                if existing["owner_invite_code"] != expected_owner:
                    raise ProjectAccessDeniedError(
                        f"Invite code '{expected_owner}' does not own project '{normalized_project_id}'."
                    )
                conn.execute(
                    """
                    UPDATE projects
                    SET title = ?, current_stage = ?, protocol_version = ?,
                        updated_at = ?, project_data = ?
                    WHERE project_id = ? AND owner_invite_code = ?
                    """,
                    (
                        project.title,
                        project.current_stage,
                        project.protocol_version,
                        now.isoformat(),
                        serialized_data,
                        normalized_project_id,
                        expected_owner,
                    ),
                )
                updated_row = conn.execute(
                    "SELECT * FROM projects WHERE project_id = ?",
                    (normalized_project_id,),
                ).fetchone()
                assert updated_row is not None
                return self._row_to_project(updated_row)

    def list_projects(self, owner_invite_code: str | None = None) -> list[ProjectMetadata]:
        with self._lock:
            conn = self._get_connection()
            if owner_invite_code is not None:
                normalized_owner = normalize_invite_code(owner_invite_code)
                if normalized_owner is None:
                    return []
                rows = conn.execute(
                    "SELECT * FROM projects WHERE owner_invite_code = ? ORDER BY created_at DESC",
                    (normalized_owner,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM projects ORDER BY created_at DESC"
                ).fetchall()
            return [self._row_to_project(row) for row in rows]

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
