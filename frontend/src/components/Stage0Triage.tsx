import { type ChangeEvent, useMemo, useState } from "react";
import { ApiRequestError, createProject, inspectTabularFile, updateProject } from "../lib/api";
import {
  clearLocalDataset,
  parseLocalFile,
  parsePastedTextLocally,
  scanInlinePiiPatterns,
  stripDatasetLocally,
  type InlinePiiMatchSummary,
  type ParsedLocalDataset,
  type StrippedDatasetPayload,
} from "../lib/piiStripper";
import type {
  CodesignMode,
  DecisionLogEntry,
  PiiHandlingMode,
  ProjectResponse,
  ProtocolSnapshot,
  Stage0DatasetSummary,
  Stage0Intake,
  TabularInspectResponse,
  UnitPreset,
} from "../types/api";

interface Stage0TriageProps {
  activeInviteCode: string | null;
  project: ProjectResponse | null;
  localDataset: ParsedLocalDataset | null;
  strippedPayload: StrippedDatasetPayload | null;
  onLocalDatasetChange: (
    dataset: ParsedLocalDataset | null,
    stripped: StrippedDatasetPayload | null
  ) => void;
  onProjectSaved: (project: ProjectResponse) => void;
  onAdvanceToStage1: () => void;
}

const UNIT_PRESET_OPTIONS: ReadonlyArray<{
  value: UnitPreset;
  label: string;
  badge?: string;
  description: string;
  snapshotText: string;
}> = [
  {
    value: "short_survey_response",
    label: "Short open-ended survey response",
    badge: "Recommended",
    description: "One respondent's short answer (typically 1–3 sentences) to an open-ended question.",
    snapshotText: "Short open-ended survey response (1–3 sentences per respondent)",
  },
  {
    value: "social_media_post",
    label: "Social media post or comment",
    description: "An individual public post, reply, or forum comment coded as a single unit.",
    snapshotText: "Individual social media post or comment",
  },
  {
    value: "paragraph_excerpt",
    label: "Paragraph or document excerpt",
    description: "A paragraph from an interview transcript, policy document, or news article.",
    snapshotText: "Paragraph or document excerpt",
  },
  {
    value: "custom",
    label: "Custom unit of analysis",
    description: "Define a study-specific unit (e.g., sentence, headline, turn of talk, or vignette).",
    snapshotText: "",
  },
];

const CODESIGN_MODE_OPTIONS: ReadonlyArray<{
  value: CodesignMode;
  label: string;
  badge?: string;
  description: string;
}> = [
  {
    value: "hybrid_literature",
    label: "Hybrid with uploaded literature",
    badge: "Recommended when papers are ready",
    description:
      "Ground your deductive codebook in uploaded PDF, Word (.docx, including tables), or Markdown sources alongside your theoretical definitions.",
  },
  {
    value: "researcher_led",
    label: "Researcher-led",
    description:
      "Start directly from your own deductive categories and rules with full manual authoring.",
  },
  {
    value: "ai_assisted",
    label: "AI-assisted from research goal",
    description:
      "Use your research question and study context to draft an initial deductive framework that you review and refine.",
  },
];

const PII_ROUTING_OPTIONS: ReadonlyArray<{
  value: PiiHandlingMode;
  label: string;
  badge?: string;
  description: string;
}> = [
  {
    value: "pii_local_strip",
    label: "Contains or may contain PII — Strip locally in browser (.csv/.xlsx) or paste stripped text",
    badge: "Recommended safeguard",
    description:
      "Parse files entirely inside your browser with zero network upload, generate deterministic CASE_0001 IDs, drop unselected columns, and scan text for inline identifiers.",
  },
  {
    value: "no_pii_direct_upload",
    label: "PII-free dataset — Direct upload (.csv/.xlsx/.sav)",
    description:
      "For anonymized or public non-personal corpora. Files are inspected in server memory without saving raw participant rows to storage.",
  },
  {
    value: "defer_to_stage2",
    label: "Defer dataset upload to Stage 2",
    description:
      "Complete Stage 0 governance setup and build your Stage 1 codebook first; bring your dataset later for Stage 2 calibration.",
  },
];

function unitPresetLabel(preset: UnitPreset, customDesc: string): string {
  if (preset === "custom") {
    return customDesc.trim() || "Custom unit of analysis";
  }
  const found = UNIT_PRESET_OPTIONS.find((item) => item.value === preset);
  return found ? found.snapshotText : preset;
}

function codesignModeLabel(mode: CodesignMode): string {
  return CODESIGN_MODE_OPTIONS.find((item) => item.value === mode)?.label ?? mode;
}

function piiModeLabel(mode: PiiHandlingMode): string {
  switch (mode) {
    case "pii_local_strip":
      return "Local in-browser PII stripping (recommended safeguard)";
    case "no_pii_direct_upload":
      return "PII-free direct inspection (.csv/.xlsx/.sav)";
    case "defer_to_stage2":
      return "Dataset upload deferred to Stage 2";
  }
}

export function Stage0Triage({
  activeInviteCode,
  project,
  localDataset,
  strippedPayload,
  onLocalDatasetChange,
  onProjectSaved,
  onAdvanceToStage1,
}: Stage0TriageProps) {
  const [projectName, setProjectName] = useState(
    project?.draft_snapshot.project_name || "Untitled coding project"
  );
  const [researchQuestion, setResearchQuestion] = useState(
    project?.draft_snapshot.research_question || ""
  );
  const [studyContext, setStudyContext] = useState(project?.draft_snapshot.study_context || "");
  const [unitPreset, setUnitPreset] = useState<UnitPreset>(
    project?.stage0.unit_preset ?? "short_survey_response"
  );
  const [customUnitDescription, setCustomUnitDescription] = useState(
    project?.stage0.custom_unit_description ?? ""
  );
  const [codesignMode, setCodesignMode] = useState<CodesignMode>(
    project?.stage0.codesign_mode ?? "hybrid_literature"
  );
  const [piiHandlingMode, setPiiHandlingMode] = useState<PiiHandlingMode>(
    project?.stage0.pii_handling_mode ?? "pii_local_strip"
  );

  // Local PII stripper UI state
  const [localInputTab, setLocalInputTab] = useState<"file" | "paste">("file");
  const [pastedText, setPastedText] = useState("");
  const [selectedLocalTextCol, setSelectedLocalTextCol] = useState<string>(
    strippedPayload?.textColumnName ?? localDataset?.recommendedTextColumn ?? ""
  );
  const [selectedLocalContextCols, setSelectedLocalContextCols] = useState<string[]>(
    strippedPayload?.contextColumnNames ?? []
  );
  const [localError, setLocalError] = useState<string | null>(null);
  const [inlinePiiAcknowledged, setInlinePiiAcknowledged] = useState<boolean>(
    project?.stage0.dataset_summary?.inline_pii_acknowledged ?? false
  );

  // PII-free direct upload inspection state
  const [inspectedTabular, setInspectedTabular] = useState<TabularInspectResponse | null>(null);
  const [selectedDirectTextCol, setSelectedDirectTextCol] = useState<string>("");
  const [selectedDirectContextCols, setSelectedDirectContextCols] = useState<string[]>([]);
  const [isInspectingDirect, setIsInspectingDirect] = useState(false);
  const [directError, setDirectError] = useState<string | null>(null);

  // Submission state
  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const inlineScan: InlinePiiMatchSummary | null = useMemo(() => {
    if (!strippedPayload) {
      return null;
    }
    return scanInlinePiiPatterns(strippedPayload.rows);
  }, [strippedPayload]);

  const activeDatasetSummary: Stage0DatasetSummary | null = useMemo(() => {
    if (piiHandlingMode === "defer_to_stage2") {
      return null;
    }
    if (piiHandlingMode === "pii_local_strip") {
      if (!strippedPayload) {
        return null;
      }
      const warningCount = inlineScan?.totalFlaggedRows ?? 0;
      return {
        filename_stem: strippedPayload.filenameStem,
        file_format: strippedPayload.fileFormat,
        total_rows: strippedPayload.totalRows,
        text_column_name: strippedPayload.textColumnName,
        context_column_names: strippedPayload.contextColumnNames,
        pii_stripped_locally: true,
        inline_pii_warnings_count: warningCount,
        inline_pii_acknowledged: warningCount === 0 ? true : inlinePiiAcknowledged,
      };
    }
    if (piiHandlingMode === "no_pii_direct_upload") {
      if (inspectedTabular && selectedDirectTextCol) {
        return {
          filename_stem: inspectedTabular.filename_stem,
          file_format: inspectedTabular.file_format,
          total_rows: inspectedTabular.total_rows,
          text_column_name: selectedDirectTextCol,
          context_column_names: selectedDirectContextCols,
          pii_stripped_locally: false,
          inline_pii_warnings_count: inspectedTabular.identifier_warning_columns.length,
          inline_pii_acknowledged: true,
        };
      }
      if (project?.stage0.pii_handling_mode === "no_pii_direct_upload") {
        return project.stage0.dataset_summary;
      }
    }
    return null;
  }, [
    piiHandlingMode,
    strippedPayload,
    inlineScan,
    inlinePiiAcknowledged,
    inspectedTabular,
    selectedDirectTextCol,
    selectedDirectContextCols,
    project,
  ]);

  async function handleLocalFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) {
      return;
    }

    setLocalError(null);
    setInlinePiiAcknowledged(false);
    try {
      const parsed = await parseLocalFile(file);
      const initialTextCol = parsed.recommendedTextColumn ?? parsed.columns[0] ?? "";
      const stripped = stripDatasetLocally(parsed, initialTextCol, []);
      setSelectedLocalTextCol(initialTextCol);
      setSelectedLocalContextCols([]);
      onLocalDatasetChange(parsed, stripped);
    } catch (error) {
      setLocalError(error instanceof Error ? error.message : "Could not parse the selected file locally.");
    }
  }

  function handlePreparePastedText() {
    setLocalError(null);
    setInlinePiiAcknowledged(false);
    try {
      const { dataset, stripped } = parsePastedTextLocally(pastedText);
      setSelectedLocalTextCol(stripped.textColumnName);
      setSelectedLocalContextCols([]);
      onLocalDatasetChange(dataset, stripped);
    } catch (error) {
      setLocalError(error instanceof Error ? error.message : "Could not parse pasted text.");
    }
  }

  function handleLocalTextColumnChange(nextCol: string) {
    if (!localDataset) return;
    const nextContext = selectedLocalContextCols.filter((col) => col !== nextCol);
    setSelectedLocalTextCol(nextCol);
    setSelectedLocalContextCols(nextContext);
    setInlinePiiAcknowledged(false);
    const nextStripped = stripDatasetLocally(localDataset, nextCol, nextContext);
    onLocalDatasetChange(localDataset, nextStripped);
  }

  function handleToggleLocalContextColumn(col: string) {
    if (!localDataset || col === selectedLocalTextCol) return;
    const nextContext = selectedLocalContextCols.includes(col)
      ? selectedLocalContextCols.filter((c) => c !== col)
      : [...selectedLocalContextCols, col];
    setSelectedLocalContextCols(nextContext);
    const nextStripped = stripDatasetLocally(localDataset, selectedLocalTextCol, nextContext);
    onLocalDatasetChange(localDataset, nextStripped);
  }

  function handleClearLocalMemory() {
    clearLocalDataset(localDataset);
    setSelectedLocalTextCol("");
    setSelectedLocalContextCols([]);
    setPastedText("");
    setInlinePiiAcknowledged(false);
    setLocalError(null);
    onLocalDatasetChange(null, null);
  }

  function handlePiiHandlingModeChange(nextMode: PiiHandlingMode) {
    if (nextMode !== "pii_local_strip" && (localDataset || strippedPayload || pastedText)) {
      handleClearLocalMemory();
    }
    setPiiHandlingMode(nextMode);
  }

  async function handleDirectFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;

    if (!activeInviteCode) {
      setDirectError("Verify your tester invite code above before inspecting a PII-free file on the server.");
      return;
    }

    setDirectError(null);
    setIsInspectingDirect(true);
    try {
      const inspected = await inspectTabularFile(activeInviteCode, file);
      setInspectedTabular(inspected);
      setSelectedDirectTextCol(inspected.recommended_text_column ?? inspected.columns[0] ?? "");
      setSelectedDirectContextCols([]);
    } catch (error) {
      if (error instanceof ApiRequestError) {
        setDirectError(error.message);
      } else {
        setDirectError("Could not reach the backend dataset inspection service.");
      }
    } finally {
      setIsInspectingDirect(false);
    }
  }

  function handleToggleDirectContextColumn(col: string) {
    if (col === selectedDirectTextCol) return;
    setSelectedDirectContextCols((prev) =>
      prev.includes(col) ? prev.filter((c) => c !== col) : [...prev, col]
    );
  }

  async function handleSaveAndContinue() {
    setSaveError(null);

    if (!activeInviteCode) {
      setSaveError("Please verify your tester invite code in the bar above before saving Stage 0.");
      return;
    }
    const cleanProjectName = projectName.trim();
    if (!cleanProjectName) {
      setSaveError("Please enter a short study or project name.");
      return;
    }
    if (unitPreset === "custom" && !customUnitDescription.trim()) {
      setSaveError("Please describe your custom unit of analysis.");
      return;
    }
    if (
      piiHandlingMode === "pii_local_strip" &&
      inlineScan &&
      inlineScan.totalFlaggedRows > 0 &&
      !inlinePiiAcknowledged
    ) {
      setSaveError(
        "Please acknowledge the inline PII scan warning before proceeding to Stage 1."
      );
      return;
    }

    const resolvedUnit = unitPresetLabel(unitPreset, customUnitDescription);
    const stage0Payload: Stage0Intake = {
      unit_preset: unitPreset,
      custom_unit_description: unitPreset === "custom" ? customUnitDescription.trim() : "",
      codesign_mode: codesignMode,
      pii_handling_mode: piiHandlingMode,
      dataset_summary: activeDatasetSummary,
      completed_at: new Date().toISOString(),
    };

    const existingSnapshot = project?.draft_snapshot;
    const snapshotPayload: ProtocolSnapshot = {
      project_name: cleanProjectName,
      research_question: researchQuestion.trim(),
      unit_of_analysis: resolvedUnit,
      study_context: studyContext.trim(),
      general_instructions:
        existingSnapshot?.general_instructions ||
        "Code only what is supported by the supplied text and context. Do not infer motives or attributes not grounded in the excerpt.",
      coding_mode: existingSnapshot?.coding_mode ?? "single",
      allow_empty_multicode:
        existingSnapshot?.coding_mode === "multi"
          ? existingSnapshot.allow_empty_multicode
          : false,
      allow_hierarchy: existingSnapshot?.allow_hierarchy ?? false,
      codes: existingSnapshot?.codes ?? [],
    };

    const preservedOtherStageLogs = (project?.decision_log ?? []).filter(
      (entry) => entry.stage !== "stage0"
    );
    const stage0Logs: DecisionLogEntry[] = [
      {
        stage: "stage0",
        category: "unit_of_analysis",
        summary: `Unit of analysis set to: ${resolvedUnit}.`,
        rationale: `Selected preset '${unitPreset}' during Stage 0 triage.`,
      },
      {
        stage: "stage0",
        category: "codesign_pathway",
        summary: `Codebook co-design pathway: ${codesignModeLabel(codesignMode)}.`,
        rationale: "Selected researcher workflow entry point for Stage 1.",
      },
      {
        stage: "stage0",
        category: "responsible_data_pii",
        summary: `PII routing: ${piiModeLabel(piiHandlingMode)}.`,
        rationale: activeDatasetSummary
          ? `Recorded privacy-safe metadata for '${activeDatasetSummary.filename_stem}.${activeDatasetSummary.file_format}' (${activeDatasetSummary.total_rows} rows; text column '${activeDatasetSummary.text_column_name}'; raw participant text excluded from storage).`
          : "No dataset attached at Stage 0; raw participant text excluded from storage.",
      },
    ];

    setIsSaving(true);
    try {
      const saved = project
        ? await updateProject(activeInviteCode, project.project_id, {
            current_stage: Math.max(project.current_stage, 1),
            stage0: stage0Payload,
            draft_snapshot: snapshotPayload,
            decision_log: [...preservedOtherStageLogs, ...stage0Logs],
          })
        : await createProject(activeInviteCode, {
            project_name: cleanProjectName,
            current_stage: 1,
            stage0: stage0Payload,
            draft_snapshot: snapshotPayload,
            decision_log: stage0Logs,
          });
      onProjectSaved(saved);
      onAdvanceToStage1();
    } catch (error) {
      if (error instanceof ApiRequestError) {
        setSaveError(error.message);
      } else {
        setSaveError("Could not reach the backend API to save Stage 0 settings.");
      }
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <div className="grid grid-cols-1 gap-8 lg:grid-cols-12">
      {/* Left column: Qualtrics-style closed-ended Stage 0 cards */}
      <div className="space-y-6 lg:col-span-8">
        <div>
          <span className="inline-flex items-center rounded-md bg-indigo-50 px-2.5 py-1 text-xs font-semibold text-indigo-800 ring-1 ring-inset ring-indigo-200">
            Stage 0 · Triage &amp; Responsible Data Setup
          </span>
          <h2 className="mt-2 font-serif text-2xl font-bold tracking-tight text-slate-900">
            Configure Study Governance Before Coding Begins
          </h2>
          <p className="mt-1 text-sm leading-relaxed text-slate-600">
            Answer three quick setup steps. Your choices establish the analytical unit, Stage 1
            codebook pathway, and privacy safeguards logged in your final Methodological Appendix.
          </p>
        </div>

        {/* Card 1: Study Basics & Unit of Analysis */}
        <section
          aria-labelledby="card-study-basics"
          className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 id="card-study-basics" className="text-base font-semibold text-slate-900">
              1. Study Basics &amp; Unit of Analysis
            </h3>
            <span className="text-xs font-medium text-slate-500">Step 1 of 3</span>
          </div>

          <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <label htmlFor="stage0-project-name" className="block text-sm font-medium text-slate-800">
                Study or project title
              </label>
              <input
                id="stage0-project-name"
                type="text"
                value={projectName}
                onChange={(e) => setProjectName(e.target.value)}
                placeholder="e.g., Public Attitudes Toward Climate Policy (2026)"
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 shadow-sm focus:border-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-700/20"
              />
            </div>

            <div className="sm:col-span-2">
              <label htmlFor="stage0-rq" className="block text-sm font-medium text-slate-800">
                Research question <span className="font-normal text-slate-500">(optional)</span>
              </label>
              <textarea
                id="stage0-rq"
                rows={2}
                value={researchQuestion}
                onChange={(e) => setResearchQuestion(e.target.value)}
                placeholder="e.g., How do respondents frame institutional trust when explaining policy support?"
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 shadow-sm focus:border-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-700/20"
              />
            </div>

            <div className="sm:col-span-2">
              <label htmlFor="stage0-context" className="block text-sm font-medium text-slate-800">
                Brief study context <span className="font-normal text-slate-500">(optional)</span>
              </label>
              <input
                id="stage0-context"
                type="text"
                value={studyContext}
                onChange={(e) => setStudyContext(e.target.value)}
                placeholder="e.g., National online survey fielded in the Netherlands, wave 2"
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 shadow-sm focus:border-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-700/20"
              />
            </div>
          </div>

          <fieldset className="mt-5">
            <legend className="text-sm font-medium text-slate-800">
              What is one unit of analysis (one row to be coded)?
            </legend>
            <div className="mt-2.5 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {UNIT_PRESET_OPTIONS.map((option) => {
                const selected = unitPreset === option.value;
                return (
                  <label
                    key={option.value}
                    className={[
                      "flex cursor-pointer items-start gap-3 rounded-lg border p-3.5 transition-colors",
                      selected
                        ? "border-indigo-700 bg-indigo-50/60 ring-1 ring-indigo-700/20"
                        : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50/70",
                    ].join(" ")}
                  >
                    <input
                      type="radio"
                      name="unit_preset"
                      value={option.value}
                      checked={selected}
                      onChange={() => setUnitPreset(option.value)}
                      className="mt-1 h-4 w-4 border-slate-300 text-indigo-700 focus:ring-indigo-700"
                    />
                    <span className="min-w-0 text-sm">
                      <span className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-900">
                        <span>{option.label}</span>
                        {option.badge && (
                          <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-900">
                            {option.badge}
                          </span>
                        )}
                      </span>
                      <span className="mt-1 block text-xs leading-relaxed text-slate-600">
                        {option.description}
                      </span>
                    </span>
                  </label>
                );
              })}
            </div>

            {unitPreset === "custom" && (
              <div className="mt-3">
                <label
                  htmlFor="stage0-custom-unit"
                  className="block text-xs font-medium text-slate-700"
                >
                  Describe your custom unit of analysis
                </label>
                <input
                  id="stage0-custom-unit"
                  type="text"
                  value={customUnitDescription}
                  onChange={(e) => setCustomUnitDescription(e.target.value)}
                  placeholder="e.g., Single sentence expressing a policy claim"
                  className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-700/20"
                />
              </div>
            )}
          </fieldset>
        </section>

        {/* Card 2: Codebook Starting Point */}
        <section
          aria-labelledby="card-codesign-mode"
          className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 id="card-codesign-mode" className="text-base font-semibold text-slate-900">
              2. Codebook Starting Point
            </h3>
            <span className="text-xs font-medium text-slate-500">Step 2 of 3</span>
          </div>
          <p className="mt-1 text-xs text-slate-600">
            Choose how you plan to draft your deductive categories in Stage 1.
          </p>

          <fieldset className="mt-3.5 space-y-2.5">
            <legend className="sr-only">Codebook co-design pathway</legend>
            {CODESIGN_MODE_OPTIONS.map((option) => {
              const selected = codesignMode === option.value;
              return (
                <label
                  key={option.value}
                  className={[
                    "flex cursor-pointer items-start gap-3 rounded-lg border p-3.5 transition-colors",
                    selected
                      ? "border-indigo-700 bg-indigo-50/60 ring-1 ring-indigo-700/20"
                      : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50/70",
                  ].join(" ")}
                >
                  <input
                    type="radio"
                    name="codesign_mode"
                    value={option.value}
                    checked={selected}
                    onChange={() => setCodesignMode(option.value)}
                    className="mt-1 h-4 w-4 border-slate-300 text-indigo-700 focus:ring-indigo-700"
                  />
                  <span className="min-w-0 text-sm">
                    <span className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-900">
                      <span>{option.label}</span>
                      {option.badge && (
                        <span className="rounded-full bg-indigo-100 px-2 py-0.5 text-[11px] font-semibold text-indigo-900">
                          {option.badge}
                        </span>
                      )}
                    </span>
                    <span className="mt-1 block text-xs leading-relaxed text-slate-600">
                      {option.description}
                    </span>
                  </span>
                </label>
              );
            })}
          </fieldset>
        </section>

        {/* Card 3: Responsible Data & PII Routing */}
        <section
          aria-labelledby="card-pii-routing"
          className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 id="card-pii-routing" className="text-base font-semibold text-slate-900">
              3. Responsible Data &amp; PII Routing
            </h3>
            <span className="text-xs font-medium text-slate-500">Step 3 of 3</span>
          </div>
          <p className="mt-1 text-xs text-slate-600">
            Minimize personal data before any text leaves your browser.
          </p>

          <fieldset className="mt-3.5 space-y-2.5">
            <legend className="sr-only">Responsible data and PII handling route</legend>
            {PII_ROUTING_OPTIONS.map((option) => {
              const selected = piiHandlingMode === option.value;
              return (
                <label
                  key={option.value}
                  className={[
                    "flex cursor-pointer items-start gap-3 rounded-lg border p-3.5 transition-colors",
                    selected
                      ? "border-indigo-700 bg-indigo-50/60 ring-1 ring-indigo-700/20"
                      : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50/70",
                  ].join(" ")}
                >
                  <input
                    type="radio"
                    name="pii_handling_mode"
                    value={option.value}
                    checked={selected}
                    onChange={() => handlePiiHandlingModeChange(option.value)}
                    className="mt-1 h-4 w-4 border-slate-300 text-indigo-700 focus:ring-indigo-700"
                  />
                  <span className="min-w-0 text-sm">
                    <span className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-900">
                      <span>{option.label}</span>
                      {option.badge && (
                        <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-900">
                          {option.badge}
                        </span>
                      )}
                    </span>
                    <span className="mt-1 block text-xs leading-relaxed text-slate-600">
                      {option.description}
                    </span>
                  </span>
                </label>
              );
            })}
          </fieldset>

          {/* Contextual Panel: Local In-Browser PII Stripper */}
          {piiHandlingMode === "pii_local_strip" && (
            <div className="mt-5 space-y-4 rounded-xl border border-emerald-200 bg-emerald-50/40 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-semibold text-emerald-900">
                    <span className="h-2 w-2 rounded-full bg-emerald-600" aria-hidden="true" />
                    In-browser local PII stripper · Zero network upload
                  </span>
                </div>
                {localDataset && (
                  <button
                    type="button"
                    onClick={handleClearLocalMemory}
                    className="rounded-md border border-rose-200 bg-white px-2.5 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50"
                  >
                    Clear local dataset
                  </button>
                )}
              </div>

              <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-2.5 text-xs text-slate-700">
                <strong className="font-semibold text-slate-900">SPSS (.sav) users with PII:</strong>{" "}
                Browser-only stripping supports <code className="font-mono">.csv</code> and{" "}
                <code className="font-mono">.xlsx</code>. Export your{" "}
                <code className="font-mono">.sav</code> dataset to{" "}
                <code className="font-mono">.xlsx</code> or{" "}
                <code className="font-mono">.csv</code> in SPSS first so direct identifiers stay
                strictly on your device.
              </div>

              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setLocalInputTab("file")}
                  className={[
                    "rounded-md px-3 py-1.5 text-xs font-semibold",
                    localInputTab === "file"
                      ? "bg-indigo-700 text-white"
                      : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50",
                  ].join(" ")}
                >
                  Load .csv / .xlsx locally
                </button>
                <button
                  type="button"
                  onClick={() => setLocalInputTab("paste")}
                  className={[
                    "rounded-md px-3 py-1.5 text-xs font-semibold",
                    localInputTab === "paste"
                      ? "bg-indigo-700 text-white"
                      : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50",
                  ].join(" ")}
                >
                  Paste stripped text
                </button>
              </div>

              {localInputTab === "file" ? (
                <div>
                  <label
                    htmlFor="local-pii-file-input"
                    className="block text-xs font-medium text-slate-800"
                  >
                    Select local spreadsheet (.csv or .xlsx) — parsed strictly in your browser
                  </label>
                  <input
                    id="local-pii-file-input"
                    type="file"
                    accept=".csv,.xlsx"
                    onChange={handleLocalFileChange}
                    className="mt-1.5 block w-full text-xs text-slate-700 file:mr-3 file:rounded-md file:border-0 file:bg-indigo-50 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-indigo-800 hover:file:bg-indigo-100"
                  />
                  <p className="mt-1.5 text-[11px] text-slate-600">
                    Privacy tip: spreadsheet filenames and column headers are saved in study
                    metadata, so avoid participant names in filenames (e.g., avoid{" "}
                    <code className="font-mono">interviews_JaneDoe.xlsx</code>).
                  </p>
                </div>
              ) : (
                <div className="space-y-2">
                  <label
                    htmlFor="local-paste-textarea"
                    className="block text-xs font-medium text-slate-800"
                  >
                    Paste already-stripped responses (one case per line)
                  </label>
                  <textarea
                    id="local-paste-textarea"
                    rows={4}
                    value={pastedText}
                    onChange={(e) => setPastedText(e.target.value)}
                    placeholder={"Response 1...\nResponse 2...\nResponse 3..."}
                    className="block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-indigo-700 focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={handlePreparePastedText}
                    className="rounded-md bg-slate-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-900"
                  >
                    Assign CASE IDs &amp; scan inline PII locally
                  </button>
                </div>
              )}

              {localError && (
                <div
                  role="alert"
                  className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-900"
                >
                  {localError}
                </div>
              )}

              {localDataset && strippedPayload && (
                <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                    <div>
                      <p className="text-sm font-semibold text-slate-900">
                        {localDataset.filenameStem}.{localDataset.fileFormat}
                      </p>
                      <p className="text-xs text-slate-600">
                        {strippedPayload.totalRows.toLocaleString()} cases assigned{" "}
                        <span className="font-mono">{localDataset.caseIds[0]}</span>–
                        <span className="font-mono">
                          {localDataset.caseIds[localDataset.caseIds.length - 1]}
                        </span>
                        . All {localDataset.columns.length} original columns stay in browser memory
                        only.
                      </p>
                    </div>
                  </div>

                  {localDataset.identifierWarningColumns.length > 0 && (
                    <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs text-amber-950">
                      <strong className="font-semibold">
                        Identifier-like columns detected &amp; stripped by default:
                      </strong>{" "}
                      {localDataset.identifierWarningColumns.map((col) => (
                        <code
                          key={col}
                          className="mr-1.5 inline-block rounded bg-amber-100 px-1.5 py-0.5 font-mono text-[11px]"
                        >
                          {col}
                        </code>
                      ))}
                    </div>
                  )}

                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="local-text-column"
                        className="block text-xs font-semibold text-slate-800"
                      >
                        Qualitative text column to code
                      </label>
                      <select
                        id="local-text-column"
                        value={selectedLocalTextCol}
                        onChange={(e) => handleLocalTextColumnChange(e.target.value)}
                        className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-700 focus:outline-none"
                      >
                        {localDataset.columns.map((col) => (
                          <option key={col} value={col}>
                            {col}
                            {localDataset.identifierWarningColumns.includes(col)
                              ? " (identifier warning)"
                              : ""}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <span className="block text-xs font-semibold text-slate-800">
                        Optional non-identifying context columns
                      </span>
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {localDataset.columns
                          .filter((col) => col !== selectedLocalTextCol)
                          .map((col) => {
                            const checked = selectedLocalContextCols.includes(col);
                            const isIdCol = localDataset.identifierWarningColumns.includes(col);
                            return (
                              <label
                                key={col}
                                className={[
                                  "inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-2 py-1 text-xs",
                                  checked
                                    ? "border-indigo-600 bg-indigo-50 text-indigo-900"
                                    : isIdCol
                                      ? "border-amber-200 bg-amber-50/70 text-amber-900"
                                      : "border-slate-200 bg-slate-50 text-slate-700",
                                ].join(" ")}
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() => handleToggleLocalContextColumn(col)}
                                  className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-700"
                                />
                                <span>{col}</span>
                              </label>
                            );
                          })}
                        {localDataset.columns.length <= 1 && (
                          <span className="text-xs text-slate-500">No additional columns</span>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Inline PII scan panel */}
                  {inlineScan && (
                    <div
                      className={[
                        "rounded-lg border px-3.5 py-3 text-xs",
                        inlineScan.totalFlaggedRows > 0
                          ? "border-amber-300 bg-amber-50 text-amber-950"
                          : "border-emerald-200 bg-emerald-50 text-emerald-950",
                      ].join(" ")}
                    >
                      {inlineScan.totalFlaggedRows === 0 ? (
                        <p className="font-medium">
                          Local inline PII scan: 0 rows flagged for emails, phone numbers,
                          @handles, or 8+ digit IDs.
                        </p>
                      ) : (
                        <div className="space-y-2">
                          <p className="font-semibold">
                            Local inline PII scan flagged {inlineScan.totalFlaggedRows}{" "}
                            {inlineScan.totalFlaggedRows === 1 ? "row" : "rows"} inside{" "}
                            <code className="font-mono">{strippedPayload.textColumnName}</code>:
                          </p>
                          <div className="flex flex-wrap gap-2">
                            {inlineScan.countsByType.email > 0 && (
                              <span className="rounded bg-amber-100 px-2 py-0.5 font-medium">
                                Emails: {inlineScan.countsByType.email}
                              </span>
                            )}
                            {inlineScan.countsByType.phone > 0 && (
                              <span className="rounded bg-amber-100 px-2 py-0.5 font-medium">
                                Phone numbers: {inlineScan.countsByType.phone}
                              </span>
                            )}
                            {inlineScan.countsByType.social_handle > 0 && (
                              <span className="rounded bg-amber-100 px-2 py-0.5 font-medium">
                                @handles: {inlineScan.countsByType.social_handle}
                              </span>
                            )}
                            {inlineScan.countsByType.long_numeric_id > 0 && (
                              <span className="rounded bg-amber-100 px-2 py-0.5 font-medium">
                                8+ digit IDs: {inlineScan.countsByType.long_numeric_id}
                              </span>
                            )}
                          </div>
                          <p className="text-[11px] text-amber-900">
                            Sample flagged case IDs:{" "}
                            <span className="font-mono">{inlineScan.sampleRowIds.join(", ")}</span>
                          </p>
                          <label className="mt-1 flex cursor-pointer items-start gap-2 font-medium text-slate-900">
                            <input
                              type="checkbox"
                              checked={inlinePiiAcknowledged}
                              onChange={(e) => setInlinePiiAcknowledged(e.target.checked)}
                              className="mt-0.5 h-4 w-4 rounded border-amber-400 text-indigo-700"
                            />
                            <span>
                              I acknowledge these inline PII warnings and will redact flagged text
                              or confirm institutional approval before coding in Stage 2/3.
                            </span>
                          </label>
                        </div>
                      )}
                    </div>
                  )}

                  {/* Stripped payload preview */}
                  <div>
                    <p className="text-xs font-semibold text-slate-700">
                      Stripped payload preview (first 3 rows — unselected columns removed)
                    </p>
                    <div className="mt-1.5 overflow-x-auto rounded-lg border border-slate-200">
                      <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                        <thead className="bg-slate-50 font-semibold text-slate-700">
                          <tr>
                            <th className="px-3 py-2">CASE_ID</th>
                            <th className="px-3 py-2">{strippedPayload.textColumnName}</th>
                            {strippedPayload.contextColumnNames.map((col) => (
                              <th key={col} className="px-3 py-2">
                                {col}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 bg-white text-slate-700">
                          {strippedPayload.rows.slice(0, 3).map((row) => (
                            <tr key={row.case_id}>
                              <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-indigo-800">
                                {row.case_id}
                              </td>
                              <td className="max-w-md truncate px-3 py-2">{row.text}</td>
                              {strippedPayload.contextColumnNames.map((col) => (
                                <td key={col} className="whitespace-nowrap px-3 py-2">
                                  {row.context[col]}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Contextual Panel: PII-Free Direct Upload Inspection */}
          {piiHandlingMode === "no_pii_direct_upload" && (
            <div className="mt-5 space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4">
              <p className="text-xs leading-relaxed text-slate-700">
                Upload a confirmed PII-free <code className="font-mono">.csv</code>,{" "}
                <code className="font-mono">.xlsx</code>, or{" "}
                <code className="font-mono">.sav</code> dataset for in-memory schema inspection.
                Raw rows are returned only as a 5-row preview and are never saved to storage.
              </p>

              <div>
                <label
                  htmlFor="direct-tabular-file-input"
                  className="block text-xs font-medium text-slate-800"
                >
                  Inspect PII-free dataset (.csv, .xlsx, or .sav)
                </label>
                <input
                  id="direct-tabular-file-input"
                  type="file"
                  accept=".csv,.xlsx,.sav"
                  disabled={isInspectingDirect}
                  onChange={handleDirectFileChange}
                  className="mt-1.5 block w-full text-xs text-slate-700 file:mr-3 file:rounded-md file:border-0 file:bg-indigo-50 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-indigo-800 hover:file:bg-indigo-100"
                />
                <p className="mt-1.5 text-[11px] text-slate-600">
                  Privacy tip: filenames and column headers are recorded in study metadata, so do
                  not include participant names in filenames (e.g., avoid{" "}
                  <code className="font-mono">interviews_JaneDoe.xlsx</code>).
                </p>
              </div>

              {isInspectingDirect && (
                <p className="text-xs font-medium text-indigo-700">Inspecting file in memory…</p>
              )}

              {directError && (
                <div
                  role="alert"
                  className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-900"
                >
                  {directError}
                </div>
              )}

              {inspectedTabular && (
                <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-semibold text-slate-900">
                      {inspectedTabular.filename_stem}.{inspectedTabular.file_format} (
                      {inspectedTabular.total_rows.toLocaleString()} rows)
                    </p>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-700">
                      Inspected in memory · Not persisted
                    </span>
                  </div>

                  {inspectedTabular.identifier_warning_columns.length > 0 && (
                    <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-950">
                      <strong className="font-semibold">Potential identifier columns found:</strong>{" "}
                      {inspectedTabular.identifier_warning_columns.join(", ")}. If these hold
                      personal identifiers, switch to{" "}
                      <em>Strip locally in browser</em> above.
                    </div>
                  )}

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="direct-text-column"
                        className="block text-xs font-semibold text-slate-800"
                      >
                        Text column
                      </label>
                      <select
                        id="direct-text-column"
                        value={selectedDirectTextCol}
                        onChange={(e) => {
                          setSelectedDirectTextCol(e.target.value);
                          setSelectedDirectContextCols((prev) =>
                            prev.filter((c) => c !== e.target.value)
                          );
                        }}
                        className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900"
                      >
                        {inspectedTabular.columns.map((col) => (
                          <option key={col} value={col}>
                            {col}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <span className="block text-xs font-semibold text-slate-800">
                        Optional context columns
                      </span>
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {inspectedTabular.columns
                          .filter((col) => col !== selectedDirectTextCol)
                          .map((col) => (
                            <label
                              key={col}
                              className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-xs text-slate-700"
                            >
                              <input
                                type="checkbox"
                                checked={selectedDirectContextCols.includes(col)}
                                onChange={() => handleToggleDirectContextColumn(col)}
                                className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-700"
                              />
                              <span>{col}</span>
                            </label>
                          ))}
                      </div>
                    </div>
                  </div>

                  {inspectedTabular.preview_rows.length > 0 && (
                    <div className="overflow-x-auto rounded-lg border border-slate-200">
                      <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                        <thead className="bg-slate-50 font-semibold text-slate-700">
                          <tr>
                            {inspectedTabular.columns.map((col) => (
                              <th key={col} className="whitespace-nowrap px-3 py-2">
                                {col}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 bg-white text-slate-700">
                          {inspectedTabular.preview_rows.map((row, idx) => (
                            <tr key={idx}>
                              {inspectedTabular.columns.map((col) => (
                                <td key={col} className="max-w-xs truncate px-3 py-2">
                                  {row[col]}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Contextual Panel: Defer to Stage 2 */}
          {piiHandlingMode === "defer_to_stage2" && (
            <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-700">
              No dataset will be loaded right now. You can design and freeze your Stage 1 codebook
              first and attach or locally strip your dataset at Stage 2.
            </div>
          )}
        </section>

        {/* Save & Continue action bar */}
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          {saveError && (
            <div
              role="alert"
              className="mb-4 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-900"
            >
              {saveError}
            </div>
          )}

          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-xs text-slate-600">
              {activeInviteCode
                ? project
                  ? `Saving updates to project ${project.project_id}.`
                  : "Saving initializes a privacy-safe project record under your invite session."
                : "Verify your tester invite code in the banner above to save Stage 0."}
            </p>
            <button
              type="button"
              onClick={handleSaveAndContinue}
              disabled={isSaving}
              className="inline-flex items-center justify-center rounded-lg bg-indigo-700 px-5 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-indigo-800 disabled:opacity-60"
            >
              {isSaving
                ? "Saving Stage 0…"
                : project
                  ? "Update Stage 0 & Continue to Stage 1 →"
                  : "Complete Stage 0 & Continue to Stage 1 →"}
            </button>
          </div>
        </div>
      </div>

      {/* Right column: Persistent Methodological Appendix Transparency Preview */}
      <aside
        aria-labelledby="appendix-preview-heading"
        className="lg:col-span-4"
      >
        <div className="sticky top-6 space-y-4 rounded-xl border border-indigo-200 bg-white p-5 shadow-sm">
          <div className="border-b border-slate-100 pb-3">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-indigo-700">
              Live Audit Trail
            </span>
            <h3
              id="appendix-preview-heading"
              className="mt-0.5 font-serif text-lg font-bold text-slate-900"
            >
              Methodological Appendix Transparency Preview
            </h3>
            <p className="mt-1 text-xs leading-relaxed text-slate-600">
              Exact Stage 0 governance metadata recorded into your project record and final
              appendix.
            </p>
          </div>

          <dl className="space-y-3 text-xs">
            <div>
              <dt className="font-semibold uppercase tracking-wide text-slate-500">Study Title</dt>
              <dd className="mt-0.5 font-medium text-slate-900">
                {projectName.trim() || "Untitled coding project"}
              </dd>
            </div>
            <div>
              <dt className="font-semibold uppercase tracking-wide text-slate-500">
                Unit of Analysis
              </dt>
              <dd className="mt-0.5 text-slate-800">
                {unitPresetLabel(unitPreset, customUnitDescription)}
              </dd>
            </div>
            <div>
              <dt className="font-semibold uppercase tracking-wide text-slate-500">
                Codebook Co-Design Pathway
              </dt>
              <dd className="mt-0.5 text-slate-800">{codesignModeLabel(codesignMode)}</dd>
            </div>
            <div>
              <dt className="font-semibold uppercase tracking-wide text-slate-500">
                PII Handling &amp; Data Route
              </dt>
              <dd className="mt-0.5 text-slate-800">{piiModeLabel(piiHandlingMode)}</dd>
            </div>
            <div>
              <dt className="font-semibold uppercase tracking-wide text-slate-500">
                Recorded Dataset Summary
              </dt>
              <dd className="mt-1">
                {activeDatasetSummary ? (
                  <ul className="space-y-1 rounded-lg bg-slate-50 p-2.5 text-slate-700">
                    <li>
                      <strong>File:</strong> {activeDatasetSummary.filename_stem}.
                      {activeDatasetSummary.file_format} ({activeDatasetSummary.total_rows} rows)
                    </li>
                    <li>
                      <strong>Text column:</strong>{" "}
                      <code className="font-mono">{activeDatasetSummary.text_column_name}</code>
                    </li>
                    <li>
                      <strong>Context columns:</strong>{" "}
                      {activeDatasetSummary.context_column_names.length > 0
                        ? activeDatasetSummary.context_column_names.join(", ")
                        : "None"}
                    </li>
                    <li>
                      <strong>Stripped locally in browser:</strong>{" "}
                      {activeDatasetSummary.pii_stripped_locally ? "Yes" : "No (PII-free route)"}
                    </li>
                    <li>
                      <strong>Inline PII warnings:</strong>{" "}
                      {activeDatasetSummary.inline_pii_warnings_count}
                      {activeDatasetSummary.inline_pii_warnings_count > 0
                        ? activeDatasetSummary.inline_pii_acknowledged
                          ? " (acknowledged)"
                          : " (awaiting acknowledgment)"
                        : ""}
                    </li>
                  </ul>
                ) : (
                  <span className="text-slate-500">
                    {piiHandlingMode === "defer_to_stage2"
                      ? "Deferred to Stage 2"
                      : "No dataset prepared yet"}
                  </span>
                )}
              </dd>
            </div>
          </dl>

          <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs leading-relaxed text-emerald-950">
            <strong className="font-semibold">Privacy guarantee:</strong> Raw participant text,
            dropped identifier columns, and full dataset rows are strictly excluded from stored
            project JSON and the Methodological Appendix. Note that filenames and selected column
            headers are logged in metadata, so avoid participant names in filenames (e.g., avoid{" "}
            <code className="font-mono">interviews_JaneDoe.xlsx</code>).
          </div>
        </div>
      </aside>
    </div>
  );
}
