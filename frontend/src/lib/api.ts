import type {
  ApiErrorPayload,
  HealthStatus,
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
    let message = fallback;
    try {
      const payload = (await response.json()) as ApiErrorPayload;
      message = formatApiErrorDetail(payload, fallback);
    } catch {
      // Fallback to default message if response is not JSON.
    }
    throw new ApiRequestError(message, response.status);
  }

  return (await response.json()) as VerifyInviteResponse;
}
