import Papa from "papaparse";
import type {
  CodeDefinition,
  ProposedProtocolPatch,
  ProtocolSnapshot,
} from "../types/api";

export type CodeChangeKind = "added" | "modified" | "removed" | "unchanged";

export interface CodeFieldChange {
  field: keyof CodeDefinition;
  label: string;
  before: string;
  after: string;
}

export interface CodeDiffItem {
  code_id: string;
  kind: CodeChangeKind;
  before: CodeDefinition | null;
  after: CodeDefinition | null;
  fieldChanges: CodeFieldChange[];
}

export interface ProtocolSettingDiff {
  field: "coding_mode" | "allow_hierarchy" | "allow_empty_multicode" | "general_instructions";
  label: string;
  before: string;
  after: string;
}

export interface ProtocolDiffSummary {
  settingChanges: ProtocolSettingDiff[];
  codeChanges: CodeDiffItem[];
  addedCount: number;
  modifiedCount: number;
  removedCount: number;
  unchangedCount: number;
  hasChanges: boolean;
}

const COMPARED_CODE_FIELDS: ReadonlyArray<{ field: keyof CodeDefinition; label: string }> = [
  { field: "name", label: "Name" },
  { field: "definition", label: "Definition" },
  { field: "include_when", label: "Include When" },
  { field: "exclude_when", label: "Exclude When" },
  { field: "examples", label: "Examples" },
  { field: "parent_id", label: "Parent ID" },
  { field: "is_assignable", label: "Assignable" },
];

function normalizeFieldValue(val: unknown): string {
  if (val === null || val === undefined) {
    return "";
  }
  if (typeof val === "boolean") {
    return val ? "Yes" : "No";
  }
  return String(val).trim();
}

export function computeCodebookDiff(
  current: ProtocolSnapshot,
  proposed: ProposedProtocolPatch
): ProtocolDiffSummary {
  const settingChanges: ProtocolSettingDiff[] = [];

  if (current.coding_mode !== proposed.coding_mode) {
    settingChanges.push({
      field: "coding_mode",
      label: "Coding mode",
      before: current.coding_mode,
      after: proposed.coding_mode,
    });
  }
  if (current.allow_hierarchy !== proposed.allow_hierarchy) {
    settingChanges.push({
      field: "allow_hierarchy",
      label: "Hierarchical grouping",
      before: current.allow_hierarchy ? "Enabled" : "Flat",
      after: proposed.allow_hierarchy ? "Enabled" : "Flat",
    });
  }
  const effectiveProposedEmpty =
    proposed.coding_mode === "single" ? false : proposed.allow_empty_multicode;
  if (current.allow_empty_multicode !== effectiveProposedEmpty) {
    settingChanges.push({
      field: "allow_empty_multicode",
      label: "Allow empty multi-code",
      before: current.allow_empty_multicode ? "Allowed" : "Disallowed",
      after: effectiveProposedEmpty ? "Allowed" : "Disallowed",
    });
  }
  if (current.general_instructions.trim() !== proposed.general_instructions.trim()) {
    settingChanges.push({
      field: "general_instructions",
      label: "General instructions",
      before: current.general_instructions.trim() || "(none)",
      after: proposed.general_instructions.trim() || "(none)",
    });
  }

  const currentById = new Map<string, CodeDefinition>();
  for (const code of current.codes) {
    currentById.set(code.code_id, code);
  }
  const proposedById = new Map<string, CodeDefinition>();
  for (const code of proposed.codes) {
    proposedById.set(code.code_id, code);
  }

  const codeChanges: CodeDiffItem[] = [];
  let addedCount = 0;
  let modifiedCount = 0;
  let removedCount = 0;
  let unchangedCount = 0;

  // Iterate proposed codes first so new/modified codes appear in proposed order
  for (const afterCode of proposed.codes) {
    const beforeCode = currentById.get(afterCode.code_id) ?? null;
    if (!beforeCode) {
      addedCount += 1;
      codeChanges.push({
        code_id: afterCode.code_id,
        kind: "added",
        before: null,
        after: afterCode,
        fieldChanges: [],
      });
      continue;
    }

    const fieldChanges: CodeFieldChange[] = [];
    for (const { field, label } of COMPARED_CODE_FIELDS) {
      const beforeStr = normalizeFieldValue(beforeCode[field]);
      const afterStr = normalizeFieldValue(afterCode[field]);
      if (beforeStr !== afterStr) {
        fieldChanges.push({
          field,
          label,
          before: beforeStr || "(empty)",
          after: afterStr || "(empty)",
        });
      }
    }

    if (fieldChanges.length > 0) {
      modifiedCount += 1;
      codeChanges.push({
        code_id: afterCode.code_id,
        kind: "modified",
        before: beforeCode,
        after: afterCode,
        fieldChanges,
      });
    } else {
      unchangedCount += 1;
      codeChanges.push({
        code_id: afterCode.code_id,
        kind: "unchanged",
        before: beforeCode,
        after: afterCode,
        fieldChanges: [],
      });
    }
  }

  // Append codes present in current but absent from proposed
  for (const beforeCode of current.codes) {
    if (!proposedById.has(beforeCode.code_id)) {
      removedCount += 1;
      codeChanges.push({
        code_id: beforeCode.code_id,
        kind: "removed",
        before: beforeCode,
        after: null,
        fieldChanges: [],
      });
    }
  }

  const hasChanges =
    settingChanges.length > 0 || addedCount > 0 || modifiedCount > 0 || removedCount > 0;

  return {
    settingChanges,
    codeChanges,
    addedCount,
    modifiedCount,
    removedCount,
    unchangedCount,
    hasChanges,
  };
}

function normalizeHeaderKey(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

function parseBooleanFlag(raw: string | undefined, defaultValue: boolean): boolean {
  if (raw === undefined) {
    return defaultValue;
  }
  const cleaned = raw.trim().toLowerCase();
  if (!cleaned) {
    return defaultValue;
  }
  if (["false", "0", "no", "n", "header", "group"].includes(cleaned)) {
    return false;
  }
  if (["true", "1", "yes", "y"].includes(cleaned)) {
    return true;
  }
  return defaultValue;
}

export interface ParsedCodebookCsvResult {
  codes: CodeDefinition[];
  errors: string[];
}

export function parseCodebookCsv(csvText: string): ParsedCodebookCsvResult {
  const parsed = Papa.parse<Record<string, string>>(csvText.trim(), {
    header: true,
    skipEmptyLines: "greedy",
  });

  const errors: string[] = [];
  if (parsed.errors.length > 0) {
    for (const err of parsed.errors.slice(0, 5)) {
      errors.push(`CSV row ${(err.row ?? 0) + 1}: ${err.message}`);
    }
  }

  const codes: CodeDefinition[] = [];
  const seenIds = new Set<string>();

  parsed.data.forEach((rawRow, idx) => {
    const normalized: Record<string, string> = {};
    for (const [k, v] of Object.entries(rawRow)) {
      normalized[normalizeHeaderKey(k)] = String(v ?? "").trim();
    }

    const codeId =
      normalized.code_id || normalized.id || normalized.code || normalized.category_id || "";
    const name =
      normalized.name || normalized.label || normalized.category_name || normalized.code_name || "";

    if (!codeId || !name) {
      errors.push(`Row ${idx + 2}: missing required 'code_id' or 'name' column value.`);
      return;
    }
    if (/[,;\n\r]/.test(codeId)) {
      errors.push(`Row ${idx + 2}: code_id '${codeId}' cannot contain commas, semicolons, or newlines.`);
      return;
    }
    if (seenIds.has(codeId)) {
      errors.push(`Row ${idx + 2}: duplicate code_id '${codeId}'.`);
      return;
    }
    seenIds.add(codeId);

    const parentRaw = normalized.parent_id || normalized.parent || "";
    codes.push({
      code_id: codeId,
      name,
      definition: normalized.definition || normalized.operational_definition || "",
      include_when: normalized.include_when || normalized.inclusion || normalized.inclusion_criteria || "",
      exclude_when: normalized.exclude_when || normalized.exclusion || normalized.exclusion_criteria || "",
      examples: normalized.examples || normalized.anchor_examples || normalized.example || "",
      parent_id: parentRaw ? parentRaw : null,
      is_assignable: parseBooleanFlag(normalized.is_assignable ?? normalized.assignable, true),
    });
  });

  if (codes.length === 0 && errors.length === 0) {
    errors.push("No codebook rows were found. Include headers: code_id, name, definition, include_when, exclude_when, examples.");
  }

  return { codes, errors };
}

export function exportCodebookCsv(codes: ReadonlyArray<CodeDefinition>): string {
  const rows = codes.map((c) => ({
    code_id: c.code_id,
    name: c.name,
    definition: c.definition,
    include_when: c.include_when,
    exclude_when: c.exclude_when,
    examples: c.examples,
    parent_id: c.parent_id ?? "",
    is_assignable: c.is_assignable ? "true" : "false",
  }));
  return Papa.unparse(rows);
}
