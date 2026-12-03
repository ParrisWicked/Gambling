import type { ReactNode } from "react";
import { PageHead } from "@/components/shell";
import { useScanner, money, CopyCommand } from "@/lib/scanner";
import { cn } from "@/lib/utils";

function Flag({ on, yes, no }: { on: boolean; yes: string; no: string }) {
  return <span className={cn("inline-flex items-center gap-1.5 font-mono text-xs", on ? "text-[hsl(var(--fresh))]" : "text-[hsl(var(--stale))]")}><span className="h-1.5 w-1.5 rounded-full bg-current" />{on ? yes : no}</span>;
}
function Row({ k, children }: { k: string; children: ReactNode }) {
  return <div className="flex items-start justify-between gap-4 border-b py-2.5 last:border-b-0"><dt className="shrink-0 text-sm text-muted-foreground">{k}</dt><dd className="min-w-0 break-words text-right font-mono text-sm">{children}</dd></div>;
}
const Chips = ({ items }: { items: string[] }) => (
  <div className="flex flex-wrap justify-end gap-1">{items.length ? items.map((s) => <span key={s} className="rounded bg-muted px-1.5 py-0.5 text-xs">{s}</span>) : "--"}</div>
);

export default function SettingsPage() {
  const { data } = useScanner();
  if (!data) return null;
  const c = data.settings;
  return (
    <>
      <PageHead kicker="Read-only" title="Configuration" sub="Values come from the scanner's environment. Change them there; this page cannot edit anything." />
      <div className="grid min-w-0 grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
        <section className="rise min-w-0 rounded-lg border bg-card p-4" data-testid="panel-settings">
          <dl>
            <Row k="Odds API key"><Flag on={c.apiConfigured} yes="configured" no="missing" /></Row>
            <Row k="Discord alerts"><Flag on={c.discordConfigured} yes="configured" no="off" /></Row>
            <Row k="Observation only"><Flag on={c.observationOnly} yes="enforced" no="disabled" /></Row>
            <Row k="Database"><Flag on={data.hasDatabase} yes="connected" no="not connected" /></Row>
            <Row k="Sports"><Chips items={c.sports} /></Row>
            <Row k="Books"><Chips items={c.books} /></Row>
            <Row k="Target stake">{money(c.targetStake)}</Row>
            <Row k="Rounding step">{money(c.roundingStep)}</Row>
            <Row k="Minimum ROI">{c.minRoiPct}%</Row>
            <Row k="Max quote age">{c.maxQuoteAgeSeconds}s</Row>
            <Row k="Alert dedup window">{c.dedupMinutes} min</Row>
          </dl>
        </section>
        <section className="rise min-w-0 space-y-4" style={{ animationDelay: "80ms" }}>
          <div className="rounded-lg border bg-card p-4">
            <h2 className="font-bold">How to run a scan</h2>
            <p className="mt-1 text-sm text-muted-foreground">Each run calls the odds API and spends credits. There is no cooldown or daily scan-count cap. Every scan still requires a current-month provider reconciliation, an available monthly request and credit allowance, and a fresh saved balance; restore holds and per-request checks also remain in force. A blocked scan makes no provider request. Verify usage on the provider's site and record it with <code className="font-mono text-xs">python -m src.spending reconcile</code> (see SPENDING.md).</p>
            <div className="mt-3"><CopyCommand command={c.scanCommand} /></div>
            <ol className="mt-4 list-decimal space-y-1.5 pl-5 text-sm">
              <li>Confirm the API key and database are configured above.</li>
              <li>Run the command once; results save automatically.</li>
              <li>Come back here and press Refresh saved data.</li>
            </ol>
          </div>
          <div className="rounded-lg border bg-card p-4" data-testid="panel-kalshi-settings">
            <h2 className="font-bold">Kalshi public data</h2>
            <p className="mt-1 text-sm text-muted-foreground">Read-only public market data for comparisons on the Hedges page. {data.kalshi.requiresTradingKey ? "Configured to require a trading key." : "No Kalshi account or trading key is used."} No orders are ever placed.</p>
            <dl className="mt-2">
              <Row k="Status">{data.kalshi.status}</Row>
              <Row k="Supported">{data.kalshi.supportedSports.map((s) => s.toUpperCase()).join(", ") || "--"}</Row>
              <Row k="Snapshot window">{data.kalshi.snapshotSeconds}s</Row>
              <Row k="Max orderbooks / sport">{data.kalshi.maxOrderbooksPerSport}</Row>
            </dl>
            <p className="mt-2 text-xs text-muted-foreground">Pregame game winners only. NFL (ties), MLB (doubleheaders), spreads, totals and props are not supported. Every comparison requires manual settlement review.</p>
          </div>
          <div className="rounded-lg border border-accent/30 bg-accent/[0.06] p-4 text-sm">
            <h2 className="font-bold">Before trusting any number</h2>
            <ul className="mt-2 space-y-1.5 text-foreground/80">
              <li>Prices move in seconds. Re-check both legs in each sportsbook app.</li>
              <li>Books limit stakes and may reject or void bets. Confirm limits.</li>
              <li>Read settlement rules for pushes, overtime, and player scratches.</li>
              <li>Rounded stakes change actual outlay; the math shows both target and actual.</li>
            </ul>
          </div>
        </section>
      </div>
    </>
  );
}
