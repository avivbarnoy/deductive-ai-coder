import type { WorkflowStage } from "../data/stages";

interface StagePlaceholderCardsProps {
  stages: WorkflowStage[];
  activeStageIndex: number;
  onSelectStage: (index: number) => void;
}

export function StagePlaceholderCards({
  stages,
  activeStageIndex,
  onSelectStage,
}: StagePlaceholderCardsProps) {
  const activeStage = stages[activeStageIndex] ?? stages[0];

  return (
    <div className="space-y-8">
      <section
        aria-labelledby="active-stage-heading"
        className="rounded-xl border border-indigo-200 bg-white p-6 shadow-sm sm:p-8"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="inline-flex items-center rounded-md bg-indigo-50 px-2.5 py-1 text-xs font-semibold text-indigo-800 ring-1 ring-inset ring-indigo-200">
            Selected Workflow Step · {activeStage.shortLabel} of 4
          </span>
          <span className="inline-flex items-center rounded-md bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700">
            {activeStage.milestoneStatus}
          </span>
        </div>

        <h2
          id="active-stage-heading"
          className="mt-4 font-serif text-2xl font-bold tracking-tight text-slate-900"
        >
          {activeStage.title}
        </h2>
        <p className="mt-2 max-w-3xl text-base leading-relaxed text-slate-700">
          {activeStage.summary}
        </p>

        <div className="mt-6 grid gap-6 border-t border-slate-100 pt-6 md:grid-cols-2">
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Methodological Role
            </h3>
            <p className="mt-2 text-sm leading-relaxed text-slate-700">{activeStage.purpose}</p>
          </div>
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Planned Stage Artifacts
            </h3>
            <ul className="mt-2 space-y-1.5 text-sm text-slate-700">
              {activeStage.keyOutputs.map((output) => (
                <li key={output} className="flex items-start gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-indigo-600" aria-hidden="true" />
                  <span>{output}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      <section aria-labelledby="all-stages-heading">
        <div className="mb-4 flex items-baseline justify-between">
          <h2 id="all-stages-heading" className="text-sm font-semibold uppercase tracking-wider text-slate-600">
            Complete 5-Stage Deductive Coding Pipeline
          </h2>
          <p className="text-xs text-slate-500">Select any stage to inspect its planned scope</p>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {stages.map((stage) => {
            const isSelected = stage.index === activeStageIndex;
            return (
              <article
                key={stage.index}
                className={[
                  "flex flex-col justify-between rounded-xl border bg-white p-5 transition-shadow",
                  isSelected
                    ? "border-indigo-600 shadow-md ring-1 ring-indigo-600/20"
                    : "border-slate-200 shadow-sm hover:border-slate-300",
                ].join(" ")}
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold uppercase tracking-wide text-indigo-700">
                      {stage.shortLabel}
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                      Scaffold
                    </span>
                  </div>
                  <h3 className="mt-2 text-base font-semibold text-slate-900">{stage.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-slate-600">{stage.summary}</p>
                </div>

                <div className="mt-4 border-t border-slate-100 pt-3">
                  <button
                    type="button"
                    onClick={() => onSelectStage(stage.index)}
                    className={[
                      "text-xs font-semibold",
                      isSelected
                        ? "text-indigo-800"
                        : "text-slate-700 hover:text-indigo-700",
                    ].join(" ")}
                  >
                    {isSelected ? "Currently selected" : "Inspect stage details →"}
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      </section>
    </div>
  );
}
