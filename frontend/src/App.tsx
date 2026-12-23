import { useState } from "react";
import { HealthFooter } from "./components/HealthFooter";
import { InviteVerificationBar } from "./components/InviteVerificationBar";
import { StagePlaceholderCards } from "./components/StagePlaceholderCards";
import { StageProgressHeader } from "./components/StageProgressHeader";
import { WORKFLOW_STAGES } from "./data/stages";
import type { VerifyInviteResponse } from "./types/api";

export function App() {
  const [activeStageIndex, setActiveStageIndex] = useState(0);
  const [verifiedInvite, setVerifiedInvite] = useState<VerifyInviteResponse | null>(null);

  return (
    <div className="flex min-h-screen flex-col bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-col gap-2 px-4 py-5 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-indigo-700">
              Research Content Analysis Platform
            </p>
            <h1 className="mt-0.5 font-serif text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
              Deductive AI Coder
            </h1>
          </div>
          <p className="max-w-md text-sm text-slate-600 sm:text-right">
            Guided five-stage workflow for transparent, researcher-controlled deductive text coding
            with human-in-the-loop calibration.
          </p>
        </div>
      </header>

      <InviteVerificationBar
        verifiedInvite={verifiedInvite}
        onVerified={setVerifiedInvite}
        onClear={() => setVerifiedInvite(null)}
      />

      <StageProgressHeader
        stages={WORKFLOW_STAGES}
        activeStageIndex={activeStageIndex}
        onSelectStage={setActiveStageIndex}
      />

      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-8 sm:px-6 lg:px-8">
        <StagePlaceholderCards
          stages={WORKFLOW_STAGES}
          activeStageIndex={activeStageIndex}
          onSelectStage={setActiveStageIndex}
        />
      </main>

      <HealthFooter />
    </div>
  );
}

export default App;
