import type { ApiErrorPayload, HealthStatus, VerifyInviteResponse } from "../types/api";

export class ApiRequestError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
  }
}

export function formatApiErrorDetail(payload: ApiErrorPayload | null | undefined, fallback: string): string {
  const detail = payload?.detail;
  if (typeof detail === "string") {
    const cleaned = detail.trim();
    return cleaned || fallback;
  }

  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (typeof item?.msg === "string" ? item.msg.trim() : ""))
      .filter((msg, index, arr) => msg.length > 0 && arr.indexOf(msg) === index);
    if (messages.length > 0) {
      return messages.join("; ");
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
        ? "Please enter a valid invite code (1–64 characters)."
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
