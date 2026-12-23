import { type ChangeEvent, useEffect, useMemo, useState } from "react";
import {
  ApiRequestError,
  extractLiteratureFiles,
  freezeStage1Protocol,
  resolveStage1Proposal,
  runStage1CoDesign,
  suggestStage1Literature,
  updateProject,
} from "../lib/api";
import {
  computeCodebookDiff,
  exportCodebookCsv,
  parseCodebookCsv,
} from "../lib/codebookDiff";
import type { StrippedDatasetPayload } from "../lib/piiStripper";
import type {
  ApprovedLiteratureInput,
  CodeDefinition,
  CodingMode,
  LiteratureSourceRecord,
  ProjectResponse,
  ProtocolSnapshot,
  Stage1TranscriptTurn,
  SuggestLiteratureResponse,
} from "../types/api";

interface Stage1PanelProps {
  activeInviteCode: string | null;
  project: ProjectResponse;
  strippedPayload: StrippedDatasetPayload | null;
  onProjectUpdated: (project: ProjectResponse) => void;
  onReturnToStage0: () => void;
  onAdvanceToStage2: () => void;
}

const CODESIGN_LABELS: Record<ProjectResponse["stage0"]["codesign_mode"], string> = {
  researcher_led: "Researcher-led",
  hybrid_literature: "Hybrid with uploaded literature",
  ai_assisted: "AI-assisted from research goal",
};

const PII_LABELS: Record<ProjectResponse["stage0"]["pii_handling_mode"], string> = {
  pii_local_strip: "Local in-browser PII stripping",
  no_pii_direct_upload: "PII-free direct inspection",
  defer_to_stage2: "Deferred to Stage 2",
};

const MAX_STAGE1_CALLS_DISPLAY = 60;

function makeEmptyCode(index: number): CodeDefinition {
  return {
    code_id: `C${index}`,
    name: `Category ${index}`,
    definition: "",
    include_when: "",
    exclude_when: "",
    examples: "",
    parent_id: null,
    is_assignable: true,
  };
}

export function Stage1Panel({
  activeInviteCode,
  project,
  strippedPayload,
  onProjectUpdated,
  onReturnToStage0,
  onAdvanceToStage2,
}: Stage1PanelProps) {
  // Editable local copy of draft_snapshot for responsive manual authoring
  const [draft, setDraft] = useState<ProtocolSnapshot>(project.draft_snapshot);
  const [hasUnsavedLocalEdits, setHasUnsavedLocalEdits] = useState(false);
  const [isSavingDraft, setIsSavingDraft] = useState(false);
  const [draftError, setDraftError] = useState<string | null>(null);
  const [draftStatus, setDraftStatus] = useState<string | null>(null);

  // CSV Import state
  const [csvImportErrors, setCsvImportErrors] = useState<string[]>([]);

  // Compartment A: Live Web Search discovery state (isolated from codebook construction)
  const [searchTopic, setSearchTopic] = useState<string>(
    project.draft_snapshot.research_question || project.draft_snapshot.project_name || ""
  );
  const [isSearchingLit, setIsSearchingLit] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [searchResult, setSearchResult] = useState<SuggestLiteratureResponse | null>(null);

  // Compartment B: Uploaded Literature & in-memory extracted text cache (keyed by sha256_hash)
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [charBudget, setCharBudget] = useState<number>(60000);
  const [isExtracting, setIsExtracting] = useState(false);
  const [extractError, setExtractError] = useState<string | null>(null);
  const [inMemoryTextByHash, setInMemoryTextByHash] = useState<Record<string, string>>({});
  const [isUpdatingApproval, setIsUpdatingApproval] = useState(false);

  // AI Co-Design state
  const [selectedOptions, setSelectedOptions] = useState<Record<string, string>>({});
  const [customNuanceByQ, setCustomNuanceByQ] = useState<Record<string, string>>({});
  const [researcherNote, setResearcherNote] = useState("");
  const [isRunningCoDesign, setIsRunningCoDesign] = useState(false);
  const [codesignError, setCodesignError] = useState<string | null>(null);

  // Pending Proposal Diff Selection state
  const [selectedDiffCodeIds, setSelectedDiffCodeIds] = useState<Record<string, boolean>>({});
  const [acceptProtocolSettings, setAcceptProtocolSettings] = useState(true);
  const [resolutionRationale, setResolutionRationale] = useState("");
  const [isResolvingProposal, setIsResolvingProposal] = useState(false);
  const [resolutionError, setResolutionError] = useState<string | null>(null);

  // Freeze state
  const [freezeNote, setFreezeNote] = useState("");
  const [isFreezing, setIsFreezing] = useState(false);
  const [freezeError, setFreezeError] = useState<string | null>(null);

  // Sync local draft when server snapshot changes (e.g., after proposal resolution or project switch)
  useEffect(() => {
    setDraft(project.draft_snapshot);
    setHasUnsavedLocalEdits(false);
  }, [project.project_id, project.updated_at_utc, project.draft_snapshot]);

  const latestTurn: Stage1TranscriptTurn | null =
    project.stage1_transcript.length > 0
      ? project.stage1_transcript[project.stage1_transcript.length - 1]
      : null;

  const pendingTurn: Stage1TranscriptTurn | null = useMemo(() => {
    for (let i = project.stage1_transcript.length - 1; i >= 0; i -= 1) {
      const turn = project.stage1_transcript[i];
      if (turn.proposed_patch && turn.proposal_resolution === "pending") {
        return turn;
      }
    }
    return null;
  }, [project.stage1_transcript]);

  const pendingDiff = useMemo(() => {
    if (!pendingTurn?.proposed_patch) {
      return null;
    }
    return computeCodebookDiff(project.draft_snapshot, pendingTurn.proposed_patch);
  }, [project.draft_snapshot, pendingTurn]);

  // Pre-select all changed codes whenever a new pending proposal arrives
  useEffect(() => {
    if (!pendingDiff) {
      setSelectedDiffCodeIds({});
      return;
    }
    const next: Record<string, boolean> = {};
    for (const item of pendingDiff.codeChanges) {
      if (item.kind !== "unchanged") {
        next[item.code_id] = true;
      }
    }
    setSelectedDiffCodeIds(next);
    setAcceptProtocolSettings(true);
    setResolutionRationale("");
  }, [pendingTurn?.turn_index, pendingDiff]);

  // Pre-select recommended defaults on newly returned clarifying question cards
  useEffect(() => {
    if (!latestTurn || latestTurn.clarifying_questions.length === 0) {
      return;
    }
    const defaults: Record<string, string> = {};
    for (const card of latestTurn.clarifying_questions) {
      const rec = card.options.find((opt) => opt.is_recommended);
      if (rec) {
        defaults[card.question_id] = rec.option_id;
      }
    }
    setSelectedOptions(defaults);
    setCustomNuanceByQ({});
  }, [latestTurn?.turn_index]);

  const approvedSources = useMemo(
    () => project.literature_sources.filter((src) => src.approved_for_codesign),
    [project.literature_sources]
  );

  const assignableCount = useMemo(
    () => draft.codes.filter((c) => c.is_assignable).length,
    [draft.codes]
  );

  const activeVersion = useMemo(
    () => project.versions.find((v) => v.version_id === project.active_version_id) ?? null,
    [project.versions, project.active_version_id]
  );

  function updateDraft(updater: (prev: ProtocolSnapshot) => ProtocolSnapshot) {
    setDraft((prev) => updater(prev));
    setHasUnsavedLocalEdits(true);
    setDraftError(null);
    setDraftStatus(null);
  }

  async function handleSaveDraft(): Promise<ProjectResponse | null> {
    setDraftError(null);
    setDraftStatus(null);
    if (!activeInviteCode) {
      setDraftError("Verify your invite code before saving changes.");
      return null;
    }
    setIsSavingDraft(true);
    try {
      const normalizedSnapshot: ProtocolSnapshot = {
        ...draft,
        allow_empty_multicode:
          draft.coding_mode === "single" ? false : draft.allow_empty_multicode,
      };
      const updated = await updateProject(activeInviteCode, project.project_id, {
        current_stage: Math.max(project.current_stage, 1),
        draft_snapshot: normalizedSnapshot,
      });
      onProjectUpdated(updated);
      setHasUnsavedLocalEdits(false);
      setDraftStatus("Draft codebook saved.");
      return updated;
    } catch (error) {
      setDraftError(
        error instanceof ApiRequestError ? error.message : "Could not save draft codebook."
      );
      return null;
    } finally {
      setIsSavingDraft(false);
    }
  }

  async function handleLiveLiteratureSearch() {
    setSearchError(null);
    if (!activeInviteCode) {
      setSearchError("Verify your invite code before running literature discovery.");
      return;
    }
    if (searchTopic.trim().length < 3) {
      setSearchError("Enter at least a short topic or research question to search.");
      return;
    }
    setIsSearchingLit(true);
    try {
      const result = await suggestStage1Literature(activeInviteCode, {
        project_id: project.project_id,
        research_topic: searchTopic.trim(),
        study_context: draft.study_context,
        unit_of_analysis: draft.unit_of_analysis,
      });
      setSearchResult(result);
      onProjectUpdated(result.project);
    } catch (error) {
      setSearchError(
        error instanceof ApiRequestError ? error.message : "Live literature search failed."
      );
    } finally {
      setIsSearchingLit(false);
    }
  }

  function handleFileSelection(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    setExtractError(null);
    if (files.length > 10) {
      setExtractError("Select at most 10 literature files at once.");
      return;
    }
    setSelectedFiles(files);
  }

  async function handleRunExtraction() {
    setExtractError(null);
    if (!activeInviteCode) {
      setExtractError("Verify your invite code before extracting literature.");
      return;
    }
    if (selectedFiles.length === 0) {
      setExtractError("Choose 1 to 10 literature files (.pdf, .docx, .txt, or .md).");
      return;
    }
    setIsExtracting(true);
    try {
      const response = await extractLiteratureFiles(activeInviteCode, selectedFiles, charBudget);
      const nextTextMap = { ...inMemoryTextByHash };
      const existingByHash = new Map<string, LiteratureSourceRecord>(
        project.literature_sources.map((src) => [src.sha256_hash, src])
      );

      for (const doc of response.documents) {
        nextTextMap[doc.sha256_hash] = doc.included_text;
        const prev = existingByHash.get(doc.sha256_hash);
        existingByHash.set(doc.sha256_hash, {
          source_id: prev?.source_id,
          filename: doc.filename,
          sha256_hash: doc.sha256_hash,
          original_chars: doc.original_chars,
          included_chars: doc.included_chars,
          was_truncated: doc.was_truncated,
          tables_extracted: doc.tables_extracted,
          approved_for_codesign: prev?.approved_for_codesign ?? false,
          approved_at_utc: prev?.approved_at_utc ?? null,
        });
      }
      setInMemoryTextByHash(nextTextMap);

      // Persist ONLY privacy-safe literature metadata (never raw text!) on the project record
      const updated = await updateProject(activeInviteCode, project.project_id, {
        literature_sources: Array.from(existingByHash.values()),
      });
      onProjectUpdated(updated);
      setSelectedFiles([]);
    } catch (error) {
      setExtractError(
        error instanceof ApiRequestError
          ? error.message
          : "Could not extract uploaded literature files."
      );
    } finally {
      setIsExtracting(false);
    }
  }

  async function handleToggleLiteratureApproval(sha256Hash: string, approved: boolean) {
    if (!activeInviteCode) {
      return;
    }
    setIsUpdatingApproval(true);
    setExtractError(null);
    try {
      const updatedSources = project.literature_sources.map((src) =>
        src.sha256_hash === sha256Hash
          ? {
              ...src,
              approved_for_codesign: approved,
              approved_at_utc: approved ? new Date().toISOString() : null,
            }
          : src
      );
      const updated = await updateProject(activeInviteCode, project.project_id, {
        literature_sources: updatedSources,
      });
      onProjectUpdated(updated);
    } catch (error) {
      setExtractError(
        error instanceof ApiRequestError
          ? error.message
          : "Could not update literature approval status."
      );
    } finally {
      setIsUpdatingApproval(false);
    }
  }

  async function handleRunCoDesignTurn() {
    setCodesignError(null);
    if (!activeInviteCode) {
      setCodesignError("Verify your invite code before running AI co-design.");
      return;
    }

    // Save unsaved manual draft edits first so AI sees the latest codebook
    if (hasUnsavedLocalEdits) {
      const saved = await handleSaveDraft();
      if (!saved) {
        return;
      }
    }

    // Assemble approved Compartment B sources whose in-memory extracted text is available
    const approvedInputs: ApprovedLiteratureInput[] = [];
    for (const src of approvedSources) {
      const text = inMemoryTextByHash[src.sha256_hash];
      if (text !== undefined) {
        approvedInputs.push({
          sha256_hash: src.sha256_hash,
          filename: src.filename,
          included_text: text,
        });
      }
    }

    // Merge selected radio options with any per-question custom nuance text
    const mergedSelections: Record<string, string> = {};
    for (const [qId, optId] of Object.entries(selectedOptions)) {
      const custom = customNuanceByQ[qId]?.trim();
      mergedSelections[qId] = custom ? `${optId} (custom note: ${custom})` : optId;
    }
    for (const [qId, custom] of Object.entries(customNuanceByQ)) {
      if (custom.trim() && !mergedSelections[qId]) {
        mergedSelections[qId] = `custom: ${custom.trim()}`;
      }
    }

    setIsRunningCoDesign(true);
    try {
      const response = await runStage1CoDesign(activeInviteCode, {
        project_id: project.project_id,
        researcher_selected_options: mergedSelections,
        researcher_note: researcherNote.trim(),
        approved_sources: approvedInputs,
      });
      onProjectUpdated(response.project);
      setResearcherNote("");
    } catch (error) {
      setCodesignError(
        error instanceof ApiRequestError ? error.message : "AI co-design turn failed."
      );
    } finally {
      setIsRunningCoDesign(false);
    }
  }

  async function handleResolveProposal(action: "accept_all" | "accept_selected" | "discard") {
    if (!activeInviteCode || !pendingTurn) {
      return;
    }
    setResolutionError(null);
    setIsResolvingProposal(true);
    try {
      const selectedIds = Object.entries(selectedDiffCodeIds)
        .filter(([, checked]) => checked)
        .map(([codeId]) => codeId);

      const updated = await resolveStage1Proposal(activeInviteCode, {
        project_id: project.project_id,
        turn_index: pendingTurn.turn_index,
        action,
        selected_code_ids: action === "accept_selected" ? selectedIds : undefined,
        accept_protocol_settings: acceptProtocolSettings,
        rationale: resolutionRationale.trim(),
      });
      onProjectUpdated(updated);
    } catch (error) {
      setResolutionError(
        error instanceof ApiRequestError
          ? error.message
          : "Could not resolve the pending proposal."
      );
    } finally {
      setIsResolvingProposal(false);
    }
  }

  function handleCsvImportFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const content = String(reader.result ?? "");
      const parsed = parseCodebookCsv(content);
      setCsvImportErrors(parsed.errors);
      if (parsed.codes.length > 0) {
        const needsHierarchy = parsed.codes.some((c) => c.parent_id !== null || !c.is_assignable);
        updateDraft((prev) => ({
          ...prev,
          allow_hierarchy: prev.allow_hierarchy || needsHierarchy,
          codes: parsed.codes,
        }));
      }
    };
    reader.readAsText(file);
    event.target.value = "";
  }

  function handleCsvExportDownload() {
    const csv = exportCodebookCsv(draft.codes);
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${project.project_id}_codebook_draft.csv`;
    link.click();
    URL.revokeObjectURL(url);
  }

  async function handleFreezeAndContinue() {
    setFreezeError(null);
    if (!activeInviteCode) {
      setFreezeError("Verify your invite code before freezing a protocol version.");
      return;
    }

    // If already frozen and clean (no local or server draft edits), jump straight to Stage 2
    if (activeVersion && !project.draft_dirty && !hasUnsavedLocalEdits) {
      onAdvanceToStage2();
      return;
    }

    setIsFreezing(true);
    try {
      if (hasUnsavedLocalEdits) {
        const saved = await handleSaveDraft();
        if (!saved) {
          setIsFreezing(false);
          return;
        }
      }
      const result = await freezeStage1Protocol(activeInviteCode, {
        project_id: project.project_id,
        note: freezeNote.trim() || "Frozen from Stage 1 workbench for Stage 2 calibration",
      });
      onProjectUpdated(result.project);
      setFreezeNote("");
      onAdvanceToStage2();
    } catch (error) {
      setFreezeError(
        error instanceof ApiRequestError
          ? error.message
          : "Could not freeze protocol version."
      );
    } finally {
      setIsFreezing(false);
    }
  }

  const summary = project.stage0.dataset_summary;
  const isResearcherLed = project.stage0.codesign_mode === "researcher_led";

  const literatureAndCoDesignSection = (
    <div className="space-y-6">
      {/* Literature Firewall: Compartment A & Compartment B */}
      <section
        aria-labelledby="lit-firewall-heading"
        className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <span className="inline-flex items-center rounded-md bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-900 ring-1 ring-inset ring-amber-200">
              Two-Compartment Literature Firewall
            </span>
            <h3 id="lit-firewall-heading" className="mt-2 font-serif text-xl font-bold text-slate-900">
              Scholarly Discovery &amp; Verified Literature Input
            </h3>
          </div>
          <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700">
            Stage 1 AI calls: {project.stage1_ai_calls_used} / {MAX_STAGE1_CALLS_DISPLAY}
          </span>
        </div>

        <div className="mt-4 rounded-lg border border-amber-300 bg-amber-50/80 p-3.5 text-xs leading-relaxed text-amber-950">
          <strong className="font-semibold">Strict Literature Firewall:</strong> Compartment A live
          web search results are for scholarly discovery only and{" "}
          <strong>never enter AI codebook construction automatically</strong>. To ground AI
          co-design in published literature, download and inspect the paper yourself, upload it in
          Compartment B, and check <em>&ldquo;Approve for AI codebook construction&rdquo;</em>.
        </div>

        <div className="mt-5 grid grid-cols-1 gap-6 lg:grid-cols-2">
          {/* Compartment A: Live Web Search */}
          <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-4">
            <div className="flex items-center justify-between gap-2">
              <h4 className="text-sm font-semibold text-slate-900">
                Compartment A · Live Web Search (Discovery Only)
              </h4>
              <span className="rounded bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-900">
                Firewalled
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-600">
              Search live Google Search grounding for real peer-reviewed frameworks and published
              content-analysis codebooks.
            </p>

            <div className="mt-3 space-y-2.5">
              <label htmlFor="stage1-search-topic" className="block text-xs font-semibold text-slate-800">
                Research topic or theoretical construct
              </label>
              <textarea
                id="stage1-search-topic"
                rows={2}
                value={searchTopic}
                onChange={(e) => setSearchTopic(e.target.value)}
                placeholder="e.g., Media framing of climate policy and economic trade-offs"
                className="block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900"
              />
              <button
                type="button"
                onClick={handleLiveLiteratureSearch}
                disabled={isSearchingLit || !activeInviteCode}
                className="rounded-lg bg-slate-800 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-900 disabled:opacity-60"
              >
                {isSearchingLit ? "Searching live web…" : "Search Published Literature (APA 7)"}
              </button>
            </div>

            {searchError && (
              <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-900">
                {searchError}
              </div>
            )}

            {searchResult && (
              <div className="mt-4 space-y-3 border-t border-slate-200 pt-3">
                {searchResult.search_queries.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-600">
                    <span className="font-semibold text-slate-700">Google Search queries:</span>
                    {searchResult.search_queries.map((q) => (
                      <span key={q} className="rounded bg-white px-2 py-0.5 ring-1 ring-slate-200">
                        {q}
                      </span>
                    ))}
                  </div>
                )}

                <ul className="space-y-2.5">
                  {searchResult.suggestions.map((item, idx) => (
                    <li
                      key={`${item.url}-${idx}`}
                      className="rounded-lg border border-slate-200 bg-white p-3 text-xs"
                    >
                      <p className="font-semibold text-slate-900">{item.title}</p>
                      <p className="mt-1 text-slate-700">{item.apa_citation}</p>
                      {item.relevance_note && (
                        <p className="mt-1 text-[11px] text-slate-600">{item.relevance_note}</p>
                      )}
                      <a
                        href={item.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="mt-1.5 inline-block font-semibold text-indigo-700 underline hover:text-indigo-900"
                      >
                        Open source link ↗
                      </a>
                    </li>
                  ))}
                </ul>

                {searchResult.grounding_attributions.length > 0 && (
                  <div className="pt-1">
                    <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                      Google Search Grounding Attributions
                    </p>
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {searchResult.grounding_attributions.map((attr) => (
                        <a
                          key={attr.uri}
                          href={attr.uri}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-[11px] font-medium text-indigo-800 ring-1 ring-inset ring-indigo-200 hover:bg-indigo-100"
                        >
                          {attr.domain || attr.title} ↗
                        </a>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Compartment B: Uploaded Local Literature */}
          <div className="rounded-xl border border-indigo-200 bg-indigo-50/30 p-4">
            <div className="flex items-center justify-between gap-2">
              <h4 className="text-sm font-semibold text-slate-900">
                Compartment B · Uploaded &amp; Approved Literature
              </h4>
              <span className="rounded bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-900">
                {approvedSources.length} approved
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-600">
              Upload 1–10 <code className="font-mono">.pdf</code>,{" "}
              <code className="font-mono">.docx</code> (table-aware),{" "}
              <code className="font-mono">.txt</code>, or <code className="font-mono">.md</code>{" "}
              files. Raw article text stays in memory only; only SHA-256 metadata is stored.
            </p>

            <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="sm:col-span-2">
                <label htmlFor="stage1-lit-files" className="block text-xs font-semibold text-slate-800">
                  Select literature files
                </label>
                <input
                  id="stage1-lit-files"
                  type="file"
                  multiple
                  accept=".pdf,.docx,.txt,.md"
                  onChange={handleFileSelection}
                  className="mt-1 block w-full text-xs text-slate-700 file:mr-2 file:rounded-md file:border-0 file:bg-indigo-100 file:px-2.5 py-1.5 file:text-xs file:font-semibold file:text-indigo-900 hover:file:bg-indigo-200"
                />
              </div>
              <div>
                <label htmlFor="stage1-char-budget" className="block text-xs font-semibold text-slate-800">
                  Char budget
                </label>
                <input
                  id="stage1-char-budget"
                  type="number"
                  min={1000}
                  max={65000}
                  step={1000}
                  value={charBudget}
                  onChange={(e) => setCharBudget(Math.min(65000, Number(e.target.value) || 60000))}
                  className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                />
              </div>
            </div>

            <div className="mt-3">
              <button
                type="button"
                onClick={handleRunExtraction}
                disabled={isExtracting || selectedFiles.length === 0 || !activeInviteCode}
                className="rounded-lg bg-indigo-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-800 disabled:opacity-60"
              >
                {isExtracting ? "Extracting…" : "Extract & Register Literature"}
              </button>
            </div>

            {extractError && (
              <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-900">
                {extractError}
              </div>
            )}

            {project.literature_sources.length > 0 && (
              <div className="mt-4 space-y-2 border-t border-indigo-200/70 pt-3">
                {project.literature_sources.map((src) => {
                  const hasTextInSession = inMemoryTextByHash[src.sha256_hash] !== undefined;
                  return (
                    <div
                      key={src.sha256_hash}
                      className="rounded-lg border border-slate-200 bg-white p-3 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-slate-900">{src.filename}</span>
                        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                          <span className="font-mono text-slate-500">
                            sha256:{src.sha256_hash.slice(0, 10)}
                          </span>
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                            {src.included_chars.toLocaleString()}/{src.original_chars.toLocaleString()} chars
                          </span>
                          {src.tables_extracted > 0 && (
                            <span className="rounded bg-indigo-100 px-1.5 py-0.5 font-semibold text-indigo-900">
                              {src.tables_extracted} table(s)
                            </span>
                          )}
                          <span
                            className={[
                              "rounded px-1.5 py-0.5 font-semibold",
                              src.was_truncated
                                ? "bg-amber-100 text-amber-900"
                                : "bg-emerald-100 text-emerald-900",
                            ].join(" ")}
                          >
                            {src.was_truncated ? "Truncated" : "Complete"}
                          </span>
                        </div>
                      </div>

                      <label className="mt-2.5 flex items-center gap-2 text-xs font-medium text-slate-800">
                        <input
                          type="checkbox"
                          checked={src.approved_for_codesign}
                          disabled={isUpdatingApproval}
                          onChange={(e) =>
                            handleToggleLiteratureApproval(src.sha256_hash, e.target.checked)
                          }
                          className="h-4 w-4 rounded border-slate-300 text-indigo-700 focus:ring-indigo-600"
                        />
                        <span>Approve for AI codebook construction</span>
                        {src.approved_for_codesign && !hasTextInSession && (
                          <span className="text-[11px] text-amber-700">
                            (Re-upload file in this browser session to include text in next AI turn)
                          </span>
                        )}
                      </label>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </section>

      {/* Closed-Ended AI Co-Design & Diff-Gated Proposals */}
      <section
        aria-labelledby="stage1-codesign-heading"
        className="rounded-xl border border-indigo-200 bg-white p-6 shadow-sm"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <span className="inline-flex items-center rounded-md bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-800">
              Closed-Ended AI Co-Design · Diff-Gated Updates
            </span>
            <h3 id="stage1-codesign-heading" className="mt-2 font-serif text-xl font-bold text-slate-900">
              Interactive Codebook Co-Design Assistant
            </h3>
            <p className="mt-1 text-xs text-slate-600">
              AI proposals never overwrite your working codebook directly. Answer structured
              question cards, review the exact diff, and accept all, accept selected codes, or
              discard.
            </p>
          </div>
        </div>

        {/* Render Latest Clarifying Question Cards */}
        {latestTurn && latestTurn.clarifying_questions.length > 0 && (
          <div className="mt-5 space-y-4">
            <p className="text-xs font-semibold uppercase tracking-wide text-indigo-800">
              Clarifying Design Questions (Turn {latestTurn.turn_index})
            </p>
            {latestTurn.clarifying_questions.map((card) => (
              <fieldset
                key={card.question_id}
                className="rounded-xl border border-slate-200 bg-slate-50/70 p-4"
              >
                <legend className="px-1 text-sm font-semibold text-slate-900">
                  {card.prompt}
                </legend>
                <div className="mt-2.5 space-y-2">
                  {card.options.map((opt) => {
                    const checked = selectedOptions[card.question_id] === opt.option_id;
                    return (
                      <label
                        key={opt.option_id}
                        className={[
                          "flex cursor-pointer items-start gap-2.5 rounded-lg border p-3 text-xs transition-colors",
                          checked
                            ? "border-indigo-600 bg-indigo-50/70"
                            : "border-slate-200 bg-white hover:border-slate-300",
                        ].join(" ")}
                      >
                        <input
                          type="radio"
                          name={`q-${card.question_id}`}
                          value={opt.option_id}
                          checked={checked}
                          onChange={() =>
                            setSelectedOptions((prev) => ({
                              ...prev,
                              [card.question_id]: opt.option_id,
                            }))
                          }
                          className="mt-0.5 h-4 w-4 text-indigo-700"
                        />
                        <span className="min-w-0 flex-1">
                          <span className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-900">
                            <span>{opt.label}</span>
                            {opt.is_recommended && (
                              <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-900">
                                Recommended
                              </span>
                            )}
                          </span>
                          {opt.description && (
                            <span className="mt-0.5 block text-slate-600">{opt.description}</span>
                          )}
                        </span>
                      </label>
                    );
                  })}
                </div>
                {card.allow_custom_text && (
                  <div className="mt-3">
                    <input
                      type="text"
                      value={customNuanceByQ[card.question_id] ?? ""}
                      onChange={(e) =>
                        setCustomNuanceByQ((prev) => ({
                          ...prev,
                          [card.question_id]: e.target.value,
                        }))
                      }
                      placeholder="Optional custom nuance for this question…"
                      className="block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900"
                    />
                  </div>
                )}
              </fieldset>
            ))}
          </div>
        )}

        {/* Researcher guidance & submit */}
        <div className="mt-5 space-y-3">
          <label htmlFor="stage1-codesign-note" className="block text-xs font-semibold text-slate-800">
            Guidance or instructions for the AI co-design turn (optional)
          </label>
          <textarea
            id="stage1-codesign-note"
            rows={2}
            value={researcherNote}
            onChange={(e) => setResearcherNote(e.target.value)}
            placeholder="e.g., Draft 5–6 mutually exclusive frames with clear inclusion/exclusion rules and a residual 'Other' category."
            className="block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900"
          />
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={handleRunCoDesignTurn}
              disabled={isRunningCoDesign || !activeInviteCode}
              className="rounded-lg bg-indigo-700 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-indigo-800 disabled:opacity-60"
            >
              {isRunningCoDesign
                ? "Running AI co-design…"
                : project.stage1_transcript.length === 0
                  ? "Start AI Co-Design"
                  : "Continue AI Co-Design"}
            </button>
            <span className="text-xs text-slate-500">
              Sending {approvedSources.filter((s) => inMemoryTextByHash[s.sha256_hash] !== undefined).length}{" "}
              approved Compartment B document(s) in memory.
            </span>
          </div>
        </div>

        {codesignError && (
          <div role="alert" className="mt-4 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
            {codesignError}
          </div>
        )}

        {/* Pending Codebook Diff Preview */}
        {pendingTurn && pendingTurn.proposed_patch && pendingDiff && (
          <div className="mt-6 rounded-xl border-2 border-indigo-300 bg-indigo-50/40 p-5">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <span className="inline-flex items-center rounded-md bg-indigo-700 px-2 py-0.5 text-[11px] font-semibold text-white">
                  Pending Codebook Proposal · Turn {pendingTurn.turn_index}
                </span>
                <h4 className="mt-1.5 text-base font-semibold text-slate-900">
                  Review Diff Before Updating Working Draft
                </h4>
                <p className="mt-1 text-xs text-slate-700">{pendingTurn.assistant_summary}</p>
                {pendingTurn.proposed_patch.change_rationale && (
                  <p className="mt-1 text-xs text-slate-600">
                    <strong>Rationale:</strong> {pendingTurn.proposed_patch.change_rationale}
                  </p>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5 text-[11px] font-semibold">
                <span className="rounded bg-emerald-100 px-2 py-0.5 text-emerald-900">
                  +{pendingDiff.addedCount} Added
                </span>
                <span className="rounded bg-amber-100 px-2 py-0.5 text-amber-900">
                  ~{pendingDiff.modifiedCount} Modified
                </span>
                <span className="rounded bg-rose-100 px-2 py-0.5 text-rose-900">
                  -{pendingDiff.removedCount} Removed
                </span>
              </div>
            </div>

            {pendingDiff.settingChanges.length > 0 && (
              <div className="mt-4 rounded-lg border border-slate-200 bg-white p-3 text-xs">
                <label className="flex items-center gap-2 font-semibold text-slate-900">
                  <input
                    type="checkbox"
                    checked={acceptProtocolSettings}
                    onChange={(e) => setAcceptProtocolSettings(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-indigo-700"
                  />
                  <span>Apply protocol-level setting changes</span>
                </label>
                <ul className="mt-2 space-y-1 pl-6 text-slate-700">
                  {pendingDiff.settingChanges.map((sc) => (
                    <li key={sc.field}>
                      <strong>{sc.label}:</strong>{" "}
                      <span className="line-through text-rose-700">{sc.before}</span> →{" "}
                      <span className="font-medium text-emerald-800">{sc.after}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="mt-4 space-y-2.5">
              {pendingDiff.codeChanges
                .filter((item) => item.kind !== "unchanged")
                .map((item) => {
                  const badgeClasses =
                    item.kind === "added"
                      ? "bg-emerald-100 text-emerald-900"
                      : item.kind === "modified"
                        ? "bg-amber-100 text-amber-900"
                        : "bg-rose-100 text-rose-900";
                  const prefix =
                    item.kind === "added"
                      ? "+ Added"
                      : item.kind === "modified"
                        ? "~ Modified"
                        : "- Removed";
                  const displayCode = item.after ?? item.before;

                  return (
                    <div
                      key={item.code_id}
                      className="rounded-lg border border-slate-200 bg-white p-3 text-xs"
                    >
                      <label className="flex cursor-pointer items-start gap-2.5">
                        <input
                          type="checkbox"
                          checked={Boolean(selectedDiffCodeIds[item.code_id])}
                          onChange={(e) =>
                            setSelectedDiffCodeIds((prev) => ({
                              ...prev,
                              [item.code_id]: e.target.checked,
                            }))
                          }
                          className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-700"
                        />
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className={`rounded px-2 py-0.5 text-[11px] font-semibold ${badgeClasses}`}>
                              {prefix}
                            </span>
                            <span className="font-mono font-semibold text-slate-900">
                              {item.code_id}
                            </span>
                            <span className="font-semibold text-slate-800">
                              {displayCode?.name}
                            </span>
                          </div>
                          {item.kind === "added" && item.after && (
                            <p className="mt-1 text-slate-700">{item.after.definition}</p>
                          )}
                          {item.kind === "modified" && item.fieldChanges.length > 0 && (
                            <ul className="mt-1.5 space-y-1 text-[11px] text-slate-700">
                              {item.fieldChanges.map((fc) => (
                                <li key={fc.field}>
                                  <strong>{fc.label}:</strong>{" "}
                                  <span className="line-through text-rose-700">{fc.before}</span> →{" "}
                                  <span className="text-emerald-800">{fc.after}</span>
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      </label>
                    </div>
                  );
                })}
            </div>

            <div className="mt-4 space-y-3">
              <input
                type="text"
                value={resolutionRationale}
                onChange={(e) => setResolutionRationale(e.target.value)}
                placeholder="Optional audit note explaining why you accepted/modified/discarded this proposal…"
                className="block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900"
              />
              {resolutionError && (
                <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-900">
                  {resolutionError}
                </div>
              )}
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={isResolvingProposal}
                  onClick={() => handleResolveProposal("accept_all")}
                  className="rounded-lg bg-emerald-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-60"
                >
                  Accept All Changes
                </button>
                <button
                  type="button"
                  disabled={isResolvingProposal}
                  onClick={() => handleResolveProposal("accept_selected")}
                  className="rounded-lg bg-indigo-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-800 disabled:opacity-60"
                >
                  Accept Selected
                </button>
                <button
                  type="button"
                  disabled={isResolvingProposal}
                  onClick={() => handleResolveProposal("discard")}
                  className="rounded-lg border border-rose-300 bg-white px-3.5 py-2 text-xs font-semibold text-rose-800 hover:bg-rose-50 disabled:opacity-60"
                >
                  Discard Proposal
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Co-Design Turn History */}
        {project.stage1_transcript.length > 0 && (
          <details className="mt-5 rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-xs">
            <summary className="cursor-pointer font-semibold text-slate-800">
              Stage 1 Co-Design Audit Transcript ({project.stage1_transcript.length}{" "}
              {project.stage1_transcript.length === 1 ? "turn" : "turns"})
            </summary>
            <div className="mt-3 space-y-2.5">
              {project.stage1_transcript.map((turn) => (
                <div key={turn.turn_index} className="rounded-lg border border-slate-200 bg-white p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-slate-900">Turn {turn.turn_index}</span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                      Proposal: {turn.proposal_resolution} · {turn.model_name || "model"}
                    </span>
                  </div>
                  {turn.researcher_note && (
                    <p className="mt-1 text-slate-600">
                      <strong>Researcher note:</strong> {turn.researcher_note}
                    </p>
                  )}
                  <p className="mt-1 text-slate-800">{turn.assistant_summary}</p>
                </div>
              ))}
            </div>
          </details>
        )}
      </section>
    </div>
  );

  const structuredEditorSection = (
    <section
      aria-labelledby="stage1-editor-heading"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <span className="inline-flex items-center rounded-md bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-800">
            Working Draft Codebook · {assignableCount} Assignable Code(s)
          </span>
          <h3 id="stage1-editor-heading" className="mt-2 font-serif text-xl font-bold text-slate-900">
            Structured Codebook Editor &amp; CSV Import
          </h3>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="cursor-pointer rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50">
            Import CSV
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={handleCsvImportFile}
              className="hidden"
            />
          </label>
          <button
            type="button"
            onClick={handleCsvExportDownload}
            disabled={draft.codes.length === 0}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Export CSV
          </button>
          <button
            type="button"
            onClick={() =>
              updateDraft((prev) => ({
                ...prev,
                codes: [...prev.codes, makeEmptyCode(prev.codes.length + 1)],
              }))
            }
            className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-900"
          >
            + Add Code
          </button>
          <button
            type="button"
            onClick={() => void handleSaveDraft()}
            disabled={isSavingDraft || !activeInviteCode}
            className="rounded-lg bg-indigo-700 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-800 disabled:opacity-60"
          >
            {isSavingDraft ? "Saving…" : hasUnsavedLocalEdits ? "Save Draft*" : "Save Draft"}
          </button>
        </div>
      </div>

      {csvImportErrors.length > 0 && (
        <div role="alert" className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
          <p className="font-semibold">CSV Import Notes:</p>
          <ul className="mt-1 list-disc pl-4">
            {csvImportErrors.map((err, idx) => (
              <li key={idx}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Protocol-level settings */}
      <div className="mt-5 grid grid-cols-1 gap-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4 sm:grid-cols-3">
        <div>
          <label htmlFor="stage1-coding-mode" className="block text-xs font-semibold text-slate-800">
            Coding mode
          </label>
          <select
            id="stage1-coding-mode"
            value={draft.coding_mode}
            onChange={(e) => {
              const mode = e.target.value as CodingMode;
              updateDraft((prev) => ({
                ...prev,
                coding_mode: mode,
                allow_empty_multicode: mode === "single" ? false : prev.allow_empty_multicode,
              }));
            }}
            className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
          >
            <option value="single">Single-code (mutually exclusive)</option>
            <option value="multi">Multi-code (multiple codes per unit)</option>
          </select>
        </div>

        <div className="flex items-center pt-4">
          <label className="flex items-center gap-2 text-xs font-medium text-slate-800">
            <input
              type="checkbox"
              checked={draft.allow_hierarchy}
              onChange={(e) => {
                const enabled = e.target.checked;
                updateDraft((prev) => ({
                  ...prev,
                  allow_hierarchy: enabled,
                  codes: enabled
                    ? prev.codes
                    : prev.codes.map((c) => ({ ...c, parent_id: null, is_assignable: true })),
                }));
              }}
              className="h-4 w-4 rounded border-slate-300 text-indigo-700"
            />
            <span>Enable hierarchical grouping</span>
          </label>
        </div>

        <div className="flex items-center pt-4">
          <label className="flex items-center gap-2 text-xs font-medium text-slate-800">
            <input
              type="checkbox"
              disabled={draft.coding_mode === "single"}
              checked={draft.coding_mode === "multi" && draft.allow_empty_multicode}
              onChange={(e) =>
                updateDraft((prev) => ({
                  ...prev,
                  allow_empty_multicode: e.target.checked,
                }))
              }
              className="h-4 w-4 rounded border-slate-300 text-indigo-700 disabled:opacity-40"
            />
            <span>Allow empty &ldquo;No code applies&rdquo; (multi-code)</span>
          </label>
        </div>

        <div className="sm:col-span-3">
          <label htmlFor="stage1-general-instructions" className="block text-xs font-semibold text-slate-800">
            General coding instructions
          </label>
          <textarea
            id="stage1-general-instructions"
            rows={2}
            value={draft.general_instructions}
            onChange={(e) =>
              updateDraft((prev) => ({ ...prev, general_instructions: e.target.value }))
            }
            placeholder="Overarching decision rules applied across every analysis unit…"
            className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900"
          />
        </div>
      </div>

      {/* Code cards */}
      <div className="mt-5 space-y-3">
        {draft.codes.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-6 text-center text-xs text-slate-600">
            No codes in your working draft yet. Click <strong>+ Add Code</strong>, import a CSV
            codebook, or run AI Co-Design to draft initial categories.
          </div>
        ) : (
          draft.codes.map((code, idx) => (
            <div key={idx} className="rounded-xl border border-slate-200 bg-slate-50/40 p-4">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-12">
                <div className="sm:col-span-3">
                  <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                    Code ID
                  </label>
                  <input
                    type="text"
                    value={code.code_id}
                    onChange={(e) => {
                      const val = e.target.value;
                      updateDraft((prev) => ({
                        ...prev,
                        codes: prev.codes.map((item, i) =>
                          i === idx ? { ...item, code_id: val } : item
                        ),
                      }));
                    }}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900"
                  />
                </div>
                <div className="sm:col-span-5">
                  <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                    Category Name
                  </label>
                  <input
                    type="text"
                    value={code.name}
                    onChange={(e) => {
                      const val = e.target.value;
                      updateDraft((prev) => ({
                        ...prev,
                        codes: prev.codes.map((item, i) =>
                          i === idx ? { ...item, name: val } : item
                        ),
                      }));
                    }}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  />
                </div>

                {draft.allow_hierarchy && (
                  <div className="sm:col-span-2">
                    <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                      Parent ID
                    </label>
                    <select
                      value={code.parent_id ?? ""}
                      onChange={(e) => {
                        const val = e.target.value || null;
                        updateDraft((prev) => ({
                          ...prev,
                          codes: prev.codes.map((item, i) =>
                            i === idx ? { ...item, parent_id: val } : item
                          ),
                        }));
                      }}
                      className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-900"
                    >
                      <option value="">(Top level)</option>
                      {draft.codes
                        .filter((other) => other.code_id !== code.code_id)
                        .map((other) => (
                          <option key={other.code_id} value={other.code_id}>
                            {other.code_id}
                          </option>
                        ))}
                    </select>
                  </div>
                )}

                <div className={`${draft.allow_hierarchy ? "sm:col-span-2" : "sm:col-span-4"} flex items-end justify-end gap-2`}>
                  {draft.allow_hierarchy && (
                    <label className="flex items-center gap-1.5 pb-1.5 text-xs text-slate-700">
                      <input
                        type="checkbox"
                        checked={code.is_assignable}
                        onChange={(e) => {
                          const val = e.target.checked;
                          updateDraft((prev) => ({
                            ...prev,
                            codes: prev.codes.map((item, i) =>
                              i === idx ? { ...item, is_assignable: val } : item
                            ),
                          }));
                        }}
                        className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-700"
                      />
                      <span>Assignable</span>
                    </label>
                  )}
                  <button
                    type="button"
                    onClick={() =>
                      updateDraft((prev) => ({
                        ...prev,
                        codes: prev.codes.filter((_, i) => i !== idx),
                      }))
                    }
                    className="rounded-md border border-rose-200 bg-white px-2.5 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-50"
                  >
                    Remove
                  </button>
                </div>

                <div className="sm:col-span-6">
                  <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                    Operational Definition
                  </label>
                  <textarea
                    rows={2}
                    value={code.definition}
                    onChange={(e) => {
                      const val = e.target.value;
                      updateDraft((prev) => ({
                        ...prev,
                        codes: prev.codes.map((item, i) =>
                          i === idx ? { ...item, definition: val } : item
                        ),
                      }));
                    }}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  />
                </div>
                <div className="sm:col-span-6">
                  <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                    Anchor Examples
                  </label>
                  <textarea
                    rows={2}
                    value={code.examples}
                    onChange={(e) => {
                      const val = e.target.value;
                      updateDraft((prev) => ({
                        ...prev,
                        codes: prev.codes.map((item, i) =>
                          i === idx ? { ...item, examples: val } : item
                        ),
                      }));
                    }}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  />
                </div>
                <div className="sm:col-span-6">
                  <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                    Include When
                  </label>
                  <textarea
                    rows={2}
                    value={code.include_when}
                    onChange={(e) => {
                      const val = e.target.value;
                      updateDraft((prev) => ({
                        ...prev,
                        codes: prev.codes.map((item, i) =>
                          i === idx ? { ...item, include_when: val } : item
                        ),
                      }));
                    }}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  />
                </div>
                <div className="sm:col-span-6">
                  <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                    Exclude When
                  </label>
                  <textarea
                    rows={2}
                    value={code.exclude_when}
                    onChange={(e) => {
                      const val = e.target.value;
                      updateDraft((prev) => ({
                        ...prev,
                        codes: prev.codes.map((item, i) =>
                          i === idx ? { ...item, exclude_when: val } : item
                        ),
                      }));
                    }}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  />
                </div>
              </div>
            </div>
          ))
        )}
      </div>

      {draftError && (
        <div role="alert" className="mt-4 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
          {draftError}
        </div>
      )}
      {draftStatus && (
        <p className="mt-3 text-xs font-medium text-emerald-800">{draftStatus}</p>
      )}
    </section>
  );

  return (
    <div className="space-y-6">
      {/* Locked Stage 0 Summary */}
      <section
        aria-labelledby="stage0-locked-heading"
        className="rounded-xl border border-indigo-200 bg-white p-6 shadow-sm"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <span className="inline-flex items-center rounded-md bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-900 ring-1 ring-inset ring-emerald-200">
              Stage 0 Intake Saved · Project {project.project_id}
            </span>
            <h2
              id="stage0-locked-heading"
              className="mt-2 font-serif text-2xl font-bold tracking-tight text-slate-900"
            >
              {project.draft_snapshot.project_name}
            </h2>
            {project.draft_snapshot.research_question && (
              <p className="mt-1 text-sm text-slate-600">
                {project.draft_snapshot.research_question}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onReturnToStage0}
            className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            ← Edit Stage 0 Intake
          </button>
        </div>

        <dl className="mt-5 grid grid-cols-1 gap-4 border-t border-slate-100 pt-5 text-sm sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Unit of Analysis
            </dt>
            <dd className="mt-1 font-medium text-slate-900">
              {project.draft_snapshot.unit_of_analysis || project.stage0.unit_preset}
            </dd>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Codebook Pathway
            </dt>
            <dd className="mt-1 font-medium text-slate-900">
              {CODESIGN_LABELS[project.stage0.codesign_mode]}
            </dd>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              PII Routing
            </dt>
            <dd className="mt-1 font-medium text-slate-900">
              {PII_LABELS[project.stage0.pii_handling_mode]}
            </dd>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Dataset Metadata
            </dt>
            <dd className="mt-1 font-medium text-slate-900">
              {summary
                ? `${summary.filename_stem}.${summary.file_format} (${summary.total_rows.toLocaleString()} rows · ${summary.text_column_name})`
                : "Deferred to Stage 2"}
            </dd>
            {strippedPayload && (
              <p className="mt-1 text-[11px] text-emerald-800">
                {strippedPayload.totalRows.toLocaleString()} stripped cases ready in local browser memory
              </p>
            )}
          </div>
        </dl>
      </section>

      {/* Mode-Adaptive Order: Researcher-led shows Editor first; Hybrid/AI-assisted shows Firewall & Co-Design first */}
      {isResearcherLed ? (
        <>
          {structuredEditorSection}
          {literatureAndCoDesignSection}
        </>
      ) : (
        <>
          {literatureAndCoDesignSection}
          {structuredEditorSection}
        </>
      )}

      {/* Non-Blocking Readiness Advisories */}
      {project.readiness_advisories.length > 0 && (
        <section
          aria-labelledby="stage1-advisories-heading"
          className="rounded-xl border border-amber-200 bg-amber-50/60 p-5 shadow-sm"
        >
          <h3 id="stage1-advisories-heading" className="text-sm font-semibold text-amber-950">
            Methodological Readiness Advisories (Non-Blocking)
          </h3>
          <ul className="mt-3 space-y-2.5 text-xs text-amber-950">
            {project.readiness_advisories.map((adv) => (
              <li
                key={adv.advisory_id}
                className="rounded-lg border border-amber-200 bg-white/90 p-3"
              >
                <p className="font-semibold text-slate-900">{adv.title}</p>
                <p className="mt-1 text-slate-700">{adv.message}</p>
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* Version History & Freeze Protocol Gate */}
      <section
        aria-labelledby="stage1-freeze-heading"
        className="rounded-xl border border-emerald-200 bg-white p-6 shadow-sm"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <span className="inline-flex items-center rounded-md bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-900">
              Immutable Version Control
            </span>
            <h3 id="stage1-freeze-heading" className="mt-2 font-serif text-xl font-bold text-slate-900">
              Freeze Protocol &amp; Continue to Stage 2
            </h3>
            <p className="mt-1 text-xs text-slate-600">
              Freezing locks your working codebook with a cryptographic SHA-256 snapshot hash and
              prompt-template hash for reproducible Stage 2 calibration and Stage 3 coding.
            </p>
          </div>
          {activeVersion && (
            <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-xs">
              <p className="font-semibold text-emerald-950">
                Active Frozen Version: {activeVersion.version_id}
              </p>
              <p className="font-mono text-[11px] text-emerald-800">
                hash:{activeVersion.snapshot_hash.slice(0, 14)}…
              </p>
            </div>
          )}
        </div>

        <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="flex-1">
            <label htmlFor="stage1-freeze-note" className="block text-xs font-semibold text-slate-800">
              Version freeze note (logged in Methodological Appendix)
            </label>
            <input
              id="stage1-freeze-note"
              type="text"
              value={freezeNote}
              onChange={(e) => setFreezeNote(e.target.value)}
              placeholder="e.g., Initial protocol v1 after literature review and boundary refinement"
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900"
            />
          </div>
          <button
            type="button"
            onClick={handleFreezeAndContinue}
            disabled={isFreezing || !activeInviteCode}
            className="rounded-lg bg-emerald-700 px-5 py-2.5 text-xs font-semibold text-white shadow-sm hover:bg-emerald-800 disabled:opacity-60"
          >
            {isFreezing
              ? "Freezing protocol…"
              : activeVersion && !project.draft_dirty && !hasUnsavedLocalEdits
                ? `Continue to Stage 2 (${activeVersion.version_id}) →`
                : "Freeze Protocol & Continue to Stage 2 →"}
          </button>
        </div>

        {freezeError && (
          <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
            {freezeError}
          </div>
        )}

        {project.versions.length > 0 && (
          <div className="mt-5 border-t border-slate-100 pt-4">
            <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
              Frozen Protocol Version History ({project.versions.length})
            </h4>
            <div className="mt-2 space-y-2">
              {project.versions.map((ver) => (
                <div
                  key={ver.version_id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs"
                >
                  <div>
                    <span className="font-semibold text-slate-900">{ver.version_id}</span>
                    {ver.version_id === project.active_version_id && (
                      <span className="ml-2 rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-900">
                        Active
                      </span>
                    )}
                    <span className="ml-2 text-slate-600">
                      {ver.snapshot.codes.filter((c) => c.is_assignable).length} assignable codes ·{" "}
                      {ver.snapshot.coding_mode} mode
                    </span>
                    {ver.note && <p className="mt-0.5 text-[11px] text-slate-600">{ver.note}</p>}
                  </div>
                  <div className="text-right font-mono text-[11px] text-slate-500">
                    <div>snap:{ver.snapshot_hash.slice(0, 12)}</div>
                    {ver.prompt_template_hash && (
                      <div>prompt:{ver.prompt_template_hash.slice(0, 12)}</div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
