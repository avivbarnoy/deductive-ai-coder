from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth import require_active_invite
from app.api.projects import (
    ProjectResponse,
    load_owned_project,
    persist_owned_project,
    to_project_response,
)
from app.core.config import Settings
from app.core.models import (
    BatchRunSummaryRecord,
    DecisionLogEntry,
    ProtocolVersion,
    ResearchProject,
    utc_now,
)
from app.services.gemini_client import GeminiNotConfiguredError, get_gemini_service
from app.storage.base import BaseStore, InviteRecord, QuotaExceededError

router = APIRouter(prefix="/api/stage3", tags=["stage3"])


class CodeUnitRequest(BaseModel):
    """Single isolated 1-row batch coding request."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    protocol_version_id: str | None = None
    case_id: str = Field(..., min_length=1, max_length=128)
    text: str = ""
    context: dict[str, str] = Field(default_factory=dict)


class CodeUnitResponse(BaseModel):
    case_id: str
    skipped_blank: bool = False
    assigned_codes: list[str] = Field(default_factory=list)
    assigned_labels: list[str] = Field(default_factory=list)
    protocol_version_id: str
    model_name: str
    ai_error: str | None = None
    remaining_quota: int


class FinalizeBatchRunRequest(BaseModel):
    """Privacy-safe Stage 3 completion summary (extra='forbid' rejects raw participant text)."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    protocol_version_id: str | None = None
    started_at_utc: datetime = Field(default_factory=utc_now)
    completed_at_utc: datetime = Field(default_factory=utc_now)
    model_name: str = ""
    text_column: str = Field(default="", max_length=256)
    context_columns: list[str] = Field(default_factory=list)
    calibration_merge_policy: Literal[
        "uniform_ai",
        "retain_adjudicated_human_on_calibration",
    ] = "uniform_ai"
    total_rows: int = Field(..., ge=0)
    coded_ok_rows: int = Field(..., ge=0)
    blank_skipped_rows: int = Field(default=0, ge=0)
    ai_error_rows: int = Field(default=0, ge=0)
    human_retained_rows: int = Field(default=0, ge=0)
    code_distribution_counts: dict[str, int] = Field(default_factory=dict)


class FinalizeBatchRunResponse(BaseModel):
    batch_run: BatchRunSummaryRecord
    project: ProjectResponse


def _resolve_stage3_version(
    project: ResearchProject,
    requested_version_id: str | None,
) -> ProtocolVersion:
    target_id = (
        requested_version_id
        or project.stage2_approved_version_id
        or project.active_version_id
    )
    if not target_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No frozen protocol version exists. Freeze a protocol in Stage 1 first.",
        )
    version = next((v for v in project.versions if v.version_id == target_id), None)
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Frozen protocol version '{target_id}' not found.",
        )
    return version


@router.post("/code-unit", response_model=CodeUnitResponse)
def code_single_unit(
    payload: CodeUnitRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> CodeUnitResponse:
    """Code one single unit in an isolated Gemini call under atomic server-side row quotas."""
    store: BaseStore = request.app.state.store
    settings: Settings = request.app.state.settings
    _meta, project = load_owned_project(store, payload.project_id, invite.code)
    version = _resolve_stage3_version(project, payload.protocol_version_id)

    # Blank or whitespace-only rows skip Gemini and consume ZERO tester quota.
    if not payload.text.strip():
        return CodeUnitResponse(
            case_id=payload.case_id,
            skipped_blank=True,
            assigned_codes=[],
            assigned_labels=[],
            protocol_version_id=version.version_id,
            model_name=settings.GEMINI_DEFAULT_MODEL,
            ai_error="Blank text; not sent to model",
            remaining_quota=invite.remaining_rows,
        )

    service = get_gemini_service(request.app.state)
    if not service.is_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gemini API is not configured on this server (GEMINI_API_KEY missing).",
        )

    # Atomically deduct 1 quota row BEFORE calling Gemini.
    try:
        updated_invite = store.consume_quota(invite.code, 1)
    except QuotaExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tester row quota exhausted",
        ) from exc

    try:
        result = service.code_case(
            snapshot=version.snapshot,
            text=payload.text,
            context=payload.context or None,
            model_override=settings.GEMINI_DEFAULT_MODEL,
        )
    except GeminiNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return CodeUnitResponse(
        case_id=payload.case_id,
        skipped_blank=False,
        assigned_codes=result.assigned_codes,
        assigned_labels=result.assigned_labels,
        protocol_version_id=version.version_id,
        model_name=result.model_name,
        ai_error=result.ai_error,
        remaining_quota=updated_invite.remaining_rows,
    )


@router.post("/finalize-run", response_model=FinalizeBatchRunResponse)
def finalize_batch_run(
    payload: FinalizeBatchRunRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> FinalizeBatchRunResponse:
    """Record a privacy-safe Stage 3 batch-run summary on ResearchProject and advance to Stage 4."""
    store: BaseStore = request.app.state.store
    settings: Settings = request.app.state.settings
    meta, project = load_owned_project(store, payload.project_id, invite.code)
    version = _resolve_stage3_version(project, payload.protocol_version_id)

    batch_record = BatchRunSummaryRecord(
        started_at_utc=payload.started_at_utc,
        completed_at_utc=payload.completed_at_utc,
        protocol_version_id=version.version_id,
        snapshot_hash=version.snapshot_hash,
        prompt_template_hash=version.prompt_template_hash,
        model_name=(payload.model_name or settings.GEMINI_DEFAULT_MODEL).strip(),
        temperature=settings.GEMINI_CODING_TEMPERATURE,
        thinking_level=settings.GEMINI_THINKING_LEVEL,
        text_column=payload.text_column.strip(),
        context_columns=[c.strip() for c in payload.context_columns if c.strip()],
        calibration_merge_policy=payload.calibration_merge_policy,
        total_rows=payload.total_rows,
        coded_ok_rows=payload.coded_ok_rows,
        blank_skipped_rows=payload.blank_skipped_rows,
        ai_error_rows=payload.ai_error_rows,
        human_retained_rows=payload.human_retained_rows,
        code_distribution_counts={
            str(k): int(v) for k, v in payload.code_distribution_counts.items()
        },
    )

    decision_entry = DecisionLogEntry(
        timestamp_utc=batch_record.completed_at_utc,
        stage="stage3",
        category="batch_run_finalized",
        summary=(
            f"Finalized Stage 3 batch coding on protocol {version.version_id}: "
            f"{batch_record.coded_ok_rows}/{batch_record.total_rows} coded OK, "
            f"{batch_record.blank_skipped_rows} blank skipped, "
            f"{batch_record.ai_error_rows} AI error(s)."
        ),
        rationale=(
            f"Model={batch_record.model_name}, temperature={batch_record.temperature}, "
            f"merge_policy={batch_record.calibration_merge_policy}."
        ),
    )

    updated_project = project.model_copy(
        update={
            "batch_runs": [*project.batch_runs, batch_record],
            "decision_log": [*project.decision_log, decision_entry],
            "updated_at_utc": utc_now(),
        }
    )
    stored_meta, persisted = persist_owned_project(
        store,
        meta,
        updated_project,
        invite.code,
        current_stage=max(meta.current_stage, 4),
    )
    return FinalizeBatchRunResponse(
        batch_run=batch_record,
        project=to_project_response(stored_meta, persisted),
    )
