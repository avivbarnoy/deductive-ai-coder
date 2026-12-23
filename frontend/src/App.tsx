import { useState } from "react";
import { HealthFooter } from "./components/HealthFooter";
import { InviteVerificationBar } from "./components/InviteVerificationBar";
import { PublicCoder2View } from "./components/PublicCoder2View";
import { Stage0Triage } from "./components/Stage0Triage";
import { Stage1Panel } from "./components/Stage1Panel";
import { Stage2Panel } from "./components/Stage2Panel";
import { Stage3Panel } from "./components/Stage3Panel";
import { Stage4Panel } from "./components/Stage4Panel";
import { StagePlaceholderCards } from "./components/StagePlaceholderCards";
import { StageProgressHeader } from "./components/StageProgressHeader";
import { WORKFLOW_STAGES } from "./data/stages";
import type { BatchCaseCodedResult } from "./lib/batchCheckpointDb";
import {
  clearLocalDataset,
  type ParsedLocalDataset,
  type StrippedDatasetPayload,
} from "./lib/piiStripper";
import type { ProjectResponse, VerifyInviteResponse } from "./types/api";

export function App() {
  const coder2Token =
    typeof window !== "undefined"
      ? new URLSearchParams(window.location.search).get("coder2_token")
      : null;

  const [activeStageIndex, setActiveStageIndex] = useState(0);
  const [verifiedInvite, setVerifiedInvite] = useState<VerifyInviteResponse | null>(null);
  const [activeInviteCode, setActiveInviteCode] = useState<string | null>(null);
  const [activeProject, setActiveProject] = useState<ProjectResponse | null>(null);
  const [localDataset, setLocalDataset] = useState<ParsedLocalDataset | null>(null);
  const [strippedPayload, setStrippedPayload] = useState<StrippedDatasetPayload | null>(null);
  const [calibrationHumanCodes, setCalibrationHumanCodes] = useState<Record<string, string[]>>({});
  const [batchResultsByCaseId, setBatchResultsByCaseId] = useState<
    Record<string, BatchCaseCodedResult>
  >({});

  if (coder2Token) {
    return <PublicCoder2View token={coder2Token} />;
  }

  function handleVerified(result: VerifyInviteResponse, inviteCode: string) {
    setVerifiedInvite(result);
    setActiveInviteCode(inviteCode);
  }

  function handleQuotaUpdated(remainingRows: number) {
    setVerifiedInvite((prev) =>
      prev
        ? {
            ...prev,
            remaining_rows: remainingRows,
            rows_used: Math.max(0, prev.row_quota - remainingRows),
          }
        : prev
    );
  }

  function handleClearSession() {
    clearLocalDataset(localDataset);
    setVerifiedInvite(null);
    setActiveInviteCode(null);
    setActiveProject(null);
    setLocalDataset(null);
    setStrippedPayload(null);
    setCalibrationHumanCodes({});
    setBatchResultsByCaseId({});
    setActiveStageIndex(0);
  }

  function handleLocalDatasetChange(
    dataset: ParsedLocalDataset | null,
    stripped: StrippedDatasetPayload | null
  ) {
    setLocalDataset(dataset);
    setStrippedPayload(stripped);
  }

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
        onVerified={handleVerified}
        onClear={handleClearSession}
      />

      <StageProgressHeader
        stages={WORKFLOW_STAGES}
        activeStageIndex={activeStageIndex}
        onSelectStage={setActiveStageIndex}
      />

      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-8 sm:px-6 lg:px-8">
        {activeStageIndex === 0 ? (
          <Stage0Triage
            activeInviteCode={activeInviteCode}
            project={activeProject}
            localDataset={localDataset}
            strippedPayload={strippedPayload}
            onLocalDatasetChange={handleLocalDatasetChange}
            onProjectSaved={setActiveProject}
            onAdvanceToStage1={() => setActiveStageIndex(1)}
          />
        ) : activeStageIndex === 1 && activeProject ? (
          <Stage1Panel
            activeInviteCode={activeInviteCode}
            project={activeProject}
            strippedPayload={strippedPayload}
            onProjectUpdated={setActiveProject}
            onReturnToStage0={() => setActiveStageIndex(0)}
            onAdvanceToStage2={() => setActiveStageIndex(2)}
          />
        ) : activeStageIndex === 2 && activeProject ? (
          <Stage2Panel
            activeInviteCode={activeInviteCode}
            project={activeProject}
            localDataset={localDataset}
            strippedPayload={strippedPayload}
            onLocalDatasetChange={handleLocalDatasetChange}
            onProjectUpdated={setActiveProject}
            onQuotaUpdated={handleQuotaUpdated}
            onCalibrationHumanCodesSaved={setCalibrationHumanCodes}
            onReturnToStage1={() => setActiveStageIndex(1)}
            onAdvanceToStage3={() => setActiveStageIndex(3)}
          />
        ) : activeStageIndex === 3 && activeProject ? (
          <Stage3Panel
            activeInviteCode={activeInviteCode}
            remainingQuota={verifiedInvite?.remaining_rows ?? null}
            project={activeProject}
            localDataset={localDataset}
            strippedPayload={strippedPayload}
            calibrationHumanCodes={calibrationHumanCodes}
            batchResultsByCaseId={batchResultsByCaseId}
            onLocalDatasetChange={handleLocalDatasetChange}
            onBatchResultsChange={setBatchResultsByCaseId}
            onProjectUpdated={setActiveProject}
            onQuotaUpdated={handleQuotaUpdated}
            onReturnToStage2={() => setActiveStageIndex(2)}
            onAdvanceToStage4={() => setActiveStageIndex(4)}
          />
        ) : activeStageIndex === 4 && activeProject ? (
          <Stage4Panel
            activeInviteCode={activeInviteCode}
            project={activeProject}
            localDataset={localDataset}
            strippedPayload={strippedPayload}
            batchResultsByCaseId={batchResultsByCaseId}
            onReturnToStage3={() => setActiveStageIndex(3)}
          />
        ) : (
          <StagePlaceholderCards
            stages={WORKFLOW_STAGES}
            activeStageIndex={activeStageIndex}
            onSelectStage={setActiveStageIndex}
          />
        )}
      </main>

      <HealthFooter />
    </div>
  );
}

export default App;
