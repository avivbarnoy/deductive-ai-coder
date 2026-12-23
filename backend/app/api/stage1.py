from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api.auth import require_active_invite
from app.api.projects import (
    ProjectResponse,
    load_owned_project,
    persist_owned_project,
    to_project_response,
)
from app.core.config import Settings
from app.core.models import (
    DecisionLogEntry,
    LiteratureSearchSuggestionRecord,
    ProtocolSnapshot,
    ProtocolVersion,
    ResearchProject,
    Stage1TranscriptTurn,
    utc_now,
)
from app.services.gemini_client import (
    GeminiNotConfiguredError,
    GeminiServiceError,
    GroundingAttribution,
    LiteratureSuggestionItem,
    get_gemini_service,
)
from app.services.prompts import coding_prompt_template_hash
from app.storage.base import BaseStore, InviteRecord

router = APIRouter(prefix="/api/stage1", tags=["stage1"])

MAX_APPROVED_LITERATURE_CHARS = 65_000


class SuggestLiteratureRequest(BaseModel):
    """Compartment A live Google Search discovery request (never touches codebook/literature store)."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    research_topic: str = Field(..., min_length=3, max_length=1000)
    study_context: str = Field(default="", max_length=2000)
    unit_of_analysis: str = Field(default="", max_length=500)


class SuggestLiteratureResponse(BaseModel):
    suggestions: list[LiteratureSuggestionItem]
    search_queries: list[str]
    grounding_attributions: list[GroundingAttribution]
    model_name: str
    stage1_ai_calls_used: int
    max_stage1_ai_calls: int
    project: ProjectResponse


class ApprovedLiteratureInput(BaseModel):
    """In-memory approved literature payload verified against persisted SHA-256 metadata."""

    model_config = ConfigDict(extra="forbid")

    sha256_hash: str = Field(..., min_length=64, max_length=64)
    filename: str = Field(..., min_length=1, max_length=256)
    included_text: str = Field(default="")


class CoDesignRequest(BaseModel):
    """Compartment B Stage 1 AI co-design request."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    researcher_selected_options: dict[str, str] = Field(default_factory=dict)
    researcher_note: str = Field(default="", max_length=4000)
    approved_sources: list[ApprovedLiteratureInput] = Field(default_factory=list)


class CoDesignResponse(BaseModel):
    turn: Stage1TranscriptTurn
    stage1_ai_calls_used: int
    max_stage1_ai_calls: int
    project: ProjectResponse


class ResolveProposalRequest(BaseModel):
    """Explicit researcher resolution of a pending AI codebook proposal."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    turn_index: int = Field(..., ge=1)
    action: Literal["accept_all", "accept_selected", "discard"]
    selected_code_ids: list[str] | None = None
    accept_protocol_settings: bool = True
    rationale: str = Field(default="", max_length=2000)


class FreezeProtocolRequest(BaseModel):
    """Freeze working draft into an immutable hashed ProtocolVersion."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    note: str = Field(default="", max_length=1000)


class FreezeProtocolResponse(BaseModel):
    version: ProtocolVersion
    project: ProjectResponse


def _enforce_stage1_ai_guards(
    *,
    invite: InviteRecord,
    project: ResearchProject,
    settings: Settings,
    request: Request,
) -> None:
    if invite.remaining_rows <= 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tester row quota exhausted. Stage 1 AI calls require remaining row quota.",
        )
    if project.stage1_ai_calls_used >= settings.MAX_STAGE1_AI_CALLS_PER_PROJECT:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Stage 1 AI call limit ({settings.MAX_STAGE1_AI_CALLS_PER_PROJECT}) reached "
                "for this project."
            ),
        )
    service = get_gemini_service(request.app.state)
    if not service.is_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gemini API is not configured on this server (GEMINI_API_KEY missing).",
        )


@router.post("/suggest-literature", response_model=SuggestLiteratureResponse)
def suggest_literature(
    payload: SuggestLiteratureRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> SuggestLiteratureResponse:
    """Compartment A live web search for real published literature (never mutates codebook/sources)."""
    store: BaseStore = request.app.state.store
    settings: Settings = request.app.state.settings
    meta, project = load_owned_project(store, payload.project_id, invite.code)
    _enforce_stage1_ai_guards(invite=invite, project=project, settings=settings, request=request)

    service = get_gemini_service(request.app.state)
    try:
        result = service.suggest_literature_sources(
            research_topic=payload.research_topic,
            study_context=payload.study_context or project.draft_snapshot.study_context,
            unit_of_analysis=payload.unit_of_analysis or project.draft_snapshot.unit_of_analysis,
        )
    except GeminiNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except GeminiServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    search_record = LiteratureSearchSuggestionRecord(
        timestamp_utc=utc_now(),
        query_description=payload.research_topic.strip()[:500],
        model_name=result.model_name,
        suggestions_returned_count=len(result.suggestions),
    )
    updated_project = project.model_copy(
        update={
            "stage1_search_log": [*project.stage1_search_log, search_record],
            "stage1_ai_calls_used": project.stage1_ai_calls_used + 1,
            "updated_at_utc": utc_now(),
        }
    )
    stored_meta, persisted = persist_owned_project(
        store,
        meta,
        updated_project,
        invite.code,
        current_stage=max(meta.current_stage, 1),
    )

    return SuggestLiteratureResponse(
        suggestions=result.suggestions,
        search_queries=result.search_queries,
        grounding_attributions=result.grounding_attributions,
        model_name=result.model_name,
        stage1_ai_calls_used=persisted.stage1_ai_calls_used,
        max_stage1_ai_calls=settings.MAX_STAGE1_AI_CALLS_PER_PROJECT,
        project=to_project_response(stored_meta, persisted),
    )


@router.post("/codesign", response_model=CoDesignResponse)
def run_codesign(
    payload: CoDesignRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> CoDesignResponse:
    """Compartment B Stage 1 AI co-design turn with cryptographic literature firewall enforcement."""
    store: BaseStore = request.app.state.store
    settings: Settings = request.app.state.settings
    meta, project = load_owned_project(store, payload.project_id, invite.code)
    _enforce_stage1_ai_guards(invite=invite, project=project, settings=settings, request=request)

    # Cryptographic Literature Firewall: EVERY submitted literature source MUST exist in
    # project.literature_sources with approved_for_codesign == True, and total chars <= 65,000.
    approved_by_hash = {
        src.sha256_hash.lower(): src
        for src in project.literature_sources
        if src.approved_for_codesign
    }
    total_chars = 0
    approved_hashes_used: list[str] = []
    approved_names: list[str] = []
    literature_blocks: list[str] = []

    for item in payload.approved_sources:
        norm_hash = item.sha256_hash.strip().lower()
        registered = approved_by_hash.get(norm_hash)
        if registered is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Literature firewall rejected '{item.filename}' ({norm_hash[:12]}…): "
                    "source must be uploaded and explicitly approved for AI co-design first."
                ),
            )
        total_chars += len(item.included_text)
        if total_chars > MAX_APPROVED_LITERATURE_CHARS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Approved literature text exceeds the {MAX_APPROVED_LITERATURE_CHARS:,}-character limit."
                ),
            )
        if norm_hash not in approved_hashes_used:
            approved_hashes_used.append(norm_hash)
        approved_names.append(registered.filename)
        literature_blocks.append(
            f"=== Approved Source: {registered.filename} (sha256:{norm_hash[:12]}) ===\n"
            f"{item.included_text.strip()}"
        )

    combined_approved_text = "\n\n".join(literature_blocks)

    service = get_gemini_service(request.app.state)
    try:
        result = service.run_codesign_turn(
            project=project,
            researcher_selected_options=payload.researcher_selected_options,
            researcher_note=payload.researcher_note,
            approved_literature_text=combined_approved_text,
            approved_source_names=approved_names,
        )
    except GeminiNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except GeminiServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    turn = Stage1TranscriptTurn(
        turn_index=len(project.stage1_transcript) + 1,
        timestamp_utc=utc_now(),
        researcher_selected_options=dict(payload.researcher_selected_options),
        researcher_note=payload.researcher_note.strip(),
        approved_source_hashes_used=approved_hashes_used,
        assistant_summary=result.assistant_summary,
        clarifying_questions=result.clarifying_questions,
        proposed_patch=result.proposed_patch,
        proposal_resolution="pending" if result.proposed_patch is not None else "not_applicable",
        resolved_at_utc=None,
        model_name=result.model_name,
        prompt_template_hash=result.prompt_template_hash,
    )

    # IMPORTANT: NEVER overwrite draft_snapshot here — proposals remain pending until explicitly resolved.
    updated_project = project.model_copy(
        update={
            "stage1_transcript": [*project.stage1_transcript, turn],
            "stage1_ai_calls_used": project.stage1_ai_calls_used + 1,
            "updated_at_utc": utc_now(),
        }
    )
    stored_meta, persisted = persist_owned_project(
        store,
        meta,
        updated_project,
        invite.code,
        current_stage=max(meta.current_stage, 1),
    )

    return CoDesignResponse(
        turn=turn,
        stage1_ai_calls_used=persisted.stage1_ai_calls_used,
        max_stage1_ai_calls=settings.MAX_STAGE1_AI_CALLS_PER_PROJECT,
        project=to_project_response(stored_meta, persisted),
    )


@router.post("/resolve-proposal", response_model=ProjectResponse)
def resolve_proposal(
    payload: ResolveProposalRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> ProjectResponse:
    """Apply (accept_all / accept_selected) or discard a pending Stage 1 codebook proposal."""
    store: BaseStore = request.app.state.store
    meta, project = load_owned_project(store, payload.project_id, invite.code)

    target_idx = next(
        (idx for idx, t in enumerate(project.stage1_transcript) if t.turn_index == payload.turn_index),
        None,
    )
    if target_idx is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Co-design turn {payload.turn_index} not found.",
        )

    turn = project.stage1_transcript[target_idx]
    if turn.proposed_patch is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Turn {payload.turn_index} does not contain a codebook proposal.",
        )
    if turn.proposal_resolution != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Proposal on turn {payload.turn_index} is already resolved ({turn.proposal_resolution}).",
        )

    now = utc_now()
    patch = turn.proposed_patch
    new_draft = project.draft_snapshot
    new_resolution: Literal["accepted", "partially_accepted", "discarded"]

    if payload.action == "discard":
        new_resolution = "discarded"
        decision_summary = f"Discarded AI codebook proposal from Stage 1 turn {turn.turn_index}."
    elif payload.action == "accept_all":
        try:
            new_draft = ProtocolSnapshot(
                project_name=project.draft_snapshot.project_name,
                research_question=project.draft_snapshot.research_question,
                unit_of_analysis=project.draft_snapshot.unit_of_analysis,
                study_context=project.draft_snapshot.study_context,
                general_instructions=patch.general_instructions,
                coding_mode=patch.coding_mode,
                allow_hierarchy=patch.allow_hierarchy,
                allow_empty_multicode=patch.allow_empty_multicode,
                codes=[code.model_copy(deep=True) for code in patch.codes],
            )
        except (ValidationError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Could not apply proposal cleanly: {exc}",
            ) from exc
        new_resolution = "accepted"
        decision_summary = (
            f"Accepted full AI codebook proposal from Stage 1 turn {turn.turn_index} "
            f"({len(new_draft.assignable_codes)} assignable codes)."
        )
    else:
        # accept_selected
        selected_set = {cid.strip() for cid in (payload.selected_code_ids or []) if cid.strip()}
        if not selected_set and not payload.accept_protocol_settings:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Select at least one code change or protocol setting to accept.",
            )

        current_codes = list(project.draft_snapshot.codes)
        proposed_by_id = {c.code_id: c for c in patch.codes}
        merged_codes = []
        seen_ids: set[str] = set()

        # Keep/modify/remove existing codes according to selected_set
        for existing in current_codes:
            if existing.code_id in selected_set:
                if existing.code_id in proposed_by_id:
                    merged_codes.append(proposed_by_id[existing.code_id].model_copy(deep=True))
                    seen_ids.add(existing.code_id)
                # Else: existing was removed in patch and selected for removal -> omit
            else:
                merged_codes.append(existing.model_copy(deep=True))
                seen_ids.add(existing.code_id)

        # Append newly added codes that were selected
        for proposed_code in patch.codes:
            if proposed_code.code_id in selected_set and proposed_code.code_id not in seen_ids:
                merged_codes.append(proposed_code.model_copy(deep=True))
                seen_ids.add(proposed_code.code_id)

        next_general = (
            patch.general_instructions
            if payload.accept_protocol_settings
            else project.draft_snapshot.general_instructions
        )
        next_mode = (
            patch.coding_mode
            if payload.accept_protocol_settings
            else project.draft_snapshot.coding_mode
        )
        next_hierarchy = (
            patch.allow_hierarchy
            if payload.accept_protocol_settings
            else project.draft_snapshot.allow_hierarchy
        )
        next_empty_multi = (
            patch.allow_empty_multicode
            if payload.accept_protocol_settings
            else project.draft_snapshot.allow_empty_multicode
        )
        if next_mode == "single":
            next_empty_multi = False

        try:
            new_draft = ProtocolSnapshot(
                project_name=project.draft_snapshot.project_name,
                research_question=project.draft_snapshot.research_question,
                unit_of_analysis=project.draft_snapshot.unit_of_analysis,
                study_context=project.draft_snapshot.study_context,
                general_instructions=next_general,
                coding_mode=next_mode,
                allow_hierarchy=next_hierarchy,
                allow_empty_multicode=next_empty_multi,
                codes=merged_codes,
            )
        except (ValidationError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Selected partial changes violate codebook constraints: {exc}",
            ) from exc

        new_resolution = "partially_accepted"
        decision_summary = (
            f"Partially accepted AI codebook proposal from Stage 1 turn {turn.turn_index} "
            f"({len(selected_set)} selected code change(s))."
        )

    resolved_turn = turn.model_copy(
        update={
            "proposal_resolution": new_resolution,
            "resolved_at_utc": now,
        }
    )
    updated_transcript = list(project.stage1_transcript)
    updated_transcript[target_idx] = resolved_turn

    decision_entry = DecisionLogEntry(
        timestamp_utc=now,
        stage="stage1",
        category="codesign_proposal_resolution",
        summary=decision_summary,
        rationale=payload.rationale.strip() or patch.change_rationale,
    )

    updated_project = project.model_copy(
        update={
            "draft_snapshot": new_draft,
            "stage1_transcript": updated_transcript,
            "decision_log": [*project.decision_log, decision_entry],
            "updated_at_utc": now,
        }
    )
    stored_meta, persisted = persist_owned_project(
        store,
        meta,
        updated_project,
        invite.code,
        current_stage=max(meta.current_stage, 1),
    )
    return to_project_response(stored_meta, persisted)


@router.post("/freeze", response_model=FreezeProtocolResponse)
def freeze_protocol(
    payload: FreezeProtocolRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> FreezeProtocolResponse:
    """Create an immutable ProtocolVersion with snapshot_hash and coding_prompt_template_hash()."""
    store: BaseStore = request.app.state.store
    meta, project = load_owned_project(store, payload.project_id, invite.code)

    try:
        version = project.freeze_current_draft(
            note=payload.note,
            prompt_template_hash=coding_prompt_template_hash(),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    decision_entry = DecisionLogEntry(
        timestamp_utc=version.created_at_utc,
        stage="stage1",
        category="protocol_freeze",
        summary=(
            f"Froze immutable protocol {version.version_id} "
            f"({len(version.snapshot.assignable_codes)} assignable codes, "
            f"{version.snapshot.coding_mode} mode, hash {version.snapshot_hash[:12]}…)."
        ),
        rationale=payload.note.strip() or "Protocol frozen for Stage 2 calibration.",
    )
    updated_project = project.model_copy(
        update={
            "decision_log": [*project.decision_log, decision_entry],
            "updated_at_utc": utc_now(),
        }
    )
    stored_meta, persisted = persist_owned_project(
        store,
        meta,
        updated_project,
        invite.code,
        current_stage=max(meta.current_stage, 2),
    )
    return FreezeProtocolResponse(
        version=version,
        project=to_project_response(stored_meta, persisted),
    )
