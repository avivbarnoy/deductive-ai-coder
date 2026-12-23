import ExcelJS from "exceljs";
import { describe, expect, it } from "vitest";
import {
  clearLocalDataset,
  generateCaseId,
  looksLikeIdentifierColumn,
  mergeCodedResultsLocally,
  parseCsvTextLocally,
  parseLocalFile,
  parseXlsxBufferLocally,
  scanInlinePiiPatterns,
  stripDatasetLocally,
} from "./piiStripper";

describe("piiStripper — strictly local browser PII stripping and merging", () => {
  it("parses CSV locally, flags identifier columns, and strips unselected PII columns completely", () => {
    const csv = [
      "full_name,email,student_id,cohort,response_text",
      '"Alice Jansen",alice.jansen@uni.nl,S99441122,Wave1,"Public transit needs better evening coverage."',
      '"Bob de Vries",bob.devries@uni.nl,S88332211,Wave2,"Energy subsidies should prioritize low-income households."',
    ].join("\n");

    const dataset = parseCsvTextLocally(csv, "survey_raw.csv");

    expect(dataset.filenameStem).toBe("survey_raw");
    expect(dataset.fileFormat).toBe("csv");
    expect(dataset.caseIds).toEqual(["CASE_0001", "CASE_0002"]);
    expect(dataset.recommendedTextColumn).toBe("response_text");
    expect(dataset.identifierWarningColumns).toEqual(
      expect.arrayContaining(["full_name", "email", "student_id"])
    );
    expect(dataset.identifierWarningColumns).not.toContain("response_text");
    expect(dataset.identifierWarningColumns).not.toContain("cohort");

    const stripped = stripDatasetLocally(dataset, "response_text", ["cohort"]);

    expect(stripped.totalRows).toBe(2);
    expect(stripped.textColumnName).toBe("response_text");
    expect(stripped.contextColumnNames).toEqual(["cohort"]);
    expect(stripped.rows[0]).toEqual({
      case_id: "CASE_0001",
      text: "Public transit needs better evening coverage.",
      context: { cohort: "Wave1" },
    });

    // Prove unselected PII columns and values are completely absent from the stripped payload
    const serialized = JSON.stringify(stripped);
    for (const forbidden of [
      "full_name",
      "email",
      "student_id",
      "Alice Jansen",
      "alice.jansen@uni.nl",
      "S99441122",
      "Bob de Vries",
      "bob.devries@uni.nl",
      "S88332211",
    ]) {
      expect(serialized).not.toContain(forbidden);
    }
  });

  it("parses real in-memory .xlsx files locally and strips unselected PII columns", async () => {
    const workbook = new ExcelJS.Workbook();
    const sheet = workbook.addWorksheet("Responses");
    sheet.addRow(["full_name", "email", "student_id", "region", "open_ended"]);
    sheet.addRow([
      "Clara Bakker",
      "clara@example.org",
      "12345678",
      "Rotterdam",
      "We need clearer municipal communication on flood planning.",
    ]);
    sheet.addRow([
      "Daan Visser",
      "daan@example.org",
      "87654321",
      "Utrecht",
      "Cycling infrastructure makes commuting safer and cheaper.",
    ]);

    const rawBuffer = await workbook.xlsx.writeBuffer();
    const dataset = await parseXlsxBufferLocally(rawBuffer as ArrayBuffer, "pilot_export.xlsx");

    expect(dataset.fileFormat).toBe("xlsx");
    expect(dataset.filenameStem).toBe("pilot_export");
    expect(dataset.caseIds).toEqual(["CASE_0001", "CASE_0002"]);
    expect(dataset.recommendedTextColumn).toBe("open_ended");
    expect(dataset.identifierWarningColumns).toEqual(
      expect.arrayContaining(["full_name", "email", "student_id"])
    );

    const stripped = stripDatasetLocally(dataset, "open_ended", ["region"]);
    expect(stripped.rows).toHaveLength(2);
    expect(stripped.rows[1].case_id).toBe("CASE_0002");
    expect(stripped.rows[1].context).toEqual({ region: "Utrecht" });

    const serialized = JSON.stringify(stripped);
    for (const forbidden of [
      "full_name",
      "email",
      "student_id",
      "Clara Bakker",
      "clara@example.org",
      "12345678",
      "Daan Visser",
      "daan@example.org",
      "87654321",
    ]) {
      expect(serialized).not.toContain(forbidden);
    }
  });

  it("unwraps ExcelJS rich-text hyperlinks, uncached formulas, and error objects without [object Object]", async () => {
    const workbook = new ExcelJS.Workbook();
    const sheet = workbook.addWorksheet("ComplexCells");
    sheet.addRow(["link_col", "uncached_formula", "error_formula", "cached_formula", "response_text"]);

    const row = sheet.addRow(["", "", "", "", "Clean participant statement."]);
    row.getCell(1).value = {
      text: {
        richText: [{ text: "Visit " }, { text: "portal" }],
      },
      hyperlink: "https://example.org",
    } as unknown as ExcelJS.CellValue;
    row.getCell(2).value = { formula: "1+1" };
    row.getCell(3).value = { formula: "1/0", result: { error: "#DIV/0!" } };
    row.getCell(4).value = { formula: "2+2", result: 4 };

    const rawBuffer = await workbook.xlsx.writeBuffer();
    const dataset = await parseXlsxBufferLocally(rawBuffer as ArrayBuffer, "complex_cells.xlsx");

    expect(dataset.rows).toHaveLength(1);
    expect(dataset.rows[0].link_col).toBe("Visit portal");
    expect(dataset.rows[0].uncached_formula).toBe("");
    expect(dataset.rows[0].error_formula).toBe("");
    expect(dataset.rows[0].cached_formula).toBe("4");
    expect(JSON.stringify(dataset.rows)).not.toContain("[object Object]");
  });

  it("scans inline PII patterns accurately without flagging year ranges or score lists as phones", () => {
    const rows = [
      { case_id: "CASE_0001", text: "Clean policy opinion submitted on 2026-12-23 with 35 codes." },
      { case_id: "CASE_0002", text: "Contact me at researcher.test@example.edu for follow-up." },
      { case_id: "CASE_0003", text: "Call my office on +31 6 12345678 regarding the survey." },
      { case_id: "CASE_0004", text: "I posted this yesterday as @urban_planner on the forum." },
      { case_id: "CASE_0005", text: "My registration dossier number is 908172635." },
      {
        case_id: "CASE_0006",
        text: "Reach @policy_lead via lead@agency.gov or (555) 234-5678 about ID 44556677.",
      },
      { case_id: "CASE_0007", text: "Trends between 2019-2021 showed scores were 10 20 30 40." },
      { case_id: "CASE_0008", text: "Alternative local phone 06-12345678 or US +1-202-555-0143." },
    ];

    const report = scanInlinePiiPatterns(rows);

    expect(report.totalFlaggedRows).toBe(6);
    expect(report.countsByType).toEqual({
      email: 2,
      phone: 3,
      social_handle: 2,
      long_numeric_id: 2,
    });
    expect(report.sampleRowIds).toEqual([
      "CASE_0002",
      "CASE_0003",
      "CASE_0004",
      "CASE_0005",
      "CASE_0006",
      "CASE_0008",
    ]);
    // Confirm year range ("2019-2021") and short space-separated scores ("10 20 30 40") are not flagged
    expect(report.flaggedRows.find((r) => r.caseId === "CASE_0007")).toBeUndefined();
    // Confirm "+31 6 12345678" is flagged under phone
    expect(report.flaggedRows.find((r) => r.caseId === "CASE_0003")?.types).toContain("phone");
    // Verify email was not double-counted as a @handle on CASE_0002
    const row2 = report.flaggedRows.find((r) => r.caseId === "CASE_0002");
    expect(row2?.types).toEqual(["email"]);
  });

  it("reunites coded outputs with all original researcher columns locally and purges memory", () => {
    const csv = [
      "full_name,email,student_id,response_text",
      '"Eva Smit",eva@uni.nl,S1001,"Support solar incentives."',
      '"Finn Kok",finn@uni.nl,S1002,"Worried about grid congestion."',
    ].join("\n");

    const dataset = parseCsvTextLocally(csv, "cohort.csv");

    const merged = mergeCodedResultsLocally(dataset, {
      CASE_0001: {
        AI_Code: "ENV_SUP",
        AI_Code_Label: "Environmental Support",
        AI_Protocol_Version: "v1",
        AI_Model: "gemini-3.8-flash",
        AI_Error: "",
      },
      CASE_0002: {
        AI_Code: "INFRA_CONC",
        AI_Code_Label: "Infrastructure Concern",
        AI_Protocol_Version: "v1",
        AI_Model: "gemini-3.8-flash",
        AI_Error: "",
      },
    });

    expect(merged).toHaveLength(2);
    expect(merged[0]).toEqual({
      CASE_ID: "CASE_0001",
      full_name: "Eva Smit",
      email: "eva@uni.nl",
      student_id: "S1001",
      response_text: "Support solar incentives.",
      AI_Code: "ENV_SUP",
      AI_Code_Label: "Environmental Support",
      AI_Protocol_Version: "v1",
      AI_Model: "gemini-3.8-flash",
      AI_Error: "",
    });
    expect(merged[1].full_name).toBe("Finn Kok");
    expect(merged[1].AI_Code).toBe("INFRA_CONC");

    // clearLocalDataset purges original rows and identifiers from memory in place
    const cleared = clearLocalDataset(dataset);
    expect(cleared).toBeNull();
    expect(dataset.rows).toHaveLength(0);
    expect(dataset.caseIds).toHaveLength(0);
    expect(dataset.columns).toHaveLength(0);
    expect(dataset.identifierWarningColumns).toHaveLength(0);
  });

  it("preserves preexisting CASE_ID and AI_Code columns untouched using DAC_ prefixed output columns", () => {
    const csv = [
      "CASE_ID,AI_Code,response_text",
      'ORIG-101,HUMAN_GOLD_1,"Support transit investment."',
      'ORIG-102,HUMAN_GOLD_2,"Concerned about road tolls."',
    ].join("\n");

    const dataset = parseCsvTextLocally(csv, "preexisting_cols.csv");
    const merged = mergeCodedResultsLocally(dataset, {
      CASE_0001: {
        AI_Code: "TRANSIT",
        AI_Code_Label: "Transit Support",
        AI_Protocol_Version: "v1",
        AI_Model: "gemini-3.8-flash",
        AI_Error: "",
      },
      CASE_0002: {
        AI_Code: "COST",
        AI_Code_Label: "Cost Concern",
        AI_Protocol_Version: "v1",
        AI_Model: "gemini-3.8-flash",
        AI_Error: "",
      },
    });

    expect(merged[0]).toEqual({
      CASE_ID: "ORIG-101",
      AI_Code: "HUMAN_GOLD_1",
      response_text: "Support transit investment.",
      DAC_CASE_ID: "CASE_0001",
      DAC_AI_Code: "TRANSIT",
      AI_Code_Label: "Transit Support",
      AI_Protocol_Version: "v1",
      AI_Model: "gemini-3.8-flash",
      AI_Error: "",
    });
    expect(merged[1].CASE_ID).toBe("ORIG-102");
    expect(merged[1].AI_Code).toBe("HUMAN_GOLD_2");
    expect(merged[1].DAC_CASE_ID).toBe("CASE_0002");
    expect(merged[1].DAC_AI_Code).toBe("COST");

    // Also verifies incremental DAC_2_ fallback if DAC_AI_Code already exists
    const nestedCsv = [
      "case_id,AI_Code,DAC_AI_Code,response_text",
      'ORIG-1,OLD_1,PREV_DAC,"Excerpt one"',
    ].join("\n");
    const nestedDataset = parseCsvTextLocally(nestedCsv, "nested_collision.csv");
    const nestedMerged = mergeCodedResultsLocally(nestedDataset, {
      CASE_0001: { AI_Code: "NEW_CODE" },
    });
    expect(nestedMerged[0].case_id).toBe("ORIG-1");
    expect(nestedMerged[0].AI_Code).toBe("OLD_1");
    expect(nestedMerged[0].DAC_AI_Code).toBe("PREV_DAC");
    expect(nestedMerged[0].DAC_CASE_ID).toBe("CASE_0001");
    expect(nestedMerged[0].DAC_2_AI_Code).toBe("NEW_CODE");
  });

  it("guides SPSS .sav users to export locally and validates helper heuristics", async () => {
    const fakeSavFile = new File(["sav-bytes"], "survey.sav", {
      type: "application/octet-stream",
    });
    await expect(parseLocalFile(fakeSavFile)).rejects.toThrow(/SPSS/i);

    expect(generateCaseId(0, 10)).toBe("CASE_0001");
    expect(generateCaseId(99, 100)).toBe("CASE_0100");
    expect(looksLikeIdentifierColumn("student_id")).toBe(true);
    expect(looksLikeIdentifierColumn("response_text")).toBe(false);
  });
});
