import { useState } from "react";
import { Calculator } from "lucide-react";
import { useCalculateScannerHedge } from "@workspace/api-client-react";
import type { ComparisonSheetRow, HedgeCalculation } from "@workspace/api-client-react";
import { useScanner, american, money } from "@/lib/scanner";
import { HedgeResultBody, SettlementReviewPanel, ResearchStateBadge } from "@/components/hedge-tools";

function savedOdds(v: ComparisonSheetRow["values"]): string {
  const a = v["leg_a_american"];
  if (typeof a === "number" && a !== 0) return String(Math.round(a));
  const d = v["leg_a_decimal"];
  if (typeof d === "number" && d > 1) return String(d >= 2 ? Math.round((d - 1) * 100) : Math.round(-100 / (d - 1)));
  return "";
}

export function WhatIfPanel({ row }: { row: ComparisonSheetRow }) {
  const id = Number(row.id.replace(/^kalshi:/, ""));
  const { data } = useScanner();
  const comp = row.comparison ?? data?.comparisons.find((c) => c.id === id);
  const st = row.values["leg_a_stake"];
  const [key0, setKey0] = useState(row.id);
  const [stake, setStake] = useState(typeof st === "number" ? String(st) : "");
  const [odds, setOdds] = useState(savedOdds(row.values) || (comp ? String(comp.americanOdds) : ""));
  const [reqC, setReqC] = useState("");
  const [res, setRes] = useState<{ k: string; r: HedgeCalculation } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const calc = useCalculateScannerHedge();
  if (key0 !== row.id) {
    setKey0(row.id); setStake(typeof st === "number" ? String(st) : ""); setOdds(savedOdds(row.values) || (comp ? String(comp.americanOdds) : "")); setReqC(""); setRes(null); setErr(null);
  }
  const k = `${row.id}|${stake}|${odds}|${reqC}`;
  const sN = Number(stake), oN = Number(odds), rN = Number(reqC);
  const sOk = /^\d+(\.\d{1,2})?$/.test(stake.trim()) && sN >= 0.01 && sN <= 100000;
  const oOk = /^[+-]?\d+$/.test(odds.trim()) && oN !== 0 && Math.abs(oN) <= 100000;
  const rOk = !reqC.trim() || (/^\d+$/.test(reqC.trim()) && rN >= 1 && rN <= 10000);
  const valid = Number.isInteger(id) && id > 0 && sOk && oOk && rOk;
  const run = () => {
    if (!valid || calc.isPending) return;
    const kk = k; setErr(null);
    calc.mutate({ data: { comparisonId: id, sportsbookStake: sN, sportsbookOdds: oN, ...(reqC.trim() ? { requestedContracts: rN } : {}) } }, {
      onSuccess: (r) => setRes({ k: kk, r }),
      onError: (e) => { const x = e as { data?: { error?: string } | null; message?: string }; setErr(x?.data?.error ?? x?.message ?? "Calculation failed."); },
    });
  };
  const shown = res && res.k === k ? res.r : null;
  const inp = "mt-1 w-full rounded-md border bg-background px-2 py-1.5 font-mono text-sm font-normal outline-none focus:border-accent";
  return (
    <section className="rise mt-3 grid gap-4 rounded-lg border bg-card p-4 lg:grid-cols-[300px_minmax(0,1fr)]" data-testid="panel-sheet-what-if">
      <div>
        <div className="flex items-center gap-2"><Calculator className="h-4 w-4 text-accent" /><h2 className="font-bold">What-if hedge</h2></div>
        <p className="mt-1 text-xs text-muted-foreground">Recalculates comparison #{id} against its saved snapshot. Saved sheet rows stay unchanged. No scans, nothing saved.</p>
        {comp && <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px]"><span className="truncate font-semibold">{comp.matchup}</span><ResearchStateBadge state={comp.researchState} /></div>}
        <label className="mt-3 block text-xs font-semibold">Stake (USD)<input data-testid="input-whatif-stake" inputMode="decimal" value={stake} onChange={(e) => setStake(e.target.value)} className={inp} /></label>
        {stake && !sOk && <p className="mt-1 text-[11px] text-destructive">$0.01 to $100,000, max 2 decimals.</p>}
        <label className="mt-2 block text-xs font-semibold">Odds (American)<input data-testid="input-whatif-odds" inputMode="numeric" value={odds} onChange={(e) => setOdds(e.target.value)} className={inp} /></label>
        {odds && !oOk && <p className="mt-1 text-[11px] text-destructive">Nonzero whole American odds.</p>}
        <label className="mt-2 block text-xs font-semibold">Requested contracts <span className="font-normal text-muted-foreground">(optional)</span><input data-testid="input-whatif-contracts" inputMode="numeric" value={reqC} onChange={(e) => setReqC(e.target.value)} placeholder="auto-size" className={inp} /></label>
        {reqC && !rOk && <p className="mt-1 text-[11px] text-destructive">Whole number 1 to 10,000.</p>}
        <p className="mt-1 text-[11px] text-muted-foreground">Saved row: {typeof st === "number" ? money(st) : "--"}{savedOdds(row.values) ? ` at ${american(Number(savedOdds(row.values)))}` : ""}</p>
        <button data-testid="button-whatif-calculate" disabled={!valid || calc.isPending} onClick={run} className="mt-3 w-full rounded-md bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground transition-all active:scale-[.98] disabled:opacity-40">{calc.isPending ? "Calculating..." : "Calculate what-if"}</button>
        {err && <p className="mt-2 text-xs text-destructive" data-testid="status-whatif-error">{err} <button onClick={run} className="font-semibold text-accent hover:underline">Retry</button></p>}
      </div>
      <div className="min-w-0">
        {calc.isPending ? <div className="space-y-2"><div className="h-4 animate-pulse rounded bg-muted" /><div className="h-24 animate-pulse rounded bg-muted" /></div>
          : shown ? <div data-testid="panel-whatif-result"><HedgeResultBody sizing={shown.sizing} warning={shown.warning} coverageWarning={shown.coverageWarning} researchState={shown.researchState} riskAudit={shown.riskAudit} quoteStatus={shown.quoteStatus} snapshotExpiresAt={shown.snapshotExpiresAt} /></div>
          : <div className="grid h-full place-items-center rounded-md border border-dashed p-6 text-center text-xs text-muted-foreground">Adjust stake, odds or contracts and calculate. Results appear here, separate from the saved sheet.</div>}
        {comp ? <SettlementReviewPanel key={comp.id} c={comp} /> : <p className="mt-3 text-xs text-muted-foreground">Comparison #{id} is not in the current dashboard data, so settlement review is unavailable here.</p>}
      </div>
    </section>
  );
}
