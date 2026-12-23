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
  prompt_template_hash: string;
}

export interface LiteratureSourceRecord {
  source_id?: string;
  filename: string;
  sha256_hash: string;
  original_chars: number;
  included_chars: number;
  was_truncated: boolean;
  tables_extracted: number;
  approved_for_codesign: boolean;
  approved_at_utc: string | null;
}

export interface CoDesignOption {
  option_id: string;
  label: string;
  description: string;
  is_recommended: boolean;
}

export interface CoDesignQuestionCard {
  question_id: string;
  prompt: string;
  options: CoDesignOption[];
  allow_custom_text: boolean;
}

export interface ProposedProtocolPatch {
  general_instructions: string;
  coding_mode: CodingMode;
  allow_hierarchy: boolean;
  allow_empty_multicode: boolean;
  codes: CodeDefinition[];
  change_rationale: string;
}

export type ProposalResolution =
  | "not_applicable"
  | "pending"
  | "accepted"
  | "partially_accepted"
  | "discarded";

export interface Stage1TranscriptTurn {
  turn_index: number;
  timestamp_utc: string;
  researcher_selected_options: Record<string, string>;
  researcher_note: string;
  approved_source_hashes_used: string[];
  assistant_summary: string;
  clarifying_questions: CoDesignQuestionCard[];
  proposed_patch: ProposedProtocolPatch | null;
  proposal_resolution: ProposalResolution;
  resolved_at_utc: string | null;
  model_name: string;
  prompt_template_hash: string;
}

export interface LiteratureSearchSuggestionRecord {
  timestamp_utc: string;
  query_description: string;
  model_name: string;
  suggestions_returned_count: number;
}

export interface ReadinessAdvisory {
  advisory_id: string;
  severity: "info" | "warning";
  title: string;
  message: string;
  citation: string;
}

export interface CalibrationRunRecord {
  run_id: string;
  timestamp_utc: string;
  protocol_version_id: string;
  snapshot_hash: string;
  prompt_template_hash: string;
  phase: "pilot_2a" | "formal_2b";
  is_unseen_assessment: boolean;
  assessment_status:
    | "quick_pilot"
    | "unseen_formal_assessment"
    | "iterative_development_evidence";
  total_corpus_n: number;
  sample_n: number;
  sampling_method: string;
  sampling_seed: number | null;
  coder_setup: string[];
  ai_models_used: string[];
  n_attempted: number;
  n_usable: number;
  n_ai_error: number;
  n_missing_human: number;
  n_dual_empty: number;
  primary_alpha: number | null;
  primary_alpha_ci_lower: number | null;
  primary_alpha_ci_upper: number | null;
  percent_agreement: number | null;
  decision_band: DecisionBand;
  skew_or_rarity_warning: boolean;
  skew_warning_reasons: string[];
  human_human_alpha_all: number | null;
  human_human_alpha_ai_usable: number | null;
  metrics_payload: Record<string, unknown>;
  repeatability_summary: RepeatabilitySummary | null;
}

export type SamplingMethod = "lacy_riffe_95" | "pct_10_20" | "custom";
export type CalibrationPhase = "pilot_2a" | "formal_2b";
export type DecisionBand =
  | "meets_standard_target"
  | "tentative_exploratory"
  | "marginal_tentative_floor"
  | "insufficient_or_undefined";

export interface RepeatabilitySummary {
  n_cases: number;
  n_runs: number;
  repeatability_alpha: number | null;
  pairwise_agreement: number | null;
  exact_stability_rate: number | null;
  unstable_case_ids: string[];
  coding_mode: CodingMode;
  model_name?: string;
  temperature?: number;
  thinking_level?: string;
  timestamp_utc?: string;
}

export type CalibrationMergePolicy =
  | "uniform_ai"
  | "retain_adjudicated_human_on_calibration";

export interface BatchRunSummaryRecord {
  run_id: string;
  started_at_utc: string;
  completed_at_utc: string;
  protocol_version_id: string;
  snapshot_hash: string;
  prompt_template_hash: string;
  model_name: string;
  temperature: number;
  thinking_level: string;
  text_column: string;
  context_columns: string[];
  calibration_merge_policy: CalibrationMergePolicy;
  total_rows: number;
  coded_ok_rows: number;
  blank_skipped_rows: number;
  ai_error_rows: number;
  human_retained_rows: number;
  code_distribution_counts: Record<string, number>;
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
  literature_sources: LiteratureSourceRecord[];
  stage1_transcript: Stage1TranscriptTurn[];
  stage1_search_log: LiteratureSearchSuggestionRecord[];
  stage1_ai_calls_used: number;
  calibration_history: CalibrationRunRecord[];
  stage2_approved_version_id: string | null;
  stage2_gate_rationale: string;
  stage2_pilot_case_indices: number[];
  batch_runs: BatchRunSummaryRecord[];
  cognitive_load_warning: string | null;
  readiness_advisories: ReadinessAdvisory[];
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
  literature_sources?: LiteratureSourceRecord[];
  freeze_note?: string | null;
}

export interface BudgetedDoc {
  filename: string;
  sha256_hash: string;
  original_chars: number;
  included_chars: number;
  was_truncated: boolean;
  tables_extracted: number;
  included_text: string;
}

export interface LiteratureSuggestionItem {
  apa_citation: string;
  title: string;
  url: string;
  relevance_note: string;
}

export interface GroundingAttribution {
  title: string;
  uri: string;
  domain: string;
}

export interface SuggestLiteratureRequest {
  project_id: string;
  research_topic: string;
  study_context?: string;
  unit_of_analysis?: string;
}

export interface SuggestLiteratureResponse {
  suggestions: LiteratureSuggestionItem[];
  search_queries: string[];
  grounding_attributions: GroundingAttribution[];
  model_name: string;
  stage1_ai_calls_used: number;
  max_stage1_ai_calls: number;
  project: ProjectResponse;
}

export interface ApprovedLiteratureInput {
  sha256_hash: string;
  filename: string;
  included_text: string;
}

export interface CoDesignRequest {
  project_id: string;
  researcher_selected_options: Record<string, string>;
  researcher_note?: string;
  approved_sources: ApprovedLiteratureInput[];
}

export interface CoDesignResponse {
  turn: Stage1TranscriptTurn;
  stage1_ai_calls_used: number;
  max_stage1_ai_calls: number;
  project: ProjectResponse;
}

export interface ResolveProposalRequest {
  project_id: string;
  turn_index: number;
  action: "accept_all" | "accept_selected" | "discard";
  selected_code_ids?: string[];
  accept_protocol_settings?: boolean;
  rationale?: string;
}

export interface FreezeProtocolRequest {
  project_id: string;
  note?: string;
}

export interface FreezeProtocolResponse {
  version: ProtocolVersion;
  project: ProjectResponse;
}

// ---------------------------------------------------------------------------
// Stage 2: Calibration, Co-Coder Exchange & Reliability Engine
// ---------------------------------------------------------------------------

export interface SampleSizeRecommendation {
  total_n: number;
  recommended_n: number;
  method: SamplingMethod;
  is_census: boolean;
  pct_used: number | null;
  rationale: string;
  citation: string;
}

export interface SubsampleSelection {
  total_n: number;
  requested_n: number;
  selected_indices: number[];
  seed: number;
  phase: CalibrationPhase;
  is_unseen_assessment: boolean;
  assessment_status:
    | "quick_pilot"
    | "unseen_formal_assessment"
    | "iterative_development_evidence";
  overlap_with_excluded_count: number;
  note: string;
}

export interface RecommendSampleRequest {
  total_n: number;
  method: SamplingMethod;
  pct?: number;
  custom_n?: number | null;
  phase: CalibrationPhase;
  pilot_n?: number;
  seed?: number;
  excluded_indices?: number[];
  retest_same_rows?: boolean;
}

export interface RecommendSampleResponse {
  recommendation: SampleSizeRecommendation;
  subsample: SubsampleSelection;
}

export interface Coder2CaseInput {
  case_id: string;
  text: string;
  context?: Record<string, string>;
}

export interface ParsedHumanSheetOutOfSchemaEntry {
  case_id: string;
  raw_value: string;
  reason: string;
}

export interface ParsedHumanCodingSheet {
  ratings_by_case_id: Record<string, string[] | null>;
  missing_case_ids: string[];
  out_of_schema_entries: ParsedHumanSheetOutOfSchemaEntry[];
  total_rows: number;
}

export interface Coder2LinkStatusResponse {
  token: string;
  share_path: string;
  project_id: string;
  protocol_version_id: string;
  case_count: number;
  submitted: boolean;
  coder_label: string;
  submitted_at_utc: string | null;
  submitted_codes: Record<string, string[]> | null;
  expires_at_utc: string;
  purged_at_utc: string | null;
}

export interface PublicCoder2AssignmentResponse {
  protocol_version_id: string;
  snapshot: ProtocolSnapshot;
  cases: Array<{ case_id: string; text: string; context?: Record<string, string> }>;
  already_submitted: boolean;
  coder_label: string;
  expires_at_utc: string;
}

export interface ClassificationMetrics {
  precision: number | null;
  recall: number | null;
  f1: number | null;
  support: number;
}

export interface ConfusionMatrixData {
  labels: string[];
  matrix: number[][];
  coder_a_label: string;
  coder_b_label: string;
}

export interface PairwiseComparisonResult {
  coder_a: string;
  coder_b: string;
  n_usable: number;
  percent_agreement: number | null;
  krippendorff_alpha: number | null;
  alpha_ci_lower: number | null;
  alpha_ci_upper: number | null;
  alpha_undefined_draw_rate: number;
  sparse_bootstrap_warning: boolean;
  cohen_kappa: number | null;
  cohen_kappa_se: number | null;
  cohen_kappa_ci_lower: number | null;
  cohen_kappa_ci_upper: number | null;
  gwet_ac1: number | null;
  decision_band: DecisionBand;
  specific_agreement: Record<string, number | null>;
  classification_by_category: Record<string, ClassificationMetrics>;
  macro_f1: number | null;
  confusion_matrix: ConfusionMatrixData | null;
  skew_or_rarity_warning: boolean;
  skew_warning_reasons: string[];
}

export interface PerCodeBinaryResult {
  code_id: string;
  code_name: string;
  n_usable: number;
  prevalence_counts: Record<string, number>;
  percent_agreement: number | null;
  krippendorff_alpha: number | null;
  alpha_ci_lower: number | null;
  alpha_ci_upper: number | null;
  alpha_undefined_draw_rate: number;
  sparse_bootstrap_warning: boolean;
  cohen_kappa: number | null;
  cohen_kappa_se: number | null;
  cohen_kappa_ci_lower: number | null;
  cohen_kappa_ci_upper: number | null;
  gwet_ac1: number | null;
  positive_agreement: number | null;
  negative_agreement: number | null;
  precision: number | null;
  recall: number | null;
  f1: number | null;
  confusion_matrix: ConfusionMatrixData | null;
  decision_band: DecisionBand;
  skew_or_rarity_warning: boolean;
  skew_warning_reasons: string[];
  pairwise: PairwiseComparisonResult[];
}

export interface OutOfSchemaRating {
  case_id: string;
  coder: string;
  raw_value: string;
  reason: string;
}

export interface CalibrationReliabilityReport {
  coding_mode: CodingMode;
  coders: string[];
  n_attempted: number;
  n_usable: number;
  n_ai_error: number;
  n_missing_human: number;
  n_dual_empty: number;
  out_of_schema_entries: OutOfSchemaRating[];
  primary_alpha: number | null;
  primary_alpha_ci_lower: number | null;
  primary_alpha_ci_upper: number | null;
  primary_alpha_undefined_draw_rate: number;
  sparse_bootstrap_warning: boolean;
  percent_agreement: number | null;
  gwet_ac1: number | null;
  cohen_kappa: number | null;
  cohen_kappa_se: number | null;
  cohen_kappa_ci_lower: number | null;
  cohen_kappa_ci_upper: number | null;
  decision_band: DecisionBand;
  skew_or_rarity_warning: boolean;
  skew_warning_reasons: string[];
  category_counts: Record<string, number>;
  specific_agreement: Record<string, number | null>;
  macro_f1: number | null;
  classification_by_category: Record<string, ClassificationMetrics>;
  confusion_matrix: ConfusionMatrixData | null;
  pairwise_comparisons: PairwiseComparisonResult[];
  human_human_alpha_all: number | null;
  human_human_alpha_ai_usable: number | null;
  per_code_results: PerCodeBinaryResult[];
  exact_set_agreement: number | null;
  mean_jaccard_non_empty: number | null;
  mean_jaccard_all_units: number | null;
  n_non_empty_units: number;
}

export interface CalibrationCaseInput {
  case_id: string;
  text: string;
  context?: Record<string, string>;
  human1_codes: string[] | null;
  human2_codes?: string[] | null;
}

export interface RunCalibrationRequest {
  project_id: string;
  protocol_version_id?: string | null;
  cases: CalibrationCaseInput[];
  include_human2: boolean;
  include_second_ai: boolean;
  phase: CalibrationPhase;
  is_unseen_assessment: boolean;
  total_corpus_n: number;
  sampling_method: string;
  sampling_seed?: number | null;
  selected_row_indices?: number[];
  n_boot?: number;
}

export interface CalibrationCaseResult {
  case_id: string;
  text: string;
  context: Record<string, string>;
  coder_assignments: Record<string, string[] | null>;
  ai_errors: Record<string, string | null>;
  is_disagreement: boolean;
}

export interface RunCalibrationResponse {
  run_record: CalibrationRunRecord;
  report: CalibrationReliabilityReport;
  case_results: CalibrationCaseResult[];
  disagreements: CalibrationCaseResult[];
  remaining_quota: number;
  project: ProjectResponse;
}

export interface SuggestRefinementsResponse {
  assistant_summary: string;
  proposed_patch: ProposedProtocolPatch;
  model_name: string;
  disagreements_analyzed_count: number;
}

export interface ExplainCaseResponse {
  case_id: string;
  explanation: string;
  model_name: string;
}

export interface RepeatabilityCheckResponse {
  repeatability: RepeatabilitySummary;
  remaining_quota: number;
  project: ProjectResponse;
}

// ---------------------------------------------------------------------------
// Stage 3 & Stage 4: Resilient 1-Row Batch Coding & Exports
// ---------------------------------------------------------------------------

export interface CodeUnitRequest {
  project_id: string;
  protocol_version_id?: string | null;
  case_id: string;
  text: string;
  context?: Record<string, string>;
}

export interface CodeUnitResponse {
  case_id: string;
  skipped_blank: boolean;
  assigned_codes: string[];
  assigned_labels: string[];
  protocol_version_id: string;
  model_name: string;
  ai_error: string | null;
  remaining_quota: number;
}

export interface FinalizeBatchRunRequest {
  project_id: string;
  protocol_version_id?: string | null;
  started_at_utc: string;
  completed_at_utc: string;
  model_name: string;
  text_column: string;
  context_columns: string[];
  calibration_merge_policy: CalibrationMergePolicy;
  total_rows: number;
  coded_ok_rows: number;
  blank_skipped_rows: number;
  ai_error_rows: number;
  human_retained_rows: number;
  code_distribution_counts: Record<string, number>;
}

export interface FinalizeBatchRunResponse {
  batch_run: BatchRunSummaryRecord;
  project: ProjectResponse;
}

export interface ExportDatasetRequest {
  project_id: string;
  format: "csv" | "xlsx" | "sav";
  rows: Array<Record<string, string>>;
  columns?: string[];
  filename_stem?: string;
}

export interface ExportDatasetResult {
  blob: Blob;
  spssColumnMapping: Record<string, string> | null;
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
