from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.storage.base import (
    InviteAlreadyExistsError,
    InviteInactiveError,
    InviteNotFoundError,
    ProjectMetadata,
    QuotaExceededError,
)
from app.storage.firestore_store import FirestoreStore
from app.storage.sqlite_store import SQLiteStore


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


def test_sqlite_store_invite_lifecycle_and_quota_decrement(tmp_path: Path) -> None:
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

        # Valid invite verifies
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

        after_second = store.consume_quota("PILOT-2026", 150)
        assert after_second.rows_used == 250
        assert after_second.remaining_rows == 0

        # Over-quota request fails without mutating usage
        with pytest.raises(QuotaExceededError):
            store.consume_quota("PILOT-2026", 1)
        still_zero = store.get_invite("PILOT-2026")
        assert still_zero is not None
        assert still_zero.rows_used == 250
        assert still_zero.remaining_rows == 0

        # Unknown invite and non-positive rows raise clear errors
        with pytest.raises(InviteNotFoundError):
            store.consume_quota("NO-SUCH-CODE", 1)
        with pytest.raises(ValueError):
            store.consume_quota("PILOT-2026", 0)

        # Project metadata round-trip
        project = ProjectMetadata(
            project_id="proj-001",
            title="Parliamentary Framing Study",
            owner_invite_code="PILOT-2026",
            current_stage=1,
            protocol_version="v1.0",
        )
        store.create_project(project)
        fetched = store.get_project("proj-001")
        assert fetched is not None
        assert fetched.title == "Parliamentary Framing Study"
        assert fetched.current_stage == 1
        assert len(store.list_projects(owner_invite_code="PILOT-2026")) == 1
        assert store.list_projects(owner_invite_code="OTHER") == []
    finally:
        store.close()


def test_verify_invite_endpoint_success_and_rejection(tmp_path: Path) -> None:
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

        # Invalid code rejected
        bad_resp = client.post("/api/auth/verify-invite", json={"invite_code": "INVALID-CODE"})
        assert bad_resp.status_code == 401

        # Inactive code rejected
        inactive_resp = client.post("/api/auth/verify-invite", json={"invite_code": "EUR-INACTIVE"})
        assert inactive_resp.status_code == 401

        # Whitespace-only code rejected
        blank_resp = client.post("/api/auth/verify-invite", json={"invite_code": "   "})
        assert blank_resp.status_code == 401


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
            client.get("/openapi.json"),
            client.get("/api/nonexistent-route"),
        ]

    for resp in responses:
        assert sentinel_secret not in resp.text
        for header_value in resp.headers.values():
            assert sentinel_secret not in header_value


def test_firestore_store_isolation_defaults() -> None:
    settings = Settings(_env_file=None, STORAGE_BACKEND="firestore", GCP_PROJECT_ID="shared-gcp-proj")
    store = FirestoreStore(
        project_id=settings.GCP_PROJECT_ID,
        database=settings.FIRESTORE_DATABASE,
        collection_prefix=settings.FIRESTORE_COLLECTION_PREFIX,
    )
    assert settings.GEMINI_DEFAULT_MODEL == "gemini-3.8-flash"
    assert store.database == "deductive-ai-coder"
    assert store.collection_prefix == "dac_v2_"
    assert store.invites_collection_name == "dac_v2_invites"
    assert store.projects_collection_name == "dac_v2_projects"


def test_static_frontend_served_when_dist_present(tmp_path: Path) -> None:
    dist_dir = tmp_path / "frontend_dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>Deductive AI Coder</body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")

    settings = Settings(
        _env_file=None,
        STORAGE_BACKEND="sqlite",
        SQLITE_DB_PATH=str(tmp_path / "static_test.sqlite3"),
        FRONTEND_DIST_DIR=str(dist_dir),
    )
    app = create_app(settings=settings)

    with TestClient(app) as client:
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "Deductive AI Coder" in root_resp.text

        asset_resp = client.get("/assets/app.js")
        assert asset_resp.status_code == 200
        assert "console.log" in asset_resp.text

        missing_api = client.get("/api/does-not-exist")
        assert missing_api.status_code == 404
        assert missing_api.json() == {"detail": "Not found"}

