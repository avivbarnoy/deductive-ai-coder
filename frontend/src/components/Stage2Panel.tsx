import { type ChangeEvent, useMemo, useState } from "react";
import {
  ApiRequestError,
  createCoder2Link,
  downloadCoder2Workbook,
  explainStage2Case,
  getCoder2LinkStatus,
  parseHumanCodingSheet,
  purgeCoder2Link,
  recommendStage2Sample,
  recordStage2Decision,
  runStage2Calibration,
  runStage2RepeatabilityCheck,
  suggestStage2Refinements,
  updateProject,
} from "../lib/api";
import { computeCodebookDiff } from "../lib/codebookDiff";
import {
  parseLocalFile,
  stripDatasetLocally,
  type ParsedLocalDataset,
  type StrippedCaseRow,
  type StrippedDatasetPayload,
} from "../lib/piiStripper";
import type {
  CalibrationCaseInput,
  CalibrationPhase,
  Coder2LinkStatusResponse,
  DecisionBand,
  ProjectResponse,
  RecommendSampleResponse,
  RepeatabilitySummary,
  RunCalibrationResponse,
  SamplingMethod,
  SuggestRefinementsResponse,
} from "../types/api";

interface Stage2PanelProps {
  activeInviteCode: string | null;
  project: ProjectResponse;
  localDataset: ParsedLocalDataset | null;
  strippedPayload: StrippedDatasetPayload | null;
  onLocalDatasetChange: (
    dataset: ParsedLocalDataset | null,
    stripped: StrippedDatasetPayload | null
  ) => void;
  onProjectUpdated: (project: ProjectResponse) => void;
  onQuotaUpdated: (remainingRows: number) => void;
  onCalibrationHumanCodesSaved: (humanCodesByCaseId: Record<string, string[]>) => void;
  onReturnToStage1: () => void;
  onAdvanceToStage3: () => void;
}

const BAND_LABELS: Record<DecisionBand, { label: string; classes: string; note: string }> = {
  meets_standard_target: {
    label: "Meets standard target (alpha >= 0.800)",
    classes: "bg-emerald-100 text-emerald-950 ring-emerald-300",
    note: "Consistent with standard content-analysis reliability targets (Lacy et al., 2015).",
  },
  tentative_exploratory: {
    label: "Tentative / exploratory (0.700 <= alpha < 0.800)",
    classes: "bg-amber-100 text-amber-950 ring-amber-300",
    note: "Requires documented methodological justification before proceeding (Lacy et al., 2015; Lombard et al., 2002).",
  },
  marginal_tentative_floor: {
    label: "Marginal tentative floor (0.667 <= alpha < 0.700)",
    classes: "bg-orange-100 text-orange-950 ring-orange-300",
    note: "Strongly recommend refining ambiguous rules or dropping weak categories (Hayes & Krippendorff, 2007; Lacy et al., 2015).",
  },
  insufficient_or_undefined: {
    label: "Below tentative floor / undefined (< 0.667)",
    classes: "bg-rose-100 text-rose-950 ring-rose-300",
    note: "Recommend returning to Stage 1 for codebook revision and unseen re-testing.",
  },
};

function fmtNum(value: number | null | undefined, digits = 3): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "Undefined";
  }
  return value.toFixed(digits);
}

function fmtPct(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  return `${(value * 100).toFixed(1)}%`;
}

export function Stage2Panel({
  activeInviteCode,
  project,
  strippedPayload,
  onLocalDatasetChange,
  onProjectUpdated,
  onQuotaUpdated,
  onCalibrationHumanCodesSaved,
  onReturnToStage1,
  onAdvanceToStage3,
}: Stage2PanelProps) {
  const activeVersion = useMemo(
    () => project.versions.find((v) => v.version_id === project.active_version_id) ?? null,
    [project.versions, project.active_version_id]
  );

  // Triage configuration
  const [includeHuman2, setIncludeHuman2] = useState(false);
  const [includeSecondAi, setIncludeSecondAi] = useState(false);
  const [samplingMethod, setSamplingMethod] = useState<SamplingMethod>("lacy_riffe_95");
  const [pctValue, setPctValue] = useState(0.15);
  const [customSampleN, setCustomSampleN] = useState(50);
  const [phase, setPhase] = useState<CalibrationPhase>("formal_2b");
  const [pilotN, setPilotN] = useState(25);
  const [samplingSeed, setSamplingSeed] = useState(42);
  const [manualTotalN, setManualTotalN] = useState<number>(
    strippedPayload?.totalRows ?? project.stage0.dataset_summary?.total_rows ?? 250
  );
  const [retestSameRows, setRetestSameRows] = useState(false);
  const [sampleInfo, setSampleInfo] = useState<RecommendSampleResponse | null>(null);
  const [sampleError, setSampleError] = useState<string | null>(null);
  const [isDrawingSample, setIsDrawingSample] = useState(false);

  // Dataset upload fallback if deferred from Stage 0
  const [localUploadError, setLocalUploadError] = useState<string | null>(null);

  // Active calibration subset cases + human codes
  const [calibrationCases, setCalibrationCases] = useState<StrippedCaseRow[]>([]);
  const [selectedRowIndices, setSelectedRowIndices] = useState<number[]>([]);
  const [human1Codes, setHuman1Codes] = useState<Record<string, string[]>>({});
  const [human1NoCode, setHuman1NoCode] = useState<Record<string, boolean>>({});
  const [human2Codes, setHuman2Codes] = useState<Record<string, string[]>>({});
  const [human2NoCode, setHuman2NoCode] = useState<Record<string, boolean>>({});
  const [sheetImportNote, setSheetImportNote] = useState<string | null>(null);
  const [sheetImportError, setSheetImportError] = useState<string | null>(null);

  // Coder-2 Shareable Link modal state (PII-free mode only)
  const [coder2Link, setCoder2Link] = useState<Coder2LinkStatusResponse | null>(null);
  const [coder2LinkError, setCoder2LinkError] = useState<string | null>(null);
  const [isBusyCoder2, setIsBusyCoder2] = useState(false);

  // Calibration Run + Diagnostics state
  const [isRunningCalibration, setIsRunningCalibration] = useState(false);
  const [calibrationError, setCalibrationError] = useState<string | null>(null);
  const [calibrationOutput, setCalibrationOutput] = useState<RunCalibrationResponse | null>(null);
  const [showAdvancedDrawer, setShowAdvancedDrawer] = useState(false);

  // Repeatability check
  const [isRunningRepeatability, setIsRunningRepeatability] = useState(false);
  const [repeatabilityResult, setRepeatabilityResult] = useState<RepeatabilitySummary | null>(null);

  // Case Explanation & Refinement Diff Preview
  const [explanationsByCase, setExplanationsByCase] = useState<Record<string, string>>({});
  const [explainingCaseId, setExplainingCaseId] = useState<string | null>(null);
  const [refinementGuidance, setRefinementGuidance] = useState("");
  const [isSuggestingRefinements, setIsSuggestingRefinements] = useState(false);
  const [refinementResult, setRefinementResult] = useState<SuggestRefinementsResponse | null>(null);
  const [refinementError, setRefinementError] = useState<string | null>(null);

  // Decision Gate
  const [gateJustification, setGateJustification] = useState("");
  const [isRecordingGate, setIsRecordingGate] = useState(false);
  const [gateError, setGateError] = useState<string | null>(null);

  if (!activeVersion) {
    return (
      <section className="rounded-xl border border-amber-200 bg-white p-6 shadow-sm">
        <h2 className="font-serif text-xl font-bold text-slate-900">
          Freeze a Protocol Version First
        </h2>
        <p className="mt-2 text-sm text-slate-600">
          Stage 2 calibration evaluates a locked, cryptographically hashed protocol version. Return
          to Stage 1, finalize your working codebook, and click{" "}
          <strong>Freeze Protocol &amp; Continue to Stage 2</strong>.
        </p>
        <button
          type="button"
          onClick={onReturnToStage1}
          className="mt-4 rounded-lg bg-indigo-700 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-800"
        >
          ← Return to Stage 1
        </button>
      </section>
    );
  }

  const snapshot = activeVersion.snapshot;
  const assignable = snapshot.codes.filter((c) => c.is_assignable);
  const totalCorpusN = strippedPayload?.totalRows ?? manualTotalN;

  async function handleStage2DatasetUpload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setLocalUploadError(null);
    try {
      const parsed = await parseLocalFile(file);
      const textCol = parsed.recommendedTextColumn ?? parsed.columns[0];
      if (!textCol) {
        throw new Error("Uploaded file has no columns.");
      }
      const stripped = stripDatasetLocally(parsed, textCol, []);
      onLocalDatasetChange(parsed, stripped);
      setManualTotalN(stripped.totalRows);
    } catch (error) {
      setLocalUploadError(
        error instanceof Error ? error.message : "Could not parse uploaded dataset locally."
      );
    } finally {
      event.target.value = "";
    }
  }

  async function handleComputeAndDrawSample() {
    setSampleError(null);
    if (!activeInviteCode) {
      setSampleError("Verify your invite code first.");
      return;
    }
    setIsDrawingSample(true);
    try {
      const result = await recommendStage2Sample(activeInviteCode, {
        total_n: Math.max(1, totalCorpusN),
        method: samplingMethod,
        pct: pctValue,
        custom_n: samplingMethod === "custom" ? customSampleN : null,
        phase,
        pilot_n: pilotN,
        seed: samplingSeed,
        excluded_indices: phase === "formal_2b" ? project.stage2_pilot_case_indices : [],
        retest_same_rows: retestSameRows,
      });
      setSampleInfo(result);
      setSelectedRowIndices(result.subsample.selected_indices);

      if (strippedPayload) {
        const picked = result.subsample.selected_indices
          .map((idx) => strippedPayload.rows[idx])
          .filter((row): row is StrippedCaseRow => Boolean(row));
        setCalibrationCases(picked);
        setHuman1Codes({});
        setHuman1NoCode({});
        setHuman2Codes({});
        setHuman2NoCode({});
      }
    } catch (error) {
      setSampleError(
        error instanceof ApiRequestError ? error.message : "Could not draw calibration subsample."
      );
    } finally {
      setIsDrawingSample(false);
    }
  }

  async function handleDownloadCoder2Excel() {
    if (!activeInviteCode || calibrationCases.length === 0) return;
    setIsBusyCoder2(true);
    setCoder2LinkError(null);
    try {
      const blob = await downloadCoder2Workbook(
        activeInviteCode,
        project.project_id,
        activeVersion!.version_id,
        calibrationCases.map((c) => ({ case_id: c.case_id, text: c.text, context: c.context }))
      );
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${project.project_id}_${activeVersion!.version_id}_coder2.xlsx`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      setCoder2LinkError(
        error instanceof ApiRequestError ? error.message : "Failed to download Excel workbook."
      );
    } finally {
      setIsBusyCoder2(false);
    }
  }

  async function handleImportHumanSheet(
    event: ChangeEvent<HTMLInputElement>,
    target: "human1" | "human2"
  ) {
    const file = event.target.files?.[0];
    if (!file || !activeInviteCode) return;
    setSheetImportError(null);
    setSheetImportNote(null);
    try {
      const parsed = await parseHumanCodingSheet(
        activeInviteCode,
        project.project_id,
        activeVersion!.version_id,
        file
      );
      const nextCodes: Record<string, string[]> = {};
      const nextNoCode: Record<string, boolean> = {};
      for (const [cid, list] of Object.entries(parsed.ratings_by_case_id)) {
        if (list !== null) {
          nextCodes[cid] = list;
          if (list.length === 0 && snapshot.coding_mode === "multi") {
            nextNoCode[cid] = true;
          }
        }
      }
      if (target === "human1") {
        setHuman1Codes((prev) => ({ ...prev, ...nextCodes }));
        setHuman1NoCode((prev) => ({ ...prev, ...nextNoCode }));
      } else {
        setHuman2Codes((prev) => ({ ...prev, ...nextCodes }));
        setHuman2NoCode((prev) => ({ ...prev, ...nextNoCode }));
      }
      const warnSuffix =
        parsed.out_of_schema_entries.length > 0
          ? ` (${parsed.out_of_schema_entries.length} out-of-schema entry/entries flagged!)`
          : "";
      setSheetImportNote(
        `Imported ${Object.keys(nextCodes).length} valid ratings for ${
          target === "human1" ? "Human 1" : "Human 2"
        }${warnSuffix}.`
      );
    } catch (error) {
      setSheetImportError(
        error instanceof ApiRequestError ? error.message : "Could not parse uploaded sheet."
      );
    } finally {
      event.target.value = "";
    }
  }

  async function handleCreateShareLink() {
    if (!activeInviteCode || calibrationCases.length === 0) return;
    setCoder2LinkError(null);
    setIsBusyCoder2(true);
    try {
      const res = await createCoder2Link(
        activeInviteCode,
        project.project_id,
        activeVersion!.version_id,
        calibrationCases.map((c) => ({ case_id: c.case_id, text: c.text, context: c.context }))
      );
      setCoder2Link(res);
    } catch (error) {
      setCoder2LinkError(
        error instanceof ApiRequestError ? error.message : "Could not create Coder-2 web link."
      );
    } finally {
      setIsBusyCoder2(false);
    }
  }

  async function handleRefreshAndImportLink() {
    if (!activeInviteCode || !coder2Link) return;
    setIsBusyCoder2(true);
    setCoder2LinkError(null);
    try {
      const status = await getCoder2LinkStatus(activeInviteCode, coder2Link.token);
      setCoder2Link(status);
      if (status.submitted && status.submitted_codes) {
        setHuman2Codes((prev) => ({ ...prev, ...status.submitted_codes }));
        const emptyFlags: Record<string, boolean> = {};
        for (const [cid, arr] of Object.entries(status.submitted_codes)) {
          if (arr.length === 0 && snapshot.coding_mode === "multi") {
            emptyFlags[cid] = true;
          }
        }
        setHuman2NoCode((prev) => ({ ...prev, ...emptyFlags }));
        setSheetImportNote(
          `Imported ${Object.keys(status.submitted_codes).length} ratings submitted by ${
            status.coder_label || "Coder 2"
          }.`
        );
      }
    } catch (error) {
      setCoder2LinkError(
        error instanceof ApiRequestError ? error.message : "Could not fetch Coder-2 link status."
      );
    } finally {
      setIsBusyCoder2(false);
    }
  }

  async function handlePurgeShareLink() {
    if (!activeInviteCode || !coder2Link) return;
    setIsBusyCoder2(true);
    setCoder2LinkError(null);
    try {
      const purged = await purgeCoder2Link(activeInviteCode, coder2Link.token);
      setCoder2Link(purged);
    } catch (error) {
      setCoder2LinkError(
        error instanceof ApiRequestError ? error.message : "Could not purge Coder-2 link."
      );
    } finally {
      setIsBusyCoder2(false);
    }
  }

  function extractCoderRating(
    caseId: string,
    codesMap: Record<string, string[]>,
    noCodeMap: Record<string, boolean>
  ): string[] | null {
    const selected = codesMap[caseId];
    if (snapshot.coding_mode === "single") {
      return selected && selected.length === 1 ? selected : null;
    }
    if (noCodeMap[caseId] && snapshot.allow_empty_multicode) {
      return [];
    }
    return selected && selected.length > 0 ? selected : null;
  }

  async function handleRunCalibration() {
    setCalibrationError(null);
    if (!activeInviteCode) {
      setCalibrationError("Verify your invite code first.");
      return;
    }
    if (calibrationCases.length < 2) {
      setCalibrationError("Draw or load at least 2 calibration cases first.");
      return;
    }

    const caseInputs: CalibrationCaseInput[] = calibrationCases.map((c) => ({
      case_id: c.case_id,
      text: c.text,
      context: c.context,
      human1_codes: extractCoderRating(c.case_id, human1Codes, human1NoCode),
      human2_codes: includeHuman2
        ? extractCoderRating(c.case_id, human2Codes, human2NoCode)
        : null,
    }));

    const human1Valid: Record<string, string[]> = {};
    for (const item of caseInputs) {
      if (item.human1_codes !== null) {
        human1Valid[item.case_id] = item.human1_codes;
      }
    }
    onCalibrationHumanCodesSaved(human1Valid);

    setIsRunningCalibration(true);
    try {
      const result = await runStage2Calibration(activeInviteCode, {
        project_id: project.project_id,
        protocol_version_id: activeVersion!.version_id,
        cases: caseInputs,
        include_human2: includeHuman2,
        include_second_ai: includeSecondAi,
        phase,
        is_unseen_assessment: sampleInfo?.subsample.is_unseen_assessment ?? (phase === "formal_2b"),
        total_corpus_n: Math.max(calibrationCases.length, totalCorpusN),
        sampling_method: samplingMethod,
        sampling_seed: samplingSeed,
        selected_row_indices: selectedRowIndices,
      });
      setCalibrationOutput(result);
      onProjectUpdated(result.project);
      onQuotaUpdated(result.remaining_quota);
    } catch (error) {
      setCalibrationError(
        error instanceof ApiRequestError ? error.message : "Calibration run failed."
      );
    } finally {
      setIsRunningCalibration(false);
    }
  }

  async function handleRepeatabilityCheck() {
    if (!activeInviteCode || calibrationCases.length < 2) return;
    setIsRunningRepeatability(true);
    setCalibrationError(null);
    try {
      const res = await runStage2RepeatabilityCheck(
        activeInviteCode,
        project.project_id,
        activeVersion!.version_id,
        calibrationCases.slice(0, 50).map((c) => ({
          case_id: c.case_id,
          text: c.text,
          context: c.context,
        })),
        3
      );
      setRepeatabilityResult(res.repeatability);
      onProjectUpdated(res.project);
      onQuotaUpdated(res.remaining_quota);
    } catch (error) {
      setCalibrationError(
        error instanceof ApiRequestError ? error.message : "Repeatability check failed."
      );
    } finally {
      setIsRunningRepeatability(false);
    }
  }

  async function handleExplainCase(caseId: string, text: string, assigned: string[]) {
    if (!activeInviteCode) return;
    setExplainingCaseId(caseId);
    try {
      const res = await explainStage2Case(activeInviteCode, {
        project_id: project.project_id,
        protocol_version_id: activeVersion!.version_id,
        case_id: caseId,
        text,
        assigned_codes: assigned,
      });
      setExplanationsByCase((prev) => ({ ...prev, [caseId]: res.explanation }));
    } catch (error) {
      setExplanationsByCase((prev) => ({
        ...prev,
        [caseId]:
          error instanceof ApiRequestError ? `Error: ${error.message}` : "Could not explain case.",
      }));
    } finally {
      setExplainingCaseId(null);
    }
  }

  async function handleSuggestRefinements() {
    if (!activeInviteCode || !calibrationOutput || calibrationOutput.disagreements.length === 0) {
      return;
    }
    setRefinementError(null);
    setIsSuggestingRefinements(true);
    try {
      const res = await suggestStage2Refinements(activeInviteCode, {
        project_id: project.project_id,
        protocol_version_id: activeVersion!.version_id,
        disagreements: calibrationOutput.disagreements.map((d) => ({
          case_id: d.case_id,
          text: d.text,
          context: d.context,
          coder_assignments: d.coder_assignments,
        })),
        researcher_guidance: refinementGuidance.trim(),
      });
      setRefinementResult(res);
    } catch (error) {
      setRefinementError(
        error instanceof ApiRequestError
          ? error.message
          : "Could not generate codebook refinement proposals."
      );
    } finally {
      setIsSuggestingRefinements(false);
    }
  }

  async function handleApplyRefinementToStage1Draft() {
    if (!activeInviteCode || !refinementResult) return;
    try {
      const patch = refinementResult.proposed_patch;
      const updated = await updateProject(activeInviteCode, project.project_id, {
        current_stage: 1,
        draft_snapshot: {
          ...project.draft_snapshot,
          general_instructions: patch.general_instructions,
          coding_mode: patch.coding_mode,
          allow_hierarchy: patch.allow_hierarchy,
          allow_empty_multicode:
            patch.coding_mode === "single" ? false : patch.allow_empty_multicode,
          codes: patch.codes,
        },
      });
      onProjectUpdated(updated);
      onReturnToStage1();
    } catch (error) {
      setRefinementError(
        error instanceof ApiRequestError
          ? error.message
          : "Could not apply refinements to Stage 1 draft."
      );
    }
  }

  async function handleGateDecision(decision: "return_to_stage1" | "proceed_to_stage3") {
    if (!activeInviteCode) return;
    setGateError(null);
    setIsRecordingGate(true);
    try {
      const updated = await recordStage2Decision(activeInviteCode, {
        project_id: project.project_id,
        protocol_version_id: activeVersion!.version_id,
        decision,
        justification: gateJustification.trim(),
      });
      onProjectUpdated(updated);
      if (decision === "proceed_to_stage3") {
        onAdvanceToStage3();
      } else {
        onReturnToStage1();
      }
    } catch (error) {
      setGateError(
        error instanceof ApiRequestError ? error.message : "Could not record Stage 2 gate decision."
      );
    } finally {
      setIsRecordingGate(false);
    }
  }

  const report = calibrationOutput?.report ?? null;
  const refinementDiff = refinementResult
    ? computeCodebookDiff(snapshot, refinementResult.proposed_patch)
    : null;
  const piiLocalStripActive = project.stage0.pii_handling_mode === "pii_local_strip";

  return (
    <div className="space-y-6">
      {/* 1. Calibration Triage Cards */}
      <section className="rounded-xl border border-indigo-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <span className="inline-flex rounded-md bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-800">
              Stage 2 Calibration · Frozen Protocol {activeVersion.version_id} (
              {snapshot.coding_mode} mode)
            </span>
            <h2 className="mt-2 font-serif text-2xl font-bold text-slate-900">
              Calibration Triage &amp; Sample Design
            </h2>
            <p className="mt-1 text-xs text-slate-600">
              Configure your coder panel, sample size calculation, and pilot vs. unseen formal
              assessment before comparing AI against human coders.
            </p>
          </div>
          <button
            type="button"
            onClick={onReturnToStage1}
            className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            ← Back to Stage 1 Codebook
          </button>
        </div>

        {/* Coder Setup Cards */}
        <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-3">
          <div className="rounded-xl border-2 border-indigo-600 bg-indigo-50/50 p-4 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-slate-900">1 Human + 1 AI Coder</span>
              <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-900">
                Recommended
              </span>
            </div>
            <p className="mt-1 text-slate-600">
              Core human–AI benchmark against the frozen protocol using 1-row isolated calls
              (Riffe et al., 2024).
            </p>
          </div>

          <label className="flex cursor-pointer flex-col justify-between rounded-xl border border-slate-200 bg-slate-50/70 p-4 text-xs hover:border-slate-300">
            <div className="flex items-center gap-2 font-semibold text-slate-900">
              <input
                type="checkbox"
                checked={includeHuman2}
                onChange={(e) => setIncludeHuman2(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-indigo-700"
              />
              <span>+ 2nd Human Coder (Co-Coder Baseline)</span>
            </div>
            <p className="mt-1.5 text-slate-600">
              Establishes human–human reliability alongside human–AI agreement via offline 2-tab
              Excel or optional PII-free link (O&apos;Connor &amp; Joffe, 2020).
            </p>
          </label>

          <label className="flex cursor-pointer flex-col justify-between rounded-xl border border-slate-200 bg-slate-50/70 p-4 text-xs hover:border-slate-300">
            <div className="flex items-center gap-2 font-semibold text-slate-900">
              <input
                type="checkbox"
                checked={includeSecondAi}
                onChange={(e) => setIncludeSecondAi(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-indigo-700"
              />
              <span>+ 2nd Gemini Model (Cross-Model Check)</span>
            </div>
            <p className="mt-1.5 text-slate-600">
              Adds the secondary Gemini model for 3-coder / 4-coder comparison (uses 1 additional
              quota row per calibration unit).
            </p>
          </label>
        </div>

        {/* Dataset & Sampling Controls */}
        <div className="mt-5 grid grid-cols-1 gap-4 rounded-xl border border-slate-200 bg-slate-50/60 p-4 lg:grid-cols-4">
          <div>
            <p className="text-xs font-semibold text-slate-800">Dataset Source</p>
            {strippedPayload ? (
              <p className="mt-1 text-xs text-emerald-900">
                Loaded locally: <strong>{strippedPayload.filenameStem}</strong> (
                {strippedPayload.totalRows.toLocaleString()} rows)
              </p>
            ) : (
              <div className="mt-1.5 space-y-1.5">
                <input
                  type="file"
                  accept=".csv,.xlsx"
                  onChange={handleStage2DatasetUpload}
                  className="block w-full text-[11px] text-slate-700"
                />
                <label className="block text-[11px] text-slate-600">
                  Or manual total corpus N:
                  <input
                    type="number"
                    min={2}
                    value={manualTotalN}
                    onChange={(e) => setManualTotalN(Math.max(2, Number(e.target.value) || 100))}
                    className="mt-0.5 block w-full rounded border border-slate-300 bg-white px-2 py-1 text-xs"
                  />
                </label>
              </div>
            )}
            {localUploadError && <p className="mt-1 text-xs text-rose-700">{localUploadError}</p>}
          </div>

          <div>
            <label htmlFor="s2-sampling-method" className="block text-xs font-semibold text-slate-800">
              Sample Size Formula
            </label>
            <select
              id="s2-sampling-method"
              value={samplingMethod}
              onChange={(e) => setSamplingMethod(e.target.value as SamplingMethod)}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="lacy_riffe_95">
                Lacy–Riffe 95% probability formula [Recommended] (Riffe et al., 2024)
              </option>
              <option value="pct_10_20">
                10–20% heuristic (50–300 units; Neuendorf, 2017; Lombard et al., 2002)
              </option>
              <option value="custom">Custom sample size</option>
            </select>
            {samplingMethod === "pct_10_20" && (
              <input
                type="number"
                step={0.05}
                min={0.05}
                max={1}
                value={pctValue}
                onChange={(e) => setPctValue(Number(e.target.value) || 0.15)}
                className="mt-1.5 block w-full rounded border border-slate-300 bg-white px-2 py-1 text-xs"
              />
            )}
            {samplingMethod === "custom" && (
              <input
                type="number"
                min={2}
                value={customSampleN}
                onChange={(e) => setCustomSampleN(Math.max(2, Number(e.target.value) || 50))}
                className="mt-1.5 block w-full rounded border border-slate-300 bg-white px-2 py-1 text-xs"
              />
            )}
          </div>

          <div>
            <label htmlFor="s2-phase" className="block text-xs font-semibold text-slate-800">
              Calibration Phase
            </label>
            <select
              id="s2-phase"
              value={phase}
              onChange={(e) => setPhase(e.target.value as CalibrationPhase)}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="pilot_2a">Phase 2A: Quick Pilot (20–30 rows)</option>
              <option value="formal_2b">Phase 2B: Unseen Formal Assessment</option>
            </select>
            {phase === "pilot_2a" ? (
              <label className="mt-1.5 block text-[11px] text-slate-600">
                Pilot rows (20–30):
                <input
                  type="number"
                  min={5}
                  max={50}
                  value={pilotN}
                  onChange={(e) => setPilotN(Math.max(5, Number(e.target.value) || 25))}
                  className="ml-2 w-16 rounded border border-slate-300 bg-white px-2 py-0.5 text-xs"
                />
              </label>
            ) : (
              <label className="mt-1.5 flex items-center gap-1.5 text-[11px] text-slate-600">
                <input
                  type="checkbox"
                  checked={retestSameRows}
                  onChange={(e) => setRetestSameRows(e.target.checked)}
                />
                <span>Re-test previously seen rows (iterative evidence)</span>
              </label>
            )}
          </div>

          <div className="flex flex-col justify-between">
            <label className="block text-xs font-semibold text-slate-800">
              Random Seed
              <input
                type="number"
                value={samplingSeed}
                onChange={(e) => setSamplingSeed(Number(e.target.value) || 42)}
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              />
            </label>
            <button
              type="button"
              onClick={handleComputeAndDrawSample}
              disabled={isDrawingSample || !activeInviteCode}
              className="mt-2 rounded-lg bg-indigo-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-800 disabled:opacity-60"
            >
              {isDrawingSample ? "Sampling…" : "Calculate & Draw Calibration Sample"}
            </button>
          </div>
        </div>

        {sampleError && (
          <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
            {sampleError}
          </div>
        )}

        {sampleInfo && (
          <div className="mt-4 rounded-lg border border-indigo-200 bg-indigo-50/50 p-3.5 text-xs text-slate-800">
            <p className="font-semibold text-indigo-950">
              Recommended n = {sampleInfo.recommendation.recommended_n} (N ={" "}
              {sampleInfo.recommendation.total_n.toLocaleString()}) ·{" "}
              {sampleInfo.recommendation.citation}
            </p>
            <p className="mt-1">{sampleInfo.recommendation.rationale}</p>
            <p className="mt-1 text-slate-600">
              <strong>Subsample status ({sampleInfo.subsample.assessment_status}):</strong>{" "}
              {sampleInfo.subsample.note} ({sampleInfo.subsample.selected_indices.length} cases drawn
              with seed {sampleInfo.subsample.seed}).
            </p>
          </div>
        )}
      </section>

      {/* 2. Split-Screen Human Coding & Co-Coder Exchange */}
      {calibrationCases.length > 0 && (
        <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="font-serif text-xl font-bold text-slate-900">
                Human Benchmark Coding &amp; Co-Coder Exchange ({calibrationCases.length} cases)
              </h3>
              <p className="mt-1 text-xs text-slate-600">
                Code directly below against the frozen codebook, or upload a pre-coded CSV/Excel
                sheet.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <label className="cursor-pointer rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50">
                Upload Human 1 Sheet (.xlsx/.csv)
                <input
                  type="file"
                  accept=".xlsx,.csv"
                  onChange={(e) => void handleImportHumanSheet(e, "human1")}
                  className="hidden"
                />
              </label>
              {includeHuman2 && (
                <>
                  <button
                    type="button"
                    disabled={isBusyCoder2}
                    onClick={handleDownloadCoder2Excel}
                    className="rounded-lg border border-indigo-300 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-900 hover:bg-indigo-100"
                  >
                    Download Coder-2 Excel (.xlsx)
                  </button>
                  <label className="cursor-pointer rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50">
                    Upload Coder-2 Sheet
                    <input
                      type="file"
                      accept=".xlsx,.csv"
                      onChange={(e) => void handleImportHumanSheet(e, "human2")}
                      className="hidden"
                    />
                  </label>
                  <button
                    type="button"
                    disabled={isBusyCoder2 || piiLocalStripActive}
                    title={
                      piiLocalStripActive
                        ? "Disabled when PII local stripping is active; use offline Excel workbook."
                        : "Generate expiring PII-free web link for Coder 2"
                    }
                    onClick={handleCreateShareLink}
                    className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-900 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    Create Shareable Coder-2 Link
                  </button>
                </>
              )}
            </div>
          </div>

          {includeHuman2 && piiLocalStripActive && (
            <p className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-950">
              <strong>PII Protection Active:</strong> Shareable Coder-2 web links are disabled when
              Stage 0 PII local stripping is active. Use the offline 2-tab Excel workbook instead so
              participant data never sits on the server.
            </p>
          )}

          {coder2Link && (
            <div className="mt-3 rounded-lg border border-indigo-200 bg-indigo-50/60 p-3.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-semibold text-indigo-950">
                  Coder-2 Shareable Link ({coder2Link.submitted ? "Submitted!" : "Awaiting submission"})
                </p>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={handleRefreshAndImportLink}
                    disabled={isBusyCoder2}
                    className="rounded bg-indigo-700 px-2.5 py-1 font-semibold text-white hover:bg-indigo-800"
                  >
                    Check &amp; Import Submission
                  </button>
                  <button
                    type="button"
                    onClick={handlePurgeShareLink}
                    disabled={isBusyCoder2 || Boolean(coder2Link.purged_at_utc)}
                    className="rounded border border-rose-300 bg-white px-2.5 py-1 font-semibold text-rose-800 hover:bg-rose-50 disabled:opacity-50"
                  >
                    {coder2Link.purged_at_utc ? "Purged" : "Purge Cases from Server"}
                  </button>
                </div>
              </div>
              <p className="mt-1.5 font-mono text-[11px] text-slate-800">
                {`${window.location.origin}${coder2Link.share_path}`}
              </p>
            </div>
          )}

          {coder2LinkError && (
            <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-900">
              {coder2LinkError}
            </div>
          )}
          {sheetImportNote && (
            <p className="mt-3 text-xs font-medium text-emerald-800">{sheetImportNote}</p>
          )}
          {sheetImportError && (
            <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-900">
              {sheetImportError}
            </div>
          )}

          {/* Split-Screen Codebook + Coding Table */}
          <div className="mt-5 grid grid-cols-1 gap-5 lg:grid-cols-12">
            <aside className="lg:col-span-4">
              <div className="max-h-[540px] overflow-y-auto rounded-lg border border-slate-200 bg-slate-50/70 p-4 text-xs">
                <h4 className="font-semibold uppercase tracking-wide text-slate-600">
                  Frozen Codebook ({activeVersion.version_id})
                </h4>
                {snapshot.general_instructions && (
                  <p className="mt-2 rounded bg-white p-2 text-slate-700">
                    {snapshot.general_instructions}
                  </p>
                )}
                <div className="mt-3 space-y-2.5">
                  {snapshot.codes.map((code) => (
                    <div key={code.code_id} className="rounded border border-slate-200 bg-white p-2.5">
                      <p className="font-mono font-bold text-indigo-900">
                        {code.code_id}{" "}
                        <span className="font-sans font-semibold text-slate-900">
                          — {code.name}
                        </span>
                      </p>
                      {code.definition && <p className="mt-1 text-slate-700">{code.definition}</p>}
                      {code.include_when && (
                        <p className="mt-0.5 text-[11px] text-emerald-900">
                          <strong>In:</strong> {code.include_when}
                        </p>
                      )}
                      {code.exclude_when && (
                        <p className="mt-0.5 text-[11px] text-rose-900">
                          <strong>Ex:</strong> {code.exclude_when}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            </aside>

            <div className="max-h-[540px] space-y-2.5 overflow-y-auto lg:col-span-8">
              {calibrationCases.map((item) => {
                const h1 = human1Codes[item.case_id] ?? [];
                const h2 = human2Codes[item.case_id] ?? [];
                return (
                  <div key={item.case_id} className="rounded-lg border border-slate-200 bg-white p-3 text-xs">
                    <div className="flex items-center justify-between gap-2 text-[11px] text-slate-500">
                      <span className="font-mono font-semibold text-slate-800">{item.case_id}</span>
                    </div>
                    <p className="mt-1 whitespace-pre-wrap text-slate-900">{item.text}</p>
                    <div className="mt-2.5 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-2">
                      {snapshot.coding_mode === "single" ? (
                        <>
                          <label className="flex items-center gap-1.5">
                            <span className="font-semibold text-slate-700">Human 1:</span>
                            <select
                              value={h1[0] ?? ""}
                              onChange={(e) =>
                                setHuman1Codes((prev) => ({
                                  ...prev,
                                  [item.case_id]: e.target.value ? [e.target.value] : [],
                                }))
                              }
                              className="rounded border border-slate-300 px-2 py-1 text-xs"
                            >
                              <option value="">—</option>
                              {assignable.map((c) => (
                                <option key={c.code_id} value={c.code_id}>
                                  {c.code_id} ({c.name})
                                </option>
                              ))}
                            </select>
                          </label>
                          {includeHuman2 && (
                            <label className="flex items-center gap-1.5">
                              <span className="font-semibold text-slate-700">Human 2:</span>
                              <select
                                value={h2[0] ?? ""}
                                onChange={(e) =>
                                  setHuman2Codes((prev) => ({
                                    ...prev,
                                    [item.case_id]: e.target.value ? [e.target.value] : [],
                                  }))
                                }
                                className="rounded border border-slate-300 px-2 py-1 text-xs"
                              >
                                <option value="">—</option>
                                {assignable.map((c) => (
                                  <option key={c.code_id} value={c.code_id}>
                                    {c.code_id} ({c.name})
                                  </option>
                                ))}
                              </select>
                            </label>
                          )}
                        </>
                      ) : (
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-semibold text-slate-700">Human 1:</span>
                          {assignable.map((c) => {
                            const checked = h1.includes(c.code_id);
                            return (
                              <label
                                key={c.code_id}
                                className="flex items-center gap-1 rounded border border-slate-200 bg-slate-50 px-2 py-0.5"
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() => {
                                    setHuman1NoCode((p) => ({ ...p, [item.case_id]: false }));
                                    setHuman1Codes((prev) => {
                                      const next = new Set(prev[item.case_id] ?? []);
                                      if (next.has(c.code_id)) next.delete(c.code_id);
                                      else next.add(c.code_id);
                                      return { ...prev, [item.case_id]: Array.from(next) };
                                    });
                                  }}
                                />
                                <span>{c.code_id}</span>
                              </label>
                            );
                          })}
                          {snapshot.allow_empty_multicode && (
                            <label className="flex items-center gap-1 rounded border border-amber-200 bg-amber-50 px-2 py-0.5">
                              <input
                                type="checkbox"
                                checked={Boolean(human1NoCode[item.case_id])}
                                onChange={(e) => {
                                  const chk = e.target.checked;
                                  setHuman1NoCode((p) => ({ ...p, [item.case_id]: chk }));
                                  if (chk) setHuman1Codes((p) => ({ ...p, [item.case_id]: [] }));
                                }}
                              />
                              <span>No code</span>
                            </label>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
            <p className="text-xs text-slate-600">
              Each calibration unit is sent to Gemini in an isolated 1-row call (temperature 0.0)
              and deducts 1 quota row per AI coder.
            </p>
            <button
              type="button"
              onClick={handleRunCalibration}
              disabled={isRunningCalibration || !activeInviteCode}
              className="rounded-lg bg-indigo-700 px-5 py-2.5 text-xs font-semibold text-white shadow-sm hover:bg-indigo-800 disabled:opacity-60"
            >
              {isRunningCalibration ? "Running AI Calibration…" : "Run AI Calibration & Compute ICR"}
            </button>
          </div>
          {calibrationError && (
            <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
              {calibrationError}
            </div>
          )}
        </section>
      )}

      {/* 3. Reliability Dashboard & Disagreement Inspector */}
      {report && calibrationOutput && (
        <div className="space-y-6">
          <section className="rounded-xl border border-indigo-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="font-serif text-xl font-bold text-slate-900">
                  Intercoder Reliability Dashboard
                </h3>
                <p className="mt-1 text-xs text-slate-600">
                  Descriptive reliability support across {report.coders.join(" · ")} (
                  {calibrationOutput.run_record.assessment_status}).
                </p>
              </div>
              <span
                className={`inline-flex rounded-full px-3 py-1 text-xs font-semibold ring-1 ring-inset ${
                  BAND_LABELS[report.decision_band].classes
                }`}
              >
                {BAND_LABELS[report.decision_band].label}
              </span>
            </div>

            {/* Primary KPI Cards */}
            <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                  Krippendorff&apos;s Alpha {report.coding_mode === "multi" ? "(Mean Per-Code)" : ""}
                </p>
                <p className="mt-1 font-serif text-2xl font-bold text-slate-900">
                  {fmtNum(report.primary_alpha)}
                </p>
                {report.primary_alpha_ci_lower !== null && report.primary_alpha_ci_upper !== null && (
                  <p className="mt-0.5 text-xs text-slate-600">
                    95% Bootstrap CI: [{fmtNum(report.primary_alpha_ci_lower)},{" "}
                    {fmtNum(report.primary_alpha_ci_upper)}]
                  </p>
                )}
              </div>

              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                  {report.coding_mode === "multi" ? "Exact-Set Agreement" : "Percent Agreement"}
                </p>
                <p className="mt-1 font-serif text-2xl font-bold text-slate-900">
                  {fmtPct(report.percent_agreement)}
                </p>
                {report.coding_mode === "multi" && (
                  <p className="mt-0.5 text-xs text-slate-600">
                    Mean Jaccard (non-empty): {fmtNum(report.mean_jaccard_non_empty)} · Dual-empty:{" "}
                    {report.n_dual_empty}
                  </p>
                )}
              </div>

              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                  Usable / Attempted Units
                </p>
                <p className="mt-1 font-serif text-2xl font-bold text-slate-900">
                  {report.n_usable} / {report.n_attempted}
                </p>
                <p className="mt-0.5 text-xs text-slate-600">
                  AI errors: {report.n_ai_error} · Missing human: {report.n_missing_human}
                </p>
              </div>

              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                  Disagreements
                </p>
                <p className="mt-1 font-serif text-2xl font-bold text-slate-900">
                  {calibrationOutput.disagreements.length}
                </p>
                <p className="mt-0.5 text-xs text-slate-600">
                  {BAND_LABELS[report.decision_band].note}
                </p>
              </div>
            </div>

            {/* Pairwise Breakdown (especially for 3+ coders) */}
            {report.pairwise_comparisons.length > 0 && (
              <div className="mt-5">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                  Pairwise Coder Comparisons
                </h4>
                <div className="mt-2 overflow-x-auto">
                  <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                    <thead className="bg-slate-50 text-slate-600">
                      <tr>
                        <th className="px-3 py-2">Coder Pair</th>
                        <th className="px-3 py-2">n Usable</th>
                        <th className="px-3 py-2">Alpha (95% CI)</th>
                        <th className="px-3 py-2">Percent Agree</th>
                        <th className="px-3 py-2">Gwet&apos;s AC1</th>
                        <th className="px-3 py-2">Cohen&apos;s Kappa</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {report.pairwise_comparisons.map((pw) => (
                        <tr key={`${pw.coder_a}-${pw.coder_b}`}>
                          <td className="px-3 py-2 font-semibold text-slate-900">
                            {pw.coder_a} vs. {pw.coder_b}
                          </td>
                          <td className="px-3 py-2">{pw.n_usable}</td>
                          <td className="px-3 py-2">
                            {fmtNum(pw.krippendorff_alpha)}
                            {pw.alpha_ci_lower !== null && pw.alpha_ci_upper !== null && (
                              <span className="ml-1 text-slate-500">
                                [{fmtNum(pw.alpha_ci_lower)}, {fmtNum(pw.alpha_ci_upper)}]
                              </span>
                            )}
                          </td>
                          <td className="px-3 py-2">{fmtPct(pw.percent_agreement)}</td>
                          <td className="px-3 py-2">{fmtNum(pw.gwet_ac1)}</td>
                          <td className="px-3 py-2">{fmtNum(pw.cohen_kappa)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {report.human_human_alpha_all !== null && report.n_ai_error > 0 && (
                  <p className="mt-2 text-xs text-slate-600">
                    Human–Human baseline parity: All human-rated rows alpha ={" "}
                    <strong>{fmtNum(report.human_human_alpha_all)}</strong> vs. AI-usable subset
                    alpha = <strong>{fmtNum(report.human_human_alpha_ai_usable)}</strong>.
                  </p>
                )}
              </div>
            )}

            {/* Automatic Amber Skew / Rarity Warning Card (surfaces AC1 + counts + confusion matrix alongside alpha) */}
            {report.skew_or_rarity_warning && (
              <div className="mt-5 rounded-xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950">
                <p className="font-semibold">
                  Skew, Rare-Category, or Sample Coverage Advisory (Gwet, 2008; Lacy et al., 2015)
                </p>
                <ul className="mt-1.5 list-disc space-y-1 pl-4">
                  {report.skew_warning_reasons.map((reason, idx) => (
                    <li key={idx}>{reason}</li>
                  ))}
                </ul>
                <div className="mt-3 flex flex-wrap gap-4 border-t border-amber-200 pt-2.5 font-medium">
                  <span>Gwet&apos;s AC1: {fmtNum(report.gwet_ac1)}</span>
                  <span>
                    Category counts:{" "}
                    {Object.entries(report.category_counts)
                      .map(([k, v]) => `${k}=${v}`)
                      .join(", ")}
                  </span>
                </div>
              </div>
            )}

            {/* Multi-code per-code reliability table */}
            {report.coding_mode === "multi" && report.per_code_results.length > 0 && (
              <div className="mt-5 overflow-x-auto">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                  Per-Code Binary (0/1) Intercoder Reliability
                </h4>
                <table className="mt-2 min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead className="bg-slate-50 text-slate-600">
                    <tr>
                      <th className="px-3 py-2">Code</th>
                      <th className="px-3 py-2">Alpha (95% CI)</th>
                      <th className="px-3 py-2">Percent Agree</th>
                      <th className="px-3 py-2">Gwet&apos;s AC1</th>
                      <th className="px-3 py-2">Pos / Neg Agree</th>
                      <th className="px-3 py-2">F1</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {report.per_code_results.map((pc) => (
                      <tr key={pc.code_id}>
                        <td className="px-3 py-2 font-semibold text-slate-900">
                          {pc.code_id} <span className="font-normal text-slate-500">({pc.code_name})</span>
                        </td>
                        <td className="px-3 py-2">
                          {fmtNum(pc.krippendorff_alpha)}
                          {pc.alpha_ci_lower !== null && pc.alpha_ci_upper !== null && (
                            <span className="ml-1 text-slate-500">
                              [{fmtNum(pc.alpha_ci_lower)}, {fmtNum(pc.alpha_ci_upper)}]
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2">{fmtPct(pc.percent_agreement)}</td>
                        <td className="px-3 py-2">{fmtNum(pc.gwet_ac1)}</td>
                        <td className="px-3 py-2">
                          {fmtNum(pc.positive_agreement)} / {fmtNum(pc.negative_agreement)}
                        </td>
                        <td className="px-3 py-2">{fmtNum(pc.f1)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {/* Collapsible Advanced Diagnostics Drawer */}
            <div className="mt-5 border-t border-slate-100 pt-4">
              <button
                type="button"
                onClick={() => setShowAdvancedDrawer((v) => !v)}
                className="text-xs font-semibold text-indigo-700 hover:text-indigo-900"
              >
                {showAdvancedDrawer ? "▾ Hide Advanced Diagnostics" : "▸ Show Advanced Diagnostics (Cohen's kappa, Confusion Matrix, F1 & 3-Run Repeatability)"}
              </button>

              {showAdvancedDrawer && (
                <div className="mt-4 space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4 text-xs">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <div className="rounded bg-white p-3">
                      <p className="font-semibold text-slate-700">Cohen&apos;s Kappa (McHugh, 2012)</p>
                      <p className="mt-1 text-sm font-bold text-slate-900">
                        {fmtNum(report.cohen_kappa)}
                      </p>
                      {report.cohen_kappa_ci_lower !== null && report.cohen_kappa_ci_upper !== null && (
                        <p className="text-[11px] text-slate-500">
                          95% CI: [{fmtNum(report.cohen_kappa_ci_lower)}, {fmtNum(report.cohen_kappa_ci_upper)}]
                        </p>
                      )}
                    </div>
                    <div className="rounded bg-white p-3">
                      <p className="font-semibold text-slate-700">Gwet&apos;s AC1 (Gwet, 2008)</p>
                      <p className="mt-1 text-sm font-bold text-slate-900">
                        {fmtNum(report.gwet_ac1)}
                      </p>
                    </div>
                    <div className="rounded bg-white p-3">
                      <p className="font-semibold text-slate-700">Macro-F1 vs. Human 1</p>
                      <p className="mt-1 text-sm font-bold text-slate-900">
                        {fmtNum(report.macro_f1)}
                      </p>
                    </div>
                  </div>

                  {report.confusion_matrix && (
                    <div className="overflow-x-auto rounded bg-white p-3">
                      <p className="font-semibold text-slate-800">
                        Confusion Matrix ({report.confusion_matrix.coder_a_label} rows ×{" "}
                        {report.confusion_matrix.coder_b_label} cols)
                      </p>
                      <table className="mt-2 border-collapse text-xs">
                        <thead>
                          <tr>
                            <th className="border border-slate-200 bg-slate-50 px-2 py-1">Row \ Col</th>
                            {report.confusion_matrix.labels.map((lbl) => (
                              <th key={lbl} className="border border-slate-200 bg-slate-50 px-2 py-1">
                                {lbl}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {report.confusion_matrix.matrix.map((rowVals, rIdx) => (
                            <tr key={report.confusion_matrix!.labels[rIdx]}>
                              <th className="border border-slate-200 bg-slate-50 px-2 py-1 text-left">
                                {report.confusion_matrix!.labels[rIdx]}
                              </th>
                              {rowVals.map((val, cIdx) => (
                                <td
                                  key={cIdx}
                                  className={`border border-slate-200 px-2 py-1 text-center ${
                                    rIdx === cIdx ? "bg-emerald-50 font-semibold" : ""
                                  }`}
                                >
                                  {val}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}

                  {/* Optional 3-Run AI Repeatability Check */}
                  <div className="rounded bg-white p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <p className="font-semibold text-slate-800">
                          3-Run AI Repeatability Stability Check
                        </p>
                        <p className="text-[11px] text-slate-600">
                          Runs 3 independent passes of the fixed model/settings to flag unstable
                          cases.
                        </p>
                      </div>
                      <button
                        type="button"
                        disabled={isRunningRepeatability}
                        onClick={handleRepeatabilityCheck}
                        className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-900 disabled:opacity-60"
                      >
                        {isRunningRepeatability ? "Checking stability…" : "Run 3-Pass Repeatability"}
                      </button>
                    </div>
                    {repeatabilityResult && (
                      <div className="mt-2.5 border-t border-slate-100 pt-2 text-xs text-slate-700">
                        Repeatability alpha: <strong>{fmtNum(repeatabilityResult.repeatability_alpha)}</strong>{" "}
                        · Exact stability: <strong>{fmtPct(repeatabilityResult.exact_stability_rate)}</strong>{" "}
                        · Unstable cases:{" "}
                        {repeatabilityResult.unstable_case_ids.length > 0
                          ? repeatabilityResult.unstable_case_ids.join(", ")
                          : "None"}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          </section>

          {/* Disagreement Inspector & Refinement Proposals */}
          {calibrationOutput.disagreements.length > 0 && (
            <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="font-serif text-xl font-bold text-slate-900">
                    Disagreement Inspector ({calibrationOutput.disagreements.length} cases — full
                    list, no truncation)
                  </h3>
                  <p className="mt-1 text-xs text-slate-600">
                    Inspect every disagreement case, request protocol-grounded explanations, or
                    generate a diff-previewed codebook refinement proposal.
                  </p>
                </div>
              </div>

              <div className="mt-4 max-h-[420px] space-y-2.5 overflow-y-auto">
                {calibrationOutput.disagreements.map((row) => {
                  const aiCoderKey = Object.keys(row.coder_assignments).find((k) =>
                    k.startsWith("AI")
                  );
                  const aiCodes = (aiCoderKey ? row.coder_assignments[aiCoderKey] : null) ?? [];
                  return (
                    <div key={row.case_id} className="rounded-lg border border-slate-200 bg-slate-50/50 p-3 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono font-semibold text-slate-900">{row.case_id}</span>
                        <button
                          type="button"
                          disabled={explainingCaseId === row.case_id}
                          onClick={() => void handleExplainCase(row.case_id, row.text, aiCodes)}
                          className="rounded border border-indigo-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-indigo-800 hover:bg-indigo-50"
                        >
                          {explainingCaseId === row.case_id
                            ? "Explaining…"
                            : "Why did AI code this?"}
                        </button>
                      </div>
                      <p className="mt-1.5 text-slate-800">{row.text}</p>
                      <div className="mt-2 flex flex-wrap gap-2">
                        {Object.entries(row.coder_assignments).map(([coder, codes]) => (
                          <span key={coder} className="rounded bg-white px-2 py-0.5 ring-1 ring-slate-200">
                            <strong>{coder}:</strong>{" "}
                            {codes === null ? "(missing/error)" : codes.length ? codes.join(", ") : "(none)"}
                          </span>
                        ))}
                      </div>
                      {explanationsByCase[row.case_id] && (
                        <p className="mt-2 rounded-lg border border-indigo-200 bg-indigo-50/60 p-2.5 text-xs text-slate-800">
                          {explanationsByCase[row.case_id]}
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>

              <div className="mt-5 border-t border-slate-100 pt-4">
                <label className="block text-xs font-semibold text-slate-800">
                  Optional guidance for codebook refinement from ALL {calibrationOutput.disagreements.length} disagreements
                </label>
                <div className="mt-1.5 flex flex-col gap-2 sm:flex-row">
                  <input
                    type="text"
                    value={refinementGuidance}
                    onChange={(e) => setRefinementGuidance(e.target.value)}
                    placeholder="e.g., Clarify boundary between ECON and ENV when energy costs are mentioned"
                    className="flex-1 rounded-lg border border-slate-300 px-3 py-2 text-xs"
                  />
                  <button
                    type="button"
                    disabled={isSuggestingRefinements}
                    onClick={handleSuggestRefinements}
                    className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-900 disabled:opacity-60"
                  >
                    {isSuggestingRefinements
                      ? "Analyzing all disagreements…"
                      : "Suggest Codebook Refinements from Disagreements"}
                  </button>
                </div>
                {refinementError && (
                  <p className="mt-2 text-xs text-rose-800">{refinementError}</p>
                )}

                {refinementResult && refinementDiff && (
                  <div className="mt-4 rounded-xl border-2 border-indigo-300 bg-indigo-50/40 p-4 text-xs">
                    <p className="font-semibold text-indigo-950">
                      Refinement Proposal (analyzed all {refinementResult.disagreements_analyzed_count}{" "}
                      disagreements · frozen {activeVersion.version_id} remains untouched)
                    </p>
                    <p className="mt-1 text-slate-700">{refinementResult.assistant_summary}</p>
                    <div className="mt-2 flex flex-wrap gap-2 font-semibold">
                      <span className="rounded bg-emerald-100 px-2 py-0.5 text-emerald-900">
                        +{refinementDiff.addedCount} Added
                      </span>
                      <span className="rounded bg-amber-100 px-2 py-0.5 text-amber-900">
                        ~{refinementDiff.modifiedCount} Modified
                      </span>
                      <span className="rounded bg-rose-100 px-2 py-0.5 text-rose-900">
                        -{refinementDiff.removedCount} Removed
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={handleApplyRefinementToStage1Draft}
                      className="mt-3 rounded-lg bg-indigo-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-800"
                    >
                      Copy Proposal to Stage 1 Draft &amp; Revise →
                    </button>
                  </div>
                )}
              </div>
            </section>
          )}

          {/* Stage 2 Calibration Decision Gate */}
          <section className="rounded-xl border border-emerald-200 bg-white p-6 shadow-sm">
            <h3 className="font-serif text-xl font-bold text-slate-900">
              Stage 2 Calibration Decision Gate
            </h3>
            <p className="mt-1 text-xs text-slate-600">
              Your decision and rationale are permanently logged for the Stage 4 Methodological
              Appendix. Proceeding with alpha &lt; 0.800 or active skew/coverage warnings requires
              explicit written justification.
            </p>
            <textarea
              rows={2}
              value={gateJustification}
              onChange={(e) => setGateJustification(e.target.value)}
              placeholder="Document your methodological rationale for proceeding to Stage 3 or returning to Stage 1…"
              className="mt-3 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs"
            />
            {gateError && (
              <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
                {gateError}
              </div>
            )}
            <div className="mt-4 flex flex-wrap gap-3">
              <button
                type="button"
                disabled={isRecordingGate}
                onClick={() => void handleGateDecision("return_to_stage1")}
                className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50"
              >
                ← Revise Protocol in Stage 1
              </button>
              <button
                type="button"
                disabled={isRecordingGate}
                onClick={() => void handleGateDecision("proceed_to_stage3")}
                className="rounded-lg bg-emerald-700 px-5 py-2 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-60"
              >
                Approve &amp; Proceed to Stage 3 Full Coding →
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
