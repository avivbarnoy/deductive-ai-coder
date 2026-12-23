import type { WorkflowStage } from "../data/stages";

interface StageProgressHeaderProps {
  stages: WorkflowStage[];
  activeStageIndex: number;
  onSelectStage: (index: number) => void;
}

export function StageProgressHeader({
  stages,
  activeStageIndex,
  onSelectStage,
}: StageProgressHeaderProps) {
  return (
    <nav aria-label="Deductive coding workflow stages" className="border-b border-slate-200 bg-white">
      <div className="mx-auto max-w-7xl px-4 py-4 sm:px-6 lg:px-8">
        <ol className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5">
          {stages.map((stage) => {
            const isActive = stage.index === activeStageIndex;
            const isPrior = stage.index < activeStageIndex;

            return (
              <li key={stage.index} className="flex">
                <button
                  type="button"
                  onClick={() => onSelectStage(stage.index)}
                  aria-current={isActive ? "step" : undefined}
                  className={[
                    "group flex w-full items-start gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors",
                    isActive
                      ? "border-indigo-700 bg-indigo-50/70 text-indigo-950 shadow-sm"
                      : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50",
                  ].join(" ")}
                >
                  <span
                    className={[
                      "mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold",
                      isActive
                        ? "bg-indigo-700 text-white"
                        : isPrior
                          ? "bg-slate-700 text-white"
                          : "bg-slate-100 text-slate-700 group-hover:bg-slate-200",
                    ].join(" ")}
                  >
                    {stage.index}
                  </span>
                  <span className="min-w-0">
                    <span
                      className={[
                        "block text-[11px] font-semibold uppercase tracking-wide",
                        isActive ? "text-indigo-700" : "text-slate-500",
                      ].join(" ")}
                    >
                      {stage.shortLabel}
                    </span>
                    <span className="mt-0.5 block text-xs font-medium leading-snug text-slate-900">
                      {stage.title.replace(/^Stage \d:\s*/, "")}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      </div>
    </nav>
  );
}
