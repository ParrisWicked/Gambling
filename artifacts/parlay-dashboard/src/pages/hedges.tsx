import { useMemo, useState, type ReactNode } from "react";
import { ChevronDown, Search, Calculator, AlertTriangle, ExternalLink, Info } from "lucide-react";
import { useCalculateScannerHedge } from "@workspace/api-client-react";
import type { HedgeComparison, HedgeSizing, HedgeCalculation } from "@workspace/api-client-react";
import { Link, useLocation } from "wouter";
import { PageHead, EmptyPanel } from "@/components/shell";
import { DownloadActions } from "@/components/download-actions";
import { useScanner, money, pct, american, num, ago, stamp } from "@/lib/scanner";
import { cn } from "@/lib/utils";
import { ResearchStateBadge, CoverageWarning, LadderView, SizingMeta, RiskAudit, CompletionChecklist, SettlementReviewPanel, HedgeResultBody } from "@/components/hedge-tools";

const QS: Record<string, { label: string; cls: string; hint: string }> = {
  snapshot: { label: "Snapshot <30s", cls: "bg-[hsl(var(--fresh)/.12)] text-[hsl(var(--fresh))] border-[hsl(var(--fresh)/.3)]", hint: "Kalshi REST snapshot was within 30s and the sportsbook quote was fresh at save time. This is not verified live exchange pricing." },
  stale: { label: "Stale", cls: "bg-[hsl(var(--stale)/.12)] text-[hsl(var(--stale))] border-[hsl(var(--stale)/.3)]", hint: "Snapshot is older than its window. Historical only." },
  unknown: { label: "Unknown age", cls: "bg-muted text-muted-foreground border-border", hint: "Quote age could not be determined. Treat as historical." },
};

function HedgeQuoteBadge({ status }: { status: string }) {
  const s = QS[status] ?? QS.unknown;
  return (
    <span title={s.hint} data-testid={`status-hedge-quote-${status}`} className={cn("inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider", s.cls)}>
      <span className="h-1.5 w-1.5 rounded-full bg-current" />{s.label}
    </span>
  );
}

function ClassBadge({ c }: { c: HedgeComparison["classification"] }) {
  const arb = c === "potential_arbitrage";
  return (
    <span title={arb ? "Positive after-fee estimate on both outcomes from saved snapshot. Not verified." : "At least one outcome is not positive after estimated fees."}
      className={cn("inline-flex whitespace-nowrap rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider",
        arb ? "border-accent/40 bg-accent/10 text-accent" : "border-primary/20 bg-primary/5 text-primary")}>
      {arb ? "Potential arb / review" : "Hedge"}
    </span>
  );
}

const signed = (n: number) => <span className={cn("tnum", n < 0 ? "text-destructive" : n > 0 ? "text-[hsl(var(--fresh))]" : "")}>{money(n)}</span>;

export default function Hedges() {
  const { data } = useScanner();
  const [q, setQ] = useState("");
  const [sport, setSport] = useState("all");
  const [cls, setCls] = useState("all");
  const [qs, setQs] = useState("all");
  const [open, setOpen] = useState<number | null>(null);

  const comps = useMemo(() => data?.comparisons ?? [], [data]);
  const sports = useMemo(() => Array.from(new Set(comps.map((c) => c.sport))).sort(), [comps]);
  const rows = useMemo(() => {
    const t = q.trim().toLowerCase();
    return comps.filter((c) =>
      (sport === "all" || c.sport === sport) && (cls === "all" || c.classification === cls) && (qs === "all" || c.quoteStatus === qs) &&
      (!t || [c.matchup, c.sportsbook, c.sportsbookTeam, c.ticker, c.yesTeam, c.contractQuestion].some((v) => v.toLowerCase().includes(t))));
  }, [comps, q, sport, cls, qs]);

  if (!data) return null;
  const k = data.kalshi;

  return (
    <>
      <PageHead kicker="Kalshi x NJ books" title="Hedge comparisons"
        sub={<>Saved sportsbook prices paired with public Kalshi game-winner contracts. Every row needs settlement review. Nothing here is a verified or guaranteed arbitrage, and nothing places a trade.</>} />

      <KalshiStrip k={k} />
      <ScopeNote />

      {comps.length === 0 ? (
        <EmptyPanel title="No saved Kalshi comparisons yet"
          body={<>Comparisons appear after a confirmed scan finds an NBA or NHL pregame game-winner market on both a NJ sportsbook and Kalshi. Visit the <Link href="/dashboard" className="font-semibold text-accent underline underline-offset-2">Overview</Link> to review scan status and request a confirmed scan. This page only reads saved data and never starts a scan on its own.</>} />
      ) : (
        <div className="grid min-w-0 grid-cols-1 gap-5 xl:grid-cols-[minmax(0,1fr)_340px]">
          <section className="min-w-0">
            <div className="rise mb-3 flex flex-wrap items-center gap-2">
              <label className="relative min-w-[180px] flex-1">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                <input data-testid="input-hedge-search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Team, book, ticker"
                  className="w-full rounded-md border bg-card py-1.5 pl-8 pr-2 text-sm outline-none transition-colors focus:border-accent" />
              </label>
              <Sel id="sport" v={sport} set={setSport} opts={[["all", "All sports"], ...sports.map((s) => [s, s.toUpperCase()] as [string, string])]} />
              <Sel id="class" v={cls} set={setCls} opts={[["all", "All types"], ["potential_arbitrage", "Potential arb"], ["hedge", "Hedge"]]} />
              <Sel id="quote" v={qs} set={setQs} opts={[["all", "Any quote age"], ["snapshot", "Snapshot"], ["stale", "Stale"], ["unknown", "Unknown"]]} />
            </div>
            <div className="mb-2 font-mono text-[10px] uppercase tracking-wider text-muted-foreground" data-testid="text-hedge-count">{rows.length} of {comps.length} saved</div>
            {rows.length === 0 ? (
              <div className="rounded-lg border border-dashed bg-card p-6 text-center text-sm text-muted-foreground" data-testid="status-hedge-filtered-empty">
                No comparisons match these filters.
                <button data-testid="button-clear-filters" onClick={() => { setQ(""); setSport("all"); setCls("all"); setQs("all"); }} className="ml-2 font-semibold text-accent underline-offset-2 hover:underline">Clear filters</button>
              </div>
            ) : (
              <div className="space-y-2">
                {rows.map((c, i) => <ComparisonCard key={c.id} c={c} i={i} open={open === c.id} toggle={() => setOpen(open === c.id ? null : c.id)} />)}
              </div>
            )}
          </section>
          <HedgeCalculator comps={comps} />
        </div>
      )}
    </>
  );
}

function Sel({ id, v, set, opts }: { id: string; v: string; set: (s: string) => void; opts: [string, string][] }) {
  return (
    <select data-testid={`select-${id}`} value={v} onChange={(e) => set(e.target.value)} className="rounded-md border bg-card px-2 py-1.5 text-sm outline-none focus:border-accent">
      {opts.map(([val, l]) => <option key={val} value={val}>{l}</option>)}
    </select>
  );
}

function KalshiStrip({ k }: { k: NonNullable<ReturnType<typeof useScanner>["data"]>["kalshi"] }) {
  const items: [string, ReactNode][] = [
    ["Kalshi status", k.status],
    ["Last Kalshi scan", ago(k.lastScanAt)],
    ["Sports", k.supportedSports.map((s) => s.toUpperCase()).join(", ") || "--"],
    ["Snapshot window", `${k.snapshotSeconds}s`],
    ["Orderbooks / sport", num(k.maxOrderbooksPerSport)],
    ["Trading key", k.requiresTradingKey ? "required" : "not used"],
  ];
  return (
    <div className="rise mb-4 grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-border sm:grid-cols-3 lg:grid-cols-6" data-testid="panel-kalshi-status">
      <div className="contents">
      {items.map(([l, v]) => (
        <div key={l} className="bg-card px-3 py-2.5">
          <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">{l}</div>
          <div className="mt-0.5 truncate text-sm font-semibold">{v}</div>
        </div>
      ))}
      </div>
      {(k.message || k.runs.length > 0) && (
        <div className="bg-card px-3 py-2.5 sm:col-span-3 lg:col-span-6 col-span-2" data-testid="panel-kalshi-runs">
          {k.message && <p className="text-xs" data-testid="text-kalshi-message"><span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">Message </span>{k.message}</p>}
          {k.runs.length > 0 && (
            <ul className="mt-1.5 space-y-1 font-mono text-[11px]">
              {k.runs.slice(0, 6).map((r) => (
                <li key={r.id} className="flex min-w-0 flex-wrap gap-x-3" data-testid={`row-kalshi-run-${r.id}`}>
                  <span className="uppercase">{r.sport}</span>
                  <span className={cn(/error|fail/i.test(r.status) ? "text-destructive" : "text-muted-foreground")}>{r.status}</span>
                  <span className="text-muted-foreground">{ago(r.ranAt)}</span>
                  <span className="text-muted-foreground">{r.marketsMatched} matched / {r.comparisonsSaved} saved</span>
                  {r.message && <span className="min-w-0 break-words [overflow-wrap:anywhere]">{r.message}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {k.feeSpecWarning && (
        <div role="alert" className="col-span-2 flex items-start gap-2 border-t border-[hsl(var(--stale)/.35)] bg-[hsl(var(--stale)/.08)] px-3 py-2.5 text-xs sm:col-span-3 lg:col-span-6" data-testid="panel-fee-spec-warning">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[hsl(var(--stale))]" />
          <div><b>Fee schedule research warning</b><p className="mt-0.5">{k.feeSpecWarning}</p>
            <p className="mt-1 text-[10px] text-muted-foreground">Verified {k.feeSpecCheckedAt} · review due {k.feeSpecReviewDueAt} · {k.feeSpecVersion}</p>
          </div>
        </div>
      )}
    </div>
  );
}

function ScopeNote() {
  return (
    <details className="rise group mb-5 rounded-lg border border-accent/30 bg-accent/[0.06] px-4 py-3 text-sm" data-testid="panel-scope">
      <summary className="flex cursor-pointer list-none items-center gap-2 font-semibold">
        <Info className="h-4 w-4 text-accent" /> Supported: NBA and NHL pregame game winners only
        <ChevronDown className="ml-auto h-4 w-4 transition-transform group-open:rotate-180" />
      </summary>
      <ul className="mt-2 space-y-1 text-foreground/80">
        <li>NFL is excluded: ties can settle differently on a sportsbook moneyline than on a Kalshi winner contract.</li>
        <li>MLB is excluded: doubleheaders and postponements make game matching and settlement ambiguous.</li>
        <li>Spreads, totals, props and live markets are not compared.</li>
        <li>"Snapshot" means a Kalshi REST snapshot within 30s plus a fresh sportsbook quote at save time. It is not verified current exchange pricing.</li>
        <li>Fees shown are a conservative estimate. Sportsbook and Kalshi rules can still differ for overtime, cancellations, or postponement; read both before relying on any row.</li>
      </ul>
    </details>
  );
}

function ComparisonCard({ c, i, open, toggle }: { c: HedgeComparison; i: number; open: boolean; toggle: () => void }) {
  const s = c.sizing;
  const [, navigate] = useLocation();
  return (
    <article className={cn("rise overflow-hidden rounded-lg border bg-card transition-colors", open && "border-primary/30")} style={{ animationDelay: `${Math.min(i, 10) * 30}ms` }} data-testid={`card-comparison-${c.id}`}>
      <div className="flex items-stretch">
      <button onClick={() => navigate(`/sheet?eventId=${encodeURIComponent(c.eventId)}`)} data-testid={`button-open-sheet-${c.id}`} title="Open in Sheet View" className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-2 py-3 pl-4 pr-2 text-left hover:bg-muted/40">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">{c.sport}</span>
            <ClassBadge c={c.classification} />
            <HedgeQuoteBadge status={c.quoteStatus} />
            {c.researchState ? <ResearchStateBadge state={c.researchState} /> : <span className="rounded border border-border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-muted-foreground">Review required</span>}
            {c.coverageWarning && <span title={c.coverageWarning} className="rounded border border-[hsl(var(--stale)/.4)] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-[hsl(var(--stale))]">Coverage</span>}
          </div>
          <div className="mt-1 truncate font-bold" data-testid={`text-matchup-${c.id}`}>{c.matchup}</div>
          <div className="truncate text-xs text-muted-foreground">{c.sportsbook} {c.sportsbookTeam} {american(c.americanOdds)} / Kalshi {c.contractSide.toUpperCase()} {c.ticker} @ {(c.contractPrice * 100).toFixed(1)}c</div>
        </div>
        <div className="flex items-center gap-4 font-mono text-sm">
          <div className="text-right"><div className="text-[10px] uppercase text-muted-foreground">Min (2 outcomes)</div>{signed(s.minProfit)}</div>
          <div className="text-right"><div className="text-[10px] uppercase text-muted-foreground">ROI est.</div><span className={cn("tnum", s.roiPct < 0 && "text-destructive")}>{pct(s.roiPct)}</span></div>
        </div>
      </button>
      <button onClick={toggle} data-testid={`button-expand-${c.id}`} aria-expanded={open} aria-label="Show details" className="flex w-10 shrink-0 items-center justify-center hover:bg-muted/40">
        <ChevronDown className={cn("h-4 w-4 transition-transform", open && "rotate-180")} />
      </button>
      </div>
      {open && (
        <div className="rise border-t bg-background/40 px-4 py-4 text-sm">
          <DownloadActions eventId={c.eventId} compact className="mb-3" />
          {c.warning && <p className="mb-3 flex gap-2 rounded-md border border-[hsl(var(--stale)/.35)] bg-[hsl(var(--stale)/.08)] px-3 py-2 text-xs"><AlertTriangle className="h-3.5 w-3.5 shrink-0 text-[hsl(var(--stale))]" />{c.warning}</p>}
          {c.coverageWarning && <div className="mb-3"><CoverageWarning text={c.coverageWarning} id={c.id} /></div>}
          <div className="grid gap-3 md:grid-cols-2">
            <Leg title={`Sportsbook / ${c.sportsbook}`} rows={[
              ["Pick", c.sportsbookTeam], ["Odds", american(c.americanOdds)], ["Stake", money(s.sportsbookStake)],
              ["Freshness", c.sportsbookFreshness], ["Quote time", stamp(c.sportsbookQuoteTime)],
            ]} />
            <Leg title={`Kalshi / ${c.ticker}`} rows={[
              ["Contract", c.contractQuestion], ["Side", `${c.contractSide.toUpperCase()} (YES = ${c.yesTeam})`], ["Price", `${(c.contractPrice * 100).toFixed(1)}c`],
              ["Available depth", `${num(c.availableContracts)} contracts`], ["Contracts sized", num(s.contracts)],
              ["Fee estimate", `${money(s.feeEstimate)} (${c.feeType}, x${c.feeMultiplier})`], ["Snapshot expires", stamp(c.snapshotExpiresAt)],
            ]} />
          </div>
          <SizingGrid s={s} />
          <SizingMeta s={s} />
          <div className="mt-3"><LadderView ladder={c.ladder} allocations={s.allocations} /></div>
          <RiskAudit rows={c.riskAudit} />
          <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-muted-foreground">
            <span>Start {stamp(c.startTime)}</span><span>Observed {stamp(c.observedAt)} ({ago(c.observedAt)})</span><span>Event {c.eventId}</span>
          </div>
          <div className="mt-3 space-y-2">
            <Rule label="Primary rules" text={c.rulesPrimary} />
            <Rule label="Secondary rules" text={c.rulesSecondary} />
            {c.contractTermsUrl && <a href={c.contractTermsUrl} target="_blank" rel="noreferrer" data-testid={`link-terms-${c.id}`} className="inline-flex items-center gap-1 text-xs font-semibold text-accent hover:underline">Full Kalshi details / terms <ExternalLink className="h-3 w-3" /></a>}
          </div>
          <SettlementReviewPanel c={c} />
          <CompletionChecklist />
        </div>
      )}
    </article>
  );
}

function Leg({ title, rows }: { title: string; rows: [string, ReactNode][] }) {
  return (
    <div className="min-w-0 rounded-md border bg-card p-3">
      <div className="mb-2 min-w-0 break-words font-mono text-[10px] uppercase tracking-wider text-accent">{title}</div>
      <dl className="space-y-1">{rows.map(([k, v]) => <div key={k} className="flex min-w-0 justify-between gap-3 text-xs"><dt className="shrink-0 text-muted-foreground">{k}</dt><dd className="min-w-0 break-words text-right font-medium [overflow-wrap:anywhere]">{v}</dd></div>)}</dl>
    </div>
  );
}

function Rule({ label, text }: { label: string; text: string }) {
  return (
    <div>
      <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">{label}</div>
      <p className="mt-0.5 whitespace-pre-wrap rounded bg-muted/60 px-3 py-2 text-xs leading-relaxed">{text || "Not provided in saved snapshot."}</p>
    </div>
  );
}

function SizingGrid({ s }: { s: HedgeSizing }) {
  const cells: [string, ReactNode][] = [
    ["Contract cost", money(s.contractCost)], ["Fee estimate", money(s.feeEstimate)], ["Hedge outlay", money(s.hedgeOutlay)], ["Total outlay", money(s.totalOutlay)],
    ["Net if book wins", signed(s.netIfSportsbookWins)], ["Net if Kalshi wins", signed(s.netIfKalshiWins)], ["Min (2 outcomes)", signed(s.minProfit)], ["Unhedged min", signed(s.unhedgedWorstCase)],
  ];
  return (
    <>
      {s.liquidityLimited && <p className="mt-3 flex items-center gap-2 rounded-md border border-destructive/30 bg-destructive/[0.07] px-3 py-2 text-xs font-semibold text-destructive" data-testid="status-liquidity-limited"><AlertTriangle className="h-3.5 w-3.5" />Liquidity limited: saved depth could not fill the full hedge. Outcomes reflect partial size.</p>}
      <div className="mt-3 grid grid-cols-2 gap-px overflow-hidden rounded-md border bg-border font-mono text-xs sm:grid-cols-4">
        {cells.map(([k, v]) => <div key={k} className="bg-card px-2.5 py-2"><div className="text-[10px] uppercase text-muted-foreground">{k}</div><div className="mt-0.5 font-semibold tnum">{v}</div></div>)}
      </div>
    </>
  );
}

function HedgeCalculator({ comps }: { comps: HedgeComparison[] }) {
  const [id, setId] = useState<string>("");
  const [stake, setStake] = useState("");
  const [odds, setOdds] = useState("");
  const [reqC, setReqC] = useState("");
  const [result, setResult] = useState<{ key: string; r: HedgeCalculation } | null>(null);
  const [err, setErr] = useState<{ key: string; message: string } | null>(null);
  const calc = useCalculateScannerHedge();
  const key = `${id}|${stake}|${odds}|${reqC}`;
  const stakeN = Number(stake);
  const oddsN = Number(odds);
  const stakeOk = /^\d+(\.\d{1,2})?$/.test(stake.trim()) && stakeN >= 0.01 && stakeN <= 100000;
  const oddsOk = /^[+-]?\d+$/.test(odds.trim()) && oddsN !== 0 && Math.abs(oddsN) <= 100000;
  const reqN = Number(reqC);
  const reqOk = !reqC.trim() || (/^\d+$/.test(reqC.trim()) && reqN >= 1 && reqN <= 10000);
  const valid = !!id && stakeOk && oddsOk && reqOk;
  const shown = result && result.key === key ? result.r : null;
  const sel = comps.find((c) => String(c.id) === id);
  const shownStatus = shown?.quoteStatus === "snapshot" &&
    (Date.parse(shown.snapshotExpiresAt) <= Date.now() || sel?.quoteStatus !== "snapshot")
    ? "stale" : shown?.quoteStatus ?? "unknown";

  const reset = () => { setResult(null); setErr(null); calc.reset(); };
  const run = () => {
    if (!valid || calc.isPending) return;
    const k = key;
    setErr(null);
    calc.mutate({ data: { comparisonId: Number(id), sportsbookStake: stakeN, sportsbookOdds: oddsN, ...(reqC.trim() ? { requestedContracts: reqN } : {}) } }, {
      onSuccess: (r) => setResult({ key: k, r }),
      onError: (e) => { const x = e as { data?: { error?: string } | null; message?: string }; setErr({ key: k, message: x?.data?.error ?? x?.message ?? "Calculation failed." }); },
    });
  };

  return (
    <aside className="rise min-w-0 self-start rounded-lg border bg-card p-4 xl:sticky xl:top-4" style={{ animationDelay: "80ms" }} data-testid="panel-hedge-calculator">
      <div className="flex items-center gap-2"><Calculator className="h-4 w-4 text-accent" /><h2 className="font-bold">Existing-bet hedge</h2></div>
      <p className="mt-1 text-xs text-muted-foreground">Enter the stake you actually placed. Calculated against the saved snapshot only. No provider requests, no credits, nothing saved.</p>
      <label className="mt-3 block text-xs font-semibold">Comparison
        <select data-testid="select-calc-comparison" value={id} onChange={(e) => { const v = e.target.value; setId(v); const c = comps.find((x) => String(x.id) === v); setOdds(c ? String(c.americanOdds) : ""); reset(); }} className="mt-1 w-full rounded-md border bg-background px-2 py-1.5 text-sm font-normal outline-none focus:border-accent">
          <option value="">Select a saved comparison</option>
          {comps.map((c) => <option key={c.id} value={c.id}>{c.matchup} / {c.sportsbook} {c.sportsbookTeam} {american(c.americanOdds)}</option>)}
        </select>
      </label>
      {sel && <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground"><HedgeQuoteBadge status={sel.quoteStatus} /> observed {ago(sel.observedAt)}</div>}
      <label className="mt-3 block text-xs font-semibold">Sportsbook stake (USD)
        <input data-testid="input-calc-stake" inputMode="decimal" type="number" min={0.01} max={100000} step="0.01" value={stake}
          onChange={(e) => { setStake(e.target.value); reset(); }} onKeyDown={(e) => e.key === "Enter" && run()} placeholder="0.00"
          className="mt-1 w-full rounded-md border bg-background px-2 py-1.5 font-mono text-sm font-normal outline-none focus:border-accent" />
      </label>
      {stake && !stakeOk && <p className="mt-1 text-[11px] text-destructive" data-testid="text-stake-error">Enter $0.01 to $100,000 with at most 2 decimals. Inputs are not rounded for you.</p>}
      <label className="mt-3 block text-xs font-semibold">Actual placed odds (American)
        <input data-testid="input-calc-odds" inputMode="numeric" value={odds} onChange={(e) => { setOdds(e.target.value); reset(); }} onKeyDown={(e) => e.key === "Enter" && run()} placeholder="+150 or -120"
          className="mt-1 w-full rounded-md border bg-background px-2 py-1.5 font-mono text-sm font-normal outline-none focus:border-accent" />
      </label>
      {sel && <p className="mt-1 text-[11px] text-muted-foreground">Prefilled from saved price {american(sel.americanOdds)}. Change it to the odds on your ticket.</p>}
      {odds && !oddsOk && <p className="mt-1 text-[11px] text-destructive" data-testid="text-odds-error">Use nonzero whole American odds between -100,000 and +100,000.</p>}
      <label className="mt-3 block text-xs font-semibold">Requested contracts <span className="font-normal text-muted-foreground">(optional)</span>
        <input data-testid="input-calc-contracts" inputMode="numeric" value={reqC} onChange={(e) => { setReqC(e.target.value); reset(); }} onKeyDown={(e) => e.key === "Enter" && run()} placeholder="auto-size"
          className="mt-1 w-full rounded-md border bg-background px-2 py-1.5 font-mono text-sm font-normal outline-none focus:border-accent" />
      </label>
      {reqC && !reqOk && <p className="mt-1 text-[11px] text-destructive" data-testid="text-contracts-error">Whole number from 1 to 10,000, or leave blank.</p>}
      <button data-testid="button-calculate" disabled={!valid || calc.isPending} onClick={run}
        className="mt-3 w-full rounded-md bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground transition-all active:scale-[.98] disabled:opacity-40">
        {calc.isPending ? "Calculating..." : "Calculate hedge"}
      </button>

      {calc.isPending && <div className="mt-4 space-y-2"><div className="h-4 animate-pulse rounded bg-muted" /><div className="h-16 animate-pulse rounded bg-muted" /></div>}
      {err && err.key === key && (
        <div className="rise mt-4 rounded-md border border-destructive/30 bg-destructive/[0.06] p-3 text-xs" data-testid="status-calc-error">
          <b className="text-destructive">Could not calculate.</b> {err.message}
          <button data-testid="button-calc-retry" onClick={run} className="ml-2 font-semibold text-accent hover:underline">Retry</button>
        </div>
      )}
      {shown && !calc.isPending && (
        <div className="rise mt-4 space-y-3" data-testid="panel-calc-result">
          <div className="flex flex-wrap items-center gap-2"><HedgeQuoteBadge status={shownStatus} /><span className="font-mono text-[11px]" data-testid="text-calc-odds">at {american(shown.americanOdds)}</span>
            {shownStatus !== "snapshot" && <span className="text-[11px] font-semibold text-[hsl(var(--stale))]">Old snapshot: prices have likely moved</span>}</div>
          <HedgeResultBody sizing={shown.sizing} warning={shown.warning} coverageWarning={shown.coverageWarning} researchState={shown.researchState} riskAudit={shown.riskAudit} />
        </div>
      )}
    </aside>
  );
}
