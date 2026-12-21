import type { ApiErrorPayload, HealthStatus, VerifyInviteResponse } from "../types/api";

export class ApiRequestError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
  }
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
    let message = "Invite code verification failed.";
    try {
      const payload = (await response.json()) as ApiErrorPayload;
      if (payload.detail) {
        message = payload.detail;
      }
    } catch {
      // Fallback to default message if response is not JSON.
    }
    throw new ApiRequestError(message, response.status);
  }

  return (await response.json()) as VerifyInviteResponse;
}
