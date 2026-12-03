import { cloneElement, type FormEvent, type ReactElement, type ReactNode, useMemo, useRef, useState } from "react";
import {
  useGetPositionsLedger,
  useUpdatePositionsLedger,
  getGetPositionsLedgerQueryKey,
  exportPositionsTaxXlsx,
  type LedgerAccount,
  type LedgerOperationInputOperation,
  type LedgerPosition,
  type LedgerSnapshot,
} from "@workspace/api-client-react";
import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowDownLeft,
  ArrowUpRight,
  BookOpenCheck,
  Check,
  CircleAlert,
  CircleDollarSign,
  Download,
  FileSpreadsheet,
  Landmark,
  LockKeyhole,
  Plus,
  ReceiptText,
  RefreshCw,
  ShieldCheck,
  Upload,
  WalletCards,
  X,
} from "lucide-react";
import { PageHead } from "@/components/shell";
import { money } from "@/lib/scanner";

const localDate = () => {
  const date = new Date();
  date.setMinutes(date.getMinutes() - date.getTimezoneOffset());
  return date.toISOString().slice(0, 16);
};
const iso = (value: string) => new Date(value).toISOString();
const cents = (value: string) => {
  if (!/^\d{1,8}(\.\d{1,2})?$/.test(value)) throw new Error("Enter an amount with up to two decimal places.");
  return Math.round(Number(value) * 100);
};
const usd = (value: number) => money(value / 100);
const newKey = () => crypto.randomUUID();
const inputStyle = "w-full rounded-md border border-input bg-background px-3 py-2.5 text-sm text-foreground outline-none transition focus:border-accent focus:ring-2 focus:ring-accent/15 placeholder:text-muted-foreground/70 disabled:cursor-not-allowed disabled:opacity-60";
const buttonBase = "inline-flex min-h-10 items-center justify-center gap-2 rounded-md px-3.5 py-2 text-sm font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50";

export default function PositionsPage() {
  const qc = useQueryClient();
  const query = useGetPositionsLedger({ query: { retry: false } });
  const mutation = useUpdatePositionsLedger();
  const data = query.data as LedgerSnapshot | undefined;
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const accountKey = useRef(newKey());
  const positionKey = useRef(newKey());
  const cashKey = useRef(newKey());
  const [accountName, setAccountName] = useState("");
  const [platform, setPlatform] = useState<"sportsbook" | "exchange" | "cash">("sportsbook");
  const [opening, setOpening] = useState("");
  const [verified, setVerified] = useState(false);
  const [exposure, setExposure] = useState("");
  const [accountTz, setAccountTz] = useState("America/New_York");
  const [accountId, setAccountId] = useState("");
  const [kind, setKind] = useState<"sportsbook_bet" | "kalshi_fill">("sportsbook_bet");
  const [event, setEvent] = useState("");
  const [market, setMarket] = useState("");
  const [selection, setSelection] = useState("");
  const [stake, setStake] = useState("");
  const [fee, setFee] = useState("0");
  const [placedAt, setPlacedAt] = useState(localDate());
  const [taxCategory, setTaxCategory] = useState("unknown");
  const [taxReviewed, setTaxReviewed] = useState(false);
  const [externalRef, setExternalRef] = useState("");
  const [evidenceRef, setEvidenceRef] = useState("");
  const [groupId, setGroupId] = useState("");
  const [editing, setEditing] = useState<LedgerPosition | null>(null);
  const [cashAccount, setCashAccount] = useState("");
  const [cashKind, setCashKind] = useState<"deposit" | "withdrawal" | "fee" | "adjustment">("deposit");
  const [adjustmentDirection, setAdjustmentDirection] = useState<"increase" | "decrease">("increase");
  const [cashAmount, setCashAmount] = useState("");
  const [cashNote, setCashNote] = useState("");
  const [cashDate, setCashDate] = useState(localDate());
  const [settleId, setSettleId] = useState("");
  const [outcome, setOutcome] = useState<"win" | "loss" | "push" | "void" | "partial">("win");
  const [payout, setPayout] = useState("");
  const [settledAt, setSettledAt] = useState(localDate());
  const [csvText, setCsvText] = useState("");
  const [preview, setPreview] = useState<{ validRows: number; duplicates: number; errors: { line: number; message: string }[]; canConfirm: boolean } | null>(null);
  const [year, setYear] = useState(String(new Date().getFullYear()));
  const [exportTz, setExportTz] = useState("America/New_York");

  const accounts = data?.accounts ?? [];
  const positions = data?.positions ?? [];
  const entries = data?.entries ?? [];
  const openPositions = useMemo(() => positions.filter((p) => p.status === "open"), [positions]);
  const realized = useMemo(() => positions
    .filter((p) => (p.status === "settled" || p.status === "void") && p.payout_cents != null)
    .reduce((total, p) => total + (p.payout_cents ?? 0) - p.stake_cents - p.fee_cents, 0), [positions]);
  const cashTotal = useMemo(() => accounts.reduce((sum, account) => sum + account.cashBalanceCents, 0), [accounts]);
  const committedTotal = useMemo(() => accounts.reduce((sum, account) => sum + account.committedCents, 0), [accounts]);
  const reviewedCount = useMemo(() => positions.filter((p) => p.tax_reviewed).length, [positions]);

  function reportError(reason: unknown) {
    const apiError = reason as { data?: { error?: string }; message?: string };
    setError(apiError?.data?.error ?? apiError?.message ?? "The ledger action failed. Refresh and try again.");
  }

  async function act(operation: LedgerOperationInputOperation, payload: Record<string, unknown>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await mutation.mutateAsync({ data: { operation, data: payload } });
      await qc.invalidateQueries({ queryKey: getGetPositionsLedgerQueryKey() });
      return result as Record<string, unknown>;
    } catch (err) {
      reportError(err);
      throw err;
    } finally {
      setBusy(false);
    }
  }

  async function submitAccount(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    try {
      const result = await act("account", {
        name: accountName,
        platform,
        openingBalanceCents: cents(opening),
        cashVerified: verified,
        exposureLimitCents: exposure ? cents(exposure) : null,
        timezone: accountTz,
        openingAt: new Date().toISOString(),
        idempotencyKey: accountKey.current,
      });
      accountKey.current = newKey();
      setAccountName("");
      setOpening("");
      setExposure("");
      setVerified(false);
      setNotice("Account saved with the opening balance you entered.");
      if (typeof result.id === "string") {
        setAccountId(result.id);
        setCashAccount(result.id);
      }
    } catch (err) { reportError(err); }
  }

  async function submitPosition(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    try {
      const payload = {
        accountId,
        kind,
        event,
        market,
        selection,
        stakeCents: cents(stake),
        feeCents: cents(fee || "0"),
        placedAt: iso(placedAt),
        taxCategory,
        taxReviewed,
        externalRef,
        evidenceRef,
        groupId,
        ...(editing ? {} : { idempotencyKey: positionKey.current }),
      };
      if (editing) {
        await act("edit-draft", { positionId: editing.id, ...payload });
        setNotice("Draft updated. It has not changed account cash.");
      } else {
        await act("position", payload);
        positionKey.current = newKey();
        setNotice("Actual position saved as a draft. It does not affect cash until posted.");
      }
      setEditing(null);
      setEvent("");
      setMarket("");
      setSelection("");
      setStake("");
      setFee("0");
      setExternalRef("");
      setEvidenceRef("");
      setGroupId("");
    } catch (err) { reportError(err); }
  }

  async function submitCash(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    try {
      await act("cash-entry", {
        accountId: cashAccount,
        kind: cashKind,
        direction: cashKind === "adjustment" ? adjustmentDirection : undefined,
        amountCents: cents(cashAmount),
        occurredAt: iso(cashDate),
        note: cashNote,
        taxCategory: "unknown",
        idempotencyKey: cashKey.current,
      });
      cashKey.current = newKey();
      setCashAmount("");
      setCashNote("");
      setNotice("Cash entry added to the append-only ledger.");
    } catch (err) { reportError(err); }
  }

  async function submitSettlement(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    try {
      await act("settle", {
        positionId: settleId,
        outcome,
        payoutCents: cents(payout || "0"),
        settledAt: iso(settledAt),
        taxCategory,
        taxReviewed,
        evidenceRef,
      });
      setNotice("Settlement saved. Gross payout and net result remain separate.");
      setPayout("");
      setSettleId("");
    } catch (err) { reportError(err); }
  }

  async function loadCsv(file?: File) {
    setPreview(null);
    setError("");
    if (!file) return;
    if (file.size > 1_000_000) {
      setCsvText("");
      setError("CSV must be no larger than 1 MB.");
      return;
    }
    setCsvText(await file.text());
  }

  async function previewCsv() {
    try {
      const result = await act("import-preview", { csv: csvText });
      setPreview(result as typeof preview);
    } catch (err) { setPreview(null); reportError(err); }
  }

  async function confirmCsv() {
    try {
      const result = await act("import-confirm", { csv: csvText });
      setNotice(`${String(result.created ?? 0)} draft rows imported. Review and post actual fills individually.`);
      setPreview(null);
      setCsvText("");
    } catch (err) { reportError(err); }
  }

  async function exportTax() {
    try {
      const result = await act("export", { year: Number(year), timezone: exportTz });
      const blob = new Blob([String(result.csv ?? "")], { type: "text/csv;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `positions-tax-preparation-${year}.csv`;
      anchor.click();
      URL.revokeObjectURL(url);
      setNotice(`Exported actual ledger records for ${year} in ${exportTz}. This is not a filed return or tax determination.`);
    } catch (err) { reportError(err); }
  }

  async function exportWorkbook() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const blob = await exportPositionsTaxXlsx({ year: Number(year), timezone: exportTz });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `positions-tax-preparation-${year}.xlsx`;
      anchor.click();
      URL.revokeObjectURL(url);
      setNotice(`Exported actual ledger records for ${year} in ${exportTz}. This is not a filed return or tax determination.`);
    } catch (err) {
      reportError(err);
    } finally {
      setBusy(false);
    }
  }

  function editPosition(p: LedgerPosition) {
    setEditing(p);
    setAccountId(p.account_id);
    setKind(p.kind);
    setEvent(p.event);
    setMarket(p.market);
    setSelection(p.selection);
    setStake((p.stake_cents / 100).toFixed(2));
    setFee((p.fee_cents / 100).toFixed(2));
    setPlacedAt(p.placed_at.slice(0, 16));
    setTaxCategory(p.tax_category);
    setTaxReviewed(p.tax_reviewed);
    setExternalRef(p.external_ref ?? "");
    setEvidenceRef(p.evidence_ref ?? "");
    setGroupId(p.group_id ?? "");
  }

  async function reverseEntry(id: string) {
    const note = window.prompt("Explain this correction. The original entry will remain in the audit trail.");
    if (!note?.trim()) return;
    try {
      await act("reverse", { entryId: id, occurredAt: new Date().toISOString(), note, idempotencyKey: newKey() });
      setNotice("A reversal was appended. The original entry remains available for audit.");
    } catch (err) { reportError(err); }
  }

  async function postPosition(id: string) {
    try {
      await act("post", { positionId: id });
      setNotice("Position posted. Recorded cash and configured exposure checks were applied.");
    } catch (err) { reportError(err); }
  }

  if (query.isLoading) return (
    <div className="space-y-5" aria-label="Loading private ledger">
      <div className="h-8 w-56 animate-pulse rounded bg-muted" />
      <div className="grid gap-3 sm:grid-cols-3">{[1, 2, 3].map((item) => <div key={item} className="h-28 animate-pulse rounded-xl border bg-card" />)}</div>
      <div className="h-64 animate-pulse rounded-xl border bg-card" />
    </div>
  );
  if (query.isError || !data) return (
    <section className="mx-auto max-w-xl rounded-xl border border-destructive/30 bg-card p-8 text-center" role="alert">
      <CircleAlert className="mx-auto h-8 w-8 text-destructive" />
      <h2 className="mt-4 text-xl font-bold">Ledger unavailable</h2>
      <p className="mt-2 text-sm leading-6 text-muted-foreground">No ledger operation was completed. The scanner store may need the offline schema migration.</p>
      <button className={`${buttonBase} mt-5 bg-primary text-primary-foreground`} onClick={() => void query.refetch()}><RefreshCw className="h-4 w-4" />Retry</button>
    </section>
  );

  return (
    <div className="space-y-7 pb-10" data-testid="page-positions">
      <div className="relative overflow-hidden rounded-2xl border border-primary/10 bg-card px-5 py-6 shadow-sm md:px-8 md:py-8">
        <div className="absolute -right-10 -top-16 h-56 w-56 rounded-full border-[26px] border-accent/10" aria-hidden="true" />
        <div className="relative flex flex-col justify-between gap-6 md:flex-row md:items-end">
          <div className="max-w-2xl">
            <div className="mb-3 inline-flex items-center gap-2 rounded-full border border-primary/10 bg-background/80 px-3 py-1 font-mono text-[10px] uppercase tracking-[0.18em] text-primary">
              <LockKeyhole className="h-3 w-3" /> Private owner ledger
            </div>
            <PageHead kicker="Actual records only" title="Positions & Ledger"
              sub={<>A careful record of your real cash, fills and settlements. <span className="font-semibold text-foreground">Research quotes stay elsewhere.</span></>} />
          </div>
          <div className="relative flex shrink-0 items-center gap-2 rounded-lg border border-border/70 bg-background/80 px-3 py-2 text-xs text-muted-foreground">
            <span className="h-2 w-2 rounded-full bg-primary/70" />
            Manual records only
            {data.generatedAt && <span className="hidden border-l pl-2 font-mono sm:inline">Updated {new Date(data.generatedAt).toLocaleString()}</span>}
          </div>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-3" aria-label="Ledger overview">
        <Metric icon={<WalletCards className="h-4 w-4" />} label="Recorded cash" value={usd(cashTotal)} detail={`${accounts.length} manually recorded ${accounts.length === 1 ? "account" : "accounts"}`} />
        <Metric icon={<ArrowUpRight className="h-4 w-4" />} label="Committed in open positions" value={usd(committedTotal)} detail={`${openPositions.length} open ${openPositions.length === 1 ? "position" : "positions"}`} />
        <Metric icon={<CircleDollarSign className="h-4 w-4" />} label="Realized result" value={usd(realized)} detail={`${reviewedCount} of ${positions.length} categories reviewed`} valueClass={realized < 0 ? "text-destructive" : "text-primary"} />
      </div>

      <div className="flex gap-3 rounded-xl border border-amber-700/20 bg-amber-500/[0.07] p-4 text-sm leading-6" role="note">
        <BookOpenCheck className="mt-0.5 h-5 w-5 shrink-0 text-amber-800 dark:text-amber-400" />
        <p><strong className="text-foreground">For record-keeping and tax preparation support only.</strong> This is not tax advice, a tax determination or a filed return. Keep source statements and ask a qualified tax professional to review classifications before filing.</p>
      </div>

      {data.notice && <p className="rounded-lg border border-primary/15 bg-primary/[0.04] px-4 py-3 text-sm text-foreground/85" role="note">{data.notice}</p>}
      {error && <p className="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/[0.04] p-3 text-sm text-destructive" role="alert"><CircleAlert className="mt-0.5 h-4 w-4 shrink-0" />{error}</p>}
      {notice && <p className="flex items-start gap-2 rounded-lg border border-primary/20 bg-primary/[0.04] p-3 text-sm" role="status"><Check className="mt-0.5 h-4 w-4 shrink-0 text-primary" />{notice}</p>}
      {data.warnings.map((warning) => <p key={warning} className="flex gap-2 rounded-lg border border-amber-700/25 bg-amber-500/[0.06] p-3 text-sm text-amber-900 dark:text-amber-300" role="alert"><CircleAlert className="mt-0.5 h-4 w-4 shrink-0" />{warning}</p>)}

      <section aria-labelledby="accounts-heading" className="space-y-3">
        <SectionHeading icon={<Landmark className="h-4 w-4" />} eyebrow="Where your money sits" title="Recorded accounts" id="accounts-heading" />
        {accounts.length === 0 ? (
          <div className="rounded-xl border border-dashed border-primary/25 bg-card px-5 py-7">
            <p className="text-sm font-semibold">Start with the statement in front of you.</p>
            <p className="mt-1 max-w-2xl text-sm leading-6 text-muted-foreground">Add an account and enter its explicit opening balance. The ledger never assumes starting funds or syncs a sportsbook balance.</p>
          </div>
        ) : (
          <div className="grid gap-3 lg:grid-cols-2">
            {accounts.map((account) => <AccountCard key={account.id} account={account} />)}
          </div>
        )}
      </section>

      <section className="grid gap-4 xl:grid-cols-2" aria-label="Ledger actions">
        <form onSubmit={submitAccount} className="space-y-4 rounded-xl border bg-card p-5 shadow-sm md:p-6">
          <PanelTitle icon={<Plus className="h-4 w-4" />} eyebrow="Set the baseline" title="Add an account" />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Account name"><input required maxLength={100} className={inputStyle} value={accountName} onChange={(e) => setAccountName(e.target.value)} placeholder="For example, sportsbook wallet" /></Field>
            <Field label="Account type"><select className={inputStyle} value={platform} onChange={(e) => setPlatform(e.target.value as typeof platform)}><option value="sportsbook">Sportsbook</option><option value="exchange">Prediction market / exchange</option><option value="cash">Cash account</option></select></Field>
            <Field label="Opening balance ($)"><input required inputMode="decimal" className={inputStyle} value={opening} onChange={(e) => setOpening(e.target.value)} placeholder="0.00" /></Field>
            <Field label="Maximum committed exposure ($)"><input inputMode="decimal" className={inputStyle} value={exposure} onChange={(e) => setExposure(e.target.value)} placeholder="No limit configured" /></Field>
            <Field label="Account timezone"><input required className={inputStyle} value={accountTz} onChange={(e) => setAccountTz(e.target.value)} /></Field>
          </div>
          <label className="flex items-start gap-2.5 rounded-lg bg-muted/55 p-3 text-xs leading-5 text-muted-foreground">
            <input type="checkbox" className="mt-1 accent-primary" checked={verified} onChange={(e) => setVerified(e.target.checked)} />
            <span><strong className="text-foreground">I checked this opening balance against a statement.</strong> This is still manually recorded, not a live sync.</span>
          </label>
          <button disabled={busy} className={`${buttonBase} bg-primary text-primary-foreground`}><Plus className="h-4 w-4" />Save account</button>
        </form>

        <form onSubmit={submitPosition} className="space-y-4 rounded-xl border bg-card p-5 shadow-sm md:p-6">
          <PanelTitle icon={<ReceiptText className="h-4 w-4" />} eyebrow={editing ? "Draft changes only" : "Capture a real fill"} title={editing ? "Edit draft position" : "Record an actual position"} />
          {accounts.length === 0 ? <div className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">Create an account before recording a position.</div> : <>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Account"><select required className={inputStyle} value={accountId} onChange={(e) => setAccountId(e.target.value)}><option value="">Select account</option>{accounts.map((a) => <option key={a.id} value={a.id}>{a.name} · {a.platform}</option>)}</select></Field>
              <Field label="Position type"><select disabled={!!editing} className={inputStyle} value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}><option value="sportsbook_bet">Sportsbook bet</option><option value="kalshi_fill">Kalshi fill</option></select></Field>
              <Field label="Event"><input className={inputStyle} value={event} onChange={(e) => setEvent(e.target.value)} placeholder="Optional event label" /></Field>
              <Field label="Market"><input className={inputStyle} value={market} onChange={(e) => setMarket(e.target.value)} placeholder="Moneyline, contract, etc." /></Field>
              <Field label="Selection"><input className={inputStyle} value={selection} onChange={(e) => setSelection(e.target.value)} /></Field>
              <Field label="Stake / cost ($)"><input required inputMode="decimal" className={inputStyle} value={stake} onChange={(e) => setStake(e.target.value)} placeholder="0.00" /></Field>
              <Field label="Fees ($)"><input inputMode="decimal" className={inputStyle} value={fee} onChange={(e) => setFee(e.target.value)} /></Field>
              <Field label="Placed at"><input required type="datetime-local" className={inputStyle} value={placedAt} onChange={(e) => setPlacedAt(e.target.value)} /></Field>
              <Field label="Tax category"><input className={inputStyle} value={taxCategory} onChange={(e) => setTaxCategory(e.target.value)} placeholder="unknown" /></Field>
              <Field label="Linked hedge group ID"><input className={inputStyle} value={groupId} onChange={(e) => setGroupId(e.target.value)} placeholder="Optional shared group ID" /></Field>
              <Field label="Statement / fill ID"><input className={inputStyle} value={externalRef} onChange={(e) => setExternalRef(e.target.value)} /></Field>
              <Field label="Evidence reference"><input className={inputStyle} value={evidenceRef} onChange={(e) => setEvidenceRef(e.target.value)} placeholder="Private statement filename or note" /></Field>
            </div>
            <label className="flex items-start gap-2.5 text-xs leading-5 text-muted-foreground"><input type="checkbox" className="mt-1 accent-primary" checked={taxReviewed} onChange={(e) => setTaxReviewed(e.target.checked)} /><span>I reviewed this category. Leave unchecked or use “unknown” if classification is unresolved.</span></label>
            <p className="rounded-md bg-muted/50 px-3 py-2 text-xs leading-5 text-muted-foreground">Save creates a draft only. It does not affect account cash; posting checks recorded cash and the configured exposure limit.</p>
            <div className="flex flex-wrap gap-2">
              <button disabled={busy} className={`${buttonBase} bg-primary text-primary-foreground`}>{editing ? <Check className="h-4 w-4" /> : <Plus className="h-4 w-4" />}{editing ? "Save draft changes" : "Save as draft"}</button>
              {editing && <button type="button" className={`${buttonBase} border bg-background`} onClick={() => setEditing(null)}><X className="h-4 w-4" />Cancel edit</button>}
            </div>
          </>}
        </form>

        <form onSubmit={submitCash} className="space-y-4 rounded-xl border bg-card p-5 shadow-sm md:p-6">
          <PanelTitle icon={<ArrowDownLeft className="h-4 w-4" />} eyebrow="Append-only entry" title="Cash movement or fee" />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Account"><select required className={inputStyle} value={cashAccount} onChange={(e) => setCashAccount(e.target.value)}><option value="">Select account</option>{accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
            <Field label="Entry type"><select className={inputStyle} value={cashKind} onChange={(e) => setCashKind(e.target.value as typeof cashKind)}><option value="deposit">Deposit</option><option value="withdrawal">Withdrawal</option><option value="fee">Fee</option><option value="adjustment">Correction adjustment</option></select></Field>
            {cashKind === "adjustment" && <Field label="Adjustment direction"><select className={inputStyle} value={adjustmentDirection} onChange={(e) => setAdjustmentDirection(e.target.value as typeof adjustmentDirection)}><option value="increase">Increase recorded cash</option><option value="decrease">Decrease recorded cash</option></select></Field>}
            <Field label="Amount ($)"><input required inputMode="decimal" className={inputStyle} value={cashAmount} onChange={(e) => setCashAmount(e.target.value)} /></Field>
            <Field label="Date"><input required type="datetime-local" className={inputStyle} value={cashDate} onChange={(e) => setCashDate(e.target.value)} /></Field>
            <Field label="Note / evidence reference"><input className={inputStyle} value={cashNote} onChange={(e) => setCashNote(e.target.value)} /></Field>
          </div>
          <p className="text-xs leading-5 text-muted-foreground">Entries are added to the audit trail. Corrections append a reversal rather than changing history.</p>
          <button disabled={busy || accounts.length === 0} className={`${buttonBase} bg-primary text-primary-foreground`}><Plus className="h-4 w-4" />Append cash entry</button>
        </form>

        <form onSubmit={submitSettlement} className="space-y-4 rounded-xl border bg-card p-5 shadow-sm md:p-6">
          <PanelTitle icon={<ShieldCheck className="h-4 w-4" />} eyebrow="Close the real position" title="Reconcile a settlement" />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Open position"><select required className={inputStyle} value={settleId} onChange={(e) => setSettleId(e.target.value)}><option value="">Select position</option>{openPositions.map((p) => <option key={p.id} value={p.id}>{p.event || p.market || p.id.slice(0, 8)} · {usd(p.stake_cents)}</option>)}</select></Field>
            <Field label="Result"><select className={inputStyle} value={outcome} onChange={(e) => setOutcome(e.target.value as typeof outcome)}>{["win", "loss", "push", "void", "partial"].map((x) => <option key={x} value={x}>{x[0].toUpperCase() + x.slice(1)}</option>)}</select></Field>
            <Field label="Gross payout returned ($)"><input required inputMode="decimal" className={inputStyle} value={payout} onChange={(e) => setPayout(e.target.value)} placeholder="Includes returned stake" /></Field>
            <Field label="Settlement date"><input type="datetime-local" required className={inputStyle} value={settledAt} onChange={(e) => setSettledAt(e.target.value)} /></Field>
            <Field label="Tax category"><input className={inputStyle} value={taxCategory} onChange={(e) => setTaxCategory(e.target.value)} /></Field>
            <Field label="Evidence reference"><input className={inputStyle} value={evidenceRef} onChange={(e) => setEvidenceRef(e.target.value)} /></Field>
          </div>
          <label className="flex items-start gap-2.5 text-xs leading-5 text-muted-foreground"><input type="checkbox" className="mt-1 accent-primary" checked={taxReviewed} onChange={(e) => setTaxReviewed(e.target.checked)} /><span>I reviewed this category; this is not a tax determination.</span></label>
          <p className="rounded-md bg-muted/50 px-3 py-2 text-xs leading-5 text-muted-foreground">Gross payout includes returned principal. Net result is payout minus stake and fees; the entered result is not independently verified.</p>
          <button disabled={busy || openPositions.length === 0} className={`${buttonBase} bg-primary text-primary-foreground`}><Check className="h-4 w-4" />Save settlement</button>
        </form>
      </section>

      <section className="space-y-4 rounded-xl border bg-card p-5 shadow-sm md:p-6" aria-labelledby="import-heading">
        <PanelTitle icon={<Upload className="h-4 w-4" />} eyebrow="Manual file only · 1 MB maximum" title="Import fills as drafts" id="import-heading" />
        <p className="max-w-3xl text-sm leading-6 text-muted-foreground">Preview validates every row before import. Required headers: <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">account_id, kind, placed_at, stake_cents</code>. Use cents as integers. No formulas or provider sync are run.</p>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <label className={`${buttonBase} cursor-pointer border bg-background hover:bg-muted/60`}>
            <Upload className="h-4 w-4" />Choose CSV
            <input className="sr-only" type="file" accept=".csv,text/csv" onChange={(e) => void loadCsv(e.target.files?.[0])} />
          </label>
          <span className="text-xs text-muted-foreground" aria-live="polite">{csvText ? `${(new Blob([csvText]).size / 1024).toFixed(1)} KB loaded` : "No file selected"}</span>
          <button type="button" disabled={busy || !csvText} onClick={() => void previewCsv()} className={`${buttonBase} border bg-background`}>Preview import</button>
          {preview && <button type="button" disabled={busy || !preview.canConfirm} onClick={() => void confirmCsv()} className={`${buttonBase} bg-primary text-primary-foreground`}><Check className="h-4 w-4" />Confirm {preview.validRows} draft rows</button>}
        </div>
        {preview && <div className="mt-4 rounded-lg border bg-muted/35 p-4 text-sm" role="status">
          <p className="font-semibold">{preview.validRows} valid rows <span className="font-normal text-muted-foreground">· {preview.duplicates} idempotent duplicates · {preview.errors.length} errors</span></p>
          {preview.errors.length > 0 && <ul className="mt-2 space-y-1 text-destructive">{preview.errors.map((item) => <li key={`${item.line}-${item.message}`}>Line {item.line}: {item.message}</li>)}</ul>}
          <p className="mt-2 text-xs text-muted-foreground">Confirmed rows enter as drafts and do not affect cash until reviewed and posted.</p>
        </div>}
      </section>

      <section className="space-y-4 rounded-xl border bg-card p-5 shadow-sm md:p-6" aria-labelledby="export-heading">
        <div className="flex flex-col justify-between gap-4 md:flex-row md:items-start">
          <PanelTitle icon={<Download className="h-4 w-4" />} eyebrow="Actual ledger records" title="Tax-preparation exports" id="export-heading" />
          <span className="inline-flex w-fit items-center gap-1.5 rounded-full bg-muted px-2.5 py-1 font-mono text-[10px] uppercase tracking-wide text-muted-foreground"><ShieldCheck className="h-3.5 w-3.5" />Categories remain reviewable</span>
        </div>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <Field label="Tax year"><input type="number" min="2000" max="2100" className={`${inputStyle} sm:w-32`} value={year} onChange={(e) => setYear(e.target.value)} /></Field>
          <Field label="Report timezone"><input className={`${inputStyle} sm:w-64`} value={exportTz} onChange={(e) => setExportTz(e.target.value)} /></Field>
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy} onClick={() => void exportTax()} className={`${buttonBase} bg-primary text-primary-foreground`}><Download className="h-4 w-4" />Download CSV</button>
            <button type="button" disabled={busy} onClick={() => void exportWorkbook()} className={`${buttonBase} border bg-background`}><FileSpreadsheet className="h-4 w-4" />Download XLSX</button>
          </div>
        </div>
        <p className="mt-3 max-w-4xl text-xs leading-5 text-muted-foreground">Records are grouped by transaction date in the selected timezone. Gross result is payout minus stake, fees are separate, principal return is shown as payout, and unknown categories remain unknown. Exports are not tax advice or a filed return.</p>
      </section>

      <section className="overflow-hidden rounded-xl border bg-card shadow-sm" aria-labelledby="positions-heading">
        <div className="flex flex-col justify-between gap-2 border-b px-5 py-4 md:flex-row md:items-end md:px-6">
          <div><p className="font-mono text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Only what you entered</p><h2 id="positions-heading" className="mt-1 text-xl font-bold tracking-tight">Actual positions</h2></div>
          <p className={`font-mono text-sm ${realized < 0 ? "text-destructive" : "text-primary"}`}>Realized {usd(realized)} <span className="font-sans text-xs text-muted-foreground">· settled and void positions · payout − stake − fees</span></p>
        </div>
        {positions.length === 0 ? <EmptyState title="No actual positions recorded" body="Drafts, open fills and settlements will appear here. Scanner opportunities stay in their separate research pages." /> :
          <div className="overflow-x-auto">
            <table className="w-full min-w-[900px] text-left text-sm">
              <thead><tr className="border-b bg-muted/35 font-mono text-[10px] uppercase tracking-wider text-muted-foreground"><th className="px-5 py-3">Date / account</th><th className="px-3 py-3">Actual position</th><th className="px-3 py-3">Stake / fee</th><th className="px-3 py-3">Status / result</th><th className="px-3 py-3">Payout / net</th><th className="px-3 py-3">Tax category</th><th className="px-5 py-3">Action</th></tr></thead>
              <tbody>{positions.map((p) => <tr key={p.id} className="border-b last:border-0 hover:bg-muted/20" data-testid={`row-position-${p.id}`}>
                <td className="px-5 py-3.5 whitespace-nowrap">{new Date(p.placed_at).toLocaleString()}<div className="mt-1 text-xs text-muted-foreground">{p.account_name}</div></td>
                <td className="px-3 py-3.5"><span className="font-medium">{p.kind === "kalshi_fill" ? "Kalshi fill" : "Sportsbook bet"}</span><div>{p.event || p.market || "Unlabeled"}</div><div className="text-xs text-muted-foreground">{p.selection || "No selection entered"}</div>{p.group_id && <div className="mt-1 font-mono text-[10px] text-muted-foreground">Group {p.group_id}</div>}</td>
                <td className="px-3 py-3.5 font-mono tabular-nums whitespace-nowrap">{usd(p.stake_cents)} <span className="text-muted-foreground">/ {usd(p.fee_cents)}</span></td>
                <td className="px-3 py-3.5"><StatusBadge status={p.status} />{p.outcome && <div className="mt-1 text-xs text-muted-foreground">{p.outcome}</div>}</td>
                <td className="px-3 py-3.5 font-mono tabular-nums whitespace-nowrap">{p.payout_cents == null ? "—" : <>{usd(p.payout_cents)}<div className="mt-1 text-xs text-muted-foreground">net {usd(p.payout_cents - p.stake_cents - p.fee_cents)}</div></>}</td>
                <td className="px-3 py-3.5"><span>{p.tax_category}</span><div className={`mt-1 text-xs ${p.tax_reviewed ? "text-primary" : "text-amber-700 dark:text-amber-400"}`}>{p.tax_reviewed ? "Reviewed" : "Unreviewed"}</div></td>
                <td className="px-5 py-3.5 whitespace-nowrap">{p.status === "draft" ? <div className="flex items-center gap-3"><button className="font-semibold text-primary underline-offset-4 hover:underline" onClick={() => editPosition(p)}>Edit</button><button disabled={busy} className="font-semibold text-primary underline-offset-4 hover:underline disabled:opacity-50" onClick={() => void postPosition(p.id)}>Post</button></div> : <span className="text-xs text-muted-foreground">—</span>}</td>
              </tr>)}</tbody>
            </table>
          </div>}
      </section>

      <section className="overflow-hidden rounded-xl border bg-card shadow-sm" aria-labelledby="cash-ledger-heading">
        <div className="flex items-end justify-between gap-3 border-b px-5 py-4 md:px-6">
          <div><p className="font-mono text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Immutable history</p><h2 id="cash-ledger-heading" className="mt-1 text-xl font-bold tracking-tight">Append-only cash ledger</h2></div>
          <span className="hidden items-center gap-1.5 font-mono text-[10px] uppercase tracking-wide text-muted-foreground sm:inline-flex"><LockKeyhole className="h-3.5 w-3.5" />Audit trail</span>
        </div>
        {entries.length === 0 ? <EmptyState title="No cash movements yet" body="Posted cash movements and any later corrections will be listed here. Corrections are appended as reversals; original entries remain visible." /> :
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-sm">
              <thead><tr className="border-b bg-muted/35 font-mono text-[10px] uppercase tracking-wider text-muted-foreground"><th className="px-5 py-3">Date</th><th className="px-3 py-3">Account</th><th className="px-3 py-3">Entry</th><th className="px-3 py-3">Amount</th><th className="px-3 py-3">Evidence / correction note</th><th className="px-5 py-3">Audit</th></tr></thead>
              <tbody>{entries.map((entry) => <tr key={entry.id} className="border-b last:border-0 hover:bg-muted/20" data-testid={`row-entry-${entry.id}`}>
                <td className="whitespace-nowrap px-5 py-3.5">{new Date(entry.occurred_at).toLocaleString()}</td>
                <td className="px-3 py-3.5">{entry.account_name}</td>
                <td className="px-3 py-3.5"><span className="capitalize">{entry.kind.replace(/_/g, " ")}</span>{entry.category && <div className="mt-1 text-xs text-muted-foreground">{entry.category}{entry.category_reviewed ? " · reviewed" : " · unreviewed"}</div>}</td>
                <td className="px-3 py-3.5 font-mono tabular-nums">{usd(entry.amount_cents)}</td>
                <td className="max-w-[260px] truncate px-3 py-3.5 text-muted-foreground" title={entry.note || entry.evidence_ref || ""}>{entry.note || entry.evidence_ref || "—"}</td>
                <td className="px-5 py-3.5 whitespace-nowrap">{entry.reversal_of ? <span className="rounded-full bg-muted px-2 py-1 text-xs text-muted-foreground">Reversal</span> : <button disabled={busy} className="font-semibold text-primary underline-offset-4 hover:underline disabled:opacity-50" onClick={() => void reverseEntry(entry.id)}>Append reversal</button>}</td>
              </tr>)}</tbody>
            </table>
          </div>}
      </section>
      <p className="border-t border-border/70 pt-4 text-xs leading-5 text-muted-foreground">This private ledger is separate from scanner research. No live account connections, wagers, automated fills or tax advice are provided. Manually entered information and settlement evidence are not independently verified.</p>
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="block text-sm">
    <span className="mb-1.5 block text-xs font-semibold text-muted-foreground">{label}</span>
    {cloneElement(children as ReactElement<{ className?: string }>, {
      className: children && (children as ReactElement<{ className?: string }>).props.className ? (children as ReactElement<{ className?: string }>).props.className : inputStyle,
    })}
  </label>;
}

function PanelTitle({ icon, eyebrow, title, id }: { icon: ReactNode; eyebrow: string; title: string; id?: string }) {
  return <div className="mb-4 flex items-start gap-3">
    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/[0.08] text-primary">{icon}</span>
    <div><p className="font-mono text-[10px] uppercase tracking-[0.16em] text-muted-foreground">{eyebrow}</p><h2 id={id} className="mt-0.5 text-lg font-bold tracking-tight">{title}</h2></div>
  </div>;
}

function SectionHeading({ icon, eyebrow, title, id }: { icon: ReactNode; eyebrow: string; title: string; id: string }) {
  return <div className="flex items-center gap-3">
    <span className="flex h-9 w-9 items-center justify-center rounded-lg border bg-card text-accent">{icon}</span>
    <div><p className="font-mono text-[10px] uppercase tracking-[0.16em] text-muted-foreground">{eyebrow}</p><h2 id={id} className="text-lg font-bold">{title}</h2></div>
  </div>;
}

function Metric({ icon, label, value, detail, valueClass = "" }: { icon: ReactNode; label: string; value: string; detail: string; valueClass?: string }) {
  return <article className="relative overflow-hidden rounded-xl border bg-card p-4 md:p-5">
    <div className="flex items-center justify-between gap-2"><span className="font-mono text-[10px] uppercase tracking-[0.16em] text-muted-foreground">{label}</span><span className="text-accent">{icon}</span></div>
    <p className={`mt-3 font-mono text-2xl font-semibold tracking-tight tabular-nums md:text-3xl ${valueClass}`}>{value}</p>
    <p className="mt-1 text-xs text-muted-foreground">{detail}</p>
  </article>;
}

function AccountCard({ account }: { account: LedgerAccount }) {
  return <article className="rounded-xl border bg-card p-4 md:p-5" data-testid={`account-${account.id}`}>
    <div className="flex items-start justify-between gap-3">
      <div><h3 className="font-bold">{account.name}</h3><p className="mt-1 font-mono text-[10px] uppercase tracking-[0.15em] text-muted-foreground">{account.platform} · {account.timezone}</p></div>
      <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[10px] font-semibold ${account.cashVerified ? "bg-primary/10 text-primary" : "bg-amber-500/10 text-amber-800 dark:text-amber-300"}`}><span className={`h-1.5 w-1.5 rounded-full ${account.cashVerified ? "bg-primary" : "bg-amber-600"}`} />{account.cashVerified ? "Opening statement checked" : "Opening balance unverified"}</span>
    </div>
    <div className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 border-t pt-4">
      <AccountValue label="Recorded cash" value={usd(account.cashBalanceCents)} prominent />
      <AccountValue label="Available cash" value={usd(account.availableCashCents)} />
      <AccountValue label="Open committed" value={usd(account.committedCents)} />
      <AccountValue label="Total recorded funds" value={usd(account.totalRecordedFundsCents)} />
      <AccountValue label="Open positions" value={String(account.openPositions)} />
      <AccountValue label="Exposure limit" value={account.exposureLimitCents == null ? "Not set" : usd(account.exposureLimitCents)} />
    </div>
  </article>;
}

function AccountValue({ label, value, prominent }: { label: string; value: string; prominent?: boolean }) {
  return <div><dt className="text-[11px] text-muted-foreground">{label}</dt><dd className={`mt-0.5 font-mono tabular-nums ${prominent ? "text-lg font-semibold text-primary" : "text-sm font-medium"}`}>{value}</dd></div>;
}

function StatusBadge({ status }: { status: string }) {
  const style = status === "open" ? "bg-primary/10 text-primary" : status === "draft" ? "bg-amber-500/10 text-amber-800 dark:text-amber-300" : status === "settled" || status === "void" ? "bg-muted text-muted-foreground" : "bg-destructive/10 text-destructive";
  return <span className={`inline-flex rounded-full px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wide ${style}`}>{status}</span>;
}

function EmptyState({ title, body }: { title: string; body: string }) {
  return <div className="flex items-start gap-3 px-5 py-6 md:px-6">
    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-muted text-muted-foreground"><ReceiptText className="h-4 w-4" /></span>
    <div><h3 className="text-sm font-semibold">{title}</h3><p className="mt-1 max-w-2xl text-sm leading-6 text-muted-foreground">{body}</p></div>
  </div>;
}
