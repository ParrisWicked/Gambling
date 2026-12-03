import type { ReactNode } from "react";
import { Link, useLocation } from "wouter";
import { Gauge, ListFilter, History, SlidersHorizontal, RefreshCw, ShieldAlert, AlertTriangle, Scale, Table2, Wallet, WalletCards, Gift } from "lucide-react";
import { cn } from "@/lib/utils";
import { useScanner, useRefreshSaved, ago, CopyCommand } from "@/lib/scanner";
import { Skeleton } from "@/components/ui/skeleton";
import { ManualScan } from "@/components/manual-scan";
import { SignOutButton } from "@/components/auth";
import { BackupHealthNotice } from "@/components/backup-health";

const NAV = [
  { href: "/dashboard", label: "Overview", icon: Gauge },
  { href: "/opportunities", label: "Opportunities", icon: ListFilter },
  { href: "/hedges", label: "Hedges", icon: Scale },
  { href: "/sheet", label: "Sheet View", icon: Table2 },
  { href: "/positions", label: "Positions", icon: Wallet },
  { href: "/history", label: "History", icon: History },
  { href: "/positions", label: "Positions & Ledger", icon: WalletCards },
  { href: "/promotions", label: "Promotions", icon: Gift },
  { href: "/settings", label: "Settings", icon: SlidersHorizontal },
];

export function Shell({ children }: { children: ReactNode }) {
  const [loc] = useLocation();
  const q = useScanner();
  const refresh = useRefreshSaved();
  return (
    <div className="min-h-[100dvh] bg-background md:grid md:grid-cols-[220px_1fr]">
      <aside className="sticky top-0 z-30 bg-sidebar text-sidebar-foreground md:h-[100dvh] md:flex md:flex-col">
        <div className="flex items-center justify-between gap-3 px-4 py-3 md:block md:px-5 md:py-6">
          <div>
            <div className="font-mono text-[10px] uppercase tracking-[0.25em] text-sidebar-primary">NJ / observe only</div>
            <div className="text-xl font-extrabold leading-none tracking-tight md:mt-1 md:text-2xl">Parlay<span className="text-sidebar-primary">.</span></div>
          </div>
          <div className="flex items-center gap-2 md:mt-4"><SignOutButton /><RefreshBtn className="md:hidden" spinning={q.isFetching} onClick={refresh} /></div>
        </div>
        <nav className="flex gap-1 overflow-x-auto px-2 pb-2 md:flex-col md:px-3">
          {NAV.map((n) => {
            const active = loc.startsWith(n.href);
            return (
              <Link key={n.href} href={n.href} data-testid={`link-${n.label.toLowerCase().replace(/ /g, "-")}`}
                className={cn("group relative flex shrink-0 items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-all",
                  active ? "bg-sidebar-accent text-sidebar-foreground" : "text-sidebar-foreground/60 hover:text-sidebar-foreground hover:bg-sidebar-accent/50")}>
                <span className={cn("absolute left-0 top-1/2 hidden h-4 w-0.5 -translate-y-1/2 rounded bg-sidebar-primary transition-transform md:block", active ? "scale-y-100" : "scale-y-0")} />
                <n.icon className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
                {n.label}
              </Link>
            );
          })}
        </nav>
        <div className="mt-auto hidden space-y-3 p-5 md:block">
          <RefreshBtn spinning={q.isFetching} onClick={refresh} full />
          <div className="font-mono text-[10px] leading-relaxed text-sidebar-foreground/50">
            Reads stored data only.<br />Auto-reload every 30s.<br />
            {q.data && <>Snapshot {ago(q.data.generatedAt)}</>}
          </div>
        </div>
      </aside>
      <main className="min-w-0">
        <div className="flex items-start gap-2 border-b border-accent/25 bg-accent/[0.07] px-4 py-2 text-xs text-foreground/80 md:px-8">
          <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
          <p data-testid="text-guardrail"><b className="font-semibold">Observation only.</b> Nothing here places wagers or promises winnings. Manually verify current odds, betting limits, and settlement rules at each sportsbook before acting on anything.</p>
        </div>
        <div className="mx-auto max-w-6xl px-4 py-6 md:px-8 md:py-8">
          <BackupHealthNotice />
          <ManualScan />
          {loc.startsWith("/positions") || loc.startsWith("/promotions") ? children : q.isLoading ? <LoadingState /> : q.isError ? <ErrorState onRetry={() => q.refetch()} message={(q.error as { message?: string })?.message} /> : children}
        </div>
      </main>
    </div>
  );
}

function RefreshBtn({ spinning, onClick, full, className }: { spinning: boolean; onClick: () => void; full?: boolean; className?: string }) {
  return (
    <button data-testid="button-refresh" onClick={onClick} title="Refresh saved data (no paid scan)"
      className={cn("flex items-center justify-center gap-2 rounded-md border border-sidebar-border bg-sidebar-accent px-3 py-2 text-xs font-semibold transition-all hover:border-sidebar-primary active:scale-[.97]", full && "w-full", className)}>
      <RefreshCw className={cn("h-3.5 w-3.5", spinning && "animate-spin")} />
      <span className={cn(!full && "hidden sm:inline")}>Refresh saved data</span>
    </button>
  );
}

function LoadingState() {
  return (
    <div className="space-y-6" data-testid="status-loading">
      <Skeleton className="h-10 w-64" />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">{Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-20" />)}</div>
      <Skeleton className="h-56" />
    </div>
  );
}

function ErrorState({ onRetry, message }: { onRetry: () => void; message?: string }) {
  return (
    <div className="rise mx-auto max-w-lg rounded-lg border border-destructive/30 bg-card p-6 text-center" data-testid="status-error">
      <AlertTriangle className="mx-auto h-8 w-8 text-destructive" />
      <h2 className="mt-3 text-xl font-bold">Could not read saved scanner data</h2>
      <p className="mt-2 text-sm text-muted-foreground">The API server did not answer. No scan was attempted and no credits were spent. Check that the API server is running, then retry.</p>
      {message && <p className="mt-3 rounded bg-muted px-3 py-2 font-mono text-xs text-muted-foreground">{message}</p>}
      <button data-testid="button-retry" onClick={onRetry} className="mt-4 rounded-md bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground transition-transform active:scale-95">Retry</button>
    </div>
  );
}

export function PageHead({ kicker, title, sub }: { kicker: string; title: string; sub?: ReactNode }) {
  return (
    <header className="rise mb-6">
      <div className="font-mono text-[10px] uppercase tracking-[0.25em] text-accent">{kicker}</div>
      <h1 className="mt-1 text-3xl font-extrabold tracking-tight md:text-4xl">{title}</h1>
      {sub && <p className="mt-1.5 max-w-2xl text-sm text-muted-foreground">{sub}</p>}
    </header>
  );
}

export function EmptyPanel({ title, body, command }: { title: string; body: ReactNode; command?: string }) {
  return (
    <div className="rise rounded-lg border border-dashed border-primary/25 bg-card p-6 md:p-8" data-testid="status-empty">
      <div className="perf mb-5 opacity-80" />
      <h3 className="text-lg font-bold">{title}</h3>
      <div className="mt-2 max-w-xl text-sm text-muted-foreground">{body}</div>
      {command && <div className="mt-4 max-w-2xl"><CopyCommand command={command} /></div>}
    </div>
  );
}
