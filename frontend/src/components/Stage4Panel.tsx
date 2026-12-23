import { useState } from "react";
import {
  ApiRequestError,
  downloadStage4AuditJson,
  downloadStage4ReportDocx,
  exportStage4Dataset,
} from "../lib/api";
import type { BatchCaseCodedResult } from "../lib/batchCheckpointDb";
import type { ParsedLocalDataset, StrippedDatasetPayload } from "../lib/piiStripper";
import {
  buildDirectUploadMergedRows,
  buildLocalMergedCsvString,
  buildLocalMergedXlsxBuffer,
  buildStrippedSpssRows,
} from "../lib/stage4Export";
import type { ProjectResponse } from "../types/api";

interface Stage4PanelProps {
  activeInviteCode: string | null;
  project: ProjectResponse;
  localDataset: ParsedLocalDataset | null;
  strippedPayload: StrippedDatasetPayload | null;
  batchResultsByCaseId: Record<string, BatchCaseCodedResult>;
  onReturnToStage3: () => void;
}

function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export function Stage4Panel({
  activeInviteCode,
  project,
  localDataset,
  strippedPayload,
  batchResultsByCaseId,
  onReturnToStage3,
}: Stage4PanelProps) {
  const [isDownloadingDocx, setIsDownloadingDocx] = useState(false);
  const [isDownloadingAudit, setIsDownloadingAudit] = useState(false);
  const [isExportingData, setIsExportingData] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [spssMapping, setSpssMapping] = useState<Record<string, string> | null>(null);

  const isPiiLocalStrip = project.stage0.pii_handling_mode === "pii_local_strip";
  const hasCodedData = Object.keys(batchResultsByCaseId).length > 0;
  const activeVersion =
    project.versions.find((v) => v.version_id === project.active_version_id) ?? null;
  const latestCal =
    project.calibration_history.length > 0
      ? project.calibration_history[project.calibration_history.length - 1]
      : null;
  const latestBatch =
    project.batch_runs.length > 0 ? project.batch_runs[project.batch_runs.length - 1] : null;
  const stem = `${project.project_id}_coded`;

  async function handleDownloadDocx() {
    if (!activeInviteCode) return;
    setExportError(null);
    setIsDownloadingDocx(true);
    try {
      const blob = await downloadStage4ReportDocx(activeInviteCode, project.project_id);
      triggerBlobDownload(blob, `${project.project_id}_methodological_appendix.docx`);
    } catch (error) {
      setExportError(
        error instanceof ApiRequestError
          ? error.message
          : "Could not download Word methodological appendix."
      );
    } finally {
      setIsDownloadingDocx(false);
    }
  }

  async function handleDownloadAudit() {
    if (!activeInviteCode) return;
    setExportError(null);
    setIsDownloadingAudit(true);
    try {
      const blob = await downloadStage4AuditJson(activeInviteCode, project.project_id);
      triggerBlobDownload(blob, `${project.project_id}_audit.json`);
    } catch (error) {
      setExportError(
        error instanceof ApiRequestError ? error.message : "Could not download audit JSON."
      );
    } finally {
      setIsDownloadingAudit(false);
    }
  }

  async function handleExportCsv() {
    setExportError(null);
    setIsExportingData("csv");
    try {
      if (isPiiLocalStrip) {
        if (!localDataset) {
          throw new Error("Local dataset not present in browser memory for client-side PII merge.");
        }
        // 100% browser-local CSV merge — ZERO local PII sent over network!
        const csvString = buildLocalMergedCsvString(localDataset, batchResultsByCaseId);
        triggerBlobDownload(new Blob([csvString], { type: "text/csv;charset=utf-8;" }), `${stem}.csv`);
      } else {
        if (!activeInviteCode) throw new Error("Verify your invite code first.");
        const rows = buildDirectUploadMergedRows(localDataset, strippedPayload, batchResultsByCaseId);
        const res = await exportStage4Dataset(activeInviteCode, {
          project_id: project.project_id,
          format: "csv",
          rows,
          filename_stem: stem,
        });
        triggerBlobDownload(res.blob, `${stem}.csv`);
      }
    } catch (error) {
      setExportError(error instanceof Error ? error.message : "CSV export failed.");
    } finally {
      setIsExportingData(null);
    }
  }

  async function handleExportXlsx() {
    setExportError(null);
    setIsExportingData("xlsx");
    try {
      if (isPiiLocalStrip) {
        if (!localDataset) {
          throw new Error("Local dataset not present in browser memory for client-side PII merge.");
        }
        // 100% browser-local ExcelJS merge — ZERO local PII sent over network!
        const buf = await buildLocalMergedXlsxBuffer(localDataset, batchResultsByCaseId);
        triggerBlobDownload(
          new Blob([buf], {
            type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          }),
          `${stem}.xlsx`
        );
      } else {
        if (!activeInviteCode) throw new Error("Verify your invite code first.");
        const rows = buildDirectUploadMergedRows(localDataset, strippedPayload, batchResultsByCaseId);
        const res = await exportStage4Dataset(activeInviteCode, {
          project_id: project.project_id,
          format: "xlsx",
          rows,
          filename_stem: stem,
        });
        triggerBlobDownload(res.blob, `${stem}.xlsx`);
      }
    } catch (error) {
      setExportError(error instanceof Error ? error.message : "Excel export failed.");
    } finally {
      setIsExportingData(null);
    }
  }

  async function handleExportSav() {
    setExportError(null);
    setSpssMapping(null);
    setIsExportingData("sav");
    try {
      if (!activeInviteCode) throw new Error("Verify your invite code first.");
      // CRITICAL PRIVACY BOUNDARY:
      // In pii_local_strip mode, transmit ONLY stripped CASE_ID + coded output columns!
      const rows = isPiiLocalStrip
        ? strippedPayload
          ? buildStrippedSpssRows(strippedPayload, batchResultsByCaseId)
          : []
        : buildDirectUploadMergedRows(localDataset, strippedPayload, batchResultsByCaseId);

      if (rows.length === 0) {
        throw new Error("No coded rows available to export.");
      }

      const res = await exportStage4Dataset(activeInviteCode, {
        project_id: project.project_id,
        format: "sav",
        rows,
        filename_stem: isPiiLocalStrip ? `${stem}_stripped_join_by_CASE_ID` : stem,
      });
      setSpssMapping(res.spssColumnMapping);
      triggerBlobDownload(
        res.blob,
        isPiiLocalStrip ? `${stem}_stripped_join_by_CASE_ID.sav` : `${stem}.sav`
      );
    } catch (error) {
      setExportError(error instanceof Error ? error.message : "SPSS .sav export failed.");
    } finally {
      setIsExportingData(null);
    }
  }

  return (
    <div className="space-y-6">
      {/* Publication Artifacts */}
      <section className="rounded-xl border border-indigo-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <span className="inline-flex rounded-md bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-900">
              Stage 4 Publication Package · Reproducible Reporting
            </span>
            <h2 className="mt-2 font-serif text-2xl font-bold text-slate-900">
              Word Methodological Appendix, Audit JSON &amp; Coded Dataset Exports
            </h2>
            <p className="mt-1 text-xs text-slate-600">
              Export your complete journal-ready documentation and analysis datasets with full
              cryptographic provenance and strict privacy boundaries.
            </p>
          </div>
          <button
            type="button"
            onClick={onReturnToStage3}
            className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            ← Back to Stage 3 Batch
          </button>
        </div>

        <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-5">
            <h3 className="font-serif text-lg font-bold text-slate-900">
              Word Study Summary &amp; Methodological Appendix (.docx)
            </h3>
            <p className="mt-1.5 text-xs leading-relaxed text-slate-700">
              Always includes <strong>Part 1 (Executive &amp; Plain-Language Study Summary)</strong>{" "}
              and{" "}
              <strong>Part 2 (Analysis Methodological Appendix / Supplemental Material)</strong>{" "}
              covering provenance hashes, complete frozen codebook, prior-version dropped codes,
              calibration ICR diagnostics, batch completion summary, and verified APA 7
              methodological references.
            </p>
            <button
              type="button"
              disabled={isDownloadingDocx || !activeInviteCode}
              onClick={() => void handleDownloadDocx()}
              className="mt-4 rounded-lg bg-indigo-700 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-800 disabled:opacity-60"
            >
              {isDownloadingDocx
                ? "Generating Word document…"
                : "Download Word Report & Appendix (.docx)"}
            </button>
          </div>

          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-5">
            <h3 className="font-serif text-lg font-bold text-slate-900">
              Machine-Readable Audit Record (.json)
            </h3>
            <p className="mt-1.5 text-xs leading-relaxed text-slate-700">
              Complete JSON provenance bundle for OSF / replication repositories: app version, Git
              SHA, active &amp; historical protocol snapshots, SHA-256 literature metadata,
              timestamped Stage 1 transcript, Stage 2 reliability tables, and Stage 3 run counts —
              strictly excluding raw participant text and raw article bodies.
            </p>
            <button
              type="button"
              disabled={isDownloadingAudit || !activeInviteCode}
              onClick={() => void handleDownloadAudit()}
              className="mt-4 rounded-lg bg-slate-800 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-900 disabled:opacity-60"
            >
              {isDownloadingAudit ? "Downloading…" : "Download Audit JSON (.json)"}
            </button>
          </div>
        </div>
      </section>

      {/* Dataset Exports with Strict PII Privacy Boundary */}
      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="font-serif text-xl font-bold text-slate-900">Coded Dataset Exports</h3>
            <p className="mt-1 text-xs text-slate-600">
              Export row-aligned coded outputs (`CASE_ID`, `AI_Code`, `AI_Code_Label`,
              `AI_Protocol_Version`, `AI_Model`, `AI_Error`) in `.csv`, `.xlsx`, or SPSS `.sav`.
            </p>
          </div>
          <span
            className={[
              "rounded-full px-3 py-1 text-xs font-semibold",
              isPiiLocalStrip
                ? "bg-emerald-100 text-emerald-950"
                : "bg-indigo-100 text-indigo-950",
            ].join(" ")}
          >
            {isPiiLocalStrip
              ? "Local PII Strip Shield Active (Browser-Only Merge)"
              : "PII-Free Direct Upload Mode"}
          </span>
        </div>

        {isPiiLocalStrip && (
          <div className="mt-4 rounded-lg border border-emerald-300 bg-emerald-50/80 p-3.5 text-xs leading-relaxed text-emerald-950">
            <strong>Strict Privacy Boundary Enforced:</strong> Because Stage 0 PII local stripping
            is active, full merged <code>.csv</code> and <code>.xlsx</code> downloads are built{" "}
            <strong>100% locally in your browser</strong>, reuniting coded columns with your
            original local PII columns without transmitting PII over the network. For SPSS (
            <code>.sav</code>), only stripped <code>CASE_ID</code> + coded output columns are sent
            so you can join safely by <code>CASE_ID</code> inside SPSS.
          </div>
        )}

        <div className="mt-5 flex flex-wrap gap-3">
          <button
            type="button"
            disabled={!hasCodedData || isExportingData !== null}
            onClick={() => void handleExportCsv()}
            className="rounded-lg bg-indigo-700 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-800 disabled:opacity-50"
          >
            {isExportingData === "csv"
              ? "Preparing CSV…"
              : isPiiLocalStrip
                ? "Download Full Merged CSV (Local Browser Merge)"
                : "Download Coded CSV (.csv)"}
          </button>

          <button
            type="button"
            disabled={!hasCodedData || isExportingData !== null}
            onClick={() => void handleExportXlsx()}
            className="rounded-lg bg-emerald-700 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
          >
            {isExportingData === "xlsx"
              ? "Preparing Excel…"
              : isPiiLocalStrip
                ? "Download Full Merged Excel (.xlsx — Local Browser Merge)"
                : "Download Coded Excel (.xlsx)"}
          </button>

          <button
            type="button"
            disabled={!hasCodedData || isExportingData !== null || !activeInviteCode}
            onClick={() => void handleExportSav()}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-900 hover:bg-slate-50 disabled:opacity-50"
          >
            {isExportingData === "sav"
              ? "Generating SPSS…"
              : isPiiLocalStrip
                ? "Download Stripped Coded SPSS (.sav) — join by CASE_ID in SPSS so local PII never leaves your browser"
                : "Download Coded SPSS (.sav)"}
          </button>
        </div>

        {!hasCodedData && (
          <p className="mt-3 text-xs text-amber-800">
            Run Stage 3 full-dataset batch coding in this session to enable dataset file downloads.
            Word Appendix (.docx) and Audit JSON (.json) exports remain available at any time.
          </p>
        )}

        {exportError && (
          <div role="alert" className="mt-4 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
            {exportError}
          </div>
        )}

        {spssMapping && (
          <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
            <p className="font-semibold text-slate-800">SPSS Variable Name Mapping:</p>
            <ul className="mt-1.5 grid grid-cols-1 gap-1 sm:grid-cols-2">
              {Object.entries(spssMapping).map(([orig, spssName]) => (
                <li key={orig} className="font-mono text-[11px] text-slate-700">
                  {orig} → <strong>{spssName}</strong>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      {/* Provenance Overview */}
      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h3 className="font-serif text-lg font-bold text-slate-900">Study Provenance Summary</h3>
        <dl className="mt-4 grid grid-cols-1 gap-4 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="font-semibold uppercase text-slate-500">Active Frozen Protocol</dt>
            <dd className="mt-1 font-medium text-slate-900">
              {activeVersion
                ? `${activeVersion.version_id} (${activeVersion.snapshot_hash.slice(0, 12)}…)`
                : "None frozen"}
            </dd>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="font-semibold uppercase text-slate-500">Latest Calibration Alpha</dt>
            <dd className="mt-1 font-medium text-slate-900">
              {latestCal
                ? `${
                    latestCal.primary_alpha !== null ? latestCal.primary_alpha.toFixed(3) : "Undefined"
                  } (${latestCal.decision_band})`
                : "Not calibrated yet"}
            </dd>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="font-semibold uppercase text-slate-500">Latest Batch Run</dt>
            <dd className="mt-1 font-medium text-slate-900">
              {latestBatch
                ? `${latestBatch.coded_ok_rows.toLocaleString()} / ${latestBatch.total_rows.toLocaleString()} coded (${latestBatch.ai_error_rows} errors)`
                : "Not finalized yet"}
            </dd>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="font-semibold uppercase text-slate-500">Audit Entries</dt>
            <dd className="mt-1 font-medium text-slate-900">
              {project.decision_log.length} decisions · {project.stage1_transcript.length} co-design
              turns
            </dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
