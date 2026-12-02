import { useState } from "react";
import { PageHead, EmptyPanel } from "@/components/shell";
import { useScanner, num, stamp, ago } from "@/lib/scanner";
import { cn } from "@/lib/utils";

export default function HistoryPage() {
  const { data } = useScanner();
  const [errorsOnly, setErrorsOnly] = useState(false);
  if (!data) return null;
  const isErr = (r: { status: string; errorMessage: string | null }) => !!r.errorMessage || /err|fail/i.test(r.status);
  const runs = [...data.scans].sort((a, b) => +new Date(b.ranAt) - +new Date(a.ranAt)).filter((r) => !errorsOnly || isErr(r));
  const s = data.summary;
  return (
    <>
      <PageHead kicker="Run log" title="Scan history" sub="Each saved sport scan, what it saw, and any errors. Credits used is the API-reported account counter, not the cost of that individual scan." />
      <div className="mb-4 flex flex-wrap gap-x-6 gap-y-2 font-mono text-xs text-muted-foreground">
        <span>Runs <b className="text-foreground">{num(s.totalScans)}</b></span>
        <span>Errors <b className={cn(s.errors ? "text-destructive" : "text-foreground")}>{num(s.errors)}</b></span>
        <span>Credits used <b className="text-foreground">{num(s.creditsUsed)}</b></span>
        <span>Remaining <b className="text-foreground">{num(s.creditsRemaining)}</b></span>
        {data.scans.length > 0 && (
          <button data-testid="button-errors-only" onClick={() => setErrorsOnly(!errorsOnly)} className={cn("ml-auto rounded-full border px-3 py-0.5 uppercase tracking-wider transition-colors", errorsOnly ? "border-destructive bg-destructive text-destructive-foreground" : "bg-card")}>Errors only</button>
        )}
      </div>
      {data.scans.length === 0 ? (
        <EmptyPanel title="No scans on record" body="Quota and error history appears after the first scan writes to the database. Nothing is estimated or back-filled." command={data.settings.scanCommand} />
      ) : runs.length === 0 ? (
        <div className="rounded-lg border border-dashed bg-card p-8 text-center text-sm text-muted-foreground" data-testid="status-no-errors">No failed scans. Every run completed cleanly.</div>
      ) : (
        <ol className="relative space-y-2 border-l-2 border-border pl-5">
          {runs.map((r, i) => {
            const e = isErr(r);
            return (
              <li key={r.id} className="rise relative" style={{ animationDelay: `${Math.min(i, 12) * 25}ms` }} data-testid={`row-scan-${r.id}`}>
                <span className={cn("absolute -left-[27px] top-4 h-3 w-3 rounded-full border-2 border-background", e ? "bg-destructive" : r.arbsDetected ? "bg-accent" : "bg-primary/40")} />
                <div className={cn("rounded-lg border bg-card p-3", e && "border-destructive/30")}>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span className="font-semibold">{r.sport}</span>
                    <span className={cn("rounded px-1.5 py-0.5 font-mono text-[10px] uppercase", e ? "bg-destructive/10 text-destructive" : "bg-muted text-muted-foreground")}>{r.status}</span>
                    <span className="ml-auto font-mono text-xs text-muted-foreground" title={stamp(r.ranAt)}>{ago(r.ranAt)}</span>
                  </div>
                  <dl className="mt-2 grid grid-cols-3 gap-2 font-mono text-xs tnum sm:grid-cols-5">
                    {[["Events", r.eventsFound], ["Arbs", r.arbsDetected], ["Alerts", r.alertsSent], ["Credits used", r.creditsUsed], ["Remaining", r.creditsRemaining]].map(([k, v]) => (
                      <div key={k as string}><dt className="text-[10px] text-muted-foreground">{k}</dt><dd className="font-bold">{num(v as number | null)}</dd></div>
                    ))}
                  </dl>
                  {r.errorMessage && <pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded bg-destructive/5 p-2 font-mono text-[11px] text-destructive">{r.errorMessage}</pre>}
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </>
  );
}
