import { useEffect, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, ShieldCheck, ListChecks, Layers, Scale } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useSaveSettlementReview, getGetScannerDashboardQueryKey, getGetComparisonSheetQueryKey,
  useGetSettlementReviewHistory, getGetSettlementReviewHistoryQueryKey,
} from "@workspace/api-client-react";
import type { HedgeComparison, HedgeSizing, OrderbookLadder, SettlementScenario, SettlementReview, SettlementReviewRevision } from "@workspace/api-client-react";
import { money, num } from "@/lib/scanner";
import { cn } from "@/lib/utils";

export const signedMoney = (n: number) => <span className={cn("tnum", n < 0 ? "text-destructive" : n > 0 ? "text-[hsl(var(--fresh))]" : "")}>{money(n)}</span>;
const cents = (s: string | number) => `${(Number(s) * 100).toFixed(1)}c`;

const RS: Record<string, { label: string; cls: string; hint: string }> = {
  candidate: { label: "Candidate", cls: "border-[hsl(var(--stale)/.4)] bg-[hsl(var(--stale)/.1)] text-[hsl(var(--stale))]", hint: "Positive estimate, but rule equivalence has not been owner-approved." },
  owner_rules_reviewed: { label: "Owner rules reviewed", cls: "border-[hsl(var(--fresh)/.4)] bg-[hsl(var(--fresh)/.1)] text-[hsl(var(--fresh))]", hint: "Owner saved evidence and approved settlement equivalence for this evidence version. Prices still need live verification." },
  incompatible: { label: "Incompatible rules", cls: "border-destructive/40 bg-destructive/10 text-destructive", hint: "Owner marked settlement rules as not equivalent." },
  hedge_only: { label: "Hedge only", cls: "border-primary/25 bg-primary/5 text-primary", hint: "Not positive on both outcomes. Useful only to reduce exposure on an existing bet." },
};

export function ResearchStateBadge({ state }: { state?: string }) {
  if (!state) return null;
  const s = RS[state] ?? { label: state.replace(/_/g, " "), cls: "border-border bg-muted text-muted-foreground", hint: "" };
  return <span title={s.hint} data-testid={`status-research-${state}`} className={cn("inline-flex whitespace-nowrap rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider", s.cls)}>{s.label}</span>;
}

export function CoverageWarning({ text, id }: { text?: string; id?: string | number }) {
  if (!text) return null;
  return <p data-testid={`text-coverage-warning-${id ?? "calc"}`} className="flex gap-2 rounded-md border border-[hsl(var(--stale)/.35)] bg-[hsl(var(--stale)/.08)] px-3 py-2 text-xs"><Layers className="h-3.5 w-3.5 shrink-0 text-[hsl(var(--stale))]" /><span><b>Coverage:</b> {text}</span></p>;
}

export function LadderView({ ladder, allocations }: { ladder?: OrderbookLadder; allocations?: HedgeSizing["allocations"] }) {
  if (!ladder) return <p className="text-xs text-muted-foreground">No saved orderbook ladder for this comparison (older snapshot).</p>;
  const used = new Map((allocations ?? []).map((a) => [a.ask, a.contracts]));
  return (
    <div className="min-w-0 rounded-md border bg-card p-3" data-testid="panel-ladder">
      <div className="mb-2 flex flex-wrap items-center gap-2 font-mono text-[10px] uppercase tracking-wider">
        <span className="text-accent">Saved ask ladder</span>
        <span className={ladder.complete ? "text-[hsl(var(--fresh))]" : "text-[hsl(var(--stale))]"}>{ladder.complete ? "complete" : "incomplete"}</span>
        <span className="text-muted-foreground">depth limit {ladder.depthLimit}</span>
      </div>
      {ladder.levels.length === 0 ? <p className="text-xs text-muted-foreground">No ask levels saved.</p> : (
        <table className="w-full font-mono text-xs">
          <thead><tr className="text-[10px] uppercase text-muted-foreground"><th className="text-left font-normal">Ask</th><th className="text-right font-normal">Available</th><th className="text-right font-normal">Sized here</th></tr></thead>
          <tbody>{ladder.levels.map((l, i) => {
            const u = used.get(l.ask) ?? 0;
            return <tr key={`${l.ask}-${i}`} className={cn(u > 0 && "bg-accent/[0.08]")} data-testid={`row-ladder-${i}`}>
              <td className="py-0.5">{cents(l.ask)}</td><td className="text-right tnum">{num(l.available)}</td><td className="text-right tnum">{u ? num(u) : "--"}</td></tr>;
          })}</tbody>
        </table>
      )}
      <p className="mt-2 break-words text-[10px] text-muted-foreground [overflow-wrap:anywhere]">Provenance: {ladder.provenance || "not recorded"}</p>
      {ladder.issues.length > 0 && <ul className="mt-1 list-disc pl-4 text-[11px] text-[hsl(var(--stale))]">{ladder.issues.map((x, i) => <li key={i}>{x}</li>)}</ul>}
    </div>
  );
}

export function SizingMeta({ s }: { s: HedgeSizing }) {
  const cells: [string, ReactNode][] = [];
  if (s.requestedContracts != null) cells.push(["Requested", num(s.requestedContracts)]);
  if (s.filledContracts != null) cells.push(["Filled (model)", num(s.filledContracts)]);
  if (s.unfilledContracts != null) cells.push(["Unfilled", <span className={cn(s.unfilledContracts > 0 && "text-destructive")}>{num(s.unfilledContracts)}</span>]);
  if (s.vwap != null) cells.push(["VWAP", cents(s.vwap)]);
  if (s.slippageCents != null) cells.push(["Slippage", `${s.slippageCents.toFixed(2)}c`]);
  if (s.modelFee != null) cells.push(["Model fee", money(s.modelFee)]);
  cells.push(["Conservative reserve", money(s.feeEstimate)]);
  if (s.depthComplete != null) cells.push(["Depth complete", s.depthComplete ? "yes" : "no"]);
  if (s.fullySized != null) cells.push(["Fully sized", s.fullySized ? "yes" : "no"]);
  return (
    <div className="mt-3 space-y-2" data-testid="panel-sizing-meta">
      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-md border bg-border font-mono text-xs sm:grid-cols-3">
        {cells.map(([k, v]) => <div key={k} className="bg-card px-2.5 py-2"><div className="text-[10px] uppercase text-muted-foreground">{k}</div><div className="mt-0.5 font-semibold tnum">{v}</div></div>)}
      </div>
      {s.allocations && s.allocations.length > 0 && (
        <table className="w-full font-mono text-xs" data-testid="table-allocations">
          <thead><tr className="text-[10px] uppercase text-muted-foreground"><th className="text-left font-normal">Level</th><th className="text-right font-normal">Avail</th><th className="text-right font-normal">Contracts</th><th className="text-right font-normal">Cost</th><th className="text-right font-normal">Model fee</th></tr></thead>
          <tbody>{s.allocations.map((a, i) => <tr key={i} className="border-t" data-testid={`row-allocation-${i}`}>
            <td className="py-0.5">{cents(a.ask)}</td><td className="text-right tnum">{num(a.available)}</td><td className="text-right tnum">{num(a.contracts)}</td><td className="text-right tnum">{money(Number(a.cost))}</td><td className="text-right tnum">{money(Number(a.modelFee))}</td></tr>)}</tbody>
        </table>
      )}
      <p className="text-[11px] text-muted-foreground" data-testid="text-fee-note">
        Outcomes use the conservative fee reserve, not the model fee.{s.feeNote ? ` ${s.feeNote}` : ""}{s.feeVersion ? ` (fee schedule ${s.feeVersion})` : ""}
      </p>
      {s.feeSpecWarning && <p role="alert" data-testid="text-fee-spec-warning"
        className="flex gap-2 rounded-md border border-[hsl(var(--stale)/.4)] bg-[hsl(var(--stale)/.1)] px-2.5 py-2 text-[11px] font-semibold text-[hsl(var(--stale))]">
        <AlertTriangle className="h-3.5 w-3.5 shrink-0" />{s.feeSpecWarning}
      </p>}
    </div>
  );
}

export function RiskAudit({ rows }: { rows?: SettlementScenario[] }) {
  if (!rows || rows.length === 0) return null;
  return (
    <div className="mt-3 rounded-md border bg-card p-3" data-testid="panel-risk-audit">
      <div className="mb-2 flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-accent"><Scale className="h-3 w-3" />Settlement risk audit</div>
      <ul className="space-y-1.5 text-xs">{rows.map((r, i) => (
        <li key={i} className="grid grid-cols-[1fr_auto] gap-x-3" data-testid={`row-risk-${i}`}>
          <span className="font-semibold">{r.scenario}</span><span className="font-mono">{signedMoney(r.net)}</span>
          <span className="col-span-2 text-[11px] text-muted-foreground">{r.assumption}</span>
        </li>))}</ul>
    </div>
  );
}

export function CompletionChecklist() {
  const items = [
    "Owner has approved settlement rule equivalence for this exact evidence version (both sides).",
    "Manually verify the executable sportsbook price and the live Kalshi ask ladder right now.",
    "Manually verify account balances, bet limits and max contract sizes on both sides.",
    "Manually verify fees on the actual schedule; model fees are estimates.",
    "Record actual fills after placing; partial fills change both outcomes.",
  ];
  return (
    <div className="mt-3 rounded-md border border-primary/20 bg-primary/[0.04] p-3" data-testid="panel-completion-checklist">
      <div className="mb-1.5 flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-primary"><ListChecks className="h-3 w-3" />Before acting</div>
      <ol className="list-decimal space-y-0.5 pl-4 text-[11px]">{items.map((x) => <li key={x}>{x}</li>)}</ol>
      <p className="mt-1.5 text-[11px] text-muted-foreground">Research estimate only. No outcome is guaranteed and this app never places orders.</p>
    </div>
  );
}

export function HedgeResultBody({ sizing, warning, coverageWarning, researchState, riskAudit, quoteStatus, snapshotExpiresAt }: { sizing: HedgeSizing; warning?: string; coverageWarning?: string; researchState?: string; riskAudit?: SettlementScenario[]; quoteStatus?: string; snapshotExpiresAt?: string }) {
  const s = sizing;
  return (
    <div className="space-y-3">
      {snapshotExpiresAt && <p className="text-xs font-semibold text-[hsl(var(--stale))]">Saved snapshot: {Date.parse(snapshotExpiresAt) <= Date.now() ? "stale" : quoteStatus ?? "unknown"}. Expires {snapshotExpiresAt}. Executable freshness remains unverified.</p>}
      {researchState && <ResearchStateBadge state={researchState} />}
      {warning && <p className="flex gap-2 rounded-md border border-[hsl(var(--stale)/.35)] bg-[hsl(var(--stale)/.08)] px-2.5 py-2 text-[11px]"><AlertTriangle className="h-3.5 w-3.5 shrink-0 text-[hsl(var(--stale))]" />{warning}</p>}
      <CoverageWarning text={coverageWarning} />
      <div className={cn("rounded-md border p-3", s.minProfit < 0 ? "border-destructive/30 bg-destructive/[0.05]" : "border-[hsl(var(--fresh)/.3)] bg-[hsl(var(--fresh)/.06)]")}>
        <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">{s.minProfit < 0 ? "Possible loss / min of 2 outcomes" : "Min of 2 outcomes (est.)"}</div>
        <div className="font-mono text-2xl font-bold" data-testid="text-calc-min">{signedMoney(s.minProfit)}</div>
        <div className="mt-1 text-xs">
          {s.improvesWorstCase === undefined ? "Comparison to unhedged min unavailable." : s.improvesWorstCase
            ? <>Improves on the unhedged 2-outcome min of {money(s.unhedgedWorstCase)}.</>
            : <span className="text-destructive">Does not improve the unhedged 2-outcome min of {money(s.unhedgedWorstCase)}.</span>}
        </div>
      </div>
      <dl className="space-y-1 font-mono text-xs">
        {([["Contracts", num(s.contracts)], ["Average price", cents(s.contractPrice)], ["Contract cost", money(s.contractCost)], ["Hedge outlay", money(s.hedgeOutlay)], ["Total outlay", money(s.totalOutlay)], ["Net if book wins", signedMoney(s.netIfSportsbookWins)], ["Net if Kalshi wins", signedMoney(s.netIfKalshiWins)], ["ROI est.", `${s.roiPct.toFixed(2)}%`]] as [string, ReactNode][]).map(([k, v]) => (
          <div key={k} className="flex justify-between"><dt className="text-muted-foreground">{k}</dt><dd className="tnum">{v}</dd></div>
        ))}
      </dl>
      {s.liquidityLimited && <p className="rounded-md border border-destructive/40 bg-destructive/[0.08] px-2.5 py-2 text-xs font-bold text-destructive" data-testid="status-calc-liquidity">Liquidity limited: saved depth cannot cover the full size. The hedge is partial.</p>}
      <SizingMeta s={s} />
      <RiskAudit rows={riskAudit} />
      <CompletionChecklist />
    </div>
  );
}

export const EVIDENCE_FIELDS: [string, string][] = [
  ["sportsbookTermsUrl", "Sportsbook terms URL"], ["sportsbookTerms", "Sportsbook settlement terms"], ["eventOutcomes", "Event outcomes"],
  ["overtime", "Overtime"], ["draw", "Draw"], ["push", "Push"], ["void", "Void"], ["cancellation", "Cancellation"], ["postponement", "Postponement"],
];
const blankEvidence = () => Object.fromEntries(EVIDENCE_FIELDS.map(([k]) => [k, ""])) as Record<string, string>;

export function SettlementReviewPanel({ c }: { c: HedgeComparison }) {
  // Identity changes must remount state and detach pending mutation callbacks.
  // Same-comparison refreshes below may preserve an unsaved draft.
  return <SettlementReviewEditor key={c.id} c={c} />;
}

function SettlementReviewEditor({ c }: { c: HedgeComparison }) {
  const qc = useQueryClient();
  const save = useSaveSettlementReview();
  const history = useGetSettlementReviewHistory(c.id, {
    query: { refetchOnWindowFocus: true },
  });
  const [saved, setSaved] = useState<SettlementReview | undefined>(c.review);
  const [ev, setEv] = useState<Record<string, string>>(() => ({ ...blankEvidence(), ...(c.review?.evidence ?? {}) }));
  const [compatible, setCompatible] = useState<boolean>(c.review?.compatible ?? true);
  const [approve, setApprove] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const signature = JSON.stringify([c.id, c.evidenceVersion, c.review]);
  const initFor = useRef(signature);
  useEffect(() => {
    if (initFor.current === signature) return;
    initFor.current = signature;
    // Refresh server approval while preserving an in-progress evidence draft.
    const hasDraft = EVIDENCE_FIELDS.some(([k]) => ev[k] !== (saved?.evidence[k] ?? "")) ||
      compatible !== (saved?.compatible ?? true);
    setSaved(c.review);
    if (!hasDraft) {
      setEv({ ...blankEvidence(), ...(c.review?.evidence ?? {}) });
      setCompatible(c.review?.compatible ?? true);
    }
    setApprove(false);
  }, [signature, c.review, ev, saved, compatible]);

  const version = c.evidenceVersion ?? saved?.evidenceVersion ?? "";
  const dirty = !saved || compatible !== saved.compatible || EVIDENCE_FIELDS.some(([k]) => (saved.evidence[k] ?? "") !== ev[k]);
  const invalid = EVIDENCE_FIELDS.filter(([k]) => !ev[k].trim() || ev[k].length > 6000).map(([k]) => k);
  const firstSave = !saved;
  const canApproveOnSave = firstSave && compatible;
  const status = saved?.status ?? c.researchState;

  const submit = (approveFlag: boolean) => {
    if (invalid.length || !version || save.isPending) return;
    setErr(null);
    save.mutate({ data: { comparisonId: c.id, evidenceVersion: version, evidence: Object.fromEntries(EVIDENCE_FIELDS.map(([k]) => [k, ev[k].trim()])), compatible, approve: approveFlag } }, {
      onSuccess: (r) => {
        setSaved(r); setEv({ ...blankEvidence(), ...r.evidence }); setCompatible(r.compatible); setApprove(false);
        qc.invalidateQueries({ queryKey: getGetScannerDashboardQueryKey() });
        qc.invalidateQueries({ queryKey: getGetComparisonSheetQueryKey() });
        qc.invalidateQueries({ queryKey: getGetSettlementReviewHistoryQueryKey(c.id) });
      },
      onError: (e) => { const x = e as { data?: { error?: string } | null; message?: string }; setErr(x?.data?.error ?? x?.message ?? "Save failed."); },
    });
  };

  return (
    <div className="mt-3 rounded-md border bg-card p-3" data-testid={`panel-review-${c.id}`}>
      <div className="flex flex-wrap items-center gap-2">
        <ShieldCheck className="h-4 w-4 text-accent" /><span className="font-semibold">Owner settlement review</span>
        <ResearchStateBadge state={status} />
        {saved && <span className={cn("font-mono text-[10px] uppercase", saved.approved ? "text-[hsl(var(--fresh))]" : "text-[hsl(var(--stale))]")} data-testid={`status-review-approved-${c.id}`}>{saved.approved ? "approved" : "not approved"}</span>}
        <span className="ml-auto font-mono text-[10px] text-muted-foreground">evidence v{version || "--"}</span>
      </div>
      {saved && <p className="mt-1 text-[11px] text-muted-foreground">Last saved by {saved.reviewer} at {new Date(saved.reviewedAt).toLocaleString()}.{saved.evidenceVersion !== version && " Evidence version changed since; re-review required."}</p>}
      {!version && <p className="mt-2 text-xs text-destructive">No evidence version on this comparison. Review cannot be saved.</p>}
      <p className="mt-2 text-[11px] text-muted-foreground">Kalshi rules are shown above from the saved comparison. Record the sportsbook side and how each case settles on both sides.</p>
      <div className="mt-2 grid gap-2 md:grid-cols-2">
        {EVIDENCE_FIELDS.map(([k, label]) => {
          const bad = invalid.includes(k) && ev[k] !== "";
          const long = k === "sportsbookTerms" || k === "eventOutcomes";
          return (
            <label key={k} className={cn("block text-[11px] font-semibold", long && "md:col-span-2")}>{label}
              {k === "sportsbookTermsUrl"
                ? <input data-testid={`input-evidence-${k}`} value={ev[k]} maxLength={6000} onChange={(e) => setEv({ ...ev, [k]: e.target.value })} placeholder="https://"
                    className="mt-0.5 w-full rounded-md border bg-background px-2 py-1 font-mono text-xs font-normal outline-none focus:border-accent" />
                : <textarea data-testid={`input-evidence-${k}`} value={ev[k]} maxLength={6000} rows={long ? 3 : 2} onChange={(e) => setEv({ ...ev, [k]: e.target.value })}
                    className="mt-0.5 w-full resize-y rounded-md border bg-background px-2 py-1 text-xs font-normal outline-none focus:border-accent" />}
              {bad && <span className="text-[10px] font-normal text-destructive">Required, max 6000 characters.</span>}
            </label>
          );
        })}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
        <label className="inline-flex items-center gap-1.5"><input type="checkbox" data-testid={`checkbox-compatible-${c.id}`} checked={compatible} onChange={(e) => { setCompatible(e.target.checked); if (!e.target.checked) setApprove(false); }} />Rules are settlement-equivalent</label>
        {firstSave && <label className={cn("inline-flex items-center gap-1.5", !canApproveOnSave && "opacity-40")}><input type="checkbox" data-testid={`checkbox-approve-${c.id}`} disabled={!canApproveOnSave} checked={approve && canApproveOnSave} onChange={(e) => setApprove(e.target.checked)} />Approve with this first save</label>}
      </div>
      {!firstSave && dirty && <p className="mt-2 text-[11px] text-[hsl(var(--stale))]" data-testid={`text-review-dirty-${c.id}`}>Evidence changed. Saving clears any approval; save first, then approve again explicitly.</p>}
      <div className="mt-2 flex flex-wrap gap-2">
        <button data-testid={`button-save-review-${c.id}`} disabled={!dirty || invalid.length > 0 || !version || save.isPending} onClick={() => submit(firstSave && approve && compatible)}
          className="rounded-md bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground transition-all active:scale-[.97] disabled:opacity-40">{save.isPending ? "Saving..." : "Save evidence"}</button>
        {saved && !dirty && saved.compatible && !saved.approved && (
          <button data-testid={`button-approve-review-${c.id}`} disabled={save.isPending || invalid.length > 0 || !version} onClick={() => submit(true)}
            className="rounded-md border border-[hsl(var(--fresh)/.5)] px-3 py-1.5 text-xs font-semibold text-[hsl(var(--fresh))] transition-all hover:bg-[hsl(var(--fresh)/.08)] active:scale-[.97] disabled:opacity-40">Approve rule equivalence</button>
        )}
      </div>
      {err && <p className="mt-2 text-xs text-destructive" data-testid={`status-review-error-${c.id}`}>{err}</p>}
      <ReviewHistory revisions={history.data?.history ?? []} loading={history.isLoading}
        error={history.isError} retry={() => history.refetch()} currentVersion={history.data?.currentEvidenceVersion ?? version}
        comparisonId={c.id} />
      <p className="mt-2 text-[10px] text-muted-foreground">Approval is your own judgment on rule equivalence. It does not verify prices, balances, limits, fees or fills.</p>
    </div>
  );
}

function ReviewHistory({ revisions, loading, error, retry, currentVersion, comparisonId }: {
  revisions: SettlementReviewRevision[];
  loading: boolean;
  error: boolean;
  retry: () => void;
  currentVersion: string;
  comparisonId: number;
}) {
  return (
    <details className="mt-3 rounded-md border bg-background/60 p-2.5" data-testid={`panel-review-history-${comparisonId}`}>
      <summary className="cursor-pointer text-xs font-semibold">
        Review history ({loading ? "loading" : revisions.length})
      </summary>
      {loading ? <p className="mt-2 text-xs text-muted-foreground">Loading private review history…</p>
        : error ? <p className="mt-2 text-xs text-destructive">Review history could not be loaded. <button onClick={retry} className="font-semibold underline">Retry</button></p>
          : revisions.length === 0 ? <p className="mt-2 text-xs text-muted-foreground">No saved review revisions yet.</p>
            : <ol className="mt-2 space-y-2">
              {[...revisions].reverse().map((revision) => <ReviewHistoryEntry key={revision.id} revision={revision}
                currentVersion={currentVersion} />)}
            </ol>}
    </details>
  );
}

function ReviewHistoryEntry({ revision, currentVersion }: {
  revision: SettlementReviewRevision;
  currentVersion: string;
}) {
  const title = revision.event === "approval_invalidated" ? "Approval invalidated"
    : revision.event === "legacy_snapshot" ? "Earlier saved review"
      : revision.review.approved ? "Approved"
        : revision.review.status === "incompatible" ? "Marked incompatible" : "Evidence saved";
  const reason = revision.reason === "source_evidence_changed"
    ? "The source settlement rules changed. This approval no longer applies."
    : revision.reason === "review_evidence_changed"
      ? "The checklist changed. This approval was cleared and must be explicitly reviewed again."
      : null;
  return (
    <li className="rounded border bg-card p-2 text-xs" data-testid={`row-review-revision-${revision.id}`}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <b>{title}</b>
        <span className="text-muted-foreground">{new Date(revision.recordedAt).toLocaleString()}</span>
        <span className="text-muted-foreground">by {revision.reviewer}</span>
      </div>
      {reason && <p className="mt-1 text-[hsl(var(--stale))]">{reason}</p>}
      {revision.event !== "approval_invalidated" && revision.review.approved &&
        revision.evidenceVersion !== currentVersion && !reason &&
        <p className="mt-1 text-[hsl(var(--stale))]">Source evidence changed; this earlier approval is no longer current.</p>}
      <p className="mt-1 break-all font-mono text-[10px] text-muted-foreground">
        Source evidence version: {revision.evidenceVersion}
      </p>
      {revision.invalidatedByEvidenceVersion && <p className="break-all font-mono text-[10px] text-muted-foreground">
        New source version: {revision.invalidatedByEvidenceVersion}
      </p>}
      <details className="mt-1">
        <summary className="cursor-pointer text-[11px] font-semibold text-accent">View saved evidence</summary>
        <dl className="mt-1 grid gap-1 sm:grid-cols-2">
          {EVIDENCE_FIELDS.map(([field, label]) => <div key={field} className="min-w-0">
            <dt className="font-semibold text-muted-foreground">{label}</dt>
            <dd className="whitespace-pre-wrap break-words">{revision.review.evidence[field]}</dd>
          </div>)}
          <div><dt className="font-semibold text-muted-foreground">Rules equivalent</dt>
            <dd>{revision.review.compatible ? "Yes" : "No"}</dd></div>
          <div><dt className="font-semibold text-muted-foreground">Approval recorded</dt>
            <dd>{revision.review.approved ? "Yes" : "No"}</dd></div>
        </dl>
      </details>
    </li>
  );
}
