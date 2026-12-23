import { type ChangeEvent, useState } from "react";
import { ApiRequestError, extractLiteratureFiles } from "../lib/api";
import type { StrippedDatasetPayload } from "../lib/piiStripper";
import type { LiteratureExtractionResponse, ProjectResponse } from "../types/api";

interface Stage1PanelProps {
  activeInviteCode: string | null;
  project: ProjectResponse;
  strippedPayload: StrippedDatasetPayload | null;
  onReturnToStage0: () => void;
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

export function Stage1Panel({
  activeInviteCode,
  project,
  strippedPayload,
  onReturnToStage0,
}: Stage1PanelProps) {
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [charBudget, setCharBudget] = useState<number>(60000);
  const [isExtracting, setIsExtracting] = useState(false);
  const [extractError, setExtractError] = useState<string | null>(null);
  const [extractionResult, setExtractionResult] = useState<LiteratureExtractionResponse | null>(
    null
  );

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
      setExtractError("Verify your invite code in the top bar before extracting literature.");
      return;
    }
    if (selectedFiles.length === 0) {
      setExtractError("Choose 1 to 10 literature files (.pdf, .docx, .txt, or .md).");
      return;
    }

    setIsExtracting(true);
    try {
      const response = await extractLiteratureFiles(activeInviteCode, selectedFiles, charBudget);
      setExtractionResult(response);
    } catch (error) {
      if (error instanceof ApiRequestError) {
        setExtractError(error.message);
      } else {
        setExtractError("Could not reach the literature extraction endpoint.");
      }
    } finally {
      setIsExtracting(false);
    }
  }

  const summary = project.stage0.dataset_summary;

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
                {strippedPayload.totalRows.toLocaleString()} stripped cases ready in local browser
                memory
              </p>
            )}
          </div>
        </dl>

        <p className="mt-4 text-xs text-slate-500">
          {project.decision_log.length} audit decision{" "}
          {project.decision_log.length === 1 ? "entry" : "entries"} recorded for the Methodological
          Appendix. Raw participant text is excluded from stored project metadata.
        </p>
      </section>

      {/* Hybrid Literature Upload & Extraction Tester */}
      {project.stage0.codesign_mode === "hybrid_literature" && (
        <section
          aria-labelledby="lit-tester-heading"
          className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <span className="inline-flex items-center rounded-md bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-800">
                Hybrid Literature Engine · Table-Aware &amp; Fair-Budgeted
              </span>
              <h3 id="lit-tester-heading" className="mt-2 text-lg font-semibold text-slate-900">
                Upload &amp; Inspect Reference Literature
              </h3>
              <p className="mt-1 text-xs text-slate-600">
                Upload 1–10 <code className="font-mono">.pdf</code>,{" "}
                <code className="font-mono">.docx</code> (including Word codebook tables),{" "}
                <code className="font-mono">.txt</code>, or <code className="font-mono">.md</code>{" "}
                files (up to 15 MB each). Files are extracted strictly in memory with fair
                water-filling character allocation so large papers never starve shorter ones.
              </p>
            </div>
          </div>

          <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div className="sm:col-span-2">
              <label
                htmlFor="stage1-lit-files"
                className="block text-xs font-semibold text-slate-800"
              >
                Literature files (1–10 files)
              </label>
              <input
                id="stage1-lit-files"
                type="file"
                multiple
                accept=".pdf,.docx,.txt,.md"
                onChange={handleFileSelection}
                className="mt-1.5 block w-full text-xs text-slate-700 file:mr-3 file:rounded-md file:border-0 file:bg-indigo-50 file:px-3 py-1.5 file:text-xs file:font-semibold file:text-indigo-800 hover:file:bg-indigo-100"
              />
              {selectedFiles.length > 0 && (
                <p className="mt-1 text-xs text-slate-600">
                  Selected ({selectedFiles.length}): {selectedFiles.map((f) => f.name).join(", ")}
                </p>
              )}
            </div>

            <div>
              <label
                htmlFor="stage1-char-budget"
                className="block text-xs font-semibold text-slate-800"
              >
                Total character budget
              </label>
              <input
                id="stage1-char-budget"
                type="number"
                min={1000}
                max={200000}
                step={1000}
                value={charBudget}
                onChange={(e) => setCharBudget(Number(e.target.value) || 60000)}
                className="mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900"
              />
            </div>
          </div>

          <div className="mt-4 flex items-center gap-3">
            <button
              type="button"
              onClick={handleRunExtraction}
              disabled={isExtracting || selectedFiles.length === 0}
              className="rounded-lg bg-indigo-700 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-indigo-800 disabled:opacity-60"
            >
              {isExtracting ? "Extracting literature…" : "Extract & Budget Literature"}
            </button>
          </div>

          {extractError && (
            <div
              role="alert"
              className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-900"
            >
              {extractError}
            </div>
          )}

          {extractionResult && (
            <div className="mt-5 space-y-3 border-t border-slate-100 pt-4">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <p className="font-semibold text-slate-900">
                  Included {extractionResult.total_included_chars.toLocaleString()} /{" "}
                  {extractionResult.total_char_budget.toLocaleString()} characters across{" "}
                  {extractionResult.documents.length}{" "}
                  {extractionResult.documents.length === 1 ? "document" : "documents"}
                </p>
                <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 font-medium text-emerald-900">
                  In-memory only · Not stored on server
                </span>
              </div>

              <div className="space-y-2.5">
                {extractionResult.documents.map((doc) => (
                  <details
                    key={doc.filename}
                    className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-xs"
                  >
                    <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 font-semibold text-slate-900">
                      <span>{doc.filename}</span>
                      <span className="flex flex-wrap items-center gap-2 font-normal text-slate-600">
                        <span>
                          {doc.included_chars.toLocaleString()} /{" "}
                          {doc.original_chars.toLocaleString()} chars
                        </span>
                        {doc.tables_extracted > 0 && (
                          <span className="rounded bg-indigo-100 px-2 py-0.5 font-semibold text-indigo-900">
                            {doc.tables_extracted}{" "}
                            {doc.tables_extracted === 1 ? "table" : "tables"} extracted
                          </span>
                        )}
                        <span
                          className={[
                            "rounded px-2 py-0.5 font-semibold",
                            doc.was_truncated
                              ? "bg-amber-100 text-amber-900"
                              : "bg-emerald-100 text-emerald-900",
                          ].join(" ")}
                        >
                          {doc.was_truncated ? "Truncated fairly" : "Complete"}
                        </span>
                      </span>
                    </summary>
                    <pre className="mt-3 max-h-60 overflow-auto whitespace-pre-wrap rounded border border-slate-200 bg-white p-3 font-mono text-[11px] leading-relaxed text-slate-800">
                      {doc.included_text || "(No extractable text found)"}
                    </pre>
                  </details>
                ))}
              </div>
            </div>
          )}
        </section>
      )}

      {/* Stage 1 Co-Design Upcoming Notice */}
      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <span className="inline-flex items-center rounded-md bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700">
          Coming in Milestone 3
        </span>
        <h3 className="mt-2 font-serif text-xl font-bold text-slate-900">
          Stage 1: Interactive Codebook Co-Design Workspace
        </h3>
        <p className="mt-1 text-sm text-slate-600">
          Your Stage 0 governance setup and{" "}
          <code className="font-mono text-xs">ProtocolSnapshot</code> v2 validation engine are
          active. Interactive category authoring cards, literature-grounded drafting, and version
          freezing UI will arrive in Milestone 3.
        </p>
      </section>
    </div>
  );
}
