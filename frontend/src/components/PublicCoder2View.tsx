import { useEffect, useState } from "react";
import {
  ApiRequestError,
  fetchPublicCoder2Assignment,
  submitPublicCoder2Codes,
} from "../lib/api";
import type { PublicCoder2AssignmentResponse } from "../types/api";

interface PublicCoder2ViewProps {
  token: string;
}

export function PublicCoder2View({ token }: PublicCoder2ViewProps) {
  const [assignment, setAssignment] = useState<PublicCoder2AssignmentResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [coderLabel, setCoderLabel] = useState("Coder 2");
  const [codesByCase, setCodesByCase] = useState<Record<string, string[]>>({});
  const [noCodeFlags, setNoCodeFlags] = useState<Record<string, boolean>>({});
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submittedAt, setSubmittedAt] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError(null);
    fetchPublicCoder2Assignment(token)
      .then((data) => {
        if (!active) return;
        setAssignment(data);
        if (data.coder_label) {
          setCoderLabel(data.coder_label);
        }
      })
      .catch((error) => {
        if (!active) return;
        setLoadError(
          error instanceof ApiRequestError
            ? error.message
            : "This coding link could not be loaded."
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [token]);

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
        <p className="text-sm text-slate-600">Loading frozen codebook and calibration cases…</p>
      </div>
    );
  }

  if (loadError || !assignment) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
        <div className="max-w-md rounded-xl border border-rose-200 bg-white p-6 shadow-sm">
          <h1 className="font-serif text-xl font-bold text-slate-900">Coding Link Unavailable</h1>
          <p className="mt-2 text-sm text-rose-800">{loadError || "Assignment not found."}</p>
          <p className="mt-3 text-xs text-slate-500">
            Contact the study coordinator if you need a new calibration link or offline Excel sheet.
          </p>
        </div>
      </div>
    );
  }

  const snapshot = assignment.snapshot;
  const assignable = snapshot.codes.filter((c) => c.is_assignable);

  function setSingleCode(caseId: string, codeId: string) {
    setCodesByCase((prev) => ({
      ...prev,
      [caseId]: codeId ? [codeId] : [],
    }));
  }

  function toggleMultiCode(caseId: string, codeId: string) {
    setNoCodeFlags((prev) => ({ ...prev, [caseId]: false }));
    setCodesByCase((prev) => {
      const curr = new Set(prev[caseId] ?? []);
      if (curr.has(codeId)) {
        curr.delete(codeId);
      } else {
        curr.add(codeId);
      }
      return { ...prev, [caseId]: Array.from(curr) };
    });
  }

  function toggleNoCode(caseId: string, checked: boolean) {
    setNoCodeFlags((prev) => ({ ...prev, [caseId]: checked }));
    if (checked) {
      setCodesByCase((prev) => ({ ...prev, [caseId]: [] }));
    }
  }

  const completedCount = assignment.cases.filter((c) => {
    const selected = codesByCase[c.case_id];
    if (snapshot.coding_mode === "single") {
      return Boolean(selected && selected.length === 1);
    }
    if (snapshot.allow_empty_multicode && noCodeFlags[c.case_id]) {
      return true;
    }
    return Boolean(selected && selected.length > 0);
  }).length;

  async function handleSubmit() {
    setSubmitError(null);
    const payload: Record<string, string[]> = {};
    for (const c of assignment!.cases) {
      const selected = codesByCase[c.case_id];
      if (snapshot.coding_mode === "single") {
        if (selected && selected.length === 1) {
          payload[c.case_id] = selected;
        }
      } else if (noCodeFlags[c.case_id] && snapshot.allow_empty_multicode) {
        payload[c.case_id] = [];
      } else if (selected && selected.length > 0) {
        payload[c.case_id] = selected;
      }
    }
    if (Object.keys(payload).length === 0) {
      setSubmitError("Code at least one case before submitting.");
      return;
    }
    setIsSubmitting(true);
    try {
      const res = await submitPublicCoder2Codes(token, coderLabel.trim() || "Coder 2", payload);
      setSubmittedAt(res.submitted_at_utc);
    } catch (error) {
      setSubmitError(
        error instanceof ApiRequestError ? error.message : "Could not submit your codes."
      );
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-6 lg:px-8">
          <div>
            <span className="inline-flex rounded bg-indigo-50 px-2 py-0.5 text-[11px] font-semibold text-indigo-800">
              Independent Co-Coder Sheet · Protocol {assignment.protocol_version_id}
            </span>
            <h1 className="mt-1 font-serif text-2xl font-bold text-slate-900">
              {snapshot.project_name}
            </h1>
            <p className="text-xs text-slate-600">
              Mode: <strong>{snapshot.coding_mode}</strong> · {completedCount} /{" "}
              {assignment.cases.length} cases coded
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <div>
              <label htmlFor="coder2-label" className="block text-[11px] font-semibold text-slate-600">
                Your coder label
              </label>
              <input
                id="coder2-label"
                type="text"
                value={coderLabel}
                onChange={(e) => setCoderLabel(e.target.value)}
                className="mt-0.5 rounded-md border border-slate-300 px-2.5 py-1 text-xs"
              />
            </div>
            <button
              type="button"
              onClick={handleSubmit}
              disabled={isSubmitting}
              className="mt-4 rounded-lg bg-emerald-700 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-60"
            >
              {isSubmitting ? "Submitting…" : "Submit Coded Sheet"}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto grid max-w-7xl grid-cols-1 gap-6 px-4 py-6 lg:grid-cols-12 sm:px-6 lg:px-8">
        {submittedAt && (
          <div className="lg:col-span-12 rounded-xl border border-emerald-300 bg-emerald-50 p-4 text-sm text-emerald-950">
            <strong>Submission saved!</strong> Your coding selections were securely recorded at{" "}
            {new Date(submittedAt).toLocaleString()}. You may close this tab or update and resubmit
            if needed.
          </div>
        )}
        {submitError && (
          <div role="alert" className="lg:col-span-12 rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-900">
            {submitError}
          </div>
        )}

        {/* Frozen Codebook Reference */}
        <aside className="lg:col-span-4">
          <div className="sticky top-4 max-h-[82vh] overflow-y-auto rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="font-serif text-lg font-bold text-slate-900">Frozen Codebook Reference</h2>
            {snapshot.unit_of_analysis && (
              <p className="mt-1 text-xs text-slate-600">
                <strong>Unit:</strong> {snapshot.unit_of_analysis}
              </p>
            )}
            {snapshot.general_instructions && (
              <p className="mt-2 rounded-lg bg-slate-50 p-2.5 text-xs text-slate-700">
                <strong>Instructions:</strong> {snapshot.general_instructions}
              </p>
            )}
            <div className="mt-4 space-y-3">
              {snapshot.codes.map((code) => (
                <div
                  key={code.code_id}
                  className={[
                    "rounded-lg border p-3 text-xs",
                    code.is_assignable
                      ? "border-slate-200 bg-white"
                      : "border-indigo-200 bg-indigo-50/50",
                  ].join(" ")}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-bold text-indigo-900">{code.code_id}</span>
                    {!code.is_assignable && (
                      <span className="rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-900">
                        Header Only
                      </span>
                    )}
                  </div>
                  <p className="mt-0.5 font-semibold text-slate-900">{code.name}</p>
                  {code.definition && <p className="mt-1 text-slate-700">{code.definition}</p>}
                  {code.include_when && (
                    <p className="mt-1 text-[11px] text-emerald-900">
                      <strong>Include:</strong> {code.include_when}
                    </p>
                  )}
                  {code.exclude_when && (
                    <p className="mt-1 text-[11px] text-rose-900">
                      <strong>Exclude:</strong> {code.exclude_when}
                    </p>
                  )}
                  {code.examples && (
                    <p className="mt-1 text-[11px] text-slate-600">
                      <strong>Examples:</strong> {code.examples}
                    </p>
                  )}
                </div>
              ))}
            </div>
          </div>
        </aside>

        {/* Coding Sheet */}
        <section className="space-y-3 lg:col-span-8">
          {assignment.cases.map((item, idx) => {
            const selected = codesByCase[item.case_id] ?? [];
            return (
              <article
                key={item.case_id}
                className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              >
                <div className="flex items-center justify-between gap-2 text-xs text-slate-500">
                  <span className="font-mono font-semibold text-slate-800">
                    #{idx + 1} · {item.case_id}
                  </span>
                </div>
                <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-slate-900">
                  {item.text}
                </p>
                {item.context && Object.keys(item.context).length > 0 && (
                  <p className="mt-1.5 text-xs text-slate-500">
                    Context:{" "}
                    {Object.entries(item.context)
                      .map(([k, v]) => `${k}=${v}`)
                      .join(" · ")}
                  </p>
                )}

                <div className="mt-3 border-t border-slate-100 pt-3">
                  {snapshot.coding_mode === "single" ? (
                    <select
                      aria-label={`Code for ${item.case_id}`}
                      value={selected[0] ?? ""}
                      onChange={(e) => setSingleCode(item.case_id, e.target.value)}
                      className="block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 sm:max-w-md"
                    >
                      <option value="">— Select one assignable code —</option>
                      {assignable.map((code) => (
                        <option key={code.code_id} value={code.code_id}>
                          {code.code_id} — {code.name}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <div className="flex flex-wrap gap-2">
                      {assignable.map((code) => {
                        const checked = selected.includes(code.code_id);
                        return (
                          <label
                            key={code.code_id}
                            className={[
                              "flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs",
                              checked
                                ? "border-indigo-600 bg-indigo-50 font-semibold text-indigo-950"
                                : "border-slate-200 bg-slate-50 text-slate-700",
                            ].join(" ")}
                          >
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => toggleMultiCode(item.case_id, code.code_id)}
                            />
                            <span>
                              {code.code_id}: {code.name}
                            </span>
                          </label>
                        );
                      })}
                      {snapshot.allow_empty_multicode && (
                        <label
                          className={[
                            "flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs",
                            noCodeFlags[item.case_id]
                              ? "border-amber-600 bg-amber-50 font-semibold text-amber-950"
                              : "border-slate-200 bg-white text-slate-600",
                          ].join(" ")}
                        >
                          <input
                            type="checkbox"
                            checked={Boolean(noCodeFlags[item.case_id])}
                            onChange={(e) => toggleNoCode(item.case_id, e.target.checked)}
                          />
                          <span>No code applies</span>
                        </label>
                      )}
                    </div>
                  )}
                </div>
              </article>
            );
          })}
        </section>
      </main>
    </div>
  );
}
