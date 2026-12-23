import { type FormEvent, useEffect, useRef, useState } from "react";
import { ApiRequestError, verifyInviteCode } from "../lib/api";
import type { VerifyInviteResponse } from "../types/api";

interface InviteVerificationBarProps {
  verifiedInvite: VerifyInviteResponse | null;
  onVerified: (result: VerifyInviteResponse, inviteCode: string) => void;
  onClear: () => void;
}

export function InviteVerificationBar({
  verifiedInvite,
  onVerified,
  onClear,
}: InviteVerificationBarProps) {
  const [modalOpen, setModalOpen] = useState(false);
  const [inviteCode, setInviteCode] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!modalOpen) return;
    inputRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setModalOpen(false);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [modalOpen]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = inviteCode.trim();
    if (!trimmed) {
      setErrorMessage(
        "Please enter a tester invite code (3–64 characters: letters, numbers, hyphens, or underscores)."
      );
      return;
    }

    setIsSubmitting(true);
    setErrorMessage(null);
    try {
      const result = await verifyInviteCode(trimmed);
      onVerified(result, trimmed);
      setInviteCode("");
      setModalOpen(false);
    } catch (error) {
      if (error instanceof ApiRequestError) {
        setErrorMessage(error.message);
      } else {
        setErrorMessage("Could not reach the verification service. Check that the backend is running.");
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <>
      <section
        aria-label="Tester invite verification"
        className="border-b border-slate-200 bg-slate-100/80"
      >
        <div className="mx-auto flex max-w-7xl flex-col gap-3 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            {verifiedInvite ? (
              <>
                <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-semibold text-emerald-900">
                  <span className="h-2 w-2 rounded-full bg-emerald-600" aria-hidden="true" />
                  Invite verified
                </span>
                <span className="font-medium text-slate-900">
                  {verifiedInvite.label || "Pilot tester"}
                </span>
                <span className="text-slate-600">
                  Remaining row quota:{" "}
                  <strong className="font-semibold text-slate-900">
                    {verifiedInvite.remaining_rows.toLocaleString()}
                  </strong>{" "}
                  / {verifiedInvite.row_quota.toLocaleString()} rows
                </span>
              </>
            ) : (
              <>
                <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-semibold text-amber-900">
                  <span className="h-2 w-2 rounded-full bg-amber-600" aria-hidden="true" />
                  Pilot access
                </span>
                <span className="text-slate-700">
                  Verify your tester invite code to check your server-managed row quota.
                </span>
              </>
            )}
          </div>

          <div className="flex items-center gap-2">
            {verifiedInvite && (
              <button
                type="button"
                onClick={onClear}
                className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Clear session
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                setErrorMessage(null);
                setModalOpen(true);
              }}
              className="rounded-md bg-indigo-700 px-3.5 py-1.5 text-xs font-semibold text-white shadow-sm hover:bg-indigo-800"
            >
              {verifiedInvite ? "Switch invite code" : "Verify invite code"}
            </button>
          </div>
        </div>
      </section>

      {modalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
          role="presentation"
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              setModalOpen(false);
            }
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="invite-modal-title"
            className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-6 shadow-xl"
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 id="invite-modal-title" className="text-lg font-semibold text-slate-900">
                  Verify Tester Invite Code
                </h2>
                <p className="mt-1 text-sm text-slate-600">
                  Enter the invite code issued for this pilot to confirm active access and remaining
                  row quota.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                aria-label="Close invite verification dialog"
                className="rounded-md p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              >
                ✕
              </button>
            </div>

            <form onSubmit={handleSubmit} className="mt-5 space-y-4">
              <div>
                <label
                  htmlFor="invite-code-input"
                  className="block text-sm font-medium text-slate-800"
                >
                  Invite code
                </label>
                <input
                  ref={inputRef}
                  id="invite-code-input"
                  name="invite_code"
                  type="text"
                  maxLength={64}
                  autoComplete="off"
                  aria-describedby="invite-code-hint"
                  placeholder="e.g., EUR-PILOT-2026"
                  value={inviteCode}
                  onChange={(event) => setInviteCode(event.target.value)}
                  disabled={isSubmitting}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 shadow-sm placeholder:text-slate-400 focus:border-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-700/20 disabled:bg-slate-100"
                />
                <p id="invite-code-hint" className="mt-1.5 text-xs text-slate-500">
                  Use 3–64 characters: letters, numbers, hyphens, or underscores.
                </p>
              </div>

              {errorMessage && (
                <div
                  role="alert"
                  className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-900"
                >
                  {errorMessage}
                </div>
              )}

              <div className="flex items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  disabled={isSubmitting}
                  className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="rounded-lg bg-indigo-700 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-indigo-800 disabled:opacity-60"
                >
                  {isSubmitting ? "Verifying..." : "Verify code"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </>
  );
}
