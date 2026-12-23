from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth import require_active_invite
from app.api.files import _read_bounded_upload
from app.api.projects import (
    ProjectResponse,
    load_owned_project,
    persist_owned_project,
    to_project_response,
)
from app.core.config import Settings
from app.core.models import (
    CalibrationRunRecord,
    DecisionLogEntry,
    ProposedProtocolPatch,
    ProtocolSnapshot,
    ProtocolVersion,
    ResearchProject,
    utc_now,
)
from app.services.data_io import (
    MAX_TABULAR_FILE_BYTES,
    ParsedHumanCodingSheet,
    build_coder2_workbook_bytes,
    parse_human_coding_sheet_bytes,
)
from app.services.gemini_client import (
    GeminiNotConfiguredError,
    GeminiServiceError,
    get_gemini_service,
    validate_and_normalize_assigned_codes,
)
from app.services.reliability import (
    CalibrationPhase,
    CalibrationReliabilityReport,
    SampleSizeRecommendation,
    SamplingMethod,
    SubsampleSelection,
    compute_calibration_reliability,
    compute_repeatability_metrics,
    draw_calibration_subsample,
    recommend_calibration_sample_size,
)
from app.storage.base import (
    BaseStore,
    Coder2AssignmentExpiredError,
    Coder2AssignmentNotFoundError,
    Coder2AssignmentRecord,
    InviteRecord,
    ProjectAccessDeniedError,
    QuotaExceededError,
)

router = APIRouter(prefix="/api/stage2", tags=["stage2"])
public_router = APIRouter(prefix="/api/public/coder2", tags=["public-coder2"])


class RecommendSampleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_n: int = Field(..., ge=1, le=5_000_000)
    method: SamplingMethod = "lacy_riffe_95"
    pct: float = Field(default=0.15, gt=0.0, le=1.0)
    custom_n: int | None = Field(default=None, ge=1)
    phase: CalibrationPhase = "formal_2b"
    pilot_n: int = Field(default=25, ge=5, le=100)
    seed: int = 42
    excluded_indices: list[int] = Field(default_factory=list)
    retest_same_rows: bool = False


class RecommendSampleResponse(BaseModel):
    recommendation: SampleSizeRecommendation
    subsample: SubsampleSelection


class Coder2CaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(..., min_length=1, max_length=128)
    text: str = ""
    context: dict[str, str] = Field(default_factory=dict)


class Coder2WorkbookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    protocol_version_id: str | None = None
    cases: list[Coder2CaseInput] = Field(..., min_length=1, max_length=1000)


class CreateCoder2LinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    protocol_version_id: str | None = None
    cases: list[Coder2CaseInput] = Field(..., min_length=1, max_length=500)
    expires_days: int = Field(default=7, ge=1, le=14)


class Coder2LinkStatusResponse(BaseModel):
    token: str
    share_path: str
    project_id: str
    protocol_version_id: str
    case_count: int
    submitted: bool
    coder_label: str = ""
    submitted_at_utc: datetime | None = None
    submitted_codes: dict[str, list[str]] | None = None
    expires_at_utc: datetime
    purged_at_utc: datetime | None = None


class PublicCoder2AssignmentResponse(BaseModel):
    protocol_version_id: str
    snapshot: ProtocolSnapshot
    cases: list[dict[str, Any]]
    already_submitted: bool
    coder_label: str = ""
    expires_at_utc: datetime


class PublicCoder2SubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    coder_label: str = Field(default="Coder 2", max_length=120)
    submitted_codes: dict[str, list[str]] = Field(..., min_length=1)


class PublicCoder2SubmitResponse(BaseModel):
    status: Literal["submitted"] = "submitted"
    cases_submitted: int
    submitted_at_utc: datetime


class CalibrationCaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(..., min_length=1, max_length=128)
    text: str = ""
    context: dict[str, str] = Field(default_factory=dict)
    human1_codes: list[str] | None = None
    human2_codes: list[str] | None = None


class RunCalibrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    protocol_version_id: str | None = None
    cases: list[CalibrationCaseInput] = Field(..., min_length=2, max_length=500)
    include_human2: bool = False
    include_second_ai: bool = False
    phase: CalibrationPhase = "formal_2b"
    is_unseen_assessment: bool = True
    total_corpus_n: int = Field(..., ge=1)
    sampling_method: str = "lacy_riffe_95"
    sampling_seed: int | None = None
    selected_row_indices: list[int] = Field(default_factory=list)
    n_boot: int = Field(default=2000, ge=100, le=5000)


class CalibrationCaseResult(BaseModel):
    case_id: str
    text: str
    context: dict[str, str] = Field(default_factory=dict)
    coder_assignments: dict[str, list[str] | None] = Field(default_factory=dict)
    ai_errors: dict[str, str | None] = Field(default_factory=dict)
    is_disagreement: bool = False


class RunCalibrationResponse(BaseModel):
    run_record: CalibrationRunRecord
    report: CalibrationReliabilityReport
    case_results: list[CalibrationCaseResult]
    disagreements: list[CalibrationCaseResult]
    remaining_quota: int
    project: ProjectResponse


class RepeatabilityCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    protocol_version_id: str | None = None
    cases: list[Coder2CaseInput] = Field(..., min_length=2, max_length=200)
    n_runs: int = Field(default=3, ge=2, le=5)


class RepeatabilityCheckResponse(BaseModel):
    repeatability: dict[str, Any]
    remaining_quota: int
    project: ProjectResponse


class ExplainCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    protocol_version_id: str | None = None
    case_id: str = Field(..., min_length=1, max_length=128)
    text: str = Field(..., min_length=1)
    context: dict[str, str] = Field(default_factory=dict)
    assigned_codes: list[str] = Field(default_factory=list)
    question: str = Field(
        default="Why were these codes assigned under the frozen protocol?",
        max_length=1000,
    )


class ExplainCaseResponse(BaseModel):
    case_id: str
    explanation: str
    model_name: str


class DisagreementCaseItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    text: str
    context: dict[str, str] = Field(default_factory=dict)
    coder_assignments: dict[str, list[str] | None] = Field(default_factory=dict)


class SuggestRefinementsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    protocol_version_id: str | None = None
    disagreements: list[DisagreementCaseItem] = Field(..., min_length=1, max_length=500)
    researcher_guidance: str = Field(default="", max_length=2000)


class SuggestRefinementsResponse(BaseModel):
    assistant_summary: str
    proposed_patch: ProposedProtocolPatch
    model_name: str
    disagreements_analyzed_count: int


class RecordStage2DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=128)
    protocol_version_id: str | None = None
    decision: Literal["return_to_stage1", "proceed_to_stage3"]
    justification: str = Field(default="", max_length=3000)


def _resolve_frozen_version(
    project: ResearchProject,
    requested_version_id: str | None,
) -> ProtocolVersion:
    target_id = requested_version_id or project.active_version_id
    if not target_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No frozen protocol version exists yet. Freeze a protocol in Stage 1 first.",
        )
    version = next((v for v in project.versions if v.version_id == target_id), None)
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Frozen protocol version '{target_id}' not found.",
        )
    return version


def _is_case_disagreement(coder_assignments: dict[str, list[str] | None]) -> bool:
    valid_sets = [
        frozenset(codes) for codes in coder_assignments.values() if codes is not None
    ]
    if len(valid_sets) < 2:
        return False
    return len(set(valid_sets)) > 1


@router.post("/recommend-sample", response_model=RecommendSampleResponse)
def recommend_sample(
    payload: RecommendSampleRequest,
    _invite: InviteRecord = Depends(require_active_invite),
) -> RecommendSampleResponse:
    try:
        recommendation = recommend_calibration_sample_size(
            total_n=payload.total_n,
            method=payload.method,
            pct=payload.pct,
            custom_n=payload.custom_n,
        )
        sample_n = (
            min(payload.total_n, payload.pilot_n)
            if payload.phase == "pilot_2a"
            else recommendation.recommended_n
        )
        subsample = draw_calibration_subsample(
            total_n=payload.total_n,
            sample_n=sample_n,
            seed=payload.seed,
            excluded_indices=payload.excluded_indices,
            phase=payload.phase,
            retest_same_rows=payload.retest_same_rows,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return RecommendSampleResponse(recommendation=recommendation, subsample=subsample)


@router.post("/coder2-workbook")
def generate_coder2_workbook(
    payload: Coder2WorkbookRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> Response:
    store: BaseStore = request.app.state.store
    _meta, project = load_owned_project(store, payload.project_id, invite.code)
    version = _resolve_frozen_version(project, payload.protocol_version_id)

    try:
        xlsx_bytes = build_coder2_workbook_bytes(
            version,
            [case.model_dump() for case in payload.cases],
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    filename = f"{project.project_id}_{version.version_id}_coder2.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/parse-human-sheet", response_model=ParsedHumanCodingSheet)
async def parse_human_sheet(
    request: Request,
    file: UploadFile = File(...),
    project_id: str = Form(...),
    protocol_version_id: str | None = Form(default=None),
    invite: InviteRecord = Depends(require_active_invite),
) -> ParsedHumanCodingSheet:
    store: BaseStore = request.app.state.store
    _meta, project = load_owned_project(store, project_id, invite.code)
    version = _resolve_frozen_version(project, protocol_version_id)

    safe_name = Path(file.filename or "coding_sheet.xlsx").name
    content = await _read_bounded_upload(
        file,
        MAX_TABULAR_FILE_BYTES,
        f"Human coding sheet '{safe_name}'",
    )
    try:
        return parse_human_coding_sheet_bytes(safe_name, content, version.snapshot)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post("/coder2-link", response_model=Coder2LinkStatusResponse)
def create_coder2_link(
    payload: CreateCoder2LinkRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> Coder2LinkStatusResponse:
    store: BaseStore = request.app.state.store
    _meta, project = load_owned_project(store, payload.project_id, invite.code)

    if project.stage0.pii_handling_mode == "pii_local_strip":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Shareable web links are disabled when PII local stripping is active; "
                "use the offline 2-tab Excel workbook instead."
            ),
        )
    if project.stage0.pii_handling_mode != "no_pii_direct_upload":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Shareable web links require Stage 0 PII handling mode 'no_pii_direct_upload'. "
                "Use the offline 2-tab Excel workbook or confirm PII-free data handling first."
            ),
        )

    version = _resolve_frozen_version(project, payload.protocol_version_id)
    now = utc_now()
    token = secrets.token_urlsafe(32)
    record = Coder2AssignmentRecord(
        token=token,
        project_id=project.project_id,
        owner_invite_code=invite.code,
        protocol_version_id=version.version_id,
        frozen_snapshot_json=version.snapshot.model_dump(mode="json"),
        cases_json=[c.model_dump() for c in payload.cases],
        created_at_utc=now,
        expires_at_utc=now + timedelta(days=payload.expires_days),
    )
    stored = store.create_coder2_assignment(record)
    return Coder2LinkStatusResponse(
        token=stored.token,
        share_path=f"/?coder2_token={stored.token}",
        project_id=stored.project_id,
        protocol_version_id=stored.protocol_version_id,
        case_count=len(stored.cases_json),
        submitted=stored.submitted_codes_json is not None,
        coder_label=stored.coder_label,
        submitted_at_utc=stored.submitted_at_utc,
        submitted_codes=stored.submitted_codes_json,
        expires_at_utc=stored.expires_at_utc,
        purged_at_utc=stored.purged_at_utc,
    )


@router.get("/coder2-link/{token}", response_model=Coder2LinkStatusResponse)
def get_coder2_link_status(
    token: str,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> Coder2LinkStatusResponse:
    store: BaseStore = request.app.state.store
    record = store.get_coder2_assignment(token)
    if record is None or record.owner_invite_code != invite.code:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Coder-2 link not found.",
        )
    return Coder2LinkStatusResponse(
        token=record.token,
        share_path=f"/?coder2_token={record.token}",
        project_id=record.project_id,
        protocol_version_id=record.protocol_version_id,
        case_count=len(record.cases_json),
        submitted=record.submitted_codes_json is not None,
        coder_label=record.coder_label,
        submitted_at_utc=record.submitted_at_utc,
        submitted_codes=record.submitted_codes_json,
        expires_at_utc=record.expires_at_utc,
        purged_at_utc=record.purged_at_utc,
    )


@router.delete("/coder2-link/{token}", response_model=Coder2LinkStatusResponse)
def purge_coder2_link(
    token: str,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> Coder2LinkStatusResponse:
    store: BaseStore = request.app.state.store
    try:
        purged = store.purge_coder2_assignment(token, owner_invite_code=invite.code)
    except (Coder2AssignmentNotFoundError, ProjectAccessDeniedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Coder-2 link not found.",
        ) from exc

    return Coder2LinkStatusResponse(
        token=purged.token,
        share_path=f"/?coder2_token={purged.token}",
        project_id=purged.project_id,
        protocol_version_id=purged.protocol_version_id,
        case_count=len(purged.cases_json),
        submitted=purged.submitted_codes_json is not None,
        coder_label=purged.coder_label,
        submitted_at_utc=purged.submitted_at_utc,
        submitted_codes=purged.submitted_codes_json,
        expires_at_utc=purged.expires_at_utc,
        purged_at_utc=purged.purged_at_utc,
    )


@public_router.get("/{token}", response_model=PublicCoder2AssignmentResponse)
def get_public_coder2_assignment(
    token: str,
    request: Request,
) -> PublicCoder2AssignmentResponse:
    """Public unauthenticated endpoint gated ONLY by valid non-expired, non-purged token."""
    store: BaseStore = request.app.state.store
    record = store.get_coder2_assignment(token)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding link not found.")
    if record.purged_at_utc is not None or record.expires_at_utc <= utc_now():
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="This coding link has expired or been purged by the study owner.",
        )
    snapshot = ProtocolSnapshot.model_validate(record.frozen_snapshot_json)
    return PublicCoder2AssignmentResponse(
        protocol_version_id=record.protocol_version_id,
        snapshot=snapshot,
        cases=record.cases_json,
        already_submitted=record.submitted_codes_json is not None,
        coder_label=record.coder_label,
        expires_at_utc=record.expires_at_utc,
    )


@public_router.post("/{token}/submit", response_model=PublicCoder2SubmitResponse)
def submit_public_coder2_codes(
    token: str,
    payload: PublicCoder2SubmitRequest,
    request: Request,
) -> PublicCoder2SubmitResponse:
    """Save Coder-2 selections for a valid token (consumes ZERO Gemini API calls)."""
    store: BaseStore = request.app.state.store
    record = store.get_coder2_assignment(token)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding link not found.")
    if record.purged_at_utc is not None or record.expires_at_utc <= utc_now():
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="This coding link has expired or been purged by the study owner.",
        )

    snapshot = ProtocolSnapshot.model_validate(record.frozen_snapshot_json)
    valid_case_ids = {str(c.get("case_id", "")) for c in record.cases_json}
    normalized_submission: dict[str, list[str]] = {}

    for case_id, raw_codes in payload.submitted_codes.items():
        if case_id not in valid_case_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown case_id '{case_id}' in submission.",
            )
        try:
            cleaned, _labels = validate_and_normalize_assigned_codes(raw_codes, snapshot)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Case '{case_id}': {exc}",
            ) from exc
        normalized_submission[case_id] = cleaned

    try:
        updated = store.submit_coder2_codes(
            token=token,
            submitted_codes=normalized_submission,
            coder_label=payload.coder_label,
        )
    except Coder2AssignmentExpiredError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
    except Coder2AssignmentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return PublicCoder2SubmitResponse(
        status="submitted",
        cases_submitted=len(normalized_submission),
        submitted_at_utc=updated.submitted_at_utc or utc_now(),
    )


@router.post("/run-calibration", response_model=RunCalibrationResponse)
def run_calibration(
    payload: RunCalibrationRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> RunCalibrationResponse:
    """Execute 1-row isolated AI calibration coding, compute ICR metrics, and save privacy-safe run."""
    store: BaseStore = request.app.state.store
    settings: Settings = request.app.state.settings
    meta, project = load_owned_project(store, payload.project_id, invite.code)
    version = _resolve_frozen_version(project, payload.protocol_version_id)

    service = get_gemini_service(request.app.state)
    if not service.is_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gemini API is not configured on this server (GEMINI_API_KEY missing).",
        )

    ai_specs: list[tuple[str, str]] = [
        (f"AI 1 ({settings.GEMINI_DEFAULT_MODEL})", settings.GEMINI_DEFAULT_MODEL)
    ]
    if payload.include_second_ai:
        ai_specs.append(
            (f"AI 2 ({settings.GEMINI_SECONDARY_MODEL})", settings.GEMINI_SECONDARY_MODEL)
        )

    # Pre-check sufficient remaining quota for all non-blank AI calls before mutating quota
    non_blank_cases = sum(1 for c in payload.cases if c.text.strip())
    total_ai_calls_needed = non_blank_cases * len(ai_specs)
    if total_ai_calls_needed > invite.remaining_rows:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Calibration requires {total_ai_calls_needed} AI row calls, "
                f"but only {invite.remaining_rows} quota row(s) remain."
            ),
        )

    human_names = ["Human 1"]
    if payload.include_human2:
        human_names.append("Human 2")
    ai_names = [label for label, _ in ai_specs]
    all_coders = [*human_names, *ai_names]

    coder_ratings: dict[str, list[list[str] | None]] = {name: [] for name in all_coders}
    ai_error_flags_by_case: dict[str, bool] = {}
    case_results: list[CalibrationCaseResult] = []
    latest_invite = invite

    for case in payload.cases:
        coder_ratings["Human 1"].append(case.human1_codes)
        if payload.include_human2:
            coder_ratings["Human 2"].append(case.human2_codes)

        case_assignments: dict[str, list[str] | None] = {"Human 1": case.human1_codes}
        if payload.include_human2:
            case_assignments["Human 2"] = case.human2_codes

        case_ai_errors: dict[str, str | None] = {}
        any_ai_error = False

        for ai_label, model_name in ai_specs:
            if not case.text.strip():
                coder_ratings[ai_label].append(None)
                case_assignments[ai_label] = None
                case_ai_errors[ai_label] = "Blank text; not sent to model"
                any_ai_error = True
                continue

            try:
                latest_invite = store.consume_quota(invite.code, 1)
            except QuotaExceededError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Tester row quota exhausted during calibration.",
                ) from exc

            try:
                res = service.code_case(
                    snapshot=version.snapshot,
                    text=case.text,
                    context=case.context or None,
                    model_override=model_name,
                )
            except GeminiNotConfiguredError as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=str(exc),
                ) from exc

            if res.ai_error is not None:
                coder_ratings[ai_label].append(None)
                case_assignments[ai_label] = None
                case_ai_errors[ai_label] = res.ai_error
                any_ai_error = True
            else:
                coder_ratings[ai_label].append(res.assigned_codes)
                case_assignments[ai_label] = res.assigned_codes
                case_ai_errors[ai_label] = None

        ai_error_flags_by_case[case.case_id] = any_ai_error
        case_results.append(
            CalibrationCaseResult(
                case_id=case.case_id,
                text=case.text,
                context=case.context,
                coder_assignments=case_assignments,
                ai_errors=case_ai_errors,
                is_disagreement=_is_case_disagreement(case_assignments),
            )
        )

    case_ids = [c.case_id for c in payload.cases]
    report = compute_calibration_reliability(
        snapshot=version.snapshot,
        case_ids=case_ids,
        coder_ratings=coder_ratings,
        human_coder_names=human_names,
        ai_coder_names=ai_names,
        ai_error_flags_by_case=ai_error_flags_by_case,
        n_boot=payload.n_boot,
        seed=payload.sampling_seed if payload.sampling_seed is not None else 202604,
    )

    if payload.phase == "pilot_2a":
        assessment_status: Literal[
            "quick_pilot", "unseen_formal_assessment", "iterative_development_evidence"
        ] = "quick_pilot"
        is_unseen = False
    elif payload.is_unseen_assessment:
        assessment_status = "unseen_formal_assessment"
        is_unseen = True
    else:
        assessment_status = "iterative_development_evidence"
        is_unseen = False

    run_record = CalibrationRunRecord(
        timestamp_utc=utc_now(),
        protocol_version_id=version.version_id,
        snapshot_hash=version.snapshot_hash,
        prompt_template_hash=version.prompt_template_hash,
        phase=payload.phase,
        is_unseen_assessment=is_unseen,
        assessment_status=assessment_status,
        total_corpus_n=payload.total_corpus_n,
        sample_n=len(payload.cases),
        sampling_method=payload.sampling_method,
        sampling_seed=payload.sampling_seed,
        coder_setup=all_coders,
        ai_models_used=[model_name for _, model_name in ai_specs],
        n_attempted=report.n_attempted,
        n_usable=report.n_usable,
        n_ai_error=report.n_ai_error,
        n_missing_human=report.n_missing_human,
        n_dual_empty=report.n_dual_empty,
        primary_alpha=report.primary_alpha,
        primary_alpha_ci_lower=report.primary_alpha_ci_lower,
        primary_alpha_ci_upper=report.primary_alpha_ci_upper,
        percent_agreement=report.percent_agreement,
        decision_band=report.decision_band,
        skew_or_rarity_warning=report.skew_or_rarity_warning,
        skew_warning_reasons=report.skew_warning_reasons,
        human_human_alpha_all=report.human_human_alpha_all,
        human_human_alpha_ai_usable=report.human_human_alpha_ai_usable,
        metrics_payload=report.model_dump(mode="json"),
    )

    next_pilot_indices = list(project.stage2_pilot_case_indices)
    if payload.phase == "pilot_2a" and payload.selected_row_indices:
        next_pilot_indices = sorted(set(next_pilot_indices) | set(payload.selected_row_indices))

    alpha_str = f"{report.primary_alpha:.3f}" if report.primary_alpha is not None else "undefined"
    decision_entry = DecisionLogEntry(
        timestamp_utc=run_record.timestamp_utc,
        stage="stage2",
        category="calibration_run",
        summary=(
            f"Completed Stage 2 {assessment_status} on protocol {version.version_id} "
            f"(n={report.n_usable}/{report.n_attempted} usable, alpha={alpha_str}, "
            f"band={report.decision_band})."
        ),
        rationale=f"Coders: {', '.join(all_coders)}.",
    )

    updated_project = project.model_copy(
        update={
            "calibration_history": [*project.calibration_history, run_record],
            "stage2_pilot_case_indices": next_pilot_indices,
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

    disagreements = [row for row in case_results if row.is_disagreement]
    return RunCalibrationResponse(
        run_record=run_record,
        report=report,
        case_results=case_results,
        disagreements=disagreements,
        remaining_quota=latest_invite.remaining_rows,
        project=to_project_response(stored_meta, persisted),
    )


@router.post("/repeatability-check", response_model=RepeatabilityCheckResponse)
def repeatability_check(
    payload: RepeatabilityCheckRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> RepeatabilityCheckResponse:
    """Run 3 independent isolated AI passes to measure within-model stability."""
    store: BaseStore = request.app.state.store
    settings: Settings = request.app.state.settings
    meta, project = load_owned_project(store, payload.project_id, invite.code)
    version = _resolve_frozen_version(project, payload.protocol_version_id)

    service = get_gemini_service(request.app.state)
    if not service.is_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gemini API is not configured on this server (GEMINI_API_KEY missing).",
        )

    non_blank = sum(1 for c in payload.cases if c.text.strip())
    calls_needed = non_blank * payload.n_runs
    if calls_needed > invite.remaining_rows:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Repeatability check requires {calls_needed} AI row calls, "
                f"but only {invite.remaining_rows} quota row(s) remain."
            ),
        )

    runs_by_case: dict[str, list[list[str] | None]] = {c.case_id: [] for c in payload.cases}
    latest_invite = invite

    for case in payload.cases:
        for _ in range(payload.n_runs):
            if not case.text.strip():
                runs_by_case[case.case_id].append(None)
                continue
            try:
                latest_invite = store.consume_quota(invite.code, 1)
            except QuotaExceededError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Tester row quota exhausted during repeatability check.",
                ) from exc

            res = service.code_case(
                snapshot=version.snapshot,
                text=case.text,
                context=case.context or None,
                model_override=settings.GEMINI_DEFAULT_MODEL,
            )
            runs_by_case[case.case_id].append(None if res.ai_error else res.assigned_codes)

    rep_summary = compute_repeatability_metrics(
        snapshot=version.snapshot,
        case_ids=[c.case_id for c in payload.cases],
        runs_by_case=runs_by_case,
    )
    rep_summary["model_name"] = settings.GEMINI_DEFAULT_MODEL
    rep_summary["temperature"] = settings.GEMINI_CODING_TEMPERATURE
    rep_summary["thinking_level"] = settings.GEMINI_THINKING_LEVEL
    rep_summary["timestamp_utc"] = utc_now().isoformat()

    history = list(project.calibration_history)
    for idx in range(len(history) - 1, -1, -1):
        if history[idx].protocol_version_id == version.version_id:
            history[idx] = history[idx].model_copy(update={"repeatability_summary": rep_summary})
            break

    updated_project = project.model_copy(
        update={
            "calibration_history": history,
            "updated_at_utc": utc_now(),
        }
    )
    stored_meta, persisted = persist_owned_project(store, meta, updated_project, invite.code)
    return RepeatabilityCheckResponse(
        repeatability=rep_summary,
        remaining_quota=latest_invite.remaining_rows,
        project=to_project_response(stored_meta, persisted),
    )


@router.post("/explain-case", response_model=ExplainCaseResponse)
def explain_case(
    payload: ExplainCaseRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> ExplainCaseResponse:
    """On-demand protocol-grounded explanation for one Stage 2 case."""
    store: BaseStore = request.app.state.store
    _meta, project = load_owned_project(store, payload.project_id, invite.code)
    version = _resolve_frozen_version(project, payload.protocol_version_id)

    if invite.remaining_rows <= 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tester row quota exhausted.",
        )

    service = get_gemini_service(request.app.state)
    if not service.is_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gemini API is not configured on this server (GEMINI_API_KEY missing).",
        )

    try:
        result = service.explain_case(
            snapshot=version.snapshot,
            response_text=payload.text,
            assigned_codes=payload.assigned_codes,
            question=payload.question,
            contextual_data=payload.context or None,
        )
    except GeminiNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except GeminiServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return ExplainCaseResponse(
        case_id=payload.case_id,
        explanation=result.explanation,
        model_name=result.model_name,
    )


@router.post("/suggest-refinements", response_model=SuggestRefinementsResponse)
def suggest_refinements(
    payload: SuggestRefinementsRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> SuggestRefinementsResponse:
    """Propose codebook refinements using ALL supplied disagreement rows (ZERO silent truncation)."""
    store: BaseStore = request.app.state.store
    _meta, project = load_owned_project(store, payload.project_id, invite.code)
    version = _resolve_frozen_version(project, payload.protocol_version_id)

    if invite.remaining_rows <= 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tester row quota exhausted.",
        )

    service = get_gemini_service(request.app.state)
    if not service.is_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gemini API is not configured on this server (GEMINI_API_KEY missing).",
        )

    # Include EVERY disagreement case sent by the client — zero silent truncation!
    formatted_cases: list[str] = []
    for idx, item in enumerate(payload.disagreements, start=1):
        assignments_desc = "; ".join(
            f"{coder}={','.join(codes) if codes else ('(empty)' if codes is not None else '(missing/error)')}"
            for coder, codes in item.coder_assignments.items()
        )
        ctx_desc = (
            " | Context: " + "; ".join(f"{k}={v}" for k, v in item.context.items() if v.strip())
            if item.context
            else ""
        )
        formatted_cases.append(
            f"{idx}. Case {item.case_id}: {assignments_desc}{ctx_desc}\n   Text: {item.text}"
        )
    disagreement_text = "\n\n".join(formatted_cases)

    try:
        result = service.propose_disagreement_refinement(
            snapshot=version.snapshot,
            disagreement_cases_text=disagreement_text,
            researcher_guidance=payload.researcher_guidance,
        )
    except GeminiNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except GeminiServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return SuggestRefinementsResponse(
        assistant_summary=result.assistant_summary,
        proposed_patch=result.proposed_patch,
        model_name=result.model_name,
        disagreements_analyzed_count=len(payload.disagreements),
    )


@router.post("/record-decision", response_model=ProjectResponse)
def record_stage2_decision(
    payload: RecordStage2DecisionRequest,
    request: Request,
    invite: InviteRecord = Depends(require_active_invite),
) -> ProjectResponse:
    """Log the Stage 2 calibration gate decision, enforcing documented rationale below alpha=0.800."""
    store: BaseStore = request.app.state.store
    meta, project = load_owned_project(store, payload.project_id, invite.code)
    version = _resolve_frozen_version(project, payload.protocol_version_id)

    matching_runs = [
        run for run in project.calibration_history if run.protocol_version_id == version.version_id
    ]
    latest_run = matching_runs[-1] if matching_runs else None

    justification = payload.justification.strip()
    if payload.decision == "proceed_to_stage3":
        requires_justification = False
        reasons_needed: list[str] = []
        if latest_run is None:
            requires_justification = True
            reasons_needed.append("no calibration run recorded for this version")
        else:
            if latest_run.primary_alpha is None or latest_run.primary_alpha < 0.800:
                requires_justification = True
                reasons_needed.append("primary Krippendorff's alpha is below 0.800")
            if latest_run.skew_or_rarity_warning:
                requires_justification = True
                reasons_needed.append("active skew or category coverage warning")
            per_code = latest_run.metrics_payload.get("per_code_results") or []
            weak_codes = [
                str(item.get("code_id", ""))
                for item in per_code
                if item.get("krippendorff_alpha") is None
                or float(item["krippendorff_alpha"]) < 0.800
            ]
            if weak_codes:
                requires_justification = True
                reasons_needed.append(f"per-code alpha < 0.800 on: {', '.join(weak_codes[:6])}")

        if requires_justification and not justification:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "A documented methodological justification is required to proceed to Stage 3 "
                    f"because: {'; '.join(reasons_needed)}."
                ),
            )

    now = utc_now()
    if payload.decision == "proceed_to_stage3":
        summary = f"Approved protocol {version.version_id} at Stage 2 calibration gate to proceed to Stage 3."
        next_stage = max(meta.current_stage, 3)
        approved_version = version.version_id
        gate_rationale = justification or "Met standard target reliability (alpha >= 0.800) with no active warnings."
    else:
        summary = f"Returned from Stage 2 calibration on protocol {version.version_id} to Stage 1 for protocol revision."
        next_stage = 1
        approved_version = project.stage2_approved_version_id
        gate_rationale = justification or "Returning to Stage 1 to refine codebook definitions."

    entry = DecisionLogEntry(
        timestamp_utc=now,
        stage="stage2",
        category="calibration_gate_decision",
        summary=summary,
        rationale=gate_rationale,
    )
    updated_project = project.model_copy(
        update={
            "stage2_approved_version_id": approved_version,
            "stage2_gate_rationale": gate_rationale,
            "decision_log": [*project.decision_log, entry],
            "updated_at_utc": now,
        }
    )
    stored_meta, persisted = persist_owned_project(
        store,
        meta,
        updated_project,
        invite.code,
        current_stage=next_stage,
    )
    return to_project_response(stored_meta, persisted)
