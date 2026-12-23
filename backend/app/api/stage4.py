from __future__ import annotations

import json
import re
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth import require_active_invite
from app.api.projects import load_owned_project
from app.core.config import Settings
from app.services.audit import build_audit_record
from app.services.data_io import (
    looks_like_identifier_column,
    to_csv_bytes,
    to_sav_bytes,
    to_xlsx_bytes,
)
from app.services.report_docx import generate_methodology_report_docx
from app.storage.base import BaseStore, InviteRecord

router = APIRouter(prefix="/api/stage4", tags=["stage4"])


class ExportDatasetRequest(BaseModel):
    """Dataset export request supporting .csv, .xlsx, and .sav with strict PII guardrails."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    format: Literal["csv", "xlsx", "sav"]
    rows: list[dict[str, Any]] = Field(..., min_length=1)
    columns: list[str] | None = None
    filename_stem: str = Field(default="coded_dataset", min_length=1, max_length=128)


def _safe_download_stem(stem: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", stem.strip()).strip("_")
    return cleaned or "coded_dataset"


@router.get("/projects/{project_id}/report.docx")
def download_methodology_report_docx(
    project_id: str,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> Response:
    """Download the publication-ready Word (.docx) Study Summary + Methodological Appendix."""
    store: BaseStore = request.app.state.store
    settings: Settings = request.app.state.settings
    _meta, project = load_owned_project(store, project_id, invite.code)

    docx_bytes = generate_methodology_report_docx(project, settings)
    filename = f"{_safe_download_stem(project.project_id)}_methodological_appendix.docx"
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/projects/{project_id}/audit.json")
def download_audit_json(
    project_id: str,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> Response:
    """Download the complete machine-readable, strictly PII-free JSON audit record."""
    store: BaseStore = request.app.state.store
    settings: Settings = request.app.state.settings
    _meta, project = load_owned_project(store, project_id, invite.code)

    audit_payload = build_audit_record(project, settings)
    body = json.dumps(audit_payload, indent=2, ensure_ascii=False).encode("utf-8")
    filename = f"{_safe_download_stem(project.project_id)}_audit.json"
    return Response(
        content=body,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/export-dataset")
def export_coded_dataset(
    payload: ExportDatasetRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> Response:
    """Generate .csv, .xlsx, or .sav downloads while enforcing Stage 0 PII stripping boundaries."""
    store: BaseStore = request.app.state.store
    _meta, project = load_owned_project(store, payload.project_id, invite.code)

    df = pd.DataFrame(payload.rows)
    if payload.columns:
        ordered = [c for c in payload.columns if c in df.columns]
        remaining = [c for c in df.columns if c not in ordered]
        df = df[ordered + remaining]

    # Server-side privacy defense-in-depth when Stage 0 PII local stripping is active
    if project.stage0.pii_handling_mode == "pii_local_strip":
        flagged_id_cols = [
            str(col)
            for col in df.columns
            if str(col).upper() != "CASE_ID" and looks_like_identifier_column(str(col))
        ]
        if flagged_id_cols:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Local PII stripping mode blocks transmitting identifier columns to the server "
                    f"({', '.join(flagged_id_cols)}). Export merged CSV/XLSX locally in the browser "
                    "or export stripped CASE_ID + coded columns only for SPSS (.sav)."
                ),
            )

    safe_stem = _safe_download_stem(payload.filename_stem)
    if payload.format == "csv":
        return Response(
            content=to_csv_bytes(df),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_stem}.csv"'},
        )
    if payload.format == "xlsx":
        return Response(
            content=to_xlsx_bytes(df, sheet_name="coded_data"),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{safe_stem}.xlsx"'},
        )

    # SPSS .sav with explicit column-name mapping metadata header
    sav_bytes, mapping = to_sav_bytes(df)
    return Response(
        content=sav_bytes,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_stem}.sav"',
            "X-SPSS-Column-Mapping": json.dumps(mapping, ensure_ascii=True),
            "Access-Control-Expose-Headers": "X-SPSS-Column-Mapping, Content-Disposition",
        },
    )
