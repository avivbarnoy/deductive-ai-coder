import type ExcelJS from "exceljs";
import Papa from "papaparse";

export type LocalFileFormat = "csv" | "xlsx" | "pasted";
export type InlinePiiPatternType = "email" | "phone" | "social_handle" | "long_numeric_id";

export interface ParsedLocalDataset {
  filename: string;
  filenameStem: string;
  fileFormat: LocalFileFormat;
  columns: string[];
  rows: Record<string, string>[];
  caseIds: string[];
  identifierWarningColumns: string[];
  recommendedTextColumn: string | null;
}

export interface StrippedCaseRow {
  case_id: string;
  text: string;
  context: Record<string, string>;
}

export interface StrippedDatasetPayload {
  filenameStem: string;
  fileFormat: LocalFileFormat;
  totalRows: number;
  textColumnName: string;
  contextColumnNames: string[];
  rows: StrippedCaseRow[];
}

export interface InlinePiiRowFlag {
  caseId: string;
  types: InlinePiiPatternType[];
}

export interface InlinePiiMatchSummary {
  totalFlaggedRows: number;
  countsByType: Record<InlinePiiPatternType, number>;
  sampleRowIds: string[];
  flaggedRows: InlinePiiRowFlag[];
}

export interface CodedResultRow {
  case_id: string;
  AI_Code: string;
  AI_Code_Label: string;
  AI_Protocol_Version: string;
  AI_Model: string;
  AI_Error: string;
}

const IDENTIFIER_SINGLE_TOKENS = new Set([
  "name",
  "fullname",
  "firstname",
  "lastname",
  "surname",
  "middlename",
  "email",
  "phone",
  "telephone",
  "mobile",
  "cell",
  "cellphone",
  "ssn",
  "bsn",
  "passport",
  "address",
  "street",
  "postcode",
  "zipcode",
  "dob",
  "birthdate",
  "birthday",
  "username",
  "userid",
  "studentid",
  "employeeid",
  "patientid",
  "participantid",
  "respondentid",
  "nationalid",
  "taxid",
  "mrn",
  "orcid",
  "handle",
  "ip",
  "ipaddress",
  "linkedin",
  "instagram",
  "signature",
]);

const IDENTIFIER_TOKEN_PAIRS: ReadonlyArray<[string, string]> = [
  ["first", "name"],
  ["last", "name"],
  ["full", "name"],
  ["middle", "name"],
  ["given", "name"],
  ["family", "name"],
  ["participant", "name"],
  ["respondent", "name"],
  ["student", "name"],
  ["author", "name"],
  ["user", "name"],
  ["e", "mail"],
  ["email", "address"],
  ["phone", "number"],
  ["mobile", "number"],
  ["contact", "number"],
  ["student", "id"],
  ["employee", "id"],
  ["patient", "id"],
  ["participant", "id"],
  ["respondent", "id"],
  ["user", "id"],
  ["member", "id"],
  ["customer", "id"],
  ["national", "id"],
  ["tax", "id"],
  ["social", "security"],
  ["date", "birth"],
  ["birth", "date"],
  ["ip", "address"],
  ["street", "address"],
  ["home", "address"],
  ["postal", "code"],
  ["zip", "code"],
  ["twitter", "handle"],
  ["social", "handle"],
];

const NON_PERSONAL_NAME_PREFIXES = new Set([
  "project",
  "file",
  "dataset",
  "column",
  "sheet",
  "code",
  "study",
  "model",
  "category",
  "topic",
  "brand",
  "company",
  "organization",
  "org",
  "country",
  "city",
  "platform",
  "source",
  "channel",
]);

const PERSONAL_NAME_PREFIXES = new Set([
  "first",
  "last",
  "full",
  "middle",
  "given",
  "family",
  "participant",
  "respondent",
  "student",
  "user",
  "author",
  "person",
]);

const TEXT_COLUMN_KEYWORDS = [
  "response_text",
  "open_ended",
  "open_text",
  "response",
  "verbatim",
  "verbatims",
  "comment",
  "comments",
  "excerpt",
  "transcript",
  "statement",
  "utterance",
  "post_text",
  "tweet_text",
  "post",
  "tweet",
  "message",
  "feedback",
  "answer",
  "essay",
  "narrative",
  "quote",
  "speech",
  "review",
  "abstract",
  "article",
  "body",
  "content",
  "description",
  "text",
];

const EMAIL_PATTERN = /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g;
const SOCIAL_HANDLE_PATTERN = /(?:^|[\s([{"',;:])@[A-Za-z0-9_]{2,30}\b/;
const LONG_NUMERIC_ID_PATTERN = /(?<!\d)\d{8,}(?!\d)/;
const ISO_OR_SLASH_DATE_PATTERN = /\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4})\b/g;
const YEAR_RANGE_PATTERN = /^\d{4}\s*-\s*\d{4}$/;
const PHONE_STRUCTURE_PATTERNS: ReadonlyArray<RegExp> = [
  // International with leading '+': e.g., +31 6 12345678, +31 6 1234 5678, +1-202-555-0143
  /(?<!\w)\+\d{1,3}(?:[\s.-]?\(?\d{1,4}\)?)(?:[\s.-]?\d{2,10}){1,4}(?!\d)/g,
  // Parenthesized area code: e.g., (555) 234-5678, (020) 1234 5678
  /(?<!\d)\(\d{2,5}\)[\s.-]?\d{3,4}[\s.-]?\d{3,4}(?:[\s.-]?\d{1,4})?(?!\d)/g,
  // Leading-zero national format: e.g., 06-12345678, 06 1234 5678, 020-7946-0958
  /(?<!\d)0\d{1,4}[\s.-]\d{3,10}(?:[\s.-]\d{2,4})?(?!\d)/g,
  // Standard 3-3-4 dashed or dotted format: e.g., 555-234-5678, 555.234.5678
  /(?<!\d)\d{3}[-.]\d{3}[-.]\d{4}(?!\d)/g,
];

function tokenizeColumnName(columnName: string): string[] {
  const spaced = columnName
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2");
  const matches = spaced.match(/[A-Za-z0-9]+/g);
  return matches ? matches.map((tok) => tok.toLowerCase()) : [];
}

export function generateCaseId(index: number, totalCount?: number): string {
  const width = Math.max(4, String(totalCount ?? index + 1).length);
  return `CASE_${String(index + 1).padStart(width, "0")}`;
}

export function getFilenameStem(filename: string): string {
  const base = filename.split(/[/\\]/).pop() ?? filename;
  const lastDot = base.lastIndexOf(".");
  const stem = lastDot > 0 ? base.slice(0, lastDot) : base;
  return stem.trim() || "dataset";
}

export function looksLikeIdentifierColumn(columnName: string): boolean {
  const tokens = tokenizeColumnName(columnName);
  if (tokens.length === 0) {
    return false;
  }

  const tokenSet = new Set(tokens);
  const joined = tokens.join("");

  if (IDENTIFIER_SINGLE_TOKENS.has(joined)) {
    return true;
  }

  for (const tok of tokens) {
    if (IDENTIFIER_SINGLE_TOKENS.has(tok)) {
      if (
        tok === "name" &&
        tokens.length > 1 &&
        tokens[tokens.length - 1] === "name" &&
        NON_PERSONAL_NAME_PREFIXES.has(tokens[0]) &&
        !tokens.some((t) => PERSONAL_NAME_PREFIXES.has(t))
      ) {
        continue;
      }
      return true;
    }
  }

  for (const [first, second] of IDENTIFIER_TOKEN_PAIRS) {
    if (tokenSet.has(first) && tokenSet.has(second)) {
      return true;
    }
  }

  return false;
}

export function preferredTextColumn(
  columns: string[],
  rows?: ReadonlyArray<Record<string, string>>
): string | null {
  if (columns.length === 0) {
    return null;
  }

  const nonIdCols = columns.filter((col) => !looksLikeIdentifierColumn(col));
  const candidates = nonIdCols.length > 0 ? nonIdCols : columns;

  let bestKeywordCol: string | null = null;
  let bestKeywordRank = Number.POSITIVE_INFINITY;
  for (const col of candidates) {
    const tokens = tokenizeColumnName(col);
    const normalized = tokens.join("_");
    const tokenSet = new Set(tokens);
    for (let rank = 0; rank < TEXT_COLUMN_KEYWORDS.length; rank += 1) {
      const kw = TEXT_COLUMN_KEYWORDS[rank];
      if (normalized === kw || tokenSet.has(kw) || (kw.includes("_") && normalized.includes(kw))) {
        if (rank < bestKeywordRank) {
          bestKeywordRank = rank;
          bestKeywordCol = col;
        }
        break;
      }
    }
  }
  if (bestKeywordCol !== null) {
    return bestKeywordCol;
  }

  if (rows && rows.length > 0) {
    let bestLenCol: string | null = null;
    let bestAvgLen = -1;
    const sampleRows = rows.slice(0, 200);
    for (const col of candidates) {
      let totalLen = 0;
      let count = 0;
      for (const row of sampleRows) {
        const val = (row[col] ?? "").trim();
        if (val.length > 0) {
          totalLen += val.length;
          count += 1;
        }
      }
      if (count > 0) {
        const avg = totalLen / count;
        if (avg > bestAvgLen) {
          bestAvgLen = avg;
          bestLenCol = col;
        }
      }
    }
    if (bestLenCol !== null) {
      return bestLenCol;
    }
  }

  return candidates[0];
}

function makeUniqueHeaders(rawHeaders: string[]): string[] {
  const seen = new Map<string, number>();
  return rawHeaders.map((raw, idx) => {
    const base = raw.trim() || `Column_${idx + 1}`;
    const count = seen.get(base) ?? 0;
    seen.set(base, count + 1);
    return count === 0 ? base : `${base}_${count + 1}`;
  });
}

function buildParsedDataset(
  filename: string,
  fileFormat: LocalFileFormat,
  columns: string[],
  rows: Record<string, string>[]
): ParsedLocalDataset {
  const caseIds = rows.map((_, idx) => generateCaseId(idx, rows.length));
  const identifierWarningColumns = columns.filter((col) => looksLikeIdentifierColumn(col));
  const recommendedTextColumn = preferredTextColumn(columns, rows);

  return {
    filename,
    filenameStem: getFilenameStem(filename),
    fileFormat,
    columns,
    rows,
    caseIds,
    identifierWarningColumns,
    recommendedTextColumn,
  };
}

export function parseCsvTextLocally(csvText: string, filename = "dataset.csv"): ParsedLocalDataset {
  const cleanedText = csvText.replace(/^\uFEFF/, "");
  if (!cleanedText.trim()) {
    throw new Error("The selected CSV file is empty.");
  }

  const parsed = Papa.parse<string[]>(cleanedText, {
    header: false,
    skipEmptyLines: "greedy",
  });

  if (parsed.errors.length > 0 && parsed.data.length === 0) {
    throw new Error(`Could not parse CSV file: ${parsed.errors[0].message}`);
  }

  const matrix = parsed.data.filter(
    (row) => Array.isArray(row) && row.some((cell) => String(cell ?? "").trim().length > 0)
  );
  if (matrix.length < 2) {
    throw new Error("CSV file must contain a header row and at least one data row.");
  }

  const columns = makeUniqueHeaders(matrix[0].map((cell) => String(cell ?? "")));
  const rows: Record<string, string>[] = matrix.slice(1).map((rawRow) => {
    const record: Record<string, string> = {};
    for (let c = 0; c < columns.length; c += 1) {
      record[columns[c]] = String(rawRow[c] ?? "");
    }
    return record;
  });

  return buildParsedDataset(filename, "csv", columns, rows);
}

function excelCellValueToString(value: unknown, depth = 0): string {
  if (value === null || value === undefined || depth > 8) {
    return "";
  }
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (value instanceof Date) {
    return value.toISOString();
  }
  if (typeof value === "object") {
    const obj = value as Record<string, unknown>;

    // Error cells (e.g. { error: "#REF!" }): normalize to empty string.
    if ("error" in obj) {
      return "";
    }

    // Rich text cells: { richText: Array<{ text?: unknown }> }.
    if ("richText" in obj && Array.isArray(obj.richText)) {
      return obj.richText
        .map((part) => {
          if (part && typeof part === "object" && "text" in part) {
            return excelCellValueToString((part as { text?: unknown }).text, depth + 1);
          }
          return excelCellValueToString(part, depth + 1);
        })
        .join("");
    }

    // Hyperlink cells: { hyperlink: string, text?: unknown } (including nested richText).
    if ("hyperlink" in obj) {
      if (obj.text !== undefined && obj.text !== null) {
        const unwrappedText = excelCellValueToString(obj.text, depth + 1);
        if (unwrappedText.length > 0) {
          return unwrappedText;
        }
      }
      return typeof obj.hyperlink === "string" ? obj.hyperlink : "";
    }

    // Formula cells: { formula: string, result?: unknown } / { sharedFormula: string, result?: unknown }.
    if ("formula" in obj || "sharedFormula" in obj) {
      if ("result" in obj && obj.result !== undefined && obj.result !== null) {
        return excelCellValueToString(obj.result, depth + 1);
      }
      return "";
    }

    // Unrecognized object shape: never fall through to "[object Object]".
    return "";
  }
  return "";
}

export async function parseXlsxBufferLocally(
  buffer: ArrayBuffer | Uint8Array,
  filename = "dataset.xlsx"
): Promise<ParsedLocalDataset> {
  const excelModule = await import("exceljs");
  const ExcelRuntime = (excelModule.default ?? excelModule) as typeof ExcelJS;
  const workbook = new ExcelRuntime.Workbook();
  const arrayBuffer =
    buffer instanceof Uint8Array
      ? buffer.buffer.slice(buffer.byteOffset, buffer.byteOffset + buffer.byteLength)
      : buffer;

  try {
    await workbook.xlsx.load(arrayBuffer as ArrayBuffer);
  } catch (error) {
    const reason = error instanceof Error ? error.message : "invalid workbook";
    throw new Error(`Could not parse Excel (.xlsx) file locally: ${reason}`);
  }

  const worksheet = workbook.worksheets[0];
  if (!worksheet || worksheet.rowCount < 2) {
    throw new Error("Excel workbook must contain a worksheet with a header row and at least one data row.");
  }

  const matrix: string[][] = [];
  let maxCols = 0;

  worksheet.eachRow({ includeEmpty: false }, (row) => {
    const rowValues: string[] = [];
    row.eachCell({ includeEmpty: true }, (cell, colNumber) => {
      rowValues[colNumber - 1] = excelCellValueToString(cell.value);
      if (colNumber > maxCols) {
        maxCols = colNumber;
      }
    });
    if (rowValues.some((cell) => (cell ?? "").trim().length > 0)) {
      matrix.push(rowValues);
    }
  });

  if (matrix.length < 2 || maxCols === 0) {
    throw new Error("Excel worksheet must contain a header row and at least one non-empty data row.");
  }

  const rawHeaders = Array.from({ length: maxCols }, (_, idx) => matrix[0][idx] ?? "");
  const columns = makeUniqueHeaders(rawHeaders);

  const rows: Record<string, string>[] = matrix.slice(1).map((rawRow) => {
    const record: Record<string, string> = {};
    for (let c = 0; c < columns.length; c += 1) {
      record[columns[c]] = rawRow[c] ?? "";
    }
    return record;
  });

  return buildParsedDataset(filename, "xlsx", columns, rows);
}

export async function parseLocalFile(file: File): Promise<ParsedLocalDataset> {
  const lowerName = file.name.toLowerCase();
  if (lowerName.endsWith(".sav")) {
    throw new Error(
      "SPSS .sav files cannot be stripped inside the browser. Export your dataset to .xlsx or .csv in SPSS first to strip PII locally."
    );
  }
  if (lowerName.endsWith(".csv")) {
    const text = await file.text();
    return parseCsvTextLocally(text, file.name);
  }
  if (lowerName.endsWith(".xlsx")) {
    const buffer = await file.arrayBuffer();
    return parseXlsxBufferLocally(buffer, file.name);
  }
  throw new Error(
    "Unsupported file format for local browser PII stripping. Please select a .csv or .xlsx file."
  );
}

export function parsePastedTextLocally(
  rawText: string,
  filenameStem = "pasted_responses"
): { dataset: ParsedLocalDataset; stripped: StrippedDatasetPayload } {
  const lines = rawText
    .replace(/\r\n/g, "\n")
    .replace(/\r/g, "\n")
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line.length > 0);

  if (lines.length === 0) {
    throw new Error("Please paste at least one non-empty response line.");
  }

  const columns = ["response_text"];
  const rows = lines.map((line) => ({ response_text: line }));
  const dataset = buildParsedDataset(`${filenameStem}.txt`, "pasted", columns, rows);
  const stripped = stripDatasetLocally(dataset, "response_text", []);
  return { dataset, stripped };
}

export function stripDatasetLocally(
  dataset: ParsedLocalDataset,
  textColumnName: string,
  contextColumnNames: string[] = []
): StrippedDatasetPayload {
  if (!dataset.columns.includes(textColumnName)) {
    throw new Error(`Selected text column '${textColumnName}' does not exist in the local dataset.`);
  }

  const cleanContextCols: string[] = [];
  const seen = new Set<string>();
  for (const col of contextColumnNames) {
    if (col === textColumnName || seen.has(col)) {
      continue;
    }
    if (!dataset.columns.includes(col)) {
      throw new Error(`Selected context column '${col}' does not exist in the local dataset.`);
    }
    seen.add(col);
    cleanContextCols.push(col);
  }

  const strippedRows: StrippedCaseRow[] = dataset.rows.map((originalRow, idx) => {
    const context: Record<string, string> = {};
    for (const ctxCol of cleanContextCols) {
      context[ctxCol] = String(originalRow[ctxCol] ?? "");
    }
    return {
      case_id: dataset.caseIds[idx] ?? generateCaseId(idx, dataset.rows.length),
      text: String(originalRow[textColumnName] ?? ""),
      context,
    };
  });

  return {
    filenameStem: dataset.filenameStem,
    fileFormat: dataset.fileFormat,
    totalRows: strippedRows.length,
    textColumnName,
    contextColumnNames: cleanContextCols,
    rows: strippedRows,
  };
}

function scanAndMaskPhoneNumbers(text: string): { hasPhone: boolean; maskedText: string } {
  const withoutDates = text.replace(ISO_OR_SLASH_DATE_PATTERN, " ");
  let hasPhone = false;
  let masked = withoutDates;

  for (const pattern of PHONE_STRUCTURE_PATTERNS) {
    pattern.lastIndex = 0;
    masked = masked.replace(pattern, (candidate) => {
      const trimmed = candidate.trim();
      if (YEAR_RANGE_PATTERN.test(trimmed)) {
        return candidate;
      }
      const digits = trimmed.replace(/\D/g, "");
      if (digits.length >= 9 && digits.length <= 15) {
        hasPhone = true;
        return " ";
      }
      return candidate;
    });
  }
  return { hasPhone, maskedText: masked };
}

export function scanInlinePiiPatterns(
  rows: ReadonlyArray<{ case_id: string; text: string }>
): InlinePiiMatchSummary {
  const countsByType: Record<InlinePiiPatternType, number> = {
    email: 0,
    phone: 0,
    social_handle: 0,
    long_numeric_id: 0,
  };
  const flaggedRows: InlinePiiRowFlag[] = [];

  for (const row of rows) {
    const text = row.text ?? "";
    if (!text) {
      continue;
    }

    const rowTypes: InlinePiiPatternType[] = [];

    EMAIL_PATTERN.lastIndex = 0;
    const hasEmail = EMAIL_PATTERN.test(text);
    if (hasEmail) {
      rowTypes.push("email");
      countsByType.email += 1;
    }

    const textWithoutEmails = hasEmail ? text.replace(EMAIL_PATTERN, " ") : text;

    const { hasPhone, maskedText: textWithoutPhones } = scanAndMaskPhoneNumbers(textWithoutEmails);
    if (hasPhone) {
      rowTypes.push("phone");
      countsByType.phone += 1;
    }

    if (SOCIAL_HANDLE_PATTERN.test(textWithoutEmails)) {
      rowTypes.push("social_handle");
      countsByType.social_handle += 1;
    }

    if (LONG_NUMERIC_ID_PATTERN.test(textWithoutPhones)) {
      rowTypes.push("long_numeric_id");
      countsByType.long_numeric_id += 1;
    }

    if (rowTypes.length > 0) {
      flaggedRows.push({ caseId: row.case_id, types: rowTypes });
    }
  }

  return {
    totalFlaggedRows: flaggedRows.length,
    countsByType,
    sampleRowIds: flaggedRows.slice(0, 10).map((item) => item.caseId),
    flaggedRows,
  };
}

function resolveOutputColumnName(baseName: string, usedLower: Set<string>): string {
  if (!usedLower.has(baseName.toLowerCase())) {
    usedLower.add(baseName.toLowerCase());
    return baseName;
  }
  let candidate = `DAC_${baseName}`;
  let counter = 2;
  while (usedLower.has(candidate.toLowerCase())) {
    candidate = `DAC_${counter}_${baseName}`;
    counter += 1;
  }
  usedLower.add(candidate.toLowerCase());
  return candidate;
}

export function mergeCodedResultsLocally(
  originalDataset: ParsedLocalDataset,
  codedRowsByCaseId: Record<string, Partial<CodedResultRow>> | Map<string, Partial<CodedResultRow>>
): Array<Record<string, string>> {
  const lookup = (caseId: string): Partial<CodedResultRow> | undefined => {
    if (codedRowsByCaseId instanceof Map) {
      return codedRowsByCaseId.get(caseId);
    }
    return codedRowsByCaseId[caseId];
  };

  // Reserve all preexisting original column names (case-insensitively) so researcher columns
  // are never overwritten during local merge.
  const usedLower = new Set<string>();
  for (const col of originalDataset.columns) {
    usedLower.add(col.toLowerCase());
  }
  for (const row of originalDataset.rows) {
    for (const key of Object.keys(row)) {
      usedLower.add(key.toLowerCase());
    }
  }

  const caseIdCol = resolveOutputColumnName("CASE_ID", usedLower);
  const aiCodeCol = resolveOutputColumnName("AI_Code", usedLower);
  const aiCodeLabelCol = resolveOutputColumnName("AI_Code_Label", usedLower);
  const aiProtocolVersionCol = resolveOutputColumnName("AI_Protocol_Version", usedLower);
  const aiModelCol = resolveOutputColumnName("AI_Model", usedLower);
  const aiErrorCol = resolveOutputColumnName("AI_Error", usedLower);

  return originalDataset.rows.map((originalRow, idx) => {
    const caseId = originalDataset.caseIds[idx] ?? generateCaseId(idx, originalDataset.rows.length);
    const coded = lookup(caseId);
    return {
      [caseIdCol]: caseId,
      ...originalRow,
      [aiCodeCol]: coded?.AI_Code ?? "",
      [aiCodeLabelCol]: coded?.AI_Code_Label ?? "",
      [aiProtocolVersionCol]: coded?.AI_Protocol_Version ?? "",
      [aiModelCol]: coded?.AI_Model ?? "",
      [aiErrorCol]: coded?.AI_Error ?? "",
    };
  });
}

export function clearLocalDataset(dataset: ParsedLocalDataset | null): null {
  if (dataset) {
    dataset.rows.length = 0;
    dataset.caseIds.length = 0;
    dataset.columns.length = 0;
    dataset.identifierWarningColumns.length = 0;
    dataset.recommendedTextColumn = null;
  }
  return null;
}
