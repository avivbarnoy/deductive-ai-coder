export interface HealthStatus {
  status: "ok";
  app_version: string;
  git_commit: string;
  storage_backend: "sqlite" | "firestore";
  gemini_configured: boolean;
}

export interface VerifyInviteResponse {
  valid: boolean;
  label: string;
  row_quota: number;
  rows_used: number;
  remaining_rows: number;
}

export interface ValidationErrorDetail {
  loc?: Array<string | number>;
  msg?: string;
  message?: string;
  type?: string;
}

export interface ApiErrorPayload {
  detail?: string | ValidationErrorDetail | ValidationErrorDetail[];
}
