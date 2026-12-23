import Papa from "papaparse";
import type { BatchCaseCodedResult } from "./batchCheckpointDb";
import {
  mergeCodedResultsLocally,
  type CodedResultRow,
  type ParsedLocalDataset,
  type StrippedDatasetPayload,
} from "./piiStripper";

/**
 * Convert Stage 3 per-case coding results into standardized export output columns.
 */
export function buildCodedRowsMap(
  resultsByCaseId: Record<string, BatchCaseCodedResult>
): Record<string, CodedResultRow> {
  const out: Record<string, CodedResultRow> = {};
  for (const [caseId, item] of Object.entries(resultsByCaseId)) {
    out[caseId] = {
      case_id: caseId,
      AI_Code: item.assigned_codes.join("; "),
      AI_Code_Label: item.assigned_labels.join("; "),
      AI_Protocol_Version: item.protocol_version_id,
      AI_Model:
        item.coding_source === "human_calibration_retained"
          ? `${item.model_name} (Human Calibration Retained)`
          : item.model_name,
      AI_Error: item.ai_error ?? "",
    };
  }
  return out;
}

/**
 * Build 100% browser-local UTF-8 BOM CSV bytes merging coded outputs back onto the original
 * local dataset (reuniting local PII columns strictly inside the researcher's browser).
 */
export function buildLocalMergedCsvString(
  localDataset: ParsedLocalDataset,
  resultsByCaseId: Record<string, BatchCaseCodedResult>
): string {
  const codedMap = buildCodedRowsMap(resultsByCaseId);
  const mergedRows = mergeCodedResultsLocally(localDataset, codedMap);
  return "\ufeff" + Papa.unparse(mergedRows);
}

/**
 * Build 100% browser-local Excel (.xlsx) ArrayBuffer via ExcelJS without transmitting local PII.
 */
export async function buildLocalMergedXlsxBuffer(
  localDataset: ParsedLocalDataset,
  resultsByCaseId: Record<string, BatchCaseCodedResult>
): Promise<ArrayBuffer> {
  const ExcelJS = (await import("exceljs")).default;
  const codedMap = buildCodedRowsMap(resultsByCaseId);
  const mergedRows = mergeCodedResultsLocally(localDataset, codedMap);

  const workbook = new ExcelJS.Workbook();
  const sheet = workbook.addWorksheet("coded_data");
  const headers = mergedRows.length > 0 ? Object.keys(mergedRows[0]) : ["CASE_ID"];
  sheet.addRow(headers);
  for (const row of mergedRows) {
    sheet.addRow(headers.map((col) => row[col] ?? ""));
  }
  return await workbook.xlsx.writeBuffer();
}

/**
 * Build strictly STRIPPED rows (CASE_ID + coded outputs ONLY — ZERO original or PII columns!)
 * for SPSS (.sav) server generation when Stage 0 pii_handling_mode === 'pii_local_strip'.
 */
export function buildStrippedSpssRows(
  strippedPayload: StrippedDatasetPayload,
  resultsByCaseId: Record<string, BatchCaseCodedResult>
): Array<Record<string, string>> {
  const codedMap = buildCodedRowsMap(resultsByCaseId);
  return strippedPayload.rows.map((row) => {
    const coded = codedMap[row.case_id];
    return {
      CASE_ID: row.case_id,
      AI_Code: coded?.AI_Code ?? "",
      AI_Code_Label: coded?.AI_Code_Label ?? "",
      AI_Protocol_Version: coded?.AI_Protocol_Version ?? "",
      AI_Model: coded?.AI_Model ?? "",
      AI_Error: coded?.AI_Error ?? "",
    };
  });
}

/**
 * Build full merged rows for server export ONLY when Stage 0 pii_handling_mode === 'no_pii_direct_upload'.
 */
export function buildDirectUploadMergedRows(
  localDataset: ParsedLocalDataset | null,
  strippedPayload: StrippedDatasetPayload | null,
  resultsByCaseId: Record<string, BatchCaseCodedResult>
): Array<Record<string, string>> {
  if (localDataset) {
    return mergeCodedResultsLocally(localDataset, buildCodedRowsMap(resultsByCaseId));
  }
  if (strippedPayload) {
    const codedMap = buildCodedRowsMap(resultsByCaseId);
    return strippedPayload.rows.map((row) => {
      const coded = codedMap[row.case_id];
      return {
        CASE_ID: row.case_id,
        [strippedPayload.textColumnName]: row.text,
        ...row.context,
        AI_Code: coded?.AI_Code ?? "",
        AI_Code_Label: coded?.AI_Code_Label ?? "",
        AI_Protocol_Version: coded?.AI_Protocol_Version ?? "",
        AI_Model: coded?.AI_Model ?? "",
        AI_Error: coded?.AI_Error ?? "",
      };
    });
  }
  return [];
}
