from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven configuration for Deductive AI Coder v2."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    APP_VERSION: str = "0.2.0-beta.1"
    GIT_COMMIT_SHA: str = "dev"

    # Strictly server-side secret; never exposed by any API endpoint.
    GEMINI_API_KEY: SecretStr | None = None
    GEMINI_DEFAULT_MODEL: str = "gemini-3.8-flash"
    GEMINI_CODESIGN_MODEL: str = "gemini-3.8-flash"
    GEMINI_SECONDARY_MODEL: str = "gemini-3.8-pro"
    GEMINI_CODING_TEMPERATURE: float = Field(default=0.0, ge=0.0, le=2.0)
    GEMINI_THINKING_LEVEL: Literal["minimal", "low", "medium", "high"] = "low"
    MAX_STAGE1_AI_CALLS_PER_PROJECT: int = Field(default=60, ge=1)

    # Optional local/pilot bootstrap invite code (disabled by default when unset)
    BOOTSTRAP_INVITE_CODE: str | None = None
    BOOTSTRAP_INVITE_QUOTA: int = Field(default=5000, ge=0)

    # Storage backend configuration
    STORAGE_BACKEND: Literal["sqlite", "firestore"] = "sqlite"
    SQLITE_DB_PATH: str = "./data/deductive_ai_coder.sqlite3"

    # Google Cloud Firestore isolation settings for shared GCP projects
    GCP_PROJECT_ID: str | None = None
    FIRESTORE_DATABASE: str = "deductive-ai-coder"
    FIRESTORE_COLLECTION_PREFIX: str = "dac_v2_"

    # Frontend bundle & CORS configuration (set CORS_ORIGINS=[] for single-origin Cloud Run)
    FRONTEND_DIST_DIR: str | None = None
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )

    @field_validator("GIT_COMMIT_SHA", mode="before")
    @classmethod
    def _default_git_commit(cls, value: object) -> str:
        if value is None:
            return "dev"
        cleaned = str(value).strip()
        return cleaned if cleaned else "dev"

    @field_validator("GEMINI_API_KEY", "BOOTSTRAP_INVITE_CODE", mode="before")
    @classmethod
    def _normalize_optional_empty_strings(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw or raw in {'""', "''"}:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON value must be a list of strings.")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [
                cleaned
                for item in raw.split(",")
                if (cleaned := item.strip().strip('"').strip("'").strip())
            ]
        raise ValueError("CORS_ORIGINS must be a list of origin strings or JSON/comma-separated string.")

    @property
    def gemini_configured(self) -> bool:
        return bool(self.GEMINI_API_KEY and self.GEMINI_API_KEY.get_secret_value().strip())

    def resolve_frontend_dist_dir(self) -> Path:
        if self.FRONTEND_DIST_DIR:
            return Path(self.FRONTEND_DIST_DIR).resolve()
        # Default: <repo_root>/frontend/dist relative to backend/app/core/config.py
        repo_root = Path(__file__).resolve().parents[3]
        return (repo_root / "frontend" / "dist").resolve()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
