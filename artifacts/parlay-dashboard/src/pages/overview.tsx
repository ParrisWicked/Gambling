import { Link } from "wouter";
import { ArrowRight } from "lucide-react";
import { PageHead, EmptyPanel } from "@/components/shell";
import { OpportunityRow } from "@/components/opportunity-row";
import { useScanner, num, ago, stamp } from "@/lib/scanner";
import { cn } from "@/lib/utils";

export default function Overview() {
  const { data } = useScanner();
  if (!data) return null;
  const s = data.summary;
  const fresh = data.opportunities.filter((o) => o.quoteStatus === "fresh");
  const recent = [...data.opportunities].sort((a, b) => +new Date(b.observedAt) - +new Date(a.observedAt)).slice(0, 5);
  const stats: [string, string, string?][] = [
    ["Scans run", num(s.totalScans)],
    ["Events observed", num(s.eventsObserved)],
    ["Opportunities logged", num(s.opportunitiesDetected)],
    ["Fresh right now", num(fresh.length), fresh.length ? "fresh" : undefined],
    ["Alerts sent", num(s.alertsSent)],
    ["Errors", num(s.errors), s.errors ? "err" : undefined],
    ["Credits used", num(s.creditsUsed)],
    ["Credits remaining", num(s.creditsRemaining)],
  ];
  const empty = s.totalScans === 0 && data.opportunities.length === 0;
  return (
    <>
      <PageHead kicker="Overview" title="The observation desk" sub={<>Last scan {s.lastScanAt ? <b className="text-foreground">{ago(s.lastScanAt)}</b> : <b className="text-foreground">not recorded yet</b>} / data read {stamp(data.generatedAt)}</>} />
      {!data.hasDatabase && (
        <div className="rise mb-5 rounded-md border border-[hsl(var(--stale)/.35)] bg-[hsl(var(--stale)/.08)] px-4 py-3 text-sm" data-testid="status-no-database">
          <b>No database connected.</b> The dashboard has nowhere to read history from, so every number below is zero by fact, not by estimate.
        </div>
      )}
      <Link href="/hedges" data-testid="link-overview-hedges" className="rise mb-4 flex items-center justify-between gap-3 rounded-md border bg-card px-4 py-2.5 text-sm transition-colors hover:border-accent">
        <span><b>{data.comparisons.length}</b> saved Kalshi hedge comparison{data.comparisons.length === 1 ? "" : "s"} <span className="text-muted-foreground">/ review required</span></span>
        <ArrowRight className="h-4 w-4 text-accent" />
      </Link>
      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-border md:grid-cols-4">
        {stats.map(([k, v, tone], i) => (
          <div key={k} className="rise bg-card p-4" style={{ animationDelay: `${i * 40}ms` }} data-testid={`stat-${k.toLowerCase().replace(/\s+/g, "-")}`}>
            <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">{k}</div>
            <div className={cn("mt-1 font-mono text-2xl font-bold tnum", tone === "fresh" && "text-[hsl(var(--fresh))]", tone === "err" && "text-destructive")}>{v}</div>
          </div>
        ))}
      </div>
      <section className="mt-8">
        <div className="mb-3 flex items-end justify-between">
          <h2 className="text-lg font-bold">Latest snapshots</h2>
          {recent.length > 0 && <Link href="/opportunities" data-testid="link-all-opportunities" className="group flex items-center gap-1 text-sm font-semibold text-accent">All {data.opportunities.length} <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-1" /></Link>}
        </div>
        {recent.length ? (
          <div className="overflow-hidden rounded-lg border bg-card">{recent.map((o, i) => <OpportunityRow key={o.id} o={o} i={i} />)}</div>
        ) : (
          <EmptyPanel
            title={empty ? "Nothing recorded yet, and that is expected" : "No opportunities saved"}
            body={empty
              ? <>No saved scan history is available. Visit the <Link href="/scan" className="font-semibold text-accent underline underline-offset-2">Scan page</Link> to review access and request one scan with explicit credit-use confirmation. Refreshing saved data never spends credits.</>
              : <>Scans have run, but none cleared the minimum ROI of {data.settings.minRoiPct}% within the quote age limit. That is the normal outcome for most scans.</>}
            command={data.settings.scanCommand}
          />
        )}
      </section>
    </>
  );
}
