import type {
  ApiErrorPayload,
  CoDesignRequest,
  CoDesignResponse,
  CodeUnitRequest,
  CodeUnitResponse,
  Coder2CaseInput,
  Coder2LinkStatusResponse,
  CreateProjectRequest,
  ExplainCaseResponse,
  ExportDatasetRequest,
  ExportDatasetResult,
  FinalizeBatchRunRequest,
  FinalizeBatchRunResponse,
  FreezeProtocolRequest,
  FreezeProtocolResponse,
  HealthStatus,
  LiteratureExtractionResponse,
  ParsedHumanCodingSheet,
  ProjectListResponse,
  ProjectResponse,
  PublicCoder2AssignmentResponse,
  RecommendSampleRequest,
  RecommendSampleResponse,
  RepeatabilityCheckResponse,
  ResolveProposalRequest,
  RunCalibrationRequest,
  RunCalibrationResponse,
  SuggestLiteratureRequest,
  SuggestLiteratureResponse,
  SuggestRefinementsResponse,
  TabularInspectResponse,
  UpdateProjectRequest,
  ValidationErrorDetail,
  VerifyInviteResponse,
} from "../types/api";

export class ApiRequestError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
  }
}

function extractObjectDetailMessage(item: ValidationErrorDetail | null | undefined): string {
  if (!item || typeof item !== "object") {
    return "";
  }
  if (typeof item.msg === "string" && item.msg.trim().length > 0) {
    return item.msg.trim();
  }
  if (typeof item.message === "string" && item.message.trim().length > 0) {
    return item.message.trim();
  }
  return "";
}

export function formatApiErrorDetail(payload: ApiErrorPayload | null | undefined, fallback: string): string {
  const detail = payload?.detail;
  if (typeof detail === "string") {
    const cleaned = detail.trim();
    return cleaned || fallback;
  }

  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => extractObjectDetailMessage(item))
      .filter((msg, index, arr) => msg.length > 0 && arr.indexOf(msg) === index);
    if (messages.length > 0) {
      return messages.join("; ");
    }
  } else if (detail && typeof detail === "object") {
    const message = extractObjectDetailMessage(detail);
    if (message) {
      return message;
    }
  }

  return fallback;
}

async function parseErrorResponse(response: Response, fallback: string): Promise<ApiRequestError> {
  let message = fallback;
  try {
    const payload = (await response.json()) as ApiErrorPayload;
    message = formatApiErrorDetail(payload, fallback);
  } catch {
    // Fallback to default message if response is not JSON.
  }
  return new ApiRequestError(message, response.status);
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthStatus> {
  const response = await fetch("/api/health", {
    method: "GET",
    headers: { Accept: "application/json" },
    signal,
  });

  if (!response.ok) {
    throw new ApiRequestError("Unable to retrieve backend health status.", response.status);
  }

  return (await response.json()) as HealthStatus;
}

export async function verifyInviteCode(inviteCode: string): Promise<VerifyInviteResponse> {
  const response = await fetch("/api/auth/verify-invite", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({ invite_code: inviteCode }),
  });

  if (!response.ok) {
    const fallback =
      response.status === 422
        ? "Please enter a valid invite code (3–64 characters: letters, numbers, hyphens, or underscores)."
        : "Invite code verification failed.";
    throw await parseErrorResponse(response, fallback);
  }

  return (await response.json()) as VerifyInviteResponse;
}

export async function createProject(
  inviteCode: string,
  payload: CreateProjectRequest
): Promise<ProjectResponse> {
  const response = await fetch("/api/projects", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, "Unable to create research project.");
  }

  return (await response.json()) as ProjectResponse;
}

export async function listProjects(inviteCode: string): Promise<ProjectListResponse> {
  const response = await fetch("/api/projects", {
    method: "GET",
    headers: {
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, "Unable to load your projects.");
  }

  return (await response.json()) as ProjectListResponse;
}

export async function getProject(
  inviteCode: string,
  projectId: string
): Promise<ProjectResponse> {
  const response = await fetch(`/api/projects/${encodeURIComponent(projectId)}`, {
    method: "GET",
    headers: {
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, "Unable to load project details.");
  }

  return (await response.json()) as ProjectResponse;
}

export async function updateProject(
  inviteCode: string,
  projectId: string,
  payload: UpdateProjectRequest
): Promise<ProjectResponse> {
  const response = await fetch(`/api/projects/${encodeURIComponent(projectId)}`, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, "Unable to save project changes.");
  }

  return (await response.json()) as ProjectResponse;
}

export async function extractLiteratureFiles(
  inviteCode: string,
  files: File[],
  totalCharBudget = 60000
): Promise<LiteratureExtractionResponse> {
  const formData = new FormData();
  for (const file of files) {
    formData.append("files", file, file.name);
  }
  formData.append("total_char_budget", String(totalCharBudget));

  const response = await fetch("/api/files/extract-literature", {
    method: "POST",
    headers: {
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: formData,
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, "Literature extraction failed.");
  }

  return (await response.json()) as LiteratureExtractionResponse;
}

export async function inspectTabularFile(
  inviteCode: string,
  file: File
): Promise<TabularInspectResponse> {
  const formData = new FormData();
  formData.append("file", file, file.name);

  const response = await fetch("/api/files/inspect-tabular", {
    method: "POST",
    headers: {
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: formData,
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, "Dataset inspection failed.");
  }

  return (await response.json()) as TabularInspectResponse;
}

export async function suggestStage1Literature(
  inviteCode: string,
  payload: SuggestLiteratureRequest
): Promise<SuggestLiteratureResponse> {
  const response = await fetch("/api/stage1/suggest-literature", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, "Live literature search failed.");
  }

  return (await response.json()) as SuggestLiteratureResponse;
}

export async function runStage1CoDesign(
  inviteCode: string,
  payload: CoDesignRequest
): Promise<CoDesignResponse> {
  const response = await fetch("/api/stage1/codesign", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, "AI co-design turn failed.");
  }

  return (await response.json()) as CoDesignResponse;
}

export async function resolveStage1Proposal(
  inviteCode: string,
  payload: ResolveProposalRequest
): Promise<ProjectResponse> {
  const response = await fetch("/api/stage1/resolve-proposal", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not resolve codebook proposal.");
  }

  return (await response.json()) as ProjectResponse;
}

export async function freezeStage1Protocol(
  inviteCode: string,
  payload: FreezeProtocolRequest
): Promise<FreezeProtocolResponse> {
  const response = await fetch("/api/stage1/freeze", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not freeze protocol version.");
  }

  return (await response.json()) as FreezeProtocolResponse;
}

export async function recommendStage2Sample(
  inviteCode: string,
  payload: RecommendSampleRequest
): Promise<RecommendSampleResponse> {
  const response = await fetch("/api/stage2/recommend-sample", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not calculate calibration sample size.");
  }
  return (await response.json()) as RecommendSampleResponse;
}

export async function downloadCoder2Workbook(
  inviteCode: string,
  projectId: string,
  protocolVersionId: string | null,
  cases: Coder2CaseInput[]
): Promise<Blob> {
  const response = await fetch("/api/stage2/coder2-workbook", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify({
      project_id: projectId,
      protocol_version_id: protocolVersionId,
      cases,
    }),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not generate Coder-2 Excel workbook.");
  }
  return await response.blob();
}

export async function parseHumanCodingSheet(
  inviteCode: string,
  projectId: string,
  protocolVersionId: string | null,
  file: File
): Promise<ParsedHumanCodingSheet> {
  const formData = new FormData();
  formData.append("file", file, file.name);
  formData.append("project_id", projectId);
  if (protocolVersionId) {
    formData.append("protocol_version_id", protocolVersionId);
  }
  const response = await fetch("/api/stage2/parse-human-sheet", {
    method: "POST",
    headers: {
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: formData,
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not parse uploaded human coding sheet.");
  }
  return (await response.json()) as ParsedHumanCodingSheet;
}

export async function createCoder2Link(
  inviteCode: string,
  projectId: string,
  protocolVersionId: string | null,
  cases: Coder2CaseInput[],
  expiresDays = 7
): Promise<Coder2LinkStatusResponse> {
  const response = await fetch("/api/stage2/coder2-link", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify({
      project_id: projectId,
      protocol_version_id: protocolVersionId,
      cases,
      expires_days: expiresDays,
    }),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not create shareable Coder-2 link.");
  }
  return (await response.json()) as Coder2LinkStatusResponse;
}

export async function getCoder2LinkStatus(
  inviteCode: string,
  token: string
): Promise<Coder2LinkStatusResponse> {
  const response = await fetch(`/api/stage2/coder2-link/${encodeURIComponent(token)}`, {
    method: "GET",
    headers: {
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not check Coder-2 link status.");
  }
  return (await response.json()) as Coder2LinkStatusResponse;
}

export async function purgeCoder2Link(
  inviteCode: string,
  token: string
): Promise<Coder2LinkStatusResponse> {
  const response = await fetch(`/api/stage2/coder2-link/${encodeURIComponent(token)}`, {
    method: "DELETE",
    headers: {
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not purge Coder-2 link.");
  }
  return (await response.json()) as Coder2LinkStatusResponse;
}

export async function fetchPublicCoder2Assignment(
  token: string
): Promise<PublicCoder2AssignmentResponse> {
  const response = await fetch(`/api/public/coder2/${encodeURIComponent(token)}`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "This coding link is invalid, expired, or purged.");
  }
  return (await response.json()) as PublicCoder2AssignmentResponse;
}

export async function submitPublicCoder2Codes(
  token: string,
  coderLabel: string,
  submittedCodes: Record<string, string[]>
): Promise<{ status: "submitted"; cases_submitted: number; submitted_at_utc: string }> {
  const response = await fetch(`/api/public/coder2/${encodeURIComponent(token)}/submit`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({ coder_label: coderLabel, submitted_codes: submittedCodes }),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not submit coding selections.");
  }
  return (await response.json()) as {
    status: "submitted";
    cases_submitted: number;
    submitted_at_utc: string;
  };
}

export async function runStage2Calibration(
  inviteCode: string,
  payload: RunCalibrationRequest
): Promise<RunCalibrationResponse> {
  const response = await fetch("/api/stage2/run-calibration", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Stage 2 calibration run failed.");
  }
  return (await response.json()) as RunCalibrationResponse;
}

export async function runStage2RepeatabilityCheck(
  inviteCode: string,
  projectId: string,
  protocolVersionId: string | null,
  cases: Coder2CaseInput[],
  nRuns = 3
): Promise<RepeatabilityCheckResponse> {
  const response = await fetch("/api/stage2/repeatability-check", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify({
      project_id: projectId,
      protocol_version_id: protocolVersionId,
      cases,
      n_runs: nRuns,
    }),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Repeatability check failed.");
  }
  return (await response.json()) as RepeatabilityCheckResponse;
}

export async function explainStage2Case(
  inviteCode: string,
  payload: {
    project_id: string;
    protocol_version_id?: string | null;
    case_id: string;
    text: string;
    context?: Record<string, string>;
    assigned_codes: string[];
    question?: string;
  }
): Promise<ExplainCaseResponse> {
  const response = await fetch("/api/stage2/explain-case", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Case explanation failed.");
  }
  return (await response.json()) as ExplainCaseResponse;
}

export async function suggestStage2Refinements(
  inviteCode: string,
  payload: {
    project_id: string;
    protocol_version_id?: string | null;
    disagreements: Array<{
      case_id: string;
      text: string;
      context?: Record<string, string>;
      coder_assignments: Record<string, string[] | null>;
    }>;
    researcher_guidance?: string;
  }
): Promise<SuggestRefinementsResponse> {
  const response = await fetch("/api/stage2/suggest-refinements", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not generate codebook refinement suggestions.");
  }
  return (await response.json()) as SuggestRefinementsResponse;
}

export async function recordStage2Decision(
  inviteCode: string,
  payload: {
    project_id: string;
    protocol_version_id?: string | null;
    decision: "return_to_stage1" | "proceed_to_stage3";
    justification?: string;
  }
): Promise<ProjectResponse> {
  const response = await fetch("/api/stage2/record-decision", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not record Stage 2 gate decision.");
  }
  return (await response.json()) as ProjectResponse;
}

export async function codeStage3Unit(
  inviteCode: string,
  payload: CodeUnitRequest
): Promise<CodeUnitResponse> {
  const response = await fetch("/api/stage3/code-unit", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Unit coding request failed.");
  }
  return (await response.json()) as CodeUnitResponse;
}

export async function finalizeStage3Run(
  inviteCode: string,
  payload: FinalizeBatchRunRequest
): Promise<FinalizeBatchRunResponse> {
  const response = await fetch("/api/stage3/finalize-run", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not finalize batch coding summary.");
  }
  return (await response.json()) as FinalizeBatchRunResponse;
}

export async function downloadStage4ReportDocx(
  inviteCode: string,
  projectId: string
): Promise<Blob> {
  const response = await fetch(`/api/stage4/projects/${encodeURIComponent(projectId)}/report.docx`, {
    method: "GET",
    headers: {
      "X-Invite-Code": inviteCode,
    },
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not generate Word methodological appendix.");
  }
  return await response.blob();
}

export async function downloadStage4AuditJson(
  inviteCode: string,
  projectId: string
): Promise<Blob> {
  const response = await fetch(`/api/stage4/projects/${encodeURIComponent(projectId)}/audit.json`, {
    method: "GET",
    headers: {
      Accept: "application/json",
      "X-Invite-Code": inviteCode,
    },
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not download audit JSON.");
  }
  return await response.blob();
}

export async function exportStage4Dataset(
  inviteCode: string,
  payload: ExportDatasetRequest
): Promise<ExportDatasetResult> {
  const response = await fetch("/api/stage4/export-dataset", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Invite-Code": inviteCode,
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response, "Could not export dataset.");
  }
  const mappingHeader = response.headers.get("X-SPSS-Column-Mapping");
  let spssColumnMapping: Record<string, string> | null = null;
  if (mappingHeader) {
    try {
      spssColumnMapping = JSON.parse(mappingHeader) as Record<string, string>;
    } catch {
      spssColumnMapping = null;
    }
  }
  return {
    blob: await response.blob(),
    spssColumnMapping,
  };
}
