export interface WorkflowStage {
  index: number;
  shortLabel: string;
  title: string;
  summary: string;
  purpose: string;
  keyOutputs: string[];
  milestoneStatus: string;
}

export const WORKFLOW_STAGES: WorkflowStage[] = [
  {
    index: 0,
    shortLabel: "Stage 0",
    title: "Stage 0: Triage & Data Setup",
    summary:
      "Assess study suitability, screen for direct identifiers and sensitive attributes, and configure your dataset structure before any text leaves your workspace.",
    purpose:
      "Establishes responsible data governance, unit-of-analysis boundaries, and clean tabular inputs prior to codebook design.",
    keyOutputs: [
      "Dataset schema & qualitative text column selection",
      "PII / responsible-data triage checklist",
      "Study metadata and project record initialization",
    ],
    milestoneStatus: "Active (Milestone 2)",
  },
  {
    index: 1,
    shortLabel: "Stage 1",
    title: "Stage 1: Codebook Co-Design",
    summary:
      "Define deductive categories, inclusion and exclusion rules, residual/fallback rules, and anchor examples grounded in your theoretical framework.",
    purpose:
      "Translates theoretical constructs into an explicit, versioned coding protocol with transparent decision criteria.",
    keyOutputs: [
      "Structured deductive codebook with operational definitions",
      "Inclusion/exclusion boundaries and edge-case rules",
      "Immutable frozen protocol version ready for calibration",
    ],
    milestoneStatus: "Stage 0 summary & literature tester active",
  },
  {
    index: 2,
    shortLabel: "Stage 2",
    title: "Stage 2: Calibration & Reliability",
    summary:
      "Compare AI classifications against human coders on a calibration subset, inspect case-level disagreements, compute intercoder reliability, and refine rules.",
    purpose:
      "Validates human–AI alignment empirically before scaling to the full corpus and documents iterative protocol revisions.",
    keyOutputs: [
      "Human–AI agreement & intercoder reliability metrics",
      "Disagreement diagnostics and case rationales",
      "Tracked protocol refinements across calibration rounds",
    ],
    milestoneStatus: "Planned for upcoming milestone",
  },
  {
    index: 3,
    shortLabel: "Stage 3",
    title: "Stage 3: Full Dataset Coding",
    summary:
      "Apply a locked, version-stamped protocol across the complete dataset under server-enforced tester row quotas with per-row error and provenance tracking.",
    purpose:
      "Executes reproducible batch annotation using a frozen protocol without silent drift in prompts, categories, or model parameters.",
    keyOutputs: [
      "Coded dataset aligned row-for-row with source identifiers",
      "Per-row model output, confidence/rationale, and error log",
      "Quota-accounted execution audit record",
    ],
    milestoneStatus: "Planned for upcoming milestone",
  },
  {
    index: 4,
    shortLabel: "Stage 4",
    title: "Stage 4: Report & Appendix",
    summary:
      "Export publication-ready coded data tables alongside a structured methodological appendix summarizing protocol versions, calibration reliability, and run provenance.",
    purpose:
      "Supports transparent peer review and reproducibility by packaging empirical outputs with verifiable methodological documentation.",
    keyOutputs: [
      "Structured methodological appendix for manuscripts",
      "Machine-readable JSON audit log and protocol snapshot",
      "Analysis-ready coded dataset exports",
    ],
    milestoneStatus: "Planned for upcoming milestone",
  },
];
