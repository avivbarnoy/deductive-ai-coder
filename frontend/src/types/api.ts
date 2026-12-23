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

export type CodingMode = "single" | "multi";
export type UnitPreset =
  | "short_survey_response"
  | "social_media_post"
  | "paragraph_excerpt"
  | "custom";
export type CodesignMode = "researcher_led" | "hybrid_literature" | "ai_assisted";
export type PiiHandlingMode = "no_pii_direct_upload" | "pii_local_strip" | "defer_to_stage2";
export type WorkflowStageId = "stage0" | "stage1" | "stage2" | "stage3" | "stage4";

export interface CodeDefinition {
  code_id: string;
  name: string;
  definition: string;
  include_when: string;
  exclude_when: string;
  examples: string;
  parent_id: string | null;
  is_assignable: boolean;
}

export interface ProtocolSnapshot {
  project_name: string;
  research_question: string;
  unit_of_analysis: string;
  study_context: string;
  general_instructions: string;
  coding_mode: CodingMode;
  allow_empty_multicode: boolean;
  allow_hierarchy: boolean;
  codes: CodeDefinition[];
}

export interface Stage0DatasetSummary {
  filename_stem: string;
  file_format: string;
  total_rows: number;
  text_column_name: string;
  context_column_names: string[];
  pii_stripped_locally: boolean;
  inline_pii_warnings_count: number;
  inline_pii_acknowledged: boolean;
}

export interface Stage0Intake {
  unit_preset: UnitPreset;
  custom_unit_description: string;
  codesign_mode: CodesignMode;
  pii_handling_mode: PiiHandlingMode;
  dataset_summary: Stage0DatasetSummary | null;
  completed_at: string | null;
}

export interface DecisionLogEntry {
  entry_id?: string;
  timestamp_utc?: string;
  stage: WorkflowStageId;
  category: string;
  summary: string;
  rationale: string;
}

export interface ProtocolVersion {
  version_id: string;
  created_at_utc: string;
  note: string;
  snapshot: ProtocolSnapshot;
  snapshot_hash: string;
}

export interface ProjectResponse {
  project_id: string;
  title: string;
  current_stage: number;
  created_at_utc: string;
  updated_at_utc: string;
  stage0: Stage0Intake;
  draft_snapshot: ProtocolSnapshot;
  draft_dirty: boolean;
  active_version_id: string | null;
  versions: ProtocolVersion[];
  decision_log: DecisionLogEntry[];
  cognitive_load_warning: string | null;
}

export interface ProjectListResponse {
  projects: ProjectResponse[];
}

export interface CreateProjectRequest {
  project_id?: string;
  project_name?: string;
  current_stage?: number;
  stage0: Stage0Intake;
  draft_snapshot: ProtocolSnapshot;
  decision_log: DecisionLogEntry[];
}

export interface UpdateProjectRequest {
  current_stage?: number;
  stage0?: Stage0Intake;
  draft_snapshot?: ProtocolSnapshot;
  draft_dirty?: boolean;
  decision_log?: DecisionLogEntry[];
  freeze_note?: string | null;
}

export interface BudgetedDoc {
  filename: string;
  original_chars: number;
  included_chars: number;
  was_truncated: boolean;
  tables_extracted: number;
  included_text: string;
}

export interface LiteratureExtractionResponse {
  total_char_budget: number;
  total_included_chars: number;
  documents: BudgetedDoc[];
  combined_text: string;
  persisted: boolean;
}

export interface TabularInspectResponse {
  filename_stem: string;
  file_format: string;
  total_rows: number;
  columns: string[];
  recommended_text_column: string | null;
  identifier_warning_columns: string[];
  preview_rows: Record<string, string>[];
  persisted: boolean;
}
