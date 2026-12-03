import { useState } from "react";
import { AlertTriangle, ArrowDownToLine, BadgeCheck, BookOpenCheck, FileUp, Plus, ShieldAlert, WalletCards } from "lucide-react";
import { exportLedger, useGetLedger } from "@workspace/api-client-react";
import type { LedgerAccount, LedgerEntry, LedgerPosition } from "@workspace/api-client-react";
import { useToast } from "@/hooks/use-toast";
import { EmptyPanel, PageHead } from "@/components/shell";
import { CreateAccountDialog, AccountSettingsDialog } from "@/components/ledger/account-dialogs";
import { TransactionDialog, blankTx, txFromEntry, type TxValues } from "@/components/ledger/transaction-form";
import { useLedger, useLedgerAction, errMsg, parseCents, centsToInput, usd, when } from "@/lib/ledger";
import { Notice, Tag } from "@/components/ledger/fields";

const CSV_TEMPLATE = "accountId,kind,occurredAt,externalRef,amountCents,feeCents,label,groupId,contracts,positionId,basisCents,proceedsCents,outcome,evidence,note,category,categoryReviewed\r\n";
const localDateTime = () => {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};

type TransactionDialogState = {
  initial: TxValues;
  draft?: { id: string; version: number };
  lockKind?: boolean;
  title: string;
};
type AllocationInput = { accountId: string; amount: string };

export default function PositionsPage() {
  const ledger = useLedger();
  const { run, pending } = useLedgerAction();
  const { toast } = useToast();
  const [error, setError] = useState("");
  const [accountDialog, setAccountDialog] = useState(false);
  const [settingsAccount, setSettingsAccount] = useState<LedgerAccount | null>(null);
  const [transaction, setTransaction] = useState<TransactionDialogState | null>(null);
  const [importCsv, setImportCsv] = useState("");
  const [preview, setPreview] = useState<Record<string, unknown> | null>(null);
  const [exportYear, setExportYear] = useState(String(new Date().getFullYear()));
  const [exportTimezone, setExportTimezone] = useState(() => {
    try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "America/New_York"; }
    catch { return "America/New_York"; }
  });
  const [allocations, setAllocations] = useState<AllocationInput[]>([{ accountId: "", amount: "" }]);
  const [allocationResult, setAllocationResult] = useState<Record<string, unknown> | null>(null);

  if (ledger.isLoading) return <div className="rounded-lg border bg-card p-6 text-sm" data-testid="status-ledger-loading">Loading owner-entered ledger…</div>;
  if (ledger.isError || !ledger.data) return (
    <section className="max-w-2xl rounded-lg border border-destructive/30 bg-card p-6" data-testid="status-ledger-error">
      <AlertTriangle className="mb-2 h-5 w-5 text-destructive" />
      <h1 className="text-xl font-bold">The actual-transactions ledger is unavailable</h1>
      <p className="mt-2 text-sm text-muted-foreground">No quote or opening balance was used as a substitute. Verify the local store and run the documented offline migration. No scan or trade was attempted.</p>
      <button className="mt-4 rounded border px-3 py-2 text-sm" onClick={() => void ledger.refetch()}>Retry ledger</button>
    </section>
  );

  const { accounts, entries, positions, drafts, imports, notes } = ledger.data;
  const byAccount = new Map(accounts.map(a => [a.id, a]));
  const openPositions = positions.filter(p => p.remainingCents > 0);
  const totals = [
    { label: "Available cash", cents: accounts.reduce((n, a) => n + a.availableCents, 0), hint: "Recorded owner-entered balances" },
    { label: "Committed funds", cents: accounts.reduce((n, a) => n + a.committedCents, 0), hint: "Basis still in actual open positions" },
    { label: "Realized P&L", cents: accounts.reduce((n, a) => n + a.realizedCents, 0), hint: "Settlements and actual recorded fees" },
  ];

  const showSuccess = (message: string) => toast({ title: "Saved", description: message });
  const runCommand = async (action: Parameters<typeof run>[0], data: Record<string, unknown>) => {
    setError("");
    try {
      const result = await run(action, data);
      return result;
    } catch (err) {
      setError(errMsg(err));
      throw err;
    }
  };

  const reverse = async (entry: LedgerEntry) => {
    const reason = window.prompt("Why is this posted entry incorrect? The original remains in the audit trail.");
    if (!reason?.trim()) return;
    const evidence = window.prompt("Evidence reference for this correction (optional):") ?? "";
    try {
      await runCommand("reverse", { entryId: entry.id, occurredAt: new Date().toISOString(), note: reason.trim(), evidence });
      showSuccess("A signed reversal was appended. The original entry remains visible.");
    } catch { /* The visible error state explains the failed operation. */ }
  };

  const reviewCategory = async (entry: LedgerEntry) => {
    const category = window.prompt("Enter the owner-reviewed tax category. Leave blank to keep it unknown:", entry.category === "unknown" ? "" : entry.category);
    if (!category?.trim()) return;
    const evidence = window.prompt("Evidence or adviser note for this category (optional):") ?? "";
    try {
      await runCommand("classify", { entryId: entry.id, category: category.trim(), reviewed: true, evidence, note: "Owner-reviewed label; not a legal determination." });
      showSuccess("The category review was appended to the audit history.");
    } catch { /* The visible error state explains the failed operation. */ }
  };

  const previewCsv = async (text: string) => {
    setError("");
    try {
      const result = await runCommand("import_preview", { csv: text });
      setPreview(result);
      showSuccess("Preview created. No transactions were posted.");
    } catch { setPreview(null); }
  };

  const confirmImport = async () => {
    if (!preview?.id) return;
    try {
      const result = await runCommand("import_confirm", { id: String(preview.id) });
      setPreview({ ...preview, status: "confirmed", confirmation: result });
      showSuccess(`${String(result.posted ?? 0)} new transaction(s) posted; ${String(result.duplicates ?? 0)} duplicate(s) skipped.`);
    } catch { /* Preview remains available to inspect and retry. */ }
  };

  const downloadExport = async (format: "csv" | "xlsx") => {
    setError("");
    const year = Number(exportYear);
    if (!Number.isInteger(year) || year < 2000 || year > 2200 || !exportTimezone.trim()) {
      setError("Choose a reporting year from 2000 to 2200 and an IANA timezone.");
      return;
    }
    try {
      const blob = await exportLedger({ year, timezone: exportTimezone.trim(), format }, { responseType: "blob" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url; link.download = `actual-ledger-${year}.${format}`; link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      showSuccess("Tax-preparation export downloaded. Have a qualified tax professional review treatment before filing.");
    } catch (err) { setError(errMsg(err)); }
  };

  const checkAllocation = async () => {
    setAllocationResult(null);
    const values: { accountId: string; amountCents: number }[] = [];
    for (let index = 0; index < allocations.length; index++) {
      const row = allocations[index];
      const amount = parseCents(row.amount);
      if (!row.accountId || amount == null || Number.isNaN(amount) || amount <= 0) {
        setError(`Allocation ${index + 1}: choose an account and enter a positive amount in dollars.`);
        return;
      }
      values.push({ accountId: row.accountId, amountCents: amount });
    }
    try {
      setAllocationResult(await runCommand("allocation_check", { allocations: values }));
    } catch { /* The visible error state explains the failed operation. */ }
  };

  const downloadTemplate = () => {
    const url = URL.createObjectURL(new Blob([CSV_TEMPLATE], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a"); link.href = url; link.download = "actual-ledger-template.csv"; link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <div className="space-y-5" data-testid="page-positions-ledger">
      <PageHead kicker="Owner-entered actuals" title="Positions & Ledger"
        sub="Record real sportsbook bets, exchange fills, fees, cash movements and settlements. No account synchronization, trading, or quote-to-fill conversion." />
      <div className="flex items-start gap-2 rounded-lg border border-accent/30 bg-accent/[0.06] p-3 text-sm">
        <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
        <p>{notes}</p>
      </div>
      {error && <Notice tone="error" testid="status-ledger-error-message">{error}</Notice>}

      <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4" aria-label="Recorded ledger totals">
        {totals.map(card => <div key={card.label} className="rounded-lg border bg-card p-4" data-testid={`card-ledger-${card.label.toLowerCase().replaceAll(" ", "-")}`}>
          <div className="text-xs uppercase tracking-wide text-muted-foreground">{card.label}</div>
          <div className="mt-1 font-mono text-2xl font-bold tabular-nums">{usd(card.cents)}</div>
          <div className="mt-1 text-xs text-muted-foreground">{card.hint}</div>
        </div>)}
        <div className="rounded-lg border bg-card p-4" data-testid="card-ledger-incomplete">
          <div className="text-xs uppercase tracking-wide text-muted-foreground">Incomplete accounts</div>
          <div className="mt-1 font-mono text-2xl font-bold">{accounts.filter(a => !a.complete).length}</div>
          <div className="mt-1 text-xs text-muted-foreground">Balances stay owner-reported and unverified</div>
        </div>
      </section>

      <div className="flex flex-wrap gap-2">
        <button data-testid="button-new-ledger-account" onClick={() => setAccountDialog(true)} className="inline-flex items-center gap-2 rounded bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground"><Plus className="h-4 w-4" />Create account</button>
        <button data-testid="button-new-ledger-transaction" onClick={() => setTransaction({ initial: blankTx(), title: "Record actual activity" })} className="inline-flex items-center gap-2 rounded border bg-card px-4 py-2 text-sm font-semibold"><Plus className="h-4 w-4" />Record transaction</button>
      </div>

      {!accounts.length ? <EmptyPanel title="No actual accounts recorded"
        body={<>Create an account using a real statement. You must explicitly enter an opening balance, including zero, or leave it unknown. Quotes and research opportunities never count as fills or funds.</>} /> :
        <div className="space-y-4">
          {accounts.map(account => <AccountPanel key={account.id} account={account}
            positions={positions.filter(p => p.accountId === account.id)}
            entries={entries.filter(e => e.accountId === account.id)}
            onSettings={() => setSettingsAccount(account)}
            onSettle={position => setTransaction({
              initial: blankTx({ accountId: account.id, kind: "settlement", positionId: position.id,
                basis: centsToInput(position.remainingCents), occurredAt: localDateTime() }),
              lockKind: true, title: `Settle ${position.label}`,
            })}
            onReverse={reverse} onClassify={reviewCategory} />)}
        </div>}

      <section className="rounded-lg border bg-card p-4" data-testid="panel-ledger-drafts">
        <h2 className="font-bold">Unposted drafts · {drafts.length}</h2>
        <p className="mt-1 text-xs text-muted-foreground">Drafts do not affect balances or tax reports until posted. Editing saves a new version; posting still validates current account and position state.</p>
        {drafts.length ? <div className="mt-3 space-y-2">{drafts.map(draft => <div key={draft.id} className="flex flex-wrap items-center justify-between gap-2 rounded border p-2 text-sm" data-testid={`row-ledger-draft-${draft.id}`}>
          <span>{String(draft.data.kind ?? "Incomplete draft")} · v{draft.version} · {String(draft.data.externalRef || draft.id.slice(0, 8))}</span>
          <div className="flex gap-2">
            <button data-testid={`button-edit-ledger-draft-${draft.id}`} onClick={() => setTransaction({
              initial: txFromEntry(draft.data), draft: { id: draft.id, version: draft.version }, title: "Edit saved draft",
            })} className="rounded border px-2.5 py-1.5 text-xs">Edit draft</button>
            <button data-testid={`button-post-ledger-draft-${draft.id}`} disabled={pending} onClick={async () => {
              try { await runCommand("draft_post", { id: draft.id, version: draft.version }); showSuccess("The draft was posted as an actual journal entry."); }
              catch { /* The visible error state explains the failed operation. */ }
            }} className="rounded border px-2.5 py-1.5 text-xs">Post</button>
            <button data-testid={`button-delete-ledger-draft-${draft.id}`} disabled={pending} onClick={async () => {
              if (!window.confirm("Delete this unposted draft? It has no balance effect.")) return;
              try { await runCommand("draft_delete", { id: draft.id, version: draft.version }); showSuccess("Unposted draft deleted."); }
              catch { /* The visible error state explains the failed operation. */ }
            }} className="rounded border border-destructive/30 px-2.5 py-1.5 text-xs text-destructive">Delete</button>
          </div>
        </div>)}</div> : <p className="mt-2 text-sm text-muted-foreground">No saved drafts.</p>}
      </section>

      <section className="grid gap-4 xl:grid-cols-2">
        <div className="rounded-lg border bg-card p-4">
          <h2 className="flex items-center gap-2 font-bold"><FileUp className="h-4 w-4" />Preview and confirm CSV import</h2>
          <p className="mt-1 text-xs text-muted-foreground">Maximum 200 rows or 60KB. Use the template for required headers; money must be integer cents. Preview validates and freezes rows without posting.</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <label className="rounded border bg-background px-3 py-2 text-sm">Choose CSV file<input data-testid="input-ledger-csv-file" className="sr-only" type="file" accept=".csv,text/csv"
              onChange={async e => {
                const file = e.target.files?.[0];
                if (!file) return;
                const text = await file.text(); setImportCsv(text); await previewCsv(text);
                e.currentTarget.value = "";
              }} /></label>
            <button data-testid="button-download-ledger-csv-template" onClick={downloadTemplate} className="rounded border px-3 py-2 text-sm">Download header template</button>
          </div>
          <textarea data-testid="input-ledger-csv-paste" rows={4} value={importCsv} onChange={e => setImportCsv(e.target.value)}
            placeholder="Or paste statement rows using the template headers…" className="mt-3 w-full rounded border bg-background p-2 font-mono text-xs" />
          <button data-testid="button-preview-ledger-csv" disabled={pending || !importCsv.trim()} onClick={() => void previewCsv(importCsv)}
            className="mt-2 rounded border px-3 py-2 text-sm disabled:opacity-50">Preview pasted CSV</button>
          {preview && <ImportPreview preview={preview} pending={pending} onConfirm={() => void confirmImport()} />}
          {!!imports.length && <p className="mt-3 text-xs text-muted-foreground">Saved import receipts: {imports.map(item => `${item.id.slice(0, 8)} (${String(item.data.status ?? "preview")})`).join(" · ")}</p>}
        </div>

        <div className="space-y-4 rounded-lg border bg-card p-4">
          <h2 className="flex items-center gap-2 font-bold"><ArrowDownToLine className="h-4 w-4" />Tax-preparation export</h2>
          <p className="text-xs text-muted-foreground">Dated actual transactions and corrections, with gross winnings/losses, fees, proceeds, cost basis and owner-reviewed categories. Sportsbook and prediction-market records stay separate. Not a filed return or definitive determination.</p>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-xs font-medium text-muted-foreground">Tax year<input data-testid="input-ledger-export-year" type="number" min="2000" max="2200" value={exportYear} onChange={e => setExportYear(e.target.value)} className="mt-1 w-full rounded border bg-background px-2 py-2 text-sm text-foreground" /></label>
            <label className="text-xs font-medium text-muted-foreground">IANA timezone<input data-testid="input-ledger-export-timezone" value={exportTimezone} onChange={e => setExportTimezone(e.target.value)} placeholder="America/New_York" className="mt-1 w-full rounded border bg-background px-2 py-2 text-sm text-foreground" /></label>
          </div>
          <p className="text-xs text-muted-foreground">The export states its year, timezone and grouping assumptions. Unknown classifications remain unknown; have a qualified tax professional approve treatment before filing.</p>
          <div className="flex gap-2"><button data-testid="button-export-ledger-csv" disabled={pending} onClick={() => void downloadExport("csv")} className="rounded border px-3 py-2 text-sm">Download CSV</button><button data-testid="button-export-ledger-xlsx" disabled={pending} onClick={() => void downloadExport("xlsx")} className="rounded bg-primary px-3 py-2 text-sm text-primary-foreground">Download XLSX</button></div>
        </div>

        <AllocationPanel accounts={accounts} allocations={allocations} setAllocations={setAllocations}
          pending={pending} result={allocationResult} onCheck={checkAllocation} />
      </section>

      <section className="rounded-lg border bg-card p-4">
        <h2 className="flex items-center gap-2 font-bold"><BookOpenCheck className="h-4 w-4" />Operator checklist</h2>
        <ol className="mt-3 grid gap-2 text-sm text-muted-foreground md:grid-cols-2">
          <li>1. Obtain dated statements, actual fill confirmations, settlement notices and fee records.</li>
          <li>2. Create accounts from explicit balances. Keep the opening unknown if the statement does not establish it.</li>
          <li>3. Preview each CSV, compare every row against its source statement, then confirm it.</li>
          <li>4. Reconcile available cash, committed basis, deposits, withdrawals, fills, fees and settlements.</li>
          <li>5. Retain the source documents and add evidence references to each account and entry.</li>
          <li>6. Select the reporting year and timezone; review unknown categories with a tax professional.</li>
          <li>7. Have a qualified tax professional approve treatment and filing before submitting anything.</li>
        </ol>
      </section>

      <CreateAccountDialog open={accountDialog} onOpenChange={setAccountDialog} />
      {settingsAccount && <AccountSettingsDialog account={settingsAccount} onClose={() => setSettingsAccount(null)} />}
      {transaction && <TransactionDialog accounts={accounts} positions={openPositions} initial={transaction.initial}
        draft={transaction.draft} lockKind={transaction.lockKind} title={transaction.title} onClose={() => setTransaction(null)} />}
    </div>
  );
}

function AccountPanel({ account, positions, entries, onSettings, onSettle, onReverse, onClassify }: {
  account: LedgerAccount;
  positions: LedgerPosition[];
  entries: LedgerEntry[];
  onSettings: () => void;
  onSettle: (position: LedgerPosition) => void;
  onReverse: (entry: LedgerEntry) => void;
  onClassify: (entry: LedgerEntry) => void;
}) {
  const open = positions.filter(p => p.remainingCents > 0);
  return <section className="rounded-lg border bg-card p-4" data-testid={`panel-ledger-account-${account.id}`}>
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="flex items-center gap-2"><WalletCards className="h-5 w-5 text-accent" /><div><h2 className="text-lg font-bold">{account.name}</h2><p className="text-xs text-muted-foreground">{account.platform === "sportsbook" ? "Sportsbook" : "Prediction market"} · Owner-reported · Not provider-verified</p></div></div>
      <button data-testid={`button-ledger-account-settings-${account.id}`} onClick={onSettings} className="rounded border px-3 py-2 text-xs font-semibold">Statement & sizing limits</button>
    </div>
    <div className="mt-3 grid grid-cols-3 gap-2 rounded bg-muted/40 p-3 text-xs">
      <div>Available cash <b className="mt-1 block font-mono">{usd(account.availableCents)}</b></div>
      <div>Committed basis <b className="mt-1 block font-mono">{usd(account.committedCents)}</b></div>
      <div>Realized P&amp;L <b className="mt-1 block font-mono">{usd(account.realizedCents, true)}</b></div>
    </div>
    {!account.complete && <Notice tone="warn" testid={`status-ledger-account-incomplete-${account.id}`}>
      Incomplete account record. {account.warnings.join(" ")} A modeled allocation will be blocked until recorded funds and evidence are sufficient.
    </Notice>}
    {!!open.length && <div className="mt-4">
      <h3 className="text-sm font-semibold">Open actual positions</h3>
      <div className="mt-2 space-y-2">{open.map(position => <div key={position.id} className="flex flex-wrap items-center justify-between gap-2 rounded border p-2 text-sm" data-testid={`row-ledger-position-${position.id}`}>
        <span className="min-w-0"><b>{position.label}</b>{position.contracts ? ` · ${position.contracts} contracts` : ""}{position.groupId ? ` · hedge ${position.groupId}` : ""}<Tag tone="ink">{position.status}</Tag></span>
        <span className="font-mono">Basis {usd(position.remainingCents)}</span>
        <button data-testid={`button-settle-position-${position.id}`} onClick={() => onSettle(position)} className="rounded border px-2.5 py-1.5 text-xs">Record settlement</button>
      </div>)}</div>
    </div>}
    <details className="mt-4">
      <summary className="cursor-pointer text-sm font-semibold">Actual journal · {entries.length} entries</summary>
      <div className="mt-2 overflow-x-auto"><table className="w-full min-w-[880px] text-left text-xs">
        <thead><tr className="border-b text-muted-foreground"><th className="p-2">Occurred</th><th>Entry</th><th>Reference / evidence</th><th>Cash change</th><th>Realized P&amp;L</th><th>Tax category</th><th>Correction</th></tr></thead>
        <tbody>{entries.map(entry => <tr key={entry.id} className="border-b align-top" data-testid={`row-ledger-entry-${entry.id}`}>
          <td className="whitespace-nowrap p-2">{when(entry.occurredAt)}</td>
          <td>{entry.kind}{entry.outcome ? ` · ${entry.outcome}` : ""}<br/>{entry.label}</td>
          <td>{entry.externalRef || "—"}<br/><span className="text-muted-foreground">{entry.evidence || entry.note || "—"}</span></td>
          <td className="font-mono">{usd(entry.cashDeltaCents, true)}</td>
          <td className="font-mono">{usd(entry.realizedCents, true)}</td>
          <td>{entry.categoryReviewed ? <Tag tone="ok">{entry.category}</Tag> : <Tag tone="warn">Unknown</Tag>}</td>
          <td><div className="flex flex-wrap gap-1">
            {!entry.reversalOf && !entry.reversed && <>
              <button data-testid={`button-review-category-${entry.id}`} onClick={() => onClassify(entry)} className="rounded border px-2 py-1">Review category</button>
              <button data-testid={`button-reverse-entry-${entry.id}`} onClick={() => onReverse(entry)} className="rounded border px-2 py-1">Reverse</button>
            </>}
            {entry.reversalOf && <span>Reversal of {entry.reversalOf.slice(0, 8)}</span>}
            {entry.reversed && <Tag tone="warn">Reversed</Tag>}
          </div></td>
        </tr>)}</tbody>
      </table>{!entries.length && <p className="py-3 text-xs text-muted-foreground">No posted actual transactions.</p>}</div>
    </details>
  </section>;
}

function ImportPreview({ preview, pending, onConfirm }: { preview: Record<string, unknown>; pending: boolean; onConfirm: () => void }) {
  const rows = Array.isArray(preview.rows) ? preview.rows as Record<string, unknown>[] : [];
  const warnings = Array.isArray(preview.warnings) ? preview.warnings.map(String) : [];
  const confirmed = preview.status === "confirmed";
  return <div className="mt-3 rounded border bg-muted/30 p-3 text-sm" data-testid="panel-ledger-import-preview">
    <div className="flex flex-wrap justify-between gap-2"><b>{rows.length} frozen preview rows</b><Tag tone={confirmed ? "ok" : "warn"}>{confirmed ? "Confirmed" : "Not posted"}</Tag></div>
    <p className="mt-1 text-xs text-muted-foreground">{String(preview.duplicates ?? 0)} existing identical reference(s) detected. Conflicting references stop confirmation.</p>
    {warnings.map(w => <p key={w} className="mt-1 text-xs text-amber-700">{w}</p>)}
    <div className="mt-2 max-h-40 overflow-auto font-mono text-xs">{rows.map((row, i) => <div key={i} className="border-t py-1">{i + 1}. {String(row.kind)} · {String(row.externalRef || "no external ref")} · {String(row.amountCents ?? row.proceedsCents ?? "—")} cents</div>)}</div>
    {!confirmed && <button data-testid="button-confirm-ledger-import" disabled={pending} onClick={onConfirm} className="mt-3 rounded bg-primary px-3 py-2 text-sm text-primary-foreground disabled:opacity-50">Confirm reviewed import</button>}
    {confirmed && <p className="mt-2 text-xs text-muted-foreground">Import confirmation is recorded. Identical retries do not post transactions twice.</p>}
  </div>;
}

function AllocationPanel({ accounts, allocations, setAllocations, pending, result, onCheck }: {
  accounts: LedgerAccount[];
  allocations: AllocationInput[];
  setAllocations: (items: AllocationInput[]) => void;
  pending: boolean;
  result: Record<string, unknown> | null;
  onCheck: () => void;
}) {
  return <section className="rounded-lg border bg-card p-4">
    <h2 className="flex items-center gap-2 font-bold"><BadgeCheck className="h-4 w-4" />Modeled allocation check</h2>
    <p className="mt-1 text-xs text-muted-foreground">Checks recorded available cash, completeness and configured single-position / exposure limits. It does not reserve funds or create a fill.</p>
    <div className="mt-3 space-y-2">{allocations.map((row, index) => <div key={index} className="grid gap-2 sm:grid-cols-[1fr_1fr_auto]">
      <label className="text-xs font-medium text-muted-foreground">Account<select data-testid={`select-modeled-account-${index}`} value={row.accountId} onChange={e => setAllocations(allocations.map((x, i) => i === index ? { ...x, accountId: e.target.value } : x))} className="mt-1 h-9 w-full rounded border bg-background px-2 text-sm text-foreground">
        <option value="">Choose account</option>{accounts.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
      </select></label>
      <label className="text-xs font-medium text-muted-foreground">Modeled outlay (USD)<input data-testid={`input-modeled-amount-${index}`} value={row.amount} onChange={e => setAllocations(allocations.map((x, i) => i === index ? { ...x, amount: e.target.value } : x))} inputMode="decimal" placeholder="0.00" className="mt-1 h-9 w-full rounded border bg-background px-2 text-sm text-foreground" /></label>
      <button type="button" aria-label={`Remove allocation ${index + 1}`} disabled={allocations.length === 1} onClick={() => setAllocations(allocations.filter((_, i) => i !== index))} className="self-end rounded border px-3 py-2 text-xs disabled:opacity-40">Remove</button>
    </div>)}</div>
    <div className="mt-3 flex flex-wrap gap-2">
      <button type="button" data-testid="button-add-modeled-allocation" disabled={allocations.length >= 10} onClick={() => setAllocations([...allocations, { accountId: "", amount: "" }])} className="rounded border px-3 py-2 text-sm">Add account allocation</button>
      <button type="button" data-testid="button-check-modeled-allocation" disabled={pending || !accounts.length} onClick={onCheck} className="rounded bg-primary px-3 py-2 text-sm text-primary-foreground disabled:opacity-50">Check only</button>
    </div>
    {result && <div className={`mt-3 rounded border p-3 text-sm ${result.allowed ? "border-[hsl(var(--fresh)/.35)]" : "border-amber-500/40"}`} data-testid="status-allocation-result">
      <b>{result.allowed ? "Allowed within recorded funds and limits" : "Blocked by incomplete records, funds or limits"}</b>
      <ul className="mt-1 list-disc pl-5">{Array.isArray(result.warnings) && result.warnings.map((warning, i) => <li key={i}>{String(warning)}</li>)}</ul>
    </div>}
  </section>;
}
