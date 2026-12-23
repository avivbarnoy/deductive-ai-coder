import { describe, expect, it } from "vitest";
import type { ProposedProtocolPatch, ProtocolSnapshot } from "../types/api";
import { computeCodebookDiff, exportCodebookCsv, parseCodebookCsv } from "./codebookDiff";

const BASE_SNAPSHOT: ProtocolSnapshot = {
  project_name: "Media Framing Study",
  research_question: "Which policy frames appear in editorial comments?",
  unit_of_analysis: "Single reader comment",
  study_context: "Public policy debate",
  general_instructions: "Code the dominant frame.",
  coding_mode: "single",
  allow_empty_multicode: false,
  allow_hierarchy: false,
  codes: [
    {
      code_id: "ECON",
      name: "Economic Frame",
      definition: "Focuses on costs, taxes, or employment.",
      include_when: "Mentions budgets or jobs.",
      exclude_when: "General moral claims without economic terms.",
      examples: "This bill will raise household taxes.",
      parent_id: null,
      is_assignable: true,
    },
    {
      code_id: "OLD",
      name: "Legacy Code",
      definition: "Outdated placeholder category.",
      include_when: "",
      exclude_when: "",
      examples: "",
      parent_id: null,
      is_assignable: true,
    },
  ],
};

describe("computeCodebookDiff", () => {
  it("classifies added, modified, removed, and unchanged codes plus setting diffs", () => {
    const patch: ProposedProtocolPatch = {
      general_instructions: "Code all applicable frames present in the comment.",
      coding_mode: "multi",
      allow_hierarchy: false,
      allow_empty_multicode: true,
      change_rationale: "Switched to multi-code, refined ECON exclusions, replaced OLD with ENV.",
      codes: [
        {
          ...BASE_SNAPSHOT.codes[0],
          exclude_when: "Purely moral or legal claims without economic impacts.",
        },
        {
          code_id: "ENV",
          name: "Environmental Frame",
          definition: "Focuses on emissions, ecosystems, or climate risk.",
          include_when: "Mentions carbon, pollution, or ecosystems.",
          exclude_when: "Mentions energy prices only.",
          examples: "Emissions will rise without regulation.",
          parent_id: null,
          is_assignable: true,
        },
      ],
    };

    const diff = computeCodebookDiff(BASE_SNAPSHOT, patch);
    expect(diff.hasChanges).toBe(true);
    expect(diff.addedCount).toBe(1);
    expect(diff.modifiedCount).toBe(1);
    expect(diff.removedCount).toBe(1);
    expect(diff.unchangedCount).toBe(0);

    expect(diff.settingChanges.map((s) => s.field)).toEqual([
      "coding_mode",
      "allow_empty_multicode",
      "general_instructions",
    ]);

    const econItem = diff.codeChanges.find((c) => c.code_id === "ECON");
    expect(econItem?.kind).toBe("modified");
    expect(econItem?.fieldChanges).toHaveLength(1);
    expect(econItem?.fieldChanges[0]?.field).toBe("exclude_when");

    const envItem = diff.codeChanges.find((c) => c.code_id === "ENV");
    expect(envItem?.kind).toBe("added");

    const oldItem = diff.codeChanges.find((c) => c.code_id === "OLD");
    expect(oldItem?.kind).toBe("removed");
  });

  it("reports zero changes when proposal matches current snapshot", () => {
    const patch: ProposedProtocolPatch = {
      general_instructions: BASE_SNAPSHOT.general_instructions,
      coding_mode: BASE_SNAPSHOT.coding_mode,
      allow_hierarchy: BASE_SNAPSHOT.allow_hierarchy,
      allow_empty_multicode: BASE_SNAPSHOT.allow_empty_multicode,
      change_rationale: "No changes needed.",
      codes: BASE_SNAPSHOT.codes.map((c) => ({ ...c })),
    };

    const diff = computeCodebookDiff(BASE_SNAPSHOT, patch);
    expect(diff.hasChanges).toBe(false);
    expect(diff.settingChanges).toHaveLength(0);
    expect(diff.unchangedCount).toBe(2);
  });
});

describe("codebook CSV import and export", () => {
  it("round-trips structured codebook definitions and rejects duplicate or invalid IDs", () => {
    const csv = exportCodebookCsv(BASE_SNAPSHOT.codes);
    const parsed = parseCodebookCsv(csv);
    expect(parsed.errors).toEqual([]);
    expect(parsed.codes).toHaveLength(2);
    expect(parsed.codes[0]?.code_id).toBe("ECON");
    expect(parsed.codes[0]?.is_assignable).toBe(true);

    const invalidCsv = [
      "code_id,name,definition",
      "BAD;ID,Invalid Semicolon,Should fail",
      "DUP,First,Valid",
      "DUP,Duplicate,Should fail",
    ].join("\n");
    const badParsed = parseCodebookCsv(invalidCsv);
    expect(badParsed.codes).toHaveLength(1);
    expect(badParsed.errors).toHaveLength(2);
  });
});
