import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import { Link } from "wouter";
import { PageHead, EmptyPanel } from "@/components/shell";
import { OpportunityRow } from "@/components/opportunity-row";
import { ago, num, useScanner } from "@/lib/scanner";
import { cn } from "@/lib/utils";

const STATUSES = ["all", "fresh", "stale", "unknown"] as const;
const SORTS = { recent: "Newest", roi: "Highest ROI", start: "Event start" } as const;
const SPORT_LABELS: Record<string, string> = {
  basketball_nba: "Basketball (NBA)",
  icehockey_nhl: "Hockey (NHL)",
  americanfootball_nfl: "Football (NFL)",
  baseball_mlb: "Baseball (MLB)",
};

export default function Opportunities() {
  const { data } = useScanner(5000);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<(typeof STATUSES)[number]>("all");
  const [sport, setSport] = useState("all");
  const [sort, setSort] = useState<keyof typeof SORTS>("recent");
  const opps = data?.opportunities ?? [];
  const sports = useMemo(
    () => Array.from(new Set([...(data?.settings.sports ?? []), ...opps.map((o) => o.sport)])).sort(),
    [data?.settings.sports, opps],
  );
  const sportCounts = useMemo(
    () => opps.reduce<Record<string, number>>((counts, opportunity) => {
      counts[opportunity.sport] = (counts[opportunity.sport] ?? 0) + 1;
      return counts;
    }, {}),
    [opps],
  );
  const selectedSportHasNoOpportunities = sport !== "all" && (sportCounts[sport] ?? 0) === 0;
  const list = useMemo(() => {
    const t = q.trim().toLowerCase();
    return opps
      .filter((o) => status === "all" || o.quoteStatus === status)
      .filter((o) => sport === "all" || o.sport === sport)
      .filter((o) => !t || [o.matchup, o.marketLabel, o.legA.book, o.legB.book, o.legA.side, o.legB.side].join(" ").toLowerCase().includes(t))
      .sort((a, b) => sort === "roi" ? b.roiPct - a.roiPct : sort === "start" ? +new Date(a.startTime) - +new Date(b.startTime) : +new Date(b.observedAt) - +new Date(a.observedAt));
  }, [opps, q, status, sport, sort]);
  if (!data) return null;
  const count = (s: string) => (s === "all" ? opps.length : opps.filter((o) => o.quoteStatus === s).length);
  const latestScanBySport = new Map<string, (typeof data.scans)[number]>();
  for (const scan of [...data.scans].sort((a, b) => +new Date(b.ranAt) - +new Date(a.ranAt))) {
    if (!latestScanBySport.has(scan.sport)) latestScanBySport.set(scan.sport, scan);
  }

  return (
    <>
      <PageHead kicker="Saved snapshots" title="Opportunities" sub="Opportunity cards show saved arbitrage gaps. Scan results below show every supported sport, including runs with no opportunities." />
      <section className="rise mb-5 rounded-lg border bg-card p-3" aria-labelledby="sport-scan-results-title" data-testid="section-sport-scan-results">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 id="sport-scan-results-title" className="text-sm font-bold">Latest scan results by sport</h2>
          <Link href="/sheet" data-testid="link-all-sport-snapshots" className="text-xs font-semibold text-accent underline underline-offset-2">Browse saved odds</Link>
        </div>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
          {sports.map((supportedSport) => {
            const scan = latestScanBySport.get(supportedSport);
            const failed = !!scan && (scan.status !== "ok" || !!scan.errorMessage);
            return (
              <article key={supportedSport} className="min-w-0 rounded-md border bg-background p-3" data-testid={`sport-scan-result-${supportedSport}`}>
                <div className="flex items-start justify-between gap-2">
                  <span className="min-w-0 text-xs font-semibold">{SPORT_LABELS[supportedSport] ?? supportedSport}</span>
                  <span className={cn("shrink-0 rounded px-1.5 py-0.5 font-mono text-[9px] uppercase", !scan ? "bg-muted text-muted-foreground" : failed ? "bg-destructive/10 text-destructive" : "bg-[hsl(var(--fresh)/.12)] text-[hsl(var(--fresh))]")}>
                    {!scan ? "No run" : failed ? "Check" : "OK"}
                  </span>
                </div>
                {scan ? (
                  <>
                    <p className="mt-2 text-[11px] text-muted-foreground">{num(scan.eventsFound)} events · {num(scan.arbsDetected)} opportunities</p>
                    <time className="mt-1 block font-mono text-[10px] text-muted-foreground" dateTime={scan.ranAt} title={new Date(scan.ranAt).toLocaleString()}>{ago(scan.ranAt)}</time>
                  </>
                ) : <p className="mt-2 text-[11px] text-muted-foreground">Not scanned yet</p>}
              </article>
            );
          })}
        </div>
      </section>
      {opps.length === 0 ? (
        <EmptyPanel title="No saved opportunities" body="When a scan finds a gap above your minimum ROI, it lands here with both legs, stakes, and payout math. Nothing has been saved yet." command={data.settings.scanCommand} />
      ) : (
        <>
          <div className="mb-3 space-y-2">
            <div className="flex flex-col gap-2 sm:flex-row">
              <label className="flex flex-1 items-center gap-2 rounded-md border bg-card px-3 focus-within:border-accent">
                <Search className="h-4 w-4 text-muted-foreground" />
                <input data-testid="input-search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Team, market, or book" className="h-9 w-full bg-transparent text-sm outline-none" />
              </label>
              <select data-testid="select-sport" value={sport} onChange={(e) => setSport(e.target.value)} className="h-9 rounded-md border bg-card px-2 text-sm">
                <option value="all">All sports ({opps.length})</option>
                {sports.map((s) => <option key={s} value={s}>{SPORT_LABELS[s] ?? s} ({sportCounts[s] ?? 0})</option>)}
              </select>
              <select data-testid="select-sort" value={sort} onChange={(e) => setSort(e.target.value as keyof typeof SORTS)} className="h-9 rounded-md border bg-card px-2 text-sm">
                {Object.entries(SORTS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            </div>
            <div className="flex gap-1 overflow-x-auto">
              {STATUSES.map((s) => (
                <button key={s} data-testid={`filter-${s}`} onClick={() => setStatus(s)}
                  className={cn("shrink-0 rounded-full border px-3 py-1 font-mono text-[11px] uppercase tracking-wider transition-all active:scale-95", status === s ? "border-primary bg-primary text-primary-foreground" : "bg-card hover:border-primary/40")}>
                  {s === "stale" ? "historical" : s} <span className="opacity-60">{count(s)}</span>
                </button>
              ))}
            </div>
          </div>
          {list.length ? (
            <div className="overflow-hidden rounded-lg border bg-card">
              <div className="hidden grid-cols-[1fr_140px_90px_110px_20px] gap-x-4 border-b bg-muted/50 px-4 py-2 font-mono text-[10px] uppercase tracking-wider text-muted-foreground md:grid">
                <span>Event / market</span><span>Observed</span><span className="text-right">ROI</span><span className="text-right">Profit</span><span />
              </div>
              {list.map((o, i) => <OpportunityRow key={o.id} o={o} i={i} />)}
            </div>
          ) : (
            <div className="rounded-lg border border-dashed bg-card p-8 text-center text-sm text-muted-foreground" data-testid="status-no-matches">
              {selectedSportHasNoOpportunities
                ? `No saved opportunities for ${SPORT_LABELS[sport] ?? sport} yet.`
                : "No snapshots match these filters."}{" "}
              <button data-testid="button-clear-filters" className="font-semibold text-accent underline-offset-2 hover:underline" onClick={() => { setQ(""); setStatus("all"); setSport("all"); }}>Clear filters</button>
            </div>
          )}
        </>
      )}
    </>
  );
}
