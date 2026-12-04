import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useGetScannerDashboard,
  getGetScannerDashboardQueryKey,
  getGetBackupHealthQueryKey,
} from "@workspace/api-client-react";
import type { ScannerOpportunity } from "@workspace/api-client-react";
import { formatDistanceToNowStrict, format } from "date-fns";
import { Check, Copy } from "lucide-react";
import { cn } from "@/lib/utils";

export function useScanner(refetchInterval = 30000) {
  return useGetScannerDashboard({ query: { refetchInterval } });
}

/** Refetches stored dashboard data only. Never triggers a paid scan. */
export function useRefreshSaved() {
  const qc = useQueryClient();
  return () => Promise.all([
    qc.invalidateQueries({ queryKey: getGetScannerDashboardQueryKey() }),
    qc.invalidateQueries({ queryKey: getGetBackupHealthQueryKey() }),
  ]);
}

export const money = (n: number | null | undefined) =>
  n == null ? "--" : n.toLocaleString("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2 });
export const pct = (n: number) => `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
export const american = (p: number) => (p > 0 ? `+${p}` : `${p}`);
export const num = (n: number | null | undefined) => (n == null ? "--" : n.toLocaleString("en-US"));
export function ago(iso: string | null | undefined) {
  if (!iso) return "never";
  const d = new Date(iso);
  return isNaN(+d) ? iso : `${formatDistanceToNowStrict(d)} ago`;
}
export function stamp(iso: string | null | undefined) {
  if (!iso) return "--";
  const d = new Date(iso);
  return isNaN(+d) ? iso : format(d, "MMM d, h:mm:ss a");
}

const QS: Record<string, { label: string; cls: string; hint: string }> = {
  fresh: { label: "Fresh now", cls: "bg-[hsl(var(--fresh)/.12)] text-[hsl(var(--fresh))] border-[hsl(var(--fresh)/.3)]", hint: "Quotes still inside the max age window. Still verify in the sportsbook." },
  stale: { label: "Historical", cls: "bg-[hsl(var(--stale)/.12)] text-[hsl(var(--stale))] border-[hsl(var(--stale)/.3)]", hint: "Snapshot is older than the quote age limit. Not a current opportunity." },
  unknown: { label: "Unverified", cls: "bg-muted text-muted-foreground border-border", hint: "Quote age could not be determined. Treat as historical." },
};

export function QuoteBadge({ status }: { status: ScannerOpportunity["quoteStatus"] }) {
  const s = QS[status] ?? QS.unknown;
  return (
    <span title={s.hint} data-testid={`status-quote-${status}`} className={cn("inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider", s.cls)}>
      <span className={cn("h-1.5 w-1.5 rounded-full bg-current", status === "fresh" && "pulse-dot")} />
      {s.label}
    </span>
  );
}

export function CopyCommand({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="group flex items-stretch overflow-hidden rounded-md border border-primary/20 bg-primary text-primary-foreground">
      <code data-testid="text-scan-command" className="flex-1 overflow-x-auto whitespace-nowrap px-3 py-2.5 font-mono text-xs">
        <span className="mr-2 text-accent">$</span>{command}
      </code>
      <button
        data-testid="button-copy-command"
        onClick={() => {
          navigator.clipboard?.writeText(command).then(() => {
            setCopied(true);
            setTimeout(() => setCopied(false), 1600);
          });
        }}
        className="flex items-center gap-1.5 border-l border-white/10 px-3 font-mono text-[11px] uppercase tracking-wider transition-colors hover:bg-white/10 active:scale-95"
      >
        {copied ? <Check className="h-3.5 w-3.5 text-accent" /> : <Copy className="h-3.5 w-3.5" />}
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}
