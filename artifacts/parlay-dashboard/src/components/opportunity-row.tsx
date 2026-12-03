import { useState } from "react";
import { ChevronDown } from "lucide-react";
import { useLocation } from "wouter";
import { DownloadActions } from "@/components/download-actions";
import type { ScannerOpportunity, ScannerLeg } from "@workspace/api-client-react";
import { cn } from "@/lib/utils";
import { QuoteBadge, money, pct, american, stamp, ago } from "@/lib/scanner";

function Leg({ tag, leg, net }: { tag: string; leg: ScannerLeg; net: number }) {
  return (
    <div className="rounded-md border bg-background/60 p-3">
      <div className="flex items-center justify-between">
        <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Leg {tag}</span>
        <span className="text-xs font-semibold">{leg.book}</span>
      </div>
      <div className="mt-1 text-sm font-semibold">{leg.side}</div>
      <dl className="mt-2 grid grid-cols-3 gap-2 font-mono text-xs tnum">
        <div><dt className="text-[10px] text-muted-foreground">Price</dt><dd className="text-sm font-bold">{american(leg.price)}</dd></div>
        <div><dt className="text-[10px] text-muted-foreground">Stake</dt><dd className="text-sm font-bold">{money(leg.stake)}</dd></div>
        <div><dt className="text-[10px] text-muted-foreground">Net if wins</dt><dd className={cn("text-sm font-bold", net >= 0 ? "text-[hsl(var(--fresh))]" : "text-destructive")}>{money(net)}</dd></div>
      </dl>
    </div>
  );
}

export function OpportunityRow({ o, i = 0 }: { o: ScannerOpportunity; i?: number }) {
  const [open, setOpen] = useState(false);
  const [, navigate] = useLocation();
  const openSheet = () => navigate(`/sheet?eventId=${encodeURIComponent(o.eventId)}`);
  const historical = o.quoteStatus !== "fresh";
  return (
    <div className="rise border-b last:border-b-0" style={{ animationDelay: `${Math.min(i, 10) * 30}ms` }} data-testid={`card-opportunity-${o.id}`}>
      <div className="flex items-stretch">
      <button onClick={openSheet} data-testid={`button-open-sheet-${o.id}`} title="Open in Sheet View"
        className="grid min-w-0 flex-1 grid-cols-[1fr_auto] items-center gap-x-4 gap-y-1 py-3 pl-4 pr-2 text-left transition-colors hover:bg-muted/50 md:grid-cols-[1fr_140px_90px_110px]">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <QuoteBadge status={o.quoteStatus} />
            <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">{o.sport}</span>
          </div>
          <div className={cn("mt-1 truncate font-semibold", historical && "text-foreground/70")}>{o.matchup}</div>
          <div className="truncate text-xs text-muted-foreground">{o.marketLabel} / {o.legA.book} vs {o.legB.book}</div>
        </div>
        <div className="hidden font-mono text-xs text-muted-foreground md:block">{ago(o.observedAt)}</div>
        <div className={cn("text-right font-mono text-base font-bold tnum", historical ? "text-muted-foreground" : "text-[hsl(var(--fresh))]")}>{pct(o.roiPct)}</div>
        <div className="hidden text-right font-mono text-sm tnum md:block">{money(o.realProfit)}</div>
      </button>
      <button onClick={() => setOpen(!open)} aria-expanded={open} aria-label="Show details" data-testid={`button-expand-${o.id}`}
        className="flex w-10 shrink-0 items-center justify-center transition-colors hover:bg-muted/50">
        <ChevronDown className={cn("h-4 w-4 text-muted-foreground transition-transform", open && "rotate-180")} />
      </button>
      </div>
      <div className={cn("grid transition-[grid-template-rows] duration-300", open ? "grid-rows-[1fr]" : "grid-rows-[0fr]")}>
        <div className="overflow-hidden">
          <div className="space-y-3 bg-muted/40 px-4 pb-4 pt-2">
            {open && <DownloadActions eventId={o.eventId} compact />}
            {historical && <p className="rounded border border-[hsl(var(--stale)/.3)] bg-[hsl(var(--stale)/.08)] px-3 py-2 text-xs">Historical snapshot, not a current opportunity. Prices have likely moved since {stamp(o.observedAt)}.</p>}
            <div className="grid gap-3 md:grid-cols-2">
              <Leg tag="A" leg={o.legA} net={o.netIfAWins} />
              <Leg tag="B" leg={o.legB} net={o.netIfBWins} />
            </div>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 font-mono text-xs tnum sm:grid-cols-4">
              {[
                ["Target stake", money(o.targetStake)],
                ["Actual outlay", money(o.totalOutlay)],
                ["Worst-case profit", money(o.realProfit)],
                ["ROI", pct(o.roiPct)],
                ["Observed", stamp(o.observedAt)],
                ["Freshness at detection", o.freshness],
                ["Event start", stamp(o.startTime)],
                ["Fingerprint", o.fingerprint.slice(0, 12)],
              ].map(([k, v]) => (
                <div key={k}><dt className="text-[10px] uppercase tracking-wider text-muted-foreground">{k}</dt><dd className="truncate" title={v}>{v}</dd></div>
              ))}
            </dl>
            <p className="text-[11px] text-muted-foreground">Math assumes both quotes are still available at these prices and stakes are accepted in full. Confirm limits and settlement rules (push, void, overtime) manually.</p>
          </div>
        </div>
      </div>
    </div>
  );
}
