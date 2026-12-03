import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useGetManualScan, useStartManualScan,
  getGetManualScanQueryKey, getGetScannerDashboardQueryKey,
  type CreditStatus, type BudgetStatus,
} from "@workspace/api-client-react";
import {
  AlertDialog, AlertDialogContent, AlertDialogHeader, AlertDialogTitle,
  AlertDialogDescription, AlertDialogFooter, AlertDialogCancel, AlertDialogAction,
} from "@/components/ui/alert-dialog";

function CreditNotice({ credits }: { credits: CreditStatus }) {
  return (
    <div className={`mt-3 rounded-md border p-3 text-sm ${credits.state === "ok" ? "text-muted-foreground" : "border-amber-500/50 text-amber-700 dark:text-amber-400"}`}
      data-testid="credit-notice" role={credits.state === "ok" ? "status" : "alert"}>
      <p className="font-semibold">{credits.message}</p>
      <p className="mt-1">
        Saved balance: {credits.remaining === null ? "unknown" : `${credits.remaining} credits`}
        {" · "}Recorded: {credits.recordedAt ? new Date(credits.recordedAt).toLocaleString() : "unknown"}.
        {" "}Not a live balance.
      </p>
      <p className="mt-1">
        Estimated scan cost: {credits.estimatedScanCredits} credits
        {" · "}Reserve: {credits.reserveThreshold}
        {" · "}Low-credit warning: {credits.warningThreshold}.
        {credits.estimatedRemainingAfterScan !== null && ` Estimated balance after scan: ${credits.estimatedRemainingAfterScan}.`}
        {" "}Actual billing and spending elsewhere may differ; this is not a guaranteed spending cap.
      </p>
      {(credits.state === "missing" || credits.state === "stale") && <p className="mt-1">
        Ask the operator to verify the balance on the provider's site and record it with the audited reconcile command (see SPENDING.md).
        This page never requests a balance refresh. Saved data must be less than {credits.maxAgeSeconds / 3600} hours old.
      </p>}
    </div>
  );
}

function BudgetNotice({ budget }: { budget: BudgetStatus }) {
  const parlay = budget.providers.find((p) => p.provider === "parlay");
  return (
    <div className={`mt-3 rounded-md border p-3 text-sm ${budget.blocked ? "border-amber-500/50 text-amber-700 dark:text-amber-400" : "text-muted-foreground"}`}
      data-testid="budget-notice" role={budget.blocked ? "alert" : "status"}>
      <p className="font-semibold">{budget.blocked ? `Paid scans blocked: ${budget.message}` : budget.message}</p>
      <p className="mt-1">
        Shared by dashboard, command-line and continuous scans · {budget.scansRemaining} of {budget.dailyLimit} scans left in the rolling day
        {budget.recoveryHoldUntil && ` · Recovery hold until ${new Date(budget.recoveryHoldUntil).toLocaleString()}`}
      </p>
      {parlay && <p className="mt-1" data-testid="budget-parlay">
        ParlayAPI {parlay.month}: {parlay.requestsUsed + parlay.requestsReserved}/{parlay.requestsLimit} requests,
        {" "}{parlay.creditsUsed + parlay.creditsReserved}/{parlay.creditsLimit} credits (used + reserved)
        {" · "}Last verified: {parlay.reconciledAt ? new Date(parlay.reconciledAt).toLocaleString() : "never"}.
        {parlay.blocked && ` ${parlay.message}`}
      </p>}
      <p className="mt-1">Local estimates only. They do not cap the provider's invoice or count spending outside this scanner.</p>
    </div>
  );
}

export function ManualScan() {
  const client = useQueryClient();
  const status = useGetManualScan({ query: { refetchInterval: 3000, retry: false } });
  const start = useStartManualScan({
    request: { headers: { "X-Scanner-Intent": "manual-scan" } },
    mutation: { retry: false },
  });
  const [open, setOpen] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState("");
  const sending = useRef(false);
  // Reuse the same ID on a network-uncertain retry, including after a reload.
  const requestId = useRef<string | null>(null);
  const seenCompletion = useRef<string | null>(null);
  const previouslyAuthorized = useRef(false);
  const data = status.data;
  const job = data?.job;
  const active = job?.state === "queued" || job?.state === "running";

  useEffect(() => {
    setConfirmed(false);
  }, [data?.credits?.state, data?.credits?.remaining, data?.credits?.reserveThreshold,
    data?.credits?.estimatedScanCredits, data?.credits?.warningThreshold]);

  useEffect(() => {
    if (previouslyAuthorized.current && data?.authorized === false) {
      void client.invalidateQueries({ queryKey: getGetScannerDashboardQueryKey() });
      setError("");
      setOpen(false);
    }
    previouslyAuthorized.current = data?.authorized === true;
  }, [data?.authorized, client]);

  useEffect(() => {
    if (job && (job.state === "succeeded" || job.state === "failed") &&
        seenCompletion.current !== job.id) {
      seenCompletion.current = job.id;
      void client.invalidateQueries({ queryKey: getGetScannerDashboardQueryKey() });
      if (sessionStorage.getItem("manual-scan-request") === job.id) {
        sessionStorage.removeItem("manual-scan-request");
        requestId.current = null;
      }
    }
  }, [job, client]);

  async function submit() {
    if (sending.current || !confirmed || disabled) return;
    sending.current = true;
    setError("");
    setOpen(false);
    try {
      requestId.current ??= sessionStorage.getItem("manual-scan-request") ?? crypto.randomUUID();
      sessionStorage.setItem("manual-scan-request", requestId.current);
      const result = await start.mutateAsync({
        data: { confirmCredits: true, requestId: requestId.current },
      });
      client.setQueryData(getGetManualScanQueryKey(), result);
    } catch (err) {
      const apiError = err as { status?: number; data?: { error?: string } };
      setError(apiError.data?.error ?? "Submission could not be confirmed. Refresh status before retrying; credits may have been consumed.");
      if (apiError.status && [400, 401, 403, 409, 429].includes(apiError.status)) {
        sessionStorage.removeItem("manual-scan-request");
        requestId.current = null;
      }
    } finally {
      sending.current = false;
      void client.invalidateQueries({ queryKey: getGetManualScanQueryKey() });
    }
  }

  const disabled = !data?.authorized || status.isError || !!active || start.isPending ||
    !!data?.nextAllowedAt || data?.attemptsRemaining === 0 || !data?.credits || data.credits.blocked || data.budget?.blocked === true;
  return (
    <section className="mb-6 rounded-lg border bg-card p-4" aria-labelledby="manual-scan-title">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 id="manual-scan-title" className="text-base font-bold">Run one controlled scan</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            Uses paid API credits. One pass only. Discord off. No wagers.
          </p>
        </div>
        <button className="rounded-md bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
          data-testid="button-manual-scan" disabled={disabled}
          onClick={() => { setConfirmed(false); setOpen(true); }}>
          {active ? "Scan in progress…" : start.isPending ? "Submitting…" : "Run one scan"}
        </button>
      </div>
      {data?.budget && <BudgetNotice budget={data.budget} />}
      {data?.credits && <CreditNotice credits={data.credits} />}
      <div className="mt-3 space-y-1 text-xs text-muted-foreground" aria-live="polite" role="status">
        <p>{status.isError ? "Scan status is temporarily unavailable. No new scan was requested; an existing scan may still finish." : data?.message ?? "Checking scan access…"}</p>
        {status.isError && <button className="font-semibold underline" onClick={() => void status.refetch()}>Check scan status again</button>}
        {data && <p>{data.cooldownSeconds / 60}-minute cooldown · Maximum {data.dailyLimit} attempts per rolling 24 hours · {data.authorized ? `${data.attemptsRemaining} remaining` : "Sign-in required"}</p>}
        {data?.nextAllowedAt && <p>Next permitted attempt: {new Date(data.nextAllowedAt).toLocaleString()}</p>}
        {job && <p className={job.state === "failed" ? "text-destructive" : "text-foreground"}>
          {job.message}
        </p>}
      </div>
      {error && <p className="mt-3 text-sm text-destructive" role="alert">{error}</p>}
      <AlertDialog open={open} onOpenChange={setOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Spend API credits on one scan?</AlertDialogTitle>
            <AlertDialogDescription>
              This requests current odds for four sports and two markets from ParlayAPI.
              It may consume paid credits even if no opportunities are found or the scan fails.
              Exact credit cost depends on ParlayAPI billing. The attempt counts toward the
              cooldown, rolling daily limit and monthly allowance shared with command-line scans. No Discord messages
              will be sent, no continuous scans will start, and no wagers will be placed.
              It also reads public Kalshi NBA/NHL game-winner data (no Kalshi account or trading key)
              to save observation-only hedge comparisons; no Kalshi orders are placed.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {data?.credits && <CreditNotice credits={data.credits} />}
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
            I understand this one scan may spend paid API credits.
          </label>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction disabled={!confirmed || disabled} onClick={() => void submit()}>
              Confirm credit use and scan once
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
