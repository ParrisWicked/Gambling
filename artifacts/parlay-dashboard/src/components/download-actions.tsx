import { useRef, useState } from "react";
import { Download, AlertTriangle, Check } from "lucide-react";
import { exportComparisonXlsx, exportComparisonCsv } from "@workspace/api-client-react";
import { cn } from "@/lib/utils";

type Kind = "xlsx" | "csv";
type Scope = "match" | "all";
type Job = { scope: Scope; kind: Kind };

const utcDate = () => new Date().toISOString().slice(0, 10);

export function DownloadActions({ eventId, compact, className }: { eventId?: string | null; compact?: boolean; className?: string }) {
  const [busy, setBusy] = useState<Job | null>(null);
  const [err, setErr] = useState<(Job & { message: string }) | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const lock = useRef(false);

  const run = async (scope: Scope, kind: Kind) => {
    if (lock.current) return;
    if (scope === "match" && !eventId) return;
    lock.current = true;
    setBusy({ scope, kind }); setErr(null); setDone(null);
    try {
      const params = scope === "match" && eventId ? { eventId } : undefined;
      const blob = kind === "xlsx"
        ? await exportComparisonXlsx(params, { responseType: "blob" })
        : await exportComparisonCsv(params, { responseType: "blob" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `nj_arb_kalshi_comparison_${utcDate()}.${kind}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setDone(`${scope === "match" ? "Match" : "All"} .${kind} downloaded`);
    } catch (e) {
      const x = e as { data?: { error?: string } | null; message?: string };
      setErr({ scope, kind, message: x?.data?.error ?? x?.message ?? "Download failed." });
    } finally {
      lock.current = false;
      setBusy(null);
    }
  };

  const btn = (scope: Scope, kind: Kind, label: string) => {
    const disabled = !!busy || (scope === "match" && !eventId);
    const active = busy?.scope === scope && busy.kind === kind;
    return (
      <button key={`${scope}-${kind}`} type="button" disabled={disabled} onClick={(e) => { e.stopPropagation(); run(scope, kind); }}
        data-testid={`button-export-${scope}-${kind}`}
        title={scope === "match" && !eventId ? "Select a match first" : scope === "all" ? "Full saved snapshot; ignores local filters" : "Selected match only"}
        className={cn("inline-flex items-center gap-1.5 whitespace-nowrap rounded-md border px-2.5 py-1.5 text-xs font-semibold transition-all active:scale-[.97] disabled:cursor-not-allowed disabled:opacity-40",
          kind === "xlsx" ? "border-primary bg-primary text-primary-foreground" : "bg-card hover:border-primary/40")}>
        <Download className={cn("h-3.5 w-3.5", active && "animate-bounce")} />
        {active ? "Preparing..." : label}
      </button>
    );
  };

  return (
    <div className={cn("min-w-0", className)} data-testid="panel-download-actions" onClick={(e) => e.stopPropagation()}>
      <div className="flex flex-wrap items-center gap-1.5">
        {btn("match", "xlsx", "Export Match (.xlsx)")}
        {btn("match", "csv", "Export Match (.csv)")}
        <span className="mx-0.5 hidden h-5 w-px bg-border sm:block" />
        {btn("all", "xlsx", "Export All (.xlsx)")}
        {btn("all", "csv", "Export All (.csv)")}
      </div>
      {!compact && <p className="mt-1 text-[11px] text-muted-foreground">Export All is always the full saved snapshot and ignores filter pills.{!eventId && " Match exports need a selected match."}</p>}
      {err && (
        <p className="rise mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-destructive" role="alert" data-testid="status-export-error">
          <AlertTriangle className="h-3.5 w-3.5" /> Export failed: {err.message}
          <button type="button" data-testid="button-export-retry" onClick={() => run(err.scope, err.kind)} className="font-semibold text-accent hover:underline">Retry</button>
        </p>
      )}
      {done && !err && <p className="rise mt-1.5 flex items-center gap-1.5 text-[11px] text-[hsl(var(--fresh))]" role="status" data-testid="status-export-done"><Check className="h-3.5 w-3.5" />{done}</p>}
    </div>
  );
}
