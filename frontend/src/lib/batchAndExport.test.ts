import ExcelJS from "exceljs";
import { describe, expect, it } from "vitest";
import {
  loadBatchCheckpoint,
  purgeBatchCheckpoint,
  saveBatchCheckpoint,
  type BatchCaseCodedResult,
} from "./batchCheckpointDb";
import { parseCsvTextLocally, stripDatasetLocally } from "./piiStripper";
import {
  buildLocalMergedCsvString,
  buildLocalMergedXlsxBuffer,
  buildStrippedSpssRows,
} from "./stage4Export";

describe("Stage 3 batchCheckpointDb", () => {
  it("saves, recovers, and purges checkpoints keyed by (project_id, protocol_version_id)", async () => {
    const resultRow: BatchCaseCodedResult = {
      case_id: "CASE_0001",
      assigned_codes: ["ECON"],
      assigned_labels: ["Economic Frame"],
      protocol_version_id: "v1",
      model_name: "gemini-3.8-flash",
      ai_error: null,
      skipped_blank: false,
      coding_source: "ai",
    };

    await saveBatchCheckpoint({
      key: "proj_cp::v1",
      project_id: "proj_cp",
      protocol_version_id: "v1",
      started_at_utc: "2026-12-23T12:00:00.000Z",
      updated_at_utc: "2026-12-23T12:01:00.000Z",
      text_column: "response_text",
      context_columns: [],
      calibration_merge_policy: "uniform_ai",
      results_by_case_id: { CASE_0001: resultRow },
    });

    const loaded = await loadBatchCheckpoint("proj_cp", "v1");
    expect(loaded).not.toBeNull();
    expect(loaded?.results_by_case_id.CASE_0001?.assigned_codes).toEqual(["ECON"]);

    // Different protocol version does not collide
    const otherVersion = await loadBatchCheckpoint("proj_cp", "v2");
    expect(otherVersion).toBeNull();

    await purgeBatchCheckpoint("proj_cp", "v1");
    expect(await loadBatchCheckpoint("proj_cp", "v1")).toBeNull();
  });
});

describe("Stage 4 local PII merge & stripped SPSS export safety", () => {
  it("merges PII locally for CSV/XLSX while strictly excluding PII from server-bound SPSS rows", async () => {
    const rawCsv = [
      "full_name,email,response_text",
      "Alice Researcher,alice@example.org,Taxes will increase household costs.",
      "Bob Participant,bob@example.org,Carbon emissions threaten coastal habitats.",
    ].join("\n");

    const localDataset = parseCsvTextLocally(rawCsv, "participants.csv");
    const stripped = stripDatasetLocally(localDataset, "response_text", []);
    const id1 = stripped.rows[0]!.case_id;
    const id2 = stripped.rows[1]!.case_id;

    const codedResults: Record<string, BatchCaseCodedResult> = {
      [id1]: {
        case_id: id1,
        assigned_codes: ["ECON"],
        assigned_labels: ["Economic Frame"],
        protocol_version_id: "v1",
        model_name: "gemini-3.8-flash",
        ai_error: null,
        skipped_blank: false,
        coding_source: "ai",
      },
      [id2]: {
        case_id: id2,
        assigned_codes: ["ENV"],
        assigned_labels: ["Environmental Frame"],
        protocol_version_id: "v1",
        model_name: "gemini-3.8-flash",
        ai_error: null,
        skipped_blank: false,
        coding_source: "ai",
      },
    };

    // 1. Local browser CSV reunites PII columns cleanly
    const csv = buildLocalMergedCsvString(localDataset, codedResults);
    expect(csv).toContain("Alice Researcher");
    expect(csv).toContain("alice@example.org");
    expect(csv).toContain("ECON");
    expect(csv).toContain("ENV");

    // 2. Local browser XLSX reunites PII columns cleanly via ExcelJS
    const xlsxBuf = await buildLocalMergedXlsxBuffer(localDataset, codedResults);
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(xlsxBuf);
    const sheet = wb.getWorksheet("coded_data");
    expect(sheet).toBeDefined();
    expect(sheet?.rowCount).toBe(3);

    // 3. Stripped SPSS (.sav) payload NEVER contains email, full_name, or response_text!
    const spssRows = buildStrippedSpssRows(stripped, codedResults);
    expect(spssRows).toHaveLength(2);
    for (const row of spssRows) {
      expect(Object.keys(row)).toEqual([
        "CASE_ID",
        "AI_Code",
        "AI_Code_Label",
        "AI_Protocol_Version",
        "AI_Model",
        "AI_Error",
      ]);
      const serialized = JSON.stringify(row);
      expect(serialized).not.toContain("alice@example.org");
      expect(serialized).not.toContain("Alice Researcher");
      expect(serialized).not.toContain("Taxes will increase");
    }
  });
});
