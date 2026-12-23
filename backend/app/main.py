from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.auth import router as auth_router
from app.api.files import router as files_router
from app.api.health import router as health_router
from app.api.projects import router as projects_router
from app.api.stage1 import router as stage1_router
from app.api.stage2 import public_router as public_coder2_router
from app.api.stage2 import router as stage2_router
from app.api.stage3 import router as stage3_router
from app.api.stage4 import router as stage4_router
from app.core.config import Settings, get_settings
from app.storage import BaseStore, InviteAlreadyExistsError, create_store, validate_invite_code


def _mount_frontend(app: FastAPI, frontend_dist: Path) -> None:
    index_html = frontend_dist / "index.html"
    if not frontend_dist.is_dir() or not index_html.is_file():
        return

    assets_dir = frontend_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    dist_root = frontend_dist.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_frontend(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")

        if full_path:
            candidate = (dist_root / full_path).resolve()
            if candidate.is_relative_to(dist_root) and candidate.is_file():
                return FileResponse(candidate)

        return FileResponse(index_html)


def create_app(
    settings: Settings | None = None,
    store: BaseStore | None = None,
    gemini_service: Any | None = None,
) -> FastAPI:
    resolved_settings = settings or get_settings()
    resolved_store = store or create_store(resolved_settings)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.store.initialize()
        if resolved_settings.BOOTSTRAP_INVITE_CODE:
            bootstrap_code = validate_invite_code(resolved_settings.BOOTSTRAP_INVITE_CODE)
            if application.state.store.get_invite(bootstrap_code) is None:
                try:
                    application.state.store.create_invite(
                        code=bootstrap_code,
                        row_quota=resolved_settings.BOOTSTRAP_INVITE_QUOTA,
                        label="Bootstrap Invite",
                        is_active=True,
                    )
                except InviteAlreadyExistsError:
                    pass
        try:
            yield
        finally:
            application.state.store.close()

    app = FastAPI(
        title="Deductive AI Coder API",
        version=resolved_settings.APP_VERSION,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.store = resolved_store
    if gemini_service is not None:
        app.state.gemini_service = gemini_service

    if resolved_settings.CORS_ORIGINS:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_settings.CORS_ORIGINS,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["*"],
        )

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(projects_router)
    app.include_router(files_router)
    app.include_router(stage1_router)
    app.include_router(stage2_router)
    app.include_router(public_coder2_router)
    app.include_router(stage3_router)
    app.include_router(stage4_router)

    _mount_frontend(app, resolved_settings.resolve_frontend_dist_dir())

    return app


app = create_app()
