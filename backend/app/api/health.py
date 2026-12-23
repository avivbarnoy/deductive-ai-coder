from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.core.config import Settings

router = APIRouter(prefix="/api", tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    app_version: str
    git_commit: str
    storage_backend: Literal["sqlite", "firestore"]
    gemini_configured: bool


@router.get("/health", response_model=HealthResponse)
def get_health(request: Request) -> HealthResponse:
    settings: Settings = request.app.state.settings
    return HealthResponse(
        status="ok",
        app_version=settings.APP_VERSION,
        git_commit=settings.GIT_COMMIT_SHA,
        storage_backend=settings.STORAGE_BACKEND,
        gemini_configured=settings.gemini_configured,
    )
