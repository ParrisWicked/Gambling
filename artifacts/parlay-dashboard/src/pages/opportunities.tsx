import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import { PageHead, EmptyPanel } from "@/components/shell";
import { OpportunityRow } from "@/components/opportunity-row";
import { useScanner } from "@/lib/scanner";
import { cn } from "@/lib/utils";

const STATUSES = ["all", "fresh", "stale", "unknown"] as const;
const SORTS = { recent: "Newest", roi: "Highest ROI", start: "Event start" } as const;

export default function Opportunities() {
  const { data } = useScanner();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<(typeof STATUSES)[number]>("all");
  const [sport, setSport] = useState("all");
  const [sort, setSort] = useState<keyof typeof SORTS>("recent");
  const opps = data?.opportunities ?? [];
  const sports = useMemo(() => Array.from(new Set(opps.map((o) => o.sport))).sort(), [opps]);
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

  return (
    <>
      <PageHead kicker="Saved snapshots" title="Opportunities" sub="Every two-way price gap the scanner logged. Badges reflect quote status now; anything not fresh is a historical record, not something you can act on." />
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
                <option value="all">All sports</option>
                {sports.map((s) => <option key={s} value={s}>{s}</option>)}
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
              No snapshots match these filters.{" "}
              <button data-testid="button-clear-filters" className="font-semibold text-accent underline-offset-2 hover:underline" onClick={() => { setQ(""); setStatus("all"); setSport("all"); }}>Clear filters</button>
            </div>
          )}
        </>
      )}
    </>
  );
}
