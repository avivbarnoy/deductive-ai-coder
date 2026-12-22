from __future__ import annotations

import tomllib
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from google.api_core import exceptions as gcp_exceptions
from google.cloud.firestore_v1.base_query import FieldFilter

from app.core.config import Settings
from app.main import create_app
from app.storage.base import (
    InviteAlreadyExistsError,
    InviteInactiveError,
    InviteNotFoundError,
    ProjectAlreadyExistsError,
    ProjectMetadata,
    QuotaExceededError,
)
from app.storage.firestore_store import FirestoreStore
from app.storage.sqlite_store import SQLiteStore

UNSAFE_INVITE_CODES = [
    "bad/code",
    "..",
    ".",
    "__reserved__",
    "has space",
    "ab",
    "a" * 65,
    "bad\ncode",
    "bad\x00code",
    "\x0bPILOT-2026",
]


class AlreadyExists(Exception):
    """Lightweight test double matching Firestore AlreadyExists class name without google.api_core."""


class Conflict(Exception):
    """Lightweight test double matching Firestore Conflict class name without google.api_core."""


class FakeDocumentSnapshot:
    def __init__(self, data: dict[str, Any] | None) -> None:
        self._data = deepcopy(data) if data is not None else None

    @property
    def exists(self) -> bool:
        return self._data is not None

    def to_dict(self) -> dict[str, Any] | None:
        return deepcopy(self._data) if self._data is not None else None


class FakeDocumentReference:
    def __init__(self, collection: FakeCollection, doc_id: str) -> None:
        self._collection = collection
        self._doc_id = doc_id

    def create(self, payload: dict[str, Any]) -> None:
        if self._doc_id in self._collection.docs:
            raise AlreadyExists(f"409 duplicate: {self._doc_id}")
        self._collection.docs[self._doc_id] = deepcopy(payload)

    def get(self, transaction: Any | None = None) -> FakeDocumentSnapshot:
        _ = transaction
        return FakeDocumentSnapshot(self._collection.docs.get(self._doc_id))

    def set(self, payload: dict[str, Any]) -> None:
        self._collection.docs[self._doc_id] = deepcopy(payload)


class FakeQuery:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def stream(self) -> list[FakeDocumentSnapshot]:
        return [FakeDocumentSnapshot(doc) for doc in self._docs]


class FakeCollection:
    def __init__(self, name: str, client: FakeFirestoreClient) -> None:
        self.name = name
        self._client = client
        self.docs: dict[str, dict[str, Any]] = {}
        self.where_filters: list[FieldFilter] = []

    def document(self, doc_id: str) -> FakeDocumentReference:
        self._client.document_calls.append((self.name, doc_id))
        if "/" in doc_id or doc_id in {".", ".."} or (doc_id.startswith("__") and doc_id.endswith("__")):
            raise AssertionError(f"Unsafe Firestore document ID reached SDK: {doc_id!r}")
        return FakeDocumentReference(self, doc_id)

    def where(self, *args: Any, filter: Any = None) -> FakeQuery:
        assert not args, "Positional .where() arguments are deprecated; use filter=FieldFilter(...)."
        assert isinstance(filter, FieldFilter), f"Expected FieldFilter, got {type(filter)!r}"
        self.where_filters.append(filter)
        if filter.op_string != "==":
            raise NotImplementedError(f"Unsupported operator in test double: {filter.op_string}")
        matched = [
            doc for doc in self.docs.values() if doc.get(filter.field_path) == filter.value
        ]
        return FakeQuery(matched)

    def stream(self) -> list[FakeDocumentSnapshot]:
        return [FakeDocumentSnapshot(doc) for doc in self.docs.values()]


class FakeTransaction:
    def __init__(self) -> None:
        self._read_only = False
        self._max_attempts = 1
        self._id: bytes | None = None
        self._pending_updates: list[tuple[FakeDocumentReference, dict[str, Any]]] = []

    def _clean_up(self) -> None:
        self._pending_updates.clear()
        self._id = None

    def _begin(self, retry_id: Any = None) -> None:
        _ = retry_id
        self._id = b"fake-txn"
        self._pending_updates.clear()

    def update(self, doc_ref: FakeDocumentReference, updates: dict[str, Any]) -> None:
        self._pending_updates.append((doc_ref, deepcopy(updates)))

    def _commit(self) -> None:
        for doc_ref, updates in self._pending_updates:
            current = doc_ref._collection.docs[doc_ref._doc_id]
            current.update(updates)
        self._pending_updates.clear()
        self._id = None

    def _rollback(self) -> None:
        self._pending_updates.clear()
        self._id = None


class FakeFirestoreClient:
    def __init__(self) -> None:
        self.collections: dict[str, FakeCollection] = {}
        self.document_calls: list[tuple[str, str]] = []

    def collection(self, name: str) -> FakeCollection:
        if name not in self.collections:
            self.collections[name] = FakeCollection(name, self)
        return self.collections[name]

    def transaction(self) -> FakeTransaction:
        return FakeTransaction()

    def close(self) -> None:
        return None


def _make_settings(
    tmp_path: Path,
    *,
    gemini_api_key: str | None = None,
    git_commit_sha: str = "abc1234",
) -> Settings:
    return Settings(
        _env_file=None,
        APP_VERSION="0.2.0-alpha.1",
        GIT_COMMIT_SHA=git_commit_sha,
        GEMINI_API_KEY=gemini_api_key,
        STORAGE_BACKEND="sqlite",
        SQLITE_DB_PATH=str(tmp_path / "test_dac.sqlite3"),
        FRONTEND_DIST_DIR=str(tmp_path / "nonexistent_dist"),
    )


def test_health_endpoint_without_gemini_key(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, gemini_api_key=None, git_commit_sha="dev")
    app = create_app(settings=settings)

    with TestClient(app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {
        "status",
        "app_version",
        "git_commit",
        "storage_backend",
        "gemini_configured",
    }
    assert body["status"] == "ok"
    assert body["app_version"] == "0.2.0-alpha.1"
    assert body["git_commit"] == "dev"
    assert body["storage_backend"] == "sqlite"
    assert body["gemini_configured"] is False


def test_health_endpoint_with_gemini_key_sets_configured_true(tmp_path: Path) -> None:
    secret_key = "SUPER_SECRET_TEST_GEMINI_KEY_987654"
    settings = _make_settings(tmp_path, gemini_api_key=secret_key, git_commit_sha="31f538f")
    app = create_app(settings=settings)

    with TestClient(app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app_version"] == "0.2.0-alpha.1"
    assert body["git_commit"] == "31f538f"
    assert body["storage_backend"] == "sqlite"
    assert body["gemini_configured"] is True
    assert secret_key not in response.text


def test_sqlite_store_invite_lifecycle_quota_and_duplicate_projects(tmp_path: Path) -> None:
    store = SQLiteStore(db_path=tmp_path / "invites.sqlite3")
    store.initialize()
    try:
        created = store.create_invite(code="PILOT-2026", row_quota=250, label="Pilot Reviewer 1")
        assert created.code == "PILOT-2026"
        assert created.label == "Pilot Reviewer 1"
        assert created.row_quota == 250
        assert created.rows_used == 0
        assert created.remaining_rows == 250
        assert created.is_active is True

        # Duplicate invite is rejected
        with pytest.raises(InviteAlreadyExistsError):
            store.create_invite(code="PILOT-2026", row_quota=100)

        # Valid invite verifies (trimming surrounding whitespace)
        verified = store.verify_invite("  PILOT-2026  ")
        assert verified is not None
        assert verified.remaining_rows == 250

        # Unknown invite returns None
        assert store.verify_invite("UNKNOWN-CODE") is None

        # Inactive invite does not verify and cannot consume quota
        store.create_invite(code="DISABLED-1", row_quota=50, is_active=False)
        assert store.verify_invite("DISABLED-1") is None
        with pytest.raises(InviteInactiveError):
            store.consume_quota("DISABLED-1", 5)

        # Quota decrement updates rows_used and remaining_rows
        after_first = store.consume_quota("PILOT-2026", 100)
        assert after_first.rows_used == 100
        assert after_first.remaining_rows == 150

        # Excess quota request while balance is positive leaves balance unchanged
        with pytest.raises(QuotaExceededError):
            store.consume_quota("PILOT-2026", 151)
        unchanged = store.get_invite("PILOT-2026")
        assert unchanged is not None
        assert unchanged.rows_used == 100
        assert unchanged.remaining_rows == 150

        after_second = store.consume_quota("PILOT-2026", 150)
        assert after_second.rows_used == 250
        assert after_second.remaining_rows == 0

        # Over-quota request at zero remaining fails without mutating usage
        with pytest.raises(QuotaExceededError):
            store.consume_quota("PILOT-2026", 1)
        still_zero = store.get_invite("PILOT-2026")
        assert still_zero is not None
        assert still_zero.rows_used == 250
        assert still_zero.remaining_rows == 0

        # Unknown invite raises InviteNotFoundError
        with pytest.raises(InviteNotFoundError):
            store.consume_quota("NO-SUCH-CODE", 1)

        # Project metadata round-trip and duplicate rejection
        project = ProjectMetadata(
            project_id="proj-001",
            title="Parliamentary Framing Study",
            owner_invite_code="PILOT-2026",
            current_stage=1,
            protocol_version="v1.0",
        )
        store.create_project(project)
        with pytest.raises(ProjectAlreadyExistsError):
            store.create_project(project)

        fetched = store.get_project("proj-001")
        assert fetched is not None
        assert fetched.title == "Parliamentary Framing Study"
        assert fetched.current_stage == 1
        assert len(store.list_projects(owner_invite_code="PILOT-2026")) == 1
        assert store.list_projects(owner_invite_code="OTHER") == []
    finally:
        store.close()


def test_sqlite_store_concurrent_quota_consumption(tmp_path: Path) -> None:
    store = SQLiteStore(db_path=tmp_path / "concurrent.sqlite3")
    store.initialize()
    try:
        store.create_invite(code="CONCURRENT-01", row_quota=100, label="Concurrency Test")

        def _try_consume(_: int) -> bool:
            try:
                store.consume_quota("CONCURRENT-01", 10)
                return True
            except QuotaExceededError:
                return False

        with ThreadPoolExecutor(max_workers=12) as pool:
            outcomes = list(pool.map(_try_consume, range(20)))

        assert outcomes.count(True) == 10
        assert outcomes.count(False) == 10
        final_record = store.get_invite("CONCURRENT-01")
        assert final_record is not None
        assert final_record.rows_used == 100
        assert final_record.remaining_rows == 0
    finally:
        store.close()


@pytest.mark.parametrize("bad_code", UNSAFE_INVITE_CODES)
def test_unsafe_invite_codes_rejected_across_sqlite_firestore_and_api(
    tmp_path: Path, bad_code: str
) -> None:
    # 1. SQLiteStore
    sqlite_store = SQLiteStore(db_path=tmp_path / "unsafe.sqlite3")
    sqlite_store.initialize()
    try:
        with pytest.raises(ValueError):
            sqlite_store.create_invite(code=bad_code, row_quota=100)
        assert sqlite_store.get_invite(bad_code) is None
        assert sqlite_store.verify_invite(bad_code) is None
        with pytest.raises(InviteNotFoundError):
            sqlite_store.consume_quota(bad_code, 1)
    finally:
        sqlite_store.close()

    # 2. Mocked FirestoreStore: must never call SDK .document() with unsafe IDs
    fake_client = FakeFirestoreClient()
    firestore_store = FirestoreStore(
        project_id="shared-gcp-proj",
        database="deductive-ai-coder",
        collection_prefix="dac_v2_",
        client=fake_client,
    )
    with pytest.raises(ValueError):
        firestore_store.create_invite(code=bad_code, row_quota=100)
    assert firestore_store.get_invite(bad_code) is None
    assert firestore_store.verify_invite(bad_code) is None
    with pytest.raises(InviteNotFoundError):
        firestore_store.consume_quota(bad_code, 1)
    assert fake_client.document_calls == []

    # 3. API endpoint: clean 401 without touching SDK
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings, store=firestore_store)
    with TestClient(app) as client:
        resp = client.post("/api/auth/verify-invite", json={"invite_code": bad_code})
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Invalid or inactive invite code."}
    assert fake_client.document_calls == []


@pytest.mark.parametrize("bad_quota", [1.5, True, False, -1, -100])
def test_invalid_row_quota_rejected_on_create_invite(tmp_path: Path, bad_quota: Any) -> None:
    sqlite_store = SQLiteStore(db_path=tmp_path / "bad_quota.sqlite3")
    sqlite_store.initialize()
    try:
        with pytest.raises(ValueError):
            sqlite_store.create_invite(code="VALID-QUOTA-01", row_quota=bad_quota)
    finally:
        sqlite_store.close()

    fake_client = FakeFirestoreClient()
    firestore_store = FirestoreStore(client=fake_client)
    with pytest.raises(ValueError):
        firestore_store.create_invite(code="VALID-QUOTA-01", row_quota=bad_quota)
    assert fake_client.document_calls == []


@pytest.mark.parametrize("bad_rows", [1.5, True, False, 0, -1, -10])
def test_invalid_rows_argument_rejected_on_consume_quota(tmp_path: Path, bad_rows: Any) -> None:
    sqlite_store = SQLiteStore(db_path=tmp_path / "bad_consume.sqlite3")
    sqlite_store.initialize()
    try:
        sqlite_store.create_invite(code="VALID-CONSUME-01", row_quota=100)
        with pytest.raises(ValueError):
            sqlite_store.consume_quota("VALID-CONSUME-01", bad_rows)
        record = sqlite_store.get_invite("VALID-CONSUME-01")
        assert record is not None
        assert record.rows_used == 0
    finally:
        sqlite_store.close()

    fake_client = FakeFirestoreClient()
    firestore_store = FirestoreStore(client=fake_client)
    firestore_store.create_invite(code="VALID-CONSUME-01", row_quota=100)
    with pytest.raises(ValueError):
        firestore_store.consume_quota("VALID-CONSUME-01", bad_rows)
    fs_record = firestore_store.get_invite("VALID-CONSUME-01")
    assert fs_record is not None
    assert fs_record.rows_used == 0


def test_firestore_store_isolation_quota_projects_and_field_filter() -> None:
    settings = Settings(_env_file=None, STORAGE_BACKEND="firestore", GCP_PROJECT_ID="shared-gcp-proj")
    fake_client = FakeFirestoreClient()
    store = FirestoreStore(
        project_id=settings.GCP_PROJECT_ID,
        database=settings.FIRESTORE_DATABASE,
        collection_prefix=settings.FIRESTORE_COLLECTION_PREFIX,
        client=fake_client,
    )
    assert settings.GEMINI_DEFAULT_MODEL == "gemini-3.8-flash"
    assert store.database == "deductive-ai-coder"
    assert store.collection_prefix == "dac_v2_"
    assert store.invites_collection_name == "dac_v2_invites"
    assert store.projects_collection_name == "dac_v2_projects"

    store.create_invite(code="FS-PILOT-01", row_quota=100, label="Firestore Pilot")
    with pytest.raises(InviteAlreadyExistsError):
        store.create_invite(code="FS-PILOT-01", row_quota=50)

    after = store.consume_quota("FS-PILOT-01", 40)
    assert after.rows_used == 40
    assert after.remaining_rows == 60

    # Excess quota leaves positive balance untouched
    with pytest.raises(QuotaExceededError):
        store.consume_quota("FS-PILOT-01", 61)
    unchanged = store.get_invite("FS-PILOT-01")
    assert unchanged is not None
    assert unchanged.rows_used == 40
    assert unchanged.remaining_rows == 60

    # Project creation rejects duplicate project_id identically to SQLite
    project_1 = ProjectMetadata(
        project_id="fs-proj-1",
        title="Media Framing Corpus",
        owner_invite_code="FS-PILOT-01",
        current_stage=2,
    )
    project_2 = ProjectMetadata(
        project_id="fs-proj-2",
        title="Policy Debate Corpus",
        owner_invite_code="FS-PILOT-02",
        current_stage=0,
    )
    store.create_project(project_1)
    with pytest.raises(ProjectAlreadyExistsError):
        store.create_project(project_1)
    store.create_project(project_2)

    # list_projects uses FieldFilter cleanly
    filtered = store.list_projects(owner_invite_code="FS-PILOT-01")
    assert [p.project_id for p in filtered] == ["fs-proj-1"]
    projects_col = fake_client.collections["dac_v2_projects"]
    assert len(projects_col.where_filters) == 1
    assert projects_col.where_filters[0].field_path == "owner_invite_code"
    assert projects_col.where_filters[0].value == "FS-PILOT-01"


def test_verify_invite_endpoint_success_rejection_and_schema_validation(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    store = SQLiteStore(db_path=tmp_path / "api_invites.sqlite3")
    app = create_app(settings=settings, store=store)

    with TestClient(app) as client:
        store.create_invite(code="EUR-TESTER-01", row_quota=500, label="Erasmus Pilot")
        store.create_invite(code="EUR-INACTIVE", row_quota=100, is_active=False)

        ok_resp = client.post("/api/auth/verify-invite", json={"invite_code": "EUR-TESTER-01"})
        assert ok_resp.status_code == 200
        assert ok_resp.json() == {
            "valid": True,
            "label": "Erasmus Pilot",
            "row_quota": 500,
            "rows_used": 0,
            "remaining_rows": 500,
        }

        # Decrement quota and confirm endpoint reflects updated remaining quota
        store.consume_quota("EUR-TESTER-01", 120)
        updated_resp = client.post("/api/auth/verify-invite", json={"invite_code": " EUR-TESTER-01 "})
        assert updated_resp.status_code == 200
        assert updated_resp.json()["rows_used"] == 120
        assert updated_resp.json()["remaining_rows"] == 380

        # Invalid, inactive, and whitespace-only codes return 401
        assert client.post("/api/auth/verify-invite", json={"invite_code": "INVALID-CODE"}).status_code == 401
        assert client.post("/api/auth/verify-invite", json={"invite_code": "EUR-INACTIVE"}).status_code == 401
        assert client.post("/api/auth/verify-invite", json={"invite_code": "   "}).status_code == 401

        # Empty, missing, or oversized (>128) payloads return 422 at schema boundary
        assert client.post("/api/auth/verify-invite", json={"invite_code": ""}).status_code == 422
        assert client.post("/api/auth/verify-invite", json={}).status_code == 422
        assert client.post("/api/auth/verify-invite", json={"invite_code": "A" * 129}).status_code == 422


def test_no_endpoint_leaks_gemini_api_key_or_secrets(tmp_path: Path) -> None:
    sentinel_secret = "AIzaSy-TEST-SENTINEL-DO-NOT-LEAK-778899"
    settings = _make_settings(tmp_path, gemini_api_key=sentinel_secret)
    store = SQLiteStore(db_path=tmp_path / "secret_check.sqlite3")
    app = create_app(settings=settings, store=store)

    assert sentinel_secret not in repr(settings)
    assert sentinel_secret not in str(settings)

    with TestClient(app) as client:
        store.create_invite(code="VALID-INVITE", row_quota=100, label="Tester")
        responses = [
            client.get("/api/health"),
            client.post("/api/auth/verify-invite", json={"invite_code": "VALID-INVITE"}),
            client.post("/api/auth/verify-invite", json={"invite_code": "WRONG-INVITE"}),
            client.post("/api/auth/verify-invite", json={"invite_code": ""}),
            client.get("/openapi.json"),
            client.get("/api/nonexistent-route"),
        ]

    for resp in responses:
        assert sentinel_secret not in resp.text
        for header_value in resp.headers.values():
            assert sentinel_secret not in header_value


def test_cors_origins_empty_in_production_disables_cors_middleware(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Default local dev retains localhost Vite origins
    dev_settings = Settings(_env_file=None, SQLITE_DB_PATH=str(tmp_path / "dev.sqlite3"))
    assert "http://localhost:5173" in dev_settings.CORS_ORIGINS
    assert "http://127.0.0.1:5173" in dev_settings.CORS_ORIGINS

    # Explicit CORS_ORIGINS=[] env var produces empty list and omits CORSMiddleware
    monkeypatch.setenv("CORS_ORIGINS", "[]")
    prod_settings = Settings(_env_file=None, SQLITE_DB_PATH=str(tmp_path / "prod.sqlite3"))
    assert prod_settings.CORS_ORIGINS == []

    prod_app = create_app(settings=prod_settings)
    assert not any(m.cls is CORSMiddleware for m in prod_app.user_middleware)

    # Literal empty quotes also parse cleanly to []
    monkeypatch.setenv("CORS_ORIGINS", '""')
    quoted_double = Settings(_env_file=None, SQLITE_DB_PATH=str(tmp_path / "prod2.sqlite3"))
    assert quoted_double.CORS_ORIGINS == []

    monkeypatch.setenv("CORS_ORIGINS", "''")
    quoted_single = Settings(_env_file=None, SQLITE_DB_PATH=str(tmp_path / "prod3.sqlite3"))
    assert quoted_single.CORS_ORIGINS == []


@pytest.mark.parametrize(
    "conflict_exc",
    [
        gcp_exceptions.Conflict("409 duplicate"),
        gcp_exceptions.AlreadyExists("409 duplicate"),
        Conflict("409 duplicate"),
        AlreadyExists("409 duplicate"),
    ],
)
def test_firestore_create_project_and_invite_translate_typed_conflicts(
    conflict_exc: Exception,
) -> None:
    class _RaisingDocRef:
        def create(self, payload: dict[str, Any]) -> None:
            _ = payload
            raise conflict_exc

    class _RaisingCollection:
        def document(self, doc_id: str) -> _RaisingDocRef:
            _ = doc_id
            return _RaisingDocRef()

    class _RaisingClient:
        def collection(self, name: str) -> _RaisingCollection:
            _ = name
            return _RaisingCollection()

    store = FirestoreStore(client=_RaisingClient())
    project = ProjectMetadata(
        project_id="dup-proj-409",
        title="Duplicate Project",
        owner_invite_code="PILOT-2026",
    )

    with pytest.raises(ProjectAlreadyExistsError):
        store.create_project(project)

    with pytest.raises(InviteAlreadyExistsError) as invite_exc_info:
        store.create_invite(code="PILOT-2026", row_quota=50)
    assert isinstance(invite_exc_info.value, ValueError)


def test_firestore_conflict_detection_does_not_match_unrelated_message_substrings() -> None:
    class _RuntimeErrorDocRef:
        def create(self, payload: dict[str, Any]) -> None:
            _ = payload
            raise RuntimeError("transient error: already exists in cache")

    class _RuntimeErrorCollection:
        def document(self, doc_id: str) -> _RuntimeErrorDocRef:
            _ = doc_id
            return _RuntimeErrorDocRef()

    class _RuntimeErrorClient:
        def collection(self, name: str) -> _RuntimeErrorCollection:
            _ = name
            return _RuntimeErrorCollection()

    store = FirestoreStore(client=_RuntimeErrorClient())
    project = ProjectMetadata(
        project_id="non-conflict-proj",
        title="Non-conflict Error Test",
        owner_invite_code="PILOT-2026",
    )
    with pytest.raises(RuntimeError):
        store.create_project(project)


def test_duplicate_invite_parity_sqlite_and_firestore(tmp_path: Path) -> None:
    assert issubclass(InviteAlreadyExistsError, ValueError)

    sqlite_store = SQLiteStore(db_path=tmp_path / "dup_invite.sqlite3")
    sqlite_store.initialize()
    try:
        sqlite_store.create_invite(code="PARITY-01", row_quota=100)
        with pytest.raises(InviteAlreadyExistsError) as sqlite_exc:
            sqlite_store.create_invite(code="PARITY-01", row_quota=200)
        assert isinstance(sqlite_exc.value, ValueError)
    finally:
        sqlite_store.close()

    fs_store = FirestoreStore(client=FakeFirestoreClient())
    fs_store.create_invite(code="PARITY-01", row_quota=100)
    with pytest.raises(InviteAlreadyExistsError) as fs_exc:
        fs_store.create_invite(code="PARITY-01", row_quota=200)
    assert isinstance(fs_exc.value, ValueError)


def test_backend_dependency_floors_consistent_across_manifests() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    requirements_lines = [
        line.strip()
        for line in (backend_dir / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    requirements_dev_lines = [
        line.strip()
        for line in (backend_dir / "requirements-dev.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    pyproject = tomllib.loads((backend_dir / "pyproject.toml").read_text(encoding="utf-8"))
    project_deps = pyproject["project"]["dependencies"]
    dev_deps = pyproject["project"]["optional-dependencies"]["dev"]

    assert "pydantic-settings>=2.7.0,<3.0.0" in requirements_lines
    assert "pydantic-settings>=2.7.0,<3.0.0" in project_deps
    assert "fastapi>=0.168.4,<1.0.0" in requirements_lines
    assert "fastapi>=0.168.4,<1.0.0" in project_deps
    assert "httpx2>=2.0.0,<3.0.0" in requirements_dev_lines
    assert "httpx2>=2.0.0,<3.0.0" in dev_deps
    assert all(not dep.startswith("httpx>") and not dep.startswith("httpx=") for dep in dev_deps)


def test_static_frontend_spa_fallback_api_404_and_path_traversal_containment(tmp_path: Path) -> None:
    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_text("TOP_SECRET_OUTSIDE_DIST", encoding="utf-8")

    dist_dir = tmp_path / "frontend_dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><body>Deductive AI Coder SPA</body></html>",
        encoding="utf-8",
    )
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")

    settings = Settings(
        _env_file=None,
        STORAGE_BACKEND="sqlite",
        SQLITE_DB_PATH=str(tmp_path / "static_test.sqlite3"),
        FRONTEND_DIST_DIR=str(dist_dir),
    )
    app = create_app(settings=settings)

    with TestClient(app) as client:
        # Root & static assets
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "Deductive AI Coder SPA" in root_resp.text

        asset_resp = client.get("/assets/app.js")
        assert asset_resp.status_code == 200
        assert "console.log" in asset_resp.text

        # SPA deep-link routes fall back to index.html
        deep_link = client.get("/stage/2/calibration")
        assert deep_link.status_code == 200
        assert "Deductive AI Coder SPA" in deep_link.text

        # Unmatched /api/* paths return JSON 404 (never HTML)
        missing_api = client.get("/api/does-not-exist")
        assert missing_api.status_code == 404
        assert missing_api.json() == {"detail": "Not found"}

        missing_nested_api = client.get("/api/auth/nonexistent")
        assert missing_nested_api.status_code == 404
        assert missing_nested_api.json() == {"detail": "Not found"}

        # Path traversal attempts never leak files outside frontend_dist
        for traversal_path in [
            "/../outside_secret.txt",
            "/%2e%2e/outside_secret.txt",
            "/assets/../../outside_secret.txt",
        ]:
            traversal_resp = client.get(traversal_path)
            assert "TOP_SECRET_OUTSIDE_DIST" not in traversal_resp.text

    # Direct invocation of the catch-all handler with an unnormalized relative traversal path
    serve_route = next(route for route in app.routes if getattr(route, "path", None) == "/{full_path:path}")
    direct_resp = serve_route.endpoint("../outside_secret.txt")
    assert Path(direct_resp.path).resolve() == (dist_dir / "index.html").resolve()
