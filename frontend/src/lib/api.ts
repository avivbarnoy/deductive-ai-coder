import type {
  ApiErrorPayload,
  CoDesignRequest,
  CoDesignResponse,
  CreateProjectRequest,
  FreezeProtocolRequest,
  FreezeProtocolResponse,
  HealthStatus,
  LiteratureExtractionResponse,
  ProjectListResponse,
  ProjectResponse,
  ResolveProposalRequest,
  SuggestLiteratureRequest,
  SuggestLiteratureResponse,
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
