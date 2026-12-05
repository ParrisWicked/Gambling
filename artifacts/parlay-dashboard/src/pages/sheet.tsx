import { useMemo, useState } from "react";
import { useLocation, useSearch } from "wouter";
import { ArrowDown, ArrowUp, ArrowUpDown, Copy, X, AlertTriangle, Check } from "lucide-react";
import { useGetComparisonSheet } from "@workspace/api-client-react";
import type { SheetColumn, ComparisonSheetRow } from "@workspace/api-client-react";
import { PageHead, EmptyPanel } from "@/components/shell";
import { DownloadActions } from "@/components/download-actions";
import { Skeleton } from "@/components/ui/skeleton";
import { ago } from "@/lib/scanner";
import { WhatIfPanel } from "@/components/sheet-what-if";
import { cn } from "@/lib/utils";

type Pill = "selected" | "fresh" | "positive" | "bookarb" | "kalshi";
const PILLS: [Pill, string][] = [
  ["selected", "Selected Event"], ["fresh", "Fresh Quotes Only"], ["positive", "Positive Min Net > $0"],
  ["bookarb", "Book-vs-Book Arbs"], ["kalshi", "Book-vs-Kalshi Hedges"],
];
const NUMERIC = new Set(["number", "decimal", "currency", "percent"]);

function fmt(v: string | number | null | undefined, c: SheetColumn): string {
  if (v === null || v === undefined || v === "") return "";
  if (typeof v !== "number") return String(v);
  switch (c.format) {
    case "currency": return `${v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    case "percent": return `${(v * 100).toFixed(2)}%`;
    case "decimal": return v.toLocaleString("en-US", { maximumFractionDigits: 4 });
    case "number": return v.toLocaleString("en-US");
    default: return String(v);
  }
}

function tsvCell(v: string | number | null | undefined, col: SheetColumn): string {
  if (v === null || v === undefined) return "";
  if (typeof v === "number") return col.format === "percent" ? (v * 100).toFixed(2) + "%" : String(v);
  let s = v.replace(/[\t\r\n]+/g, " ");
  if (/^\s*[=+\-@]/.test(s)) s = `'${s}`;
  return s;
}

const isMatchupCol = (c: SheetColumn) => /matchup|market/i.test(c.key) || /matchup/i.test(c.label);

export default function SheetPage() {
  const search = useSearch();
  const [, navigate] = useLocation();
  const eventId = useMemo(() => new URLSearchParams(search).get("eventId") || null, [search]);
  const [scope, setScope] = useState<"selected" | "all">(eventId ? "selected" : "all");
  const [pills, setPills] = useState<Set<Pill>>(new Set());
  const [sort, setSort] = useState<{ key: string; dir: "asc" | "desc" } | null>(null);
  const [selRow, setSelRow] = useState<string | null>(null);
  const [copy, setCopy] = useState<{ ok: boolean; msg: string } | null>(null);

  const params = scope === "selected" && eventId ? { eventId } : undefined;
  const q = useGetComparisonSheet(params, { query: { refetchInterval: 30000 } });
  const sheet = q.data;
  const columns = useMemo(() => sheet?.columns ?? [], [sheet]);
  const groups = useMemo(() => {
    const out: { group: string; span: number }[] = [];
    columns.forEach((c) => { const last = out[out.length - 1]; if (last && last.group === c.group) last.span++; else out.push({ group: c.group, span: 1 }); });
    return out;
  }, [columns]);
  const stickyKey = useMemo(() => (columns.find(isMatchupCol) ?? columns[0])?.key, [columns]);
  const minNetKey = useMemo(() => columns.find((c) => c.key === "minNet")?.key ?? columns.find((c) => /min.?net/i.test(c.key))?.key, [columns]);

  const rows = useMemo(() => {
    let r = sheet?.rows ?? [];
    if (pills.has("selected") && eventId) r = r.filter((x) => x.eventId === eventId);
    if (pills.has("fresh")) r = r.filter((x) => x.freshness === "FRESH");
    if (pills.has("positive") && minNetKey) r = r.filter((x) => typeof x.values[minNetKey] === "number" && (x.values[minNetKey] as number) > 0);
    const kinds: string[] = [];
    if (pills.has("bookarb")) kinds.push("book_arb");
    if (pills.has("kalshi")) kinds.push("kalshi");
    if (kinds.length) r = r.filter((x) => kinds.includes(x.kind));
    if (sort) {
      const col = columns.find((c) => c.key === sort.key);
      const numeric = col ? NUMERIC.has(col.format) : false;
      const m = sort.dir === "asc" ? 1 : -1;
      r = [...r].sort((a, b) => {
        const av = a.values[sort.key], bv = b.values[sort.key];
        if (av == null && bv == null) return 0;
        if (av == null) return 1;
        if (bv == null) return -1;
        if (numeric) return (Number(av) - Number(bv)) * m;
        return String(av).localeCompare(String(bv), undefined, { numeric: true }) * m;
      });
    }
    return r;
  }, [sheet, pills, eventId, minNetKey, sort, columns]);

  const togglePill = (p: Pill) => setPills((s) => { const n = new Set(s); if (n.has(p)) n.delete(p); else n.add(p); return n; });
  const cycleSort = (key: string) => setSort((s) => !s || s.key !== key ? { key, dir: "asc" } : s.dir === "asc" ? { key, dir: "desc" } : null);
  const focusRow = (r: ComparisonSheetRow) => {
    setSelRow(r.id); setCopy(null);
    if (r.eventId !== eventId) navigate(`/sheet?eventId=${encodeURIComponent(r.eventId)}`, { replace: true });
  };
  const selected = rows.find((r) => r.id === selRow) ?? (sheet?.rows ?? []).find((r) => r.id === selRow);

  const copyRow = async () => {
    if (!selected) return;
    const line = columns.map((c) => tsvCell(selected.values[c.key], c)).join("\t");
    try {
      await navigator.clipboard.writeText(line);
      setCopy({ ok: true, msg: `Copied ${columns.length} cells as TSV` });
    } catch (e) {
      setCopy({ ok: false, msg: `Clipboard blocked: ${(e as Error)?.message ?? "unknown error"}` });
    }
  };

  return (
    <>
      <PageHead kicker="Spreadsheet comparison" title="Sheet view"
        sub="Every saved NJ sportsbook quote and public Kalshi contract, laid out cell by cell. Values come from the server; blank means unavailable, not zero. Observation only." />

      <div className="rise mb-3 space-y-3 rounded-lg border bg-card p-3" data-testid="panel-sheet-toolbar">
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex overflow-hidden rounded-md border text-xs font-semibold">
            <button data-testid="button-scope-selected" disabled={!eventId} onClick={() => setScope("selected")}
              className={cn("px-3 py-1.5 transition-colors disabled:opacity-40", scope === "selected" && eventId ? "bg-primary text-primary-foreground" : "hover:bg-muted")}>Selected event</button>
            <button data-testid="button-scope-all" onClick={() => setScope("all")}
              className={cn("border-l px-3 py-1.5 transition-colors", scope === "all" || !eventId ? "bg-primary text-primary-foreground" : "hover:bg-muted")}>All Scanned Matches</button>
          </div>
          {eventId ? (
            <span className="inline-flex min-w-0 items-center gap-1.5 rounded-full border bg-muted/50 px-2.5 py-1 font-mono text-[11px]" data-testid="text-selected-event">
              <span className="truncate max-w-[220px]" title={eventId}>{eventId}</span>
              <button data-testid="button-clear-event" onClick={() => { setScope("all"); setSelRow(null); navigate("/sheet", { replace: true }); }} aria-label="Clear selected event"><X className="h-3 w-3" /></button>
            </span>
          ) : <span className="text-[11px] text-muted-foreground">Click a row to focus its event.</span>}
          <span className="ml-auto font-mono text-[10px] uppercase tracking-wider text-muted-foreground" data-testid="text-sheet-generated">
            {sheet ? <>Snapshot {ago(sheet.generatedAt)} / {rows.length} of {sheet.rows.length} rows</> : "Loading"}{q.isFetching && sheet ? " / refreshing" : ""}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {PILLS.map(([p, label]) => {
            const on = pills.has(p);
            const dis = p === "selected" && !eventId;
            return (
              <button key={p} data-testid={`filter-pill-${p}`} disabled={dis} onClick={() => togglePill(p)} aria-pressed={on}
                className={cn("rounded-full border px-3 py-1 font-mono text-[11px] uppercase tracking-wider transition-all active:scale-95 disabled:opacity-40",
                  on ? "border-primary bg-primary text-primary-foreground" : "bg-background hover:border-primary/40")}>{label}</button>
            );
          })}
          {(pills.size > 0 || sort) && <button data-testid="button-clear-sheet-filters" onClick={() => { setPills(new Set()); setSort(null); }} className="ml-1 text-xs font-semibold text-accent hover:underline">Clear filters</button>}
        </div>
        <div className="flex flex-wrap items-start justify-between gap-3 border-t pt-3">
          <DownloadActions eventId={eventId} />
          <div className="min-w-0">
            <button data-testid="button-copy-row" disabled={!selected} onClick={copyRow}
              className="inline-flex items-center gap-1.5 rounded-md border bg-background px-2.5 py-1.5 text-xs font-semibold transition-all hover:border-primary/40 active:scale-[.97] disabled:opacity-40">
              <Copy className="h-3.5 w-3.5" /> Copy Row (TSV)
            </button>
            {copy && <p role={copy.ok ? "status" : "alert"} data-testid="status-copy" className={cn("rise mt-1 flex items-center gap-1 text-[11px]", copy.ok ? "text-[hsl(var(--fresh))]" : "text-destructive")}>
              {copy.ok ? <Check className="h-3 w-3" /> : <AlertTriangle className="h-3 w-3" />}{copy.msg}</p>}
            {!selected && <p className="mt-1 text-[11px] text-muted-foreground">Select a row to copy.</p>}
          </div>
        </div>
      </div>

      {q.isLoading ? (
        <div className="space-y-1.5" data-testid="status-sheet-loading">
          <Skeleton className="h-8" />{Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-7" />)}
        </div>
      ) : q.isError ? (
        <div className="rise rounded-lg border border-destructive/30 bg-card p-6 text-center" data-testid="status-sheet-error">
          <AlertTriangle className="mx-auto h-7 w-7 text-destructive" />
          <h3 className="mt-2 font-bold">Could not read the comparison sheet</h3>
          <p className="mt-1 text-sm text-muted-foreground">No scan was attempted. {(q.error as { message?: string })?.message}</p>
          <button data-testid="button-sheet-retry" onClick={() => q.refetch()} className="mt-3 rounded-md bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground active:scale-95">Retry</button>
        </div>
      ) : !sheet || sheet.rows.length === 0 ? (
        <EmptyPanel title={eventId && scope === "selected" ? "No saved rows for this event" : "No saved comparison rows"}
          body={eventId && scope === "selected" ? <>Switch to <b className="text-foreground">All Scanned Matches</b> to see every saved row.</> : "Rows appear after a confirmed scan saves sportsbook or Kalshi quotes. This view never starts a scan."} />
      ) : (
        <>
          <div className="rise relative max-h-[70dvh] overflow-auto rounded-lg border bg-card" data-testid="grid-sheet">
            <table className="border-separate border-spacing-0 text-xs">
              <thead>
                <tr>
                  {groups.map((g, gi) => (
                    <th key={`${g.group}-${gi}`} colSpan={g.span}
                      className={cn("sticky top-0 z-20 h-7 border-b border-r bg-primary px-2 text-left font-mono text-[10px] uppercase tracking-[0.18em] text-primary-foreground", gi === 0 && "left-0 z-30")}>
                      {g.group}
                    </th>
                  ))}
                </tr>
                <tr>
                  {columns.map((c) => {
                    const sticky = c.key === stickyKey;
                    const s = sort?.key === c.key ? sort.dir : null;
                    const Icon = s === "asc" ? ArrowUp : s === "desc" ? ArrowDown : ArrowUpDown;
                    return (
                      <th key={c.key} className={cn("sticky top-7 z-20 border-b border-r bg-secondary p-0 font-semibold", sticky && "left-0 z-30 shadow-[1px_0_0_hsl(var(--border))]")}>
                        <button data-testid={`sort-${c.key}`} onClick={() => cycleSort(c.key)} title={c.label}
                          className={cn("flex w-full items-center gap-1 whitespace-nowrap px-2 py-1.5 hover:bg-muted", NUMERIC.has(c.format) ? "justify-end text-right" : "text-left", sticky && "min-w-[220px]")}>
                          {c.label}{c.key === minNetKey && !c.label.includes("*") && <span className="text-accent">*</span>}
                          <Icon className={cn("h-3 w-3 shrink-0", s ? "text-accent" : "opacity-30")} />
                        </button>
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 ? (
                  <tr><td colSpan={columns.length} className="p-6 text-sm text-muted-foreground" data-testid="status-sheet-filtered-empty">
                    <div className="sticky left-0 w-fit">No rows match these filters. <button onClick={() => setPills(new Set())} className="font-semibold text-accent hover:underline">Clear filters</button></div>
                  </td></tr>
                ) : rows.map((r) => {
                  const isSel = r.id === selRow;
                  const inEvent = eventId && r.eventId === eventId;
                  return (
                    <tr key={r.id} onClick={() => focusRow(r)} data-testid={`row-sheet-${r.id}`} aria-selected={isSel}
                      className={cn("group cursor-pointer", r.freshness !== "FRESH" && "text-foreground/70")}>
                      {columns.map((c) => {
                        const v = r.values[c.key];
                        const sticky = c.key === stickyKey;
                        const isNum = NUMERIC.has(c.format) && typeof v === "number";
                          const badgeish = typeof v === "string" && /HISTORICAL|REVIEW REQUIRED|STALE|UNKNOWN|RESEARCH WARNING|FEE SPECIFICATION/.test(v);
                        return (
                          <td key={c.key} title={v == null ? "Unavailable" : String(v)}
                            className={cn("border-b border-r px-2 py-1 whitespace-nowrap transition-colors group-hover:bg-accent/[0.07]",
                              isSel ? "bg-accent/[0.14]" : inEvent ? "bg-primary/[0.04]" : "bg-card",
                              sticky && "sticky left-0 z-10 max-w-[280px] truncate font-semibold shadow-[1px_0_0_hsl(var(--border))]",
                              NUMERIC.has(c.format) && "text-right font-mono tnum",
                              isNum && c.key === minNetKey && ((v as number) > 0 ? "text-[hsl(var(--fresh))] font-bold" : (v as number) < 0 ? "text-destructive" : ""),
                              isNum && c.format === "currency" && c.key !== minNetKey && (v as number) < 0 && "text-destructive",
                              badgeish && "font-mono text-[10px] uppercase tracking-wider text-[hsl(var(--stale))]",
                              !sticky && c.format === "text" && "max-w-[320px] truncate")}>
                            {v == null ? <span className="text-muted-foreground/50">--</span> : fmt(v, c)}
                            {sticky && isSel && <span className="sr-only"> (selected)</span>}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {selected && selected.kind === "kalshi" && <WhatIfPanel key={selected.id} row={selected} />}
          <div className="mt-3 space-y-1.5 text-[11px] text-muted-foreground" data-testid="text-sheet-footnotes">
            <p><b className="text-accent">*</b> <b className="text-foreground">Conditional Min Net</b> is only the minimum of the two normal modeled settlement outcomes. Push/void stress losses appear separately in the risk audit. Neither value guarantees profit or execution.</p>
            <p>Kalshi REST receipt time is not proof of quote freshness. Rows marked HISTORICAL or REVIEW REQUIRED must not be treated as current.</p>
            <p>Blank rounded stakes for quoted books that were not selected are intentional. The sheet does not recommend placing every listed bet. Select a Kalshi row for an on-page what-if hedge; it never alters the saved rows. Full what-if editing also lives in the exported Excel workbook.</p>
            {sheet.notes && <p className="whitespace-pre-wrap rounded bg-muted/60 px-3 py-2 text-foreground/80" data-testid="text-sheet-notes">{sheet.notes}</p>}
          </div>
        </>
      )}
    </>
  );
}
