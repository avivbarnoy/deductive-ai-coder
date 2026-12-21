import { useEffect, useState } from "react";
import { fetchHealth } from "../lib/api";
import type { HealthStatus } from "../types/api";

type HealthLoadState =
  | { kind: "loading" }
  | { kind: "ready"; data: HealthStatus }
  | { kind: "error" };

export function HealthFooter() {
  const [state, setState] = useState<HealthLoadState>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();

    fetchHealth(controller.signal)
      .then((data) => {
        setState({ kind: "ready", data });
      })
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError") {
          return;
        }
        setState({ kind: "error" });
      });

    return () => controller.abort();
  }, []);

  return (
    <footer className="mt-auto border-t border-slate-200 bg-white">
      <div className="mx-auto flex max-w-7xl flex-col gap-3 px-4 py-4 text-xs text-slate-600 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
        <p>
          Deductive AI Coder · Transparent, human-in-the-loop deductive text coding · MIT License
        </p>

        <div
          aria-live="polite"
          className="inline-flex flex-wrap items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-700"
        >
          {state.kind === "loading" && (
            <>
              <span className="h-2 w-2 rounded-full bg-slate-400" aria-hidden="true" />
              <span>Checking API status…</span>
            </>
          )}

          {state.kind === "error" && (
            <>
              <span className="h-2 w-2 rounded-full bg-rose-500" aria-hidden="true" />
              <span>API status unavailable</span>
            </>
          )}

          {state.kind === "ready" && (
            <>
              <span className="h-2 w-2 rounded-full bg-emerald-500" aria-hidden="true" />
              <span>API {state.data.status.toUpperCase()}</span>
              <span className="text-slate-300" aria-hidden="true">
                |
              </span>
              <span>v{state.data.app_version}</span>
              <span className="text-slate-300" aria-hidden="true">
                |
              </span>
              <span className="font-mono text-[11px]">{state.data.git_commit.slice(0, 7)}</span>
              <span className="text-slate-300" aria-hidden="true">
                |
              </span>
              <span>Store: {state.data.storage_backend}</span>
              <span className="text-slate-300" aria-hidden="true">
                |
              </span>
              <span>
                Gemini: {state.data.gemini_configured ? "Configured" : "Not configured"}
              </span>
            </>
          )}
        </div>
      </div>
    </footer>
  );
}
