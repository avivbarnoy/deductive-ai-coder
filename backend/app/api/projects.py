from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth import require_active_invite
from app.core.models import (
    BatchRunSummaryRecord,
    CalibrationRunRecord,
    DecisionLogEntry,
    LiteratureSearchSuggestionRecord,
    LiteratureSourceRecord,
    ProtocolSnapshot,
    ProtocolVersion,
    ReadinessAdvisory,
    ResearchProject,
    Stage0Intake,
    Stage1TranscriptTurn,
    utc_now,
)
from app.services.prompts import coding_prompt_template_hash
from app.storage.base import (
    BaseStore,
    InviteRecord,
    ProjectAccessDeniedError,
    ProjectAlreadyExistsError,
    ProjectMetadata,
    ProjectNotFoundError,
)

router = APIRouter(prefix="/api/projects", tags=["projects"])


class CreateProjectRequest(BaseModel):
    """Strict project creation payload (extra='forbid' rejects raw participant rows)."""

    model_config = ConfigDict(extra="forbid")

    project_id: str | None = None
    project_name: str | None = None
    current_stage: int = Field(default=0, ge=0, le=4)
    stage0: Stage0Intake = Field(default_factory=Stage0Intake)
    draft_snapshot: ProtocolSnapshot | None = None
    decision_log: list[DecisionLogEntry] = Field(default_factory=list)


class UpdateProjectRequest(BaseModel):
    """Strict project update payload (extra='forbid' rejects raw participant rows)."""

    model_config = ConfigDict(extra="forbid")

    current_stage: int | None = Field(default=None, ge=0, le=4)
    stage0: Stage0Intake | None = None
    draft_snapshot: ProtocolSnapshot | None = None
    draft_dirty: bool | None = None
    decision_log: list[DecisionLogEntry] | None = None
    literature_sources: list[LiteratureSourceRecord] | None = None
    freeze_note: str | None = None


class ProjectResponse(BaseModel):
    """Privacy-safe serialized ResearchProject plus workflow stage metadata."""

    project_id: str
    title: str
    current_stage: int = Field(default=0, ge=0, le=4)
    created_at_utc: datetime
    updated_at_utc: datetime
    stage0: Stage0Intake
    draft_snapshot: ProtocolSnapshot
    draft_dirty: bool
    active_version_id: str | None = None
    versions: list[ProtocolVersion] = Field(default_factory=list)
    decision_log: list[DecisionLogEntry] = Field(default_factory=list)
    literature_sources: list[LiteratureSourceRecord] = Field(default_factory=list)
    stage1_transcript: list[Stage1TranscriptTurn] = Field(default_factory=list)
    stage1_search_log: list[LiteratureSearchSuggestionRecord] = Field(default_factory=list)
    stage1_ai_calls_used: int = 0
    calibration_history: list[CalibrationRunRecord] = Field(default_factory=list)
    stage2_approved_version_id: str | None = None
    stage2_gate_rationale: str = ""
    stage2_pilot_case_indices: list[int] = Field(default_factory=list)
    batch_runs: list[BatchRunSummaryRecord] = Field(default_factory=list)
    cognitive_load_warning: str | None = None
    readiness_advisories: list[ReadinessAdvisory] = Field(default_factory=list)


class ProjectListResponse(BaseModel):
    projects: list[ProjectResponse]


def hydrate_project(meta: ProjectMetadata) -> ResearchProject:
    """Reconstruct a validated ResearchProject from stored ProjectMetadata."""
    if meta.project_data is not None:
        return ResearchProject.model_validate(meta.project_data)
    return ResearchProject(
        project_id=meta.project_id,
        created_at_utc=meta.created_at,
        updated_at_utc=meta.updated_at,
        draft_snapshot=ProtocolSnapshot(project_name=meta.title),
    )


def to_project_response(meta: ProjectMetadata, project: ResearchProject) -> ProjectResponse:
    return ProjectResponse(
        project_id=project.project_id,
        title=project.draft_snapshot.project_name or meta.title,
        current_stage=meta.current_stage,
        created_at_utc=project.created_at_utc,
        updated_at_utc=project.updated_at_utc,
        stage0=project.stage0,
        draft_snapshot=project.draft_snapshot,
        draft_dirty=project.draft_dirty,
        active_version_id=project.active_version_id,
        versions=project.versions,
        decision_log=project.decision_log,
        literature_sources=project.literature_sources,
        stage1_transcript=project.stage1_transcript,
        stage1_search_log=project.stage1_search_log,
        stage1_ai_calls_used=project.stage1_ai_calls_used,
        calibration_history=project.calibration_history,
        stage2_approved_version_id=project.stage2_approved_version_id,
        stage2_gate_rationale=project.stage2_gate_rationale,
        stage2_pilot_case_indices=project.stage2_pilot_case_indices,
        batch_runs=project.batch_runs,
        cognitive_load_warning=project.draft_snapshot.cognitive_load_warning,
        readiness_advisories=project.readiness_advisories(),
    )


def load_owned_project(
    store: BaseStore,
    project_id: str,
    owner_invite_code: str,
) -> tuple[ProjectMetadata, ResearchProject]:
    """Load an owner-verified project or raise HTTP 404."""
    meta = store.get_project(project_id, owner_invite_code=owner_invite_code)
    if meta is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    return meta, hydrate_project(meta)


def persist_owned_project(
    store: BaseStore,
    existing_meta: ProjectMetadata,
    project: ResearchProject,
    owner_invite_code: str,
    *,
    current_stage: int | None = None,
) -> tuple[ProjectMetadata, ResearchProject]:
    """Persist an updated ResearchProject with server-side draft_dirty recomputation."""
    active_version = project.get_active_version()
    if active_version is not None:
        server_dirty = project.draft_snapshot.snapshot_hash() != active_version.snapshot_hash
        project = project.model_copy(update={"draft_dirty": server_dirty})

    new_stage = current_stage if current_stage is not None else existing_meta.current_stage
    title = (project.draft_snapshot.project_name or existing_meta.title or "Untitled coding project")[:256]

    updated_meta = ProjectMetadata(
        project_id=existing_meta.project_id,
        title=title,
        owner_invite_code=owner_invite_code,
        current_stage=new_stage,
        protocol_version=project.active_version_id,
        created_at=existing_meta.created_at,
        updated_at=project.updated_at_utc,
        project_data=project.model_dump(mode="json"),
    )
    try:
        stored = store.update_project(updated_meta, owner_invite_code=owner_invite_code)
    except (ProjectNotFoundError, ProjectAccessDeniedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        ) from exc
    return stored, project


_hydrate_project = hydrate_project
_to_project_response = to_project_response


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: CreateProjectRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> ProjectResponse:
    now = utc_now()
    snapshot = (
        payload.draft_snapshot.model_copy(deep=True)
        if payload.draft_snapshot is not None
        else ProtocolSnapshot()
    )
    if payload.project_name is not None and payload.project_name.strip():
        snapshot = snapshot.model_copy(update={"project_name": payload.project_name.strip()})

    project_id = payload.project_id if payload.project_id is not None else f"proj_{uuid4().hex[:12]}"
    try:
        project = ResearchProject(
            project_id=project_id,
            created_at_utc=now,
            updated_at_utc=now,
            stage0=payload.stage0,
            draft_snapshot=snapshot,
            draft_dirty=False,
            active_version_id=None,
            versions=[],
            decision_log=payload.decision_log,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    title = (project.draft_snapshot.project_name or "Untitled coding project")[:256]
    metadata = ProjectMetadata(
        project_id=project.project_id,
        title=title,
        owner_invite_code=invite.code,
        current_stage=payload.current_stage,
        protocol_version=project.active_version_id,
        created_at=now,
        updated_at=now,
        project_data=project.model_dump(mode="json"),
    )

    store: BaseStore = request.app.state.store
    try:
        stored = store.create_project(metadata)
    except ProjectAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Project '{project.project_id}' already exists.",
        ) from exc

    return _to_project_response(stored, project)


@router.get("", response_model=ProjectListResponse)
def list_projects(
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> ProjectListResponse:
    store: BaseStore = request.app.state.store
    records = store.list_projects(owner_invite_code=invite.code)
    items = [_to_project_response(meta, _hydrate_project(meta)) for meta in records]
    return ProjectListResponse(projects=items)


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: str,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> ProjectResponse:
    store: BaseStore = request.app.state.store
    meta = store.get_project(project_id, owner_invite_code=invite.code)
    if meta is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    return _to_project_response(meta, _hydrate_project(meta))


@router.put("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: str,
    payload: UpdateProjectRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> ProjectResponse:
    store: BaseStore = request.app.state.store
    existing_meta = store.get_project(project_id, owner_invite_code=invite.code)
    if existing_meta is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )

    project = _hydrate_project(existing_meta)
    updates: dict[str, object] = {}
    if payload.stage0 is not None:
        updates["stage0"] = payload.stage0
    if payload.draft_snapshot is not None:
        updates["draft_snapshot"] = payload.draft_snapshot
        if payload.draft_dirty is None and project.active_version_id is not None:
            updates["draft_dirty"] = True
    if payload.draft_dirty is not None:
        updates["draft_dirty"] = payload.draft_dirty
    if payload.decision_log is not None:
        updates["decision_log"] = payload.decision_log
    if payload.literature_sources is not None:
        now_ts = utc_now()
        normalized_sources: list[LiteratureSourceRecord] = []
        for src in payload.literature_sources:
            if src.approved_for_codesign and src.approved_at_utc is None:
                normalized_sources.append(src.model_copy(update={"approved_at_utc": now_ts}))
            elif not src.approved_for_codesign:
                normalized_sources.append(src.model_copy(update={"approved_at_utc": None}))
            else:
                normalized_sources.append(src)
        updates["literature_sources"] = normalized_sources

    now = utc_now()
    updates["updated_at_utc"] = now
    project = project.model_copy(update=updates)

    # Always recompute draft_dirty server-side whenever an active frozen version exists,
    # preventing client payloads from falsely marking a modified draft as clean.
    active_version = project.get_active_version()
    if active_version is not None:
        server_dirty = project.draft_snapshot.snapshot_hash() != active_version.snapshot_hash
        project = project.model_copy(update={"draft_dirty": server_dirty})

    if payload.freeze_note is not None:
        try:
            project.freeze_current_draft(
                note=payload.freeze_note,
                prompt_template_hash=coding_prompt_template_hash(),
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

    new_stage = payload.current_stage if payload.current_stage is not None else existing_meta.current_stage
    title = (project.draft_snapshot.project_name or existing_meta.title or "Untitled coding project")[:256]

    updated_meta = ProjectMetadata(
        project_id=existing_meta.project_id,
        title=title,
        owner_invite_code=invite.code,
        current_stage=new_stage,
        protocol_version=project.active_version_id,
        created_at=existing_meta.created_at,
        updated_at=project.updated_at_utc,
        project_data=project.model_dump(mode="json"),
    )

    try:
        stored = store.update_project(updated_meta, owner_invite_code=invite.code)
    except (ProjectNotFoundError, ProjectAccessDeniedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        ) from exc

    return _to_project_response(stored, project)
