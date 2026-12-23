import { type ChangeEvent, useEffect, useMemo, useRef, useState } from "react";
import { ApiRequestError, codeStage3Unit, finalizeStage3Run } from "../lib/api";
import {
  loadBatchCheckpoint,
  purgeBatchCheckpoint,
  saveBatchCheckpoint,
  type BatchCaseCodedResult,
} from "../lib/batchCheckpointDb";
import {
  looksLikeIdentifierColumn,
  parseLocalFile,
  stripDatasetLocally,
  type ParsedLocalDataset,
  type StrippedDatasetPayload,
} from "../lib/piiStripper";
import type { CalibrationMergePolicy, ProjectResponse } from "../types/api";

interface Stage3PanelProps {
  activeInviteCode: string | null;
  remainingQuota: number | null;
  project: ProjectResponse;
  localDataset: ParsedLocalDataset | null;
  strippedPayload: StrippedDatasetPayload | null;
  calibrationHumanCodes: Record<string, string[]>;
  batchResultsByCaseId: Record<string, BatchCaseCodedResult>;
  onLocalDatasetChange: (
    dataset: ParsedLocalDataset | null,
    stripped: StrippedDatasetPayload | null
  ) => void;
  onBatchResultsChange: (results: Record<string, BatchCaseCodedResult>) => void;
  onProjectUpdated: (project: ProjectResponse) => void;
  onQuotaUpdated: (remainingRows: number) => void;
  onReturnToStage2: () => void;
  onAdvanceToStage4: () => void;
}

const WORKER_CONCURRENCY = 3;
const MAX_CLIENT_NETWORK_RETRIES = 3;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export function Stage3Panel({
  activeInviteCode,
  remainingQuota,
  project,
  localDataset,
  strippedPayload,
  calibrationHumanCodes,
  batchResultsByCaseId,
  onLocalDatasetChange,
  onBatchResultsChange,
  onProjectUpdated,
  onQuotaUpdated,
  onReturnToStage2,
  onAdvanceToStage4,
}: Stage3PanelProps) {
  const targetVersion = useMemo(() => {
    const versionId = project.stage2_approved_version_id ?? project.active_version_id;
    return project.versions.find((v) => v.version_id === versionId) ?? null;
  }, [project.versions, project.stage2_approved_version_id, project.active_version_id]);

  const [selectedTextCol, setSelectedTextCol] = useState<string>(
    strippedPayload?.textColumnName ??
      localDataset?.recommendedTextColumn ??
      project.stage0.dataset_summary?.text_column_name ??
      ""
  );
  const [selectedContextCols, setSelectedContextCols] = useState<string[]>(
    strippedPayload?.contextColumnNames ?? project.stage0.dataset_summary?.context_column_names ?? []
  );
  const [mergePolicy, setMergePolicy] = useState<CalibrationMergePolicy>("uniform_ai");

  const [startedAtUtc, setStartedAtUtc] = useState<string | null>(null);
  const [checkpointRecoveredCount, setCheckpointRecoveredCount] = useState(0);
  const [isRunning, setIsRunning] = useState(false);
  const [isPaused, setIsPaused] = useState(false);
  const [batchError, setBatchError] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [isFinalizing, setIsFinalizing] = useState(false);
  const [finalizeError, setFinalizeError] = useState<string | null>(null);

  const pauseRef = useRef(false);
  const resultsRef = useRef<Record<string, BatchCaseCodedResult>>(batchResultsByCaseId);
  resultsRef.current = batchResultsByCaseId;

  // Recover existing local browser checkpoint on mount or version change
  useEffect(() => {
    if (!targetVersion) return;
    let active = true;
    loadBatchCheckpoint(project.project_id, targetVersion.version_id).then((saved) => {
      if (!active || !saved) return;
      const count = Object.keys(saved.results_by_case_id).length;
      if (count > 0 && Object.keys(resultsRef.current).length === 0) {
        onBatchResultsChange(saved.results_by_case_id);
        setStartedAtUtc(saved.started_at_utc);
        setMergePolicy(saved.calibration_merge_policy);
        setCheckpointRecoveredCount(count);
      }
    });
    return () => {
      active = false;
    };
  }, [project.project_id, targetVersion?.version_id]);

  // Keep stripped payload synchronized when user adjusts text/context columns on localDataset
  useEffect(() => {
    if (!localDataset || !selectedTextCol) return;
    if (!localDataset.columns.includes(selectedTextCol)) return;
    const validCtx = selectedContextCols.filter(
      (c) => c !== selectedTextCol && localDataset.columns.includes(c)
    );
    if (
      strippedPayload &&
      strippedPayload.textColumnName === selectedTextCol &&
      strippedPayload.contextColumnNames.join("|") === validCtx.join("|")
    ) {
      return;
    }
    const nextStripped = stripDatasetLocally(localDataset, selectedTextCol, validCtx);
    onLocalDatasetChange(localDataset, nextStripped);
  }, [localDataset, selectedTextCol, selectedContextCols]);

  if (!targetVersion) {
    return (
      <section className="rounded-xl border border-amber-200 bg-white p-6 shadow-sm">
        <h2 className="font-serif text-xl font-bold text-slate-900">
          No Frozen Protocol Version Available
        </h2>
        <p className="mt-2 text-sm text-slate-600">
          Stage 3 requires a locked, cryptographically hashed protocol version from Stage 1 (and
          recommended calibration in Stage 2).
        </p>
        <button
          type="button"
          onClick={onReturnToStage2}
          className="mt-4 rounded-lg bg-indigo-700 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-800"
        >
          ← Return to Stage 2
        </button>
      </section>
    );
  }

  const snapshot = targetVersion.snapshot;
  const codeNameMap = useMemo(
    () => new Map(snapshot.codes.map((c) => [c.code_id, c.name])),
    [snapshot.codes]
  );

  const rows = strippedPayload?.rows ?? [];
  const totalRows = rows.length;

  const stats = useMemo(() => {
    let codedOk = 0;
    let blankSkipped = 0;
    let aiErrors = 0;
    let humanRetained = 0;
    const dist: Record<string, number> = {};

    for (const row of rows) {
      const res = batchResultsByCaseId[row.case_id];
      if (!res) continue;
      if (res.coding_source === "blank_skipped" || res.skipped_blank) {
        blankSkipped += 1;
      } else if (res.coding_source === "error" || res.ai_error) {
        aiErrors += 1;
      } else {
        codedOk += 1;
        if (res.coding_source === "human_calibration_retained") {
          humanRetained += 1;
        }
        if (res.assigned_codes.length === 0) {
          dist["(No code applies)"] = (dist["(No code applies)"] ?? 0) + 1;
        } else {
          for (const cid of res.assigned_codes) {
            dist[cid] = (dist[cid] ?? 0) + 1;
          }
        }
      }
    }
    const processed = codedOk + blankSkipped + aiErrors;
    return { codedOk, blankSkipped, aiErrors, humanRetained, processed, dist };
  }, [rows, batchResultsByCaseId]);

  const textColIdWarning = selectedTextCol ? looksLikeIdentifierColumn(selectedTextCol) : false;

  async function handleLocalDatasetUpload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setUploadError(null);
    try {
      const parsed = await parseLocalFile(file);
      const recCol = parsed.recommendedTextColumn ?? parsed.columns[0] ?? "";
      if (!recCol) throw new Error("Uploaded file has no columns.");
      const stripped = stripDatasetLocally(parsed, recCol, []);
      setSelectedTextCol(recCol);
      setSelectedContextCols([]);
      onLocalDatasetChange(parsed, stripped);
    } catch (error) {
      setUploadError(error instanceof Error ? error.message : "Could not parse uploaded dataset.");
    } finally {
      event.target.value = "";
    }
  }

  async function persistCheckpoint(
    nextMap: Record<string, BatchCaseCodedResult>,
    startedIso: string
  ) {
    await saveBatchCheckpoint({
      key: `${project.project_id}::${targetVersion!.version_id}`,
      project_id: project.project_id,
      protocol_version_id: targetVersion!.version_id,
      started_at_utc: startedIso,
      updated_at_utc: new Date().toISOString(),
      text_column: selectedTextCol,
      context_columns: selectedContextCols,
      calibration_merge_policy: mergePolicy,
      results_by_case_id: nextMap,
    });
  }

  async function executeQueue(retryFailedOnly: boolean) {
    if (!activeInviteCode || rows.length === 0) return;
    setBatchError(null);
    setFinalizeError(null);
    pauseRef.current = false;
    setIsPaused(false);
    setIsRunning(true);

    const runStarted = startedAtUtc ?? new Date().toISOString();
    if (!startedAtUtc) setStartedAtUtc(runStarted);

    const workingMap: Record<string, BatchCaseCodedResult> = { ...resultsRef.current };

    // Build queue of rows to process
    const queue = rows.filter((row) => {
      const existing = workingMap[row.case_id];
      if (retryFailedOnly) {
        return Boolean(existing && existing.coding_source === "error");
      }
      return !existing;
    });

    if (queue.length === 0) {
      setIsRunning(false);
      return;
    }

    let cursor = 0;
    let quotaStopped = false;

    async function runWorker() {
      while (!pauseRef.current && !quotaStopped) {
        const idx = cursor;
        cursor += 1;
        if (idx >= queue.length) break;
        const row = queue[idx];

        // Calibration merge policy: retain adjudicated human codes on Stage 2 rows without API call
        if (
          mergePolicy === "retain_adjudicated_human_on_calibration" &&
          calibrationHumanCodes[row.case_id] !== undefined
        ) {
          const retained = calibrationHumanCodes[row.case_id];
          workingMap[row.case_id] = {
            case_id: row.case_id,
            assigned_codes: retained,
            assigned_labels: retained.map((cid) => codeNameMap.get(cid) ?? cid),
            protocol_version_id: targetVersion!.version_id,
            model_name: "Human Calibration Retained",
            ai_error: null,
            skipped_blank: false,
            coding_source: "human_calibration_retained",
          };
          onBatchResultsChange({ ...workingMap });
          await persistCheckpoint(workingMap, runStarted);
          continue;
        }

        // Resilient 1-row call with client-side exponential backoff on network drops / 502-504
        let attempt = 0;
        while (attempt < MAX_CLIENT_NETWORK_RETRIES && !pauseRef.current && !quotaStopped) {
          attempt += 1;
          try {
            const resp = await codeStage3Unit(activeInviteCode!, {
              project_id: project.project_id,
              protocol_version_id: targetVersion!.version_id,
              case_id: row.case_id,
              text: row.text,
              context: row.context,
            });
            onQuotaUpdated(resp.remaining_quota);
            workingMap[row.case_id] = {
              case_id: row.case_id,
              assigned_codes: resp.assigned_codes,
              assigned_labels: resp.assigned_labels,
              protocol_version_id: resp.protocol_version_id,
              model_name: resp.model_name,
              ai_error: resp.ai_error,
              skipped_blank: resp.skipped_blank,
              coding_source: resp.skipped_blank
                ? "blank_skipped"
                : resp.ai_error
                  ? "error"
                  : "ai",
            };
            break;
          } catch (error) {
            if (error instanceof ApiRequestError && error.status === 403) {
              quotaStopped = true;
              setBatchError(
                "Tester row quota exhausted. Remaining rows were paused; completed rows are saved in your local browser checkpoint."
              );
              break;
            }
            const isTransient =
              !(error instanceof ApiRequestError) ||
              [429, 500, 502, 503, 504].includes(error.status);
            if (isTransient && attempt < MAX_CLIENT_NETWORK_RETRIES) {
              await sleep(600 * Math.pow(2, attempt - 1));
              continue;
            }
            workingMap[row.case_id] = {
              case_id: row.case_id,
              assigned_codes: [],
              assigned_labels: [],
              protocol_version_id: targetVersion!.version_id,
              model_name: "",
              ai_error:
                error instanceof ApiRequestError
                  ? error.message
                  : "Network error during unit coding",
              skipped_blank: false,
              coding_source: "error",
            };
            break;
          }
        }

        if (workingMap[row.case_id]) {
          onBatchResultsChange({ ...workingMap });
          await persistCheckpoint(workingMap, runStarted);
        }
      }
    }

    const workers = Array.from({ length: Math.min(WORKER_CONCURRENCY, queue.length) }, () =>
      runWorker()
    );
    await Promise.all(workers);

    setIsRunning(false);
    if (pauseRef.current) {
      setIsPaused(true);
    }
  }

  function handlePause() {
    pauseRef.current = true;
    setIsPaused(true);
  }

  async function handlePurgeCheckpoint() {
    if (!targetVersion) return;
    pauseRef.current = true;
    setIsRunning(false);
    setIsPaused(false);
    await purgeBatchCheckpoint(project.project_id, targetVersion.version_id);
    onBatchResultsChange({});
    setStartedAtUtc(null);
    setCheckpointRecoveredCount(0);
    setBatchError(null);
  }

  async function handleFinalizeAndContinue() {
    if (!activeInviteCode || !targetVersion) return;
    setFinalizeError(null);
    setIsFinalizing(true);
    try {
      const sampleModel =
        Object.values(batchResultsByCaseId).find(
          (r) => r.coding_source === "ai" && r.model_name
        )?.model_name ?? "gemini-3.8-flash";

      const res = await finalizeStage3Run(activeInviteCode, {
        project_id: project.project_id,
        protocol_version_id: targetVersion.version_id,
        started_at_utc: startedAtUtc ?? new Date().toISOString(),
        completed_at_utc: new Date().toISOString(),
        model_name: sampleModel,
        text_column: selectedTextCol || strippedPayload?.textColumnName || "",
        context_columns: selectedContextCols,
        calibration_merge_policy: mergePolicy,
        total_rows: totalRows,
        coded_ok_rows: stats.codedOk,
        blank_skipped_rows: stats.blankSkipped,
        ai_error_rows: stats.aiErrors,
        human_retained_rows: stats.humanRetained,
        code_distribution_counts: stats.dist,
      });
      onProjectUpdated(res.project);
      onAdvanceToStage4();
    } catch (error) {
      setFinalizeError(
        error instanceof ApiRequestError
          ? error.message
          : "Could not finalize batch coding summary."
      );
    } finally {
      setIsFinalizing(false);
    }
  }

  const pctComplete = totalRows > 0 ? Math.round((stats.processed / totalRows) * 100) : 0;

  return (
    <div className="space-y-6">
      {/* Header & Protocol Provenance */}
      <section className="rounded-xl border border-indigo-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <span className="inline-flex rounded-md bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-800">
              Stage 3 Full-Dataset Coding · Frozen Protocol {targetVersion.version_id}
            </span>
            <h2 className="mt-2 font-serif text-2xl font-bold text-slate-900">
              Resilient 1-Row Batch Coding &amp; Local Browser Checkpointing
            </h2>
            <p className="mt-1 text-xs text-slate-600">
              Each non-blank row executes in an isolated stateless Gemini API call (concurrency ={" "}
              {WORKER_CONCURRENCY}, temperature 0.0). Completed rows checkpoint locally in your
              browser&apos;s IndexedDB — raw participant text is never persisted on the server.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {remainingQuota !== null && (
              <span className="rounded-full bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-900 ring-1 ring-emerald-200">
                Remaining quota: {remainingQuota.toLocaleString()} rows
              </span>
            )}
            <button
              type="button"
              onClick={onReturnToStage2}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              ← Back to Stage 2
            </button>
          </div>
        </div>

        {/* Dataset & Column Confirmation */}
        <div className="mt-5 grid grid-cols-1 gap-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4 lg:grid-cols-3">
          <div>
            <p className="text-xs font-semibold text-slate-800">Active Dataset</p>
            {strippedPayload ? (
              <p className="mt-1 text-xs text-emerald-900">
                <strong>{strippedPayload.filenameStem}</strong> ({totalRows.toLocaleString()} rows
                ready locally)
              </p>
            ) : (
              <div className="mt-1.5">
                <input
                  type="file"
                  accept=".csv,.xlsx"
                  onChange={handleLocalDatasetUpload}
                  className="block w-full text-xs text-slate-700"
                />
                {uploadError && <p className="mt-1 text-xs text-rose-800">{uploadError}</p>}
              </div>
            )}
            <p className="mt-1 text-[11px] text-slate-500">
              PII mode: <strong>{project.stage0.pii_handling_mode}</strong>
            </p>
          </div>

          <div>
            <label htmlFor="s3-text-col" className="block text-xs font-semibold text-slate-800">
              Text column to code
            </label>
            {localDataset ? (
              <select
                id="s3-text-col"
                disabled={isRunning}
                value={selectedTextCol}
                onChange={(e) => setSelectedTextCol(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              >
                {localDataset.columns.map((col) => (
                  <option key={col} value={col}>
                    {col}
                  </option>
                ))}
              </select>
            ) : (
              <p className="mt-1 text-xs text-slate-700">{selectedTextCol || "(Select dataset)"}</p>
            )}
            {textColIdWarning && (
              <p className="mt-1 text-[11px] font-semibold text-amber-800">
                Warning: &lsquo;{selectedTextCol}&rsquo; resembles an identifier column. Confirm this
                holds qualitative text.
              </p>
            )}

            {localDataset && localDataset.columns.length > 1 && (
              <div className="mt-2">
                <p className="text-[11px] font-semibold text-slate-600">Optional context columns</p>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {localDataset.columns
                    .filter((col) => col !== selectedTextCol && !looksLikeIdentifierColumn(col))
                    .slice(0, 8)
                    .map((col) => {
                      const checked = selectedContextCols.includes(col);
                      return (
                        <label
                          key={col}
                          className="flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-[11px]"
                        >
                          <input
                            type="checkbox"
                            disabled={isRunning}
                            checked={checked}
                            onChange={() =>
                              setSelectedContextCols((prev) =>
                                prev.includes(col) ? prev.filter((c) => c !== col) : [...prev, col]
                              )
                            }
                          />
                          <span>{col}</span>
                        </label>
                      );
                    })}
                </div>
              </div>
            )}
          </div>

          <div>
            <p className="text-xs font-semibold text-slate-800">Calibration-Subset Merge Rule</p>
            <div className="mt-1.5 space-y-1.5 text-xs">
              <label className="flex cursor-pointer items-start gap-2 rounded border border-slate-200 bg-white p-2">
                <input
                  type="radio"
                  name="s3-merge-policy"
                  disabled={isRunning}
                  checked={mergePolicy === "uniform_ai"}
                  onChange={() => setMergePolicy("uniform_ai")}
                  className="mt-0.5"
                />
                <span>
                  <strong>Apply frozen AI coder uniformly across all rows</strong>{" "}
                  <span className="rounded bg-emerald-100 px-1 py-0.5 text-[10px] font-semibold text-emerald-900">
                    Recommended
                  </span>
                </span>
              </label>
              <label className="flex cursor-pointer items-start gap-2 rounded border border-slate-200 bg-white p-2">
                <input
                  type="radio"
                  name="s3-merge-policy"
                  disabled={isRunning}
                  checked={mergePolicy === "retain_adjudicated_human_on_calibration"}
                  onChange={() => setMergePolicy("retain_adjudicated_human_on_calibration")}
                  className="mt-0.5"
                />
                <span>
                  Retain adjudicated human codes on Stage 2 calibration rows (
                  {Object.keys(calibrationHumanCodes).length} rows available)
                </span>
              </label>
            </div>
          </div>
        </div>

        {checkpointRecoveredCount > 0 && (
          <div className="mt-4 rounded-lg border border-indigo-200 bg-indigo-50/70 p-3 text-xs text-indigo-950">
            Recovered <strong>{checkpointRecoveredCount.toLocaleString()}</strong> previously coded
            row(s) from your local browser IndexedDB checkpoint. Click <strong>Resume Batch</strong>{" "}
            to continue without re-paying API quota.
          </div>
        )}

        {/* Controls & Live Progress */}
        <div className="mt-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-semibold text-slate-800">
              Progress: {stats.processed.toLocaleString()} / {totalRows.toLocaleString()} rows (
              {pctComplete}%)
            </span>
            <span className="text-slate-600">
              Coded OK: <strong>{stats.codedOk}</strong> · Blanks skipped:{" "}
              <strong>{stats.blankSkipped}</strong> · AI errors: <strong>{stats.aiErrors}</strong>
            </span>
          </div>
          <div className="h-3 w-full overflow-hidden rounded-full bg-slate-200">
            <div
              className="h-full bg-indigo-700 transition-all duration-300"
              style={{ width: `${pctComplete}%` }}
            />
          </div>

          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            {!isRunning ? (
              <button
                type="button"
                disabled={totalRows === 0 || !activeInviteCode}
                onClick={() => void executeQueue(false)}
                className="rounded-lg bg-indigo-700 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-800 disabled:opacity-60"
              >
                {stats.processed > 0 && stats.processed < totalRows
                  ? "Resume Batch Coding"
                  : isPaused
                    ? "Resume Batch Coding"
                    : "Start Full-Dataset Batch Coding"}
              </button>
            ) : (
              <button
                type="button"
                onClick={handlePause}
                className="rounded-lg bg-amber-600 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-700"
              >
                Pause Batch
              </button>
            )}

            {stats.aiErrors > 0 && !isRunning && (
              <button
                type="button"
                onClick={() => void executeQueue(true)}
                className="rounded-lg border border-amber-400 bg-amber-50 px-3.5 py-2 text-xs font-semibold text-amber-950 hover:bg-amber-100"
              >
                Retry Failed Rows Only ({stats.aiErrors})
              </button>
            )}

            <button
              type="button"
              onClick={() => void handlePurgeCheckpoint()}
              className="rounded-lg border border-rose-300 bg-white px-3.5 py-2 text-xs font-semibold text-rose-800 hover:bg-rose-50"
            >
              Purge Local Browser Checkpoint
            </button>

            <button
              type="button"
              disabled={isRunning || isFinalizing || stats.processed === 0 || !activeInviteCode}
              onClick={() => void handleFinalizeAndContinue()}
              className="ml-auto rounded-lg bg-emerald-700 px-5 py-2 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
            >
              {isFinalizing ? "Finalizing…" : "Finalize Run & Continue to Stage 4 Exports →"}
            </button>
          </div>
        </div>

        {batchError && (
          <div role="alert" className="mt-4 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
            {batchError}
          </div>
        )}
        {finalizeError && (
          <div role="alert" className="mt-4 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
            {finalizeError}
          </div>
        )}
      </section>

      {/* Live Category Distribution Preview */}
      {Object.keys(stats.dist).length > 0 && (
        <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
          <h3 className="font-serif text-lg font-bold text-slate-900">
            Live Coded Category Distribution Preview
          </h3>
          <div className="mt-3 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50 text-slate-600">
                <tr>
                  <th className="px-3 py-2">Code ID</th>
                  <th className="px-3 py-2">Category Name</th>
                  <th className="px-3 py-2">Count</th>
                  <th className="px-3 py-2">% of Coded Rows</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {Object.entries(stats.dist)
                  .sort((a, b) => b[1] - a[1])
                  .map(([cid, cnt]) => (
                    <tr key={cid}>
                      <td className="px-3 py-2 font-mono font-semibold text-slate-900">{cid}</td>
                      <td className="px-3 py-2 text-slate-700">{codeNameMap.get(cid) ?? cid}</td>
                      <td className="px-3 py-2 font-semibold">{cnt.toLocaleString()}</td>
                      <td className="px-3 py-2">
                        {stats.codedOk > 0 ? `${((cnt / stats.codedOk) * 100).toFixed(1)}%` : "—"}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
