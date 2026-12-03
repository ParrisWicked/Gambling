import { useState } from "react";
import { useForm } from "react-hook-form";
import type { LedgerAccount, LedgerPosition } from "@workspace/api-client-react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Form } from "@/components/ui/form";
import { useToast } from "@/hooks/use-toast";
import { useLedgerAction, errMsg, parseCents, centsToInput, localToIso, isoToLocal, nowLocal, validTz, DEFAULT_TZ, KIND_LABEL, KINDS, OUTCOMES, isFill, usd, warningsOf } from "@/lib/ledger";
import { TF, TA, SF, CF, WhenField, Notice, SubmitBtn } from "./fields";

export type TxValues = {
  accountId: string; kind: string; occurredAt: string; tz: string; externalRef: string;
  amount: string; fee: string; label: string; groupId: string; contracts: string;
  positionId: string; basis: string; proceeds: string; outcome: string;
  evidence: string; note: string; category: string; categoryReviewed: boolean;
};

const s = (v: unknown) => (v == null ? "" : String(v));
const n = (v: unknown) => (typeof v === "number" ? v : null);

export function blankTx(over: Partial<TxValues> = {}): TxValues {
  return { accountId: "", kind: "sportsbook_bet", occurredAt: nowLocal(DEFAULT_TZ), tz: DEFAULT_TZ, externalRef: "", amount: "", fee: "", label: "", groupId: "", contracts: "", positionId: "", basis: "", proceeds: "", outcome: "win", evidence: "", note: "", category: "", categoryReviewed: false, ...over };
}

/** Rehydrate a stored (possibly incomplete) entry object. */
export function txFromEntry(e: Record<string, unknown>): TxValues {
  return blankTx({
    accountId: s(e.accountId), kind: s(e.kind) || "sportsbook_bet", occurredAt: isoToLocal(s(e.occurredAt), DEFAULT_TZ), externalRef: s(e.externalRef),
    amount: centsToInput(n(e.amountCents)), fee: centsToInput(n(e.feeCents)), label: s(e.label), groupId: s(e.groupId), contracts: s(e.contracts),
    positionId: s(e.positionId), basis: centsToInput(n(e.basisCents)), proceeds: centsToInput(n(e.proceedsCents)), outcome: s(e.outcome) || "win",
    evidence: s(e.evidence), note: s(e.note), category: s(e.category), categoryReviewed: e.categoryReviewed === true,
  });
}

type Errs = Partial<Record<keyof TxValues, string>>;

export function buildEntry(v: TxValues, strict: boolean, positions: LedgerPosition[]): { entry: Record<string, unknown>; errs: Errs } {
  const errs: Errs = {};
  const entry: Record<string, unknown> = { kind: v.kind };
  const need = (k: keyof TxValues, msg: string) => { if (strict) errs[k] = msg; };
  const money = (k: "amount" | "fee" | "basis" | "proceeds", opts: { required?: boolean; signed?: boolean; allowZero?: boolean }) => {
    const c = parseCents(v[k]);
    if (c == null) { if (opts.required) need(k, "Required."); return undefined; }
    if (Number.isNaN(c)) { errs[k] = "Dollars like 125.50"; return undefined; }
    if (!opts.signed && c < 0) { errs[k] = "Cannot be negative."; return undefined; }
    if (c === 0 && !opts.allowZero) { errs[k] = "Must be nonzero."; return undefined; }
    return c;
  };
  if (v.accountId) entry.accountId = v.accountId; else need("accountId", "Choose an account.");
  if (!validTz(v.tz)) errs.tz = "Invalid IANA zone.";
  const iso = v.occurredAt ? localToIso(v.occurredAt, v.tz) : "";
  if (iso) entry.occurredAt = iso; else if (v.occurredAt) errs.occurredAt = "Invalid date."; else need("occurredAt", "Required.");
  if (v.externalRef.trim()) entry.externalRef = v.externalRef.trim();
  if (v.evidence.trim()) entry.evidence = v.evidence.trim();
  if (v.note.trim()) entry.note = v.note.trim();
  if (v.category.trim()) { entry.category = v.category.trim(); entry.categoryReviewed = v.categoryReviewed; }

  if (v.kind === "settlement") {
    if (v.positionId) entry.positionId = v.positionId; else need("positionId", "Choose the fill being settled.");
    const pos = positions.find((p) => p.id === v.positionId);
    if (pos && v.accountId && pos.accountId !== v.accountId) errs.positionId = "Position belongs to a different account.";
    const basis = money("basis", { required: true });
    const proceeds = money("proceeds", { required: true, allowZero: true });
    const fee = money("fee", { allowZero: true });
    entry.outcome = v.outcome;
    if (basis !== undefined) entry.basisCents = basis;
    if (proceeds !== undefined) entry.proceedsCents = proceeds;
    entry.feeCents = fee ?? 0;
    if (pos && basis !== undefined) {
      if (basis > pos.remainingCents) errs.basis = `Exceeds remaining basis ${usd(pos.remainingCents)}.`;
      else if (v.outcome !== "partial" && basis !== pos.remainingCents) errs.basis = `Non-partial outcomes resolve all remaining basis (${usd(pos.remainingCents)}).`;
    }
    if (basis !== undefined && proceeds !== undefined) {
      if (v.outcome === "loss" && proceeds !== 0) errs.proceeds = "A loss has zero proceeds.";
      if ((v.outcome === "push" || v.outcome === "void") && proceeds !== basis) errs.proceeds = "Push/void returns exactly the basis.";
      if (v.outcome === "win" && proceeds <= basis) errs.proceeds = "Win proceeds include returned stake and exceed basis.";
    }
  } else {
    const amt = money("amount", { required: true, signed: v.kind === "adjustment" });
    if (amt !== undefined) entry.amountCents = amt;
    if (isFill(v.kind)) {
      const fee = money("fee", { allowZero: true });
      entry.feeCents = fee ?? 0;
      if (v.label.trim()) entry.label = v.label.trim(); else need("label", "Describe the actual selection.");
      if (v.groupId.trim()) entry.groupId = v.groupId.trim();
      if (v.kind === "kalshi_fill") {
        if (v.contracts.trim() === "") need("contracts", "Whole contract count required.");
        else if (!/^\d+$/.test(v.contracts.trim()) || +v.contracts === 0) errs.contracts = "Positive whole number.";
        else entry.contracts = parseInt(v.contracts, 10);
      }
    }
  }
  if (strict && !v.externalRef.trim()) errs.externalRef = "Use the statement transaction ID.";
  return { entry, errs };
}

export function TransactionDialog({ accounts, positions, initial, draft, lockKind, title, onClose }: {
  accounts: LedgerAccount[]; positions: LedgerPosition[]; initial: TxValues; draft?: { id: string; version: number };
  lockKind?: boolean; title: string; onClose: () => void;
}) {
  const { run, pending } = useLedgerAction();
  const { toast } = useToast();
  const [err, setErr] = useState<string | null>(null);
  const [warns, setWarns] = useState<string[]>([]);
  const [busy, setBusy] = useState<"post" | "draft" | null>(null);
  const form = useForm<TxValues>({ defaultValues: initial });
  const v = form.watch();
  const pos = positions.find((p) => p.id === v.positionId);
  const openPositions = positions.filter((p) => p.remainingCents > 0 && (!v.accountId || p.accountId === v.accountId));

  const go = async (mode: "post" | "draft") => {
    setErr(null); setWarns([]); form.clearErrors();
    const { entry, errs } = buildEntry(form.getValues(), mode === "post", positions);
    const keys = Object.keys(errs) as (keyof TxValues)[];
    keys.forEach((k) => form.setError(k, { message: errs[k] }));
    if (keys.length) return;
    setBusy(mode);
    try {
      if (mode === "post") {
        const r = await run("post", entry);
        const w = warningsOf(r);
        toast({ title: "Posted to journal", description: w.length ? w.join(" ") : `Entry ${String(r.id ?? "")} appended.` });
      } else {
        await run("draft_save", { ...(draft ? { id: draft.id } : {}), version: draft?.version ?? 0, entry });
        toast({ title: draft ? "Draft updated" : "Draft saved", description: "Drafts have no effect on balances until posted." });
      }
      onClose();
    } catch (e) { setErr(errMsg(e)); }
    finally { setBusy(null); }
  };

  const kindOpts = KINDS.map((k) => ({ value: k, label: KIND_LABEL[k] }));
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-2xl" data-testid="dialog-transaction">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>Actual activity only, entered from statements or confirmations. Amounts in USD; sent as integer cents.</DialogDescription>
        </DialogHeader>
        <Form {...form}>
          <form onSubmit={(e) => { e.preventDefault(); void go(draft ? "draft" : "post"); }} className="space-y-3">
            <div className="grid gap-2 sm:grid-cols-2">
              <SF form={form} name="accountId" label="Account" disabled={lockKind && !!initial.accountId}
                options={[{ value: "", label: accounts.length ? "Select account" : "No accounts yet" }, ...accounts.map((a) => ({ value: a.id, label: `${a.name}${a.openingKnown ? "" : " (opening unknown)"}` }))]} />
              <SF form={form} name="kind" label="Kind" options={kindOpts} disabled={lockKind} />
            </div>
            <WhenField form={form} name="occurredAt" tzName="tz" label="Occurred at" />
            <TF form={form} name="externalRef" label="External reference" mono placeholder="Statement transaction ID" hint="Required to post. References stay reserved even after reversal." />

            {v.kind === "settlement" ? (
              <div className="space-y-3 rounded-lg border border-primary/15 bg-primary/[0.03] p-3">
                <SF form={form} name="positionId" label="Position (fill entry)" disabled={lockKind && !!initial.positionId}
                  options={[{ value: "", label: openPositions.length ? "Select open position" : "No open positions" }, ...openPositions.map((p) => ({ value: p.id, label: `${p.label} - ${usd(p.remainingCents)} open` })), ...(pos && !openPositions.includes(pos) ? [{ value: pos.id, label: pos.label }] : [])]} />
                {pos && <div className="grid grid-cols-3 gap-2 font-mono text-[11px] tnum" data-testid="text-settle-position">
                  <div><span className="text-muted-foreground">Cost </span>{usd(pos.costCents)}</div>
                  <div><span className="text-muted-foreground">Remaining </span><b>{usd(pos.remainingCents)}</b></div>
                  <div><span className="text-muted-foreground">Contracts </span>{pos.contracts || "--"}</div>
                </div>}
                <div className="flex flex-wrap gap-1" role="radiogroup">
                  {OUTCOMES.map((o) => (
                    <button key={o} type="button" role="radio" aria-checked={v.outcome === o} data-testid={`toggle-outcome-${o}`}
                      onClick={() => {
                        form.setValue("outcome", o);
                        if (pos && o !== "partial") form.setValue("basis", centsToInput(pos.remainingCents));
                        if (o === "loss") form.setValue("proceeds", "0.00");
                        if ((o === "push" || o === "void") && pos) form.setValue("proceeds", centsToInput(pos.remainingCents));
                      }}
                      className={`rounded-md border px-3 py-1 font-mono text-[11px] font-semibold uppercase tracking-wider transition-all ${v.outcome === o ? "border-primary bg-primary text-primary-foreground" : "bg-card hover:border-primary/40"}`}>{o}</button>
                  ))}
                </div>
                <div className="grid grid-cols-3 gap-2">
                  <TF form={form} name="basis" label="Basis released" prefix="$" mono disabled={v.outcome !== "partial" && !!pos} />
                  <TF form={form} name="proceeds" label="Proceeds received" prefix="$" mono hint="Including returned stake" />
                  <TF form={form} name="fee" label="Actual fee" prefix="$" mono placeholder="0.00" />
                </div>
                <SettlePreview v={v} />
                {v.outcome === "partial" && <Notice tone="info">Partial resolves only the basis entered. The remainder stays committed until another settlement.</Notice>}
              </div>
            ) : (
              <div className="space-y-3">
                <div className="grid grid-cols-2 gap-2">
                  <TF form={form} name="amount" mono prefix="$"
                    label={v.kind === "adjustment" ? "Cash correction (signed)" : isFill(v.kind) ? (v.kind === "kalshi_fill" ? "Actual total cost" : "Stake") : "Amount"}
                    hint={v.kind === "adjustment" ? "Use a minus sign for a decrease." : undefined} />
                  {isFill(v.kind) && <TF form={form} name="fee" label="Actual fee" prefix="$" mono placeholder="0.00" />}
                </div>
                {isFill(v.kind) && <>
                  <TF form={form} name="label" label="Instrument / selection" placeholder={v.kind === "kalshi_fill" ? "Contract ticker and side as filled" : "Selection, market and odds as accepted"} />
                  <div className="grid grid-cols-2 gap-2">
                    <TF form={form} name="groupId" label="Hedge group reference" mono placeholder="optional" hint="Link related real fills. Linkage is not proof that settlement rules match." />
                    {v.kind === "kalshi_fill" && <TF form={form} name="contracts" label="Contracts" mono type="number" />}
                  </div>
                </>}
              </div>
            )}

            <div className="grid gap-2 sm:grid-cols-2">
              <TF form={form} name="evidence" label="Evidence" placeholder="Confirmation number or file" />
              <TF form={form} name="category" label="Tax category (optional)" placeholder="leave blank = unknown" />
            </div>
            {v.category.trim() && <CF form={form} name="categoryReviewed" label="Category reviewed" hint="Unreviewed categories remain unknown. Not a legal classification." />}
            <TA form={form} name="note" label="Note" />

            {warns.map((w) => <Notice key={w}>{w}</Notice>)}
            {err && <Notice tone="error" testid="status-transaction-error">{err} <span className="opacity-70">Retrying unchanged reuses the same request key.</span></Notice>}
            <div className="flex flex-wrap justify-end gap-2 pt-1">
              <SubmitBtn type="button" variant="ghost" pending={false} testid="button-cancel-transaction" onClick={onClose}>Cancel</SubmitBtn>
              <SubmitBtn type="button" variant="ghost" pending={busy === "draft"} disabled={pending} testid="button-save-draft" onClick={() => void go("draft")}>{draft ? "Save draft changes" : "Save as draft"}</SubmitBtn>
              {!draft && <SubmitBtn type="button" pending={busy === "post"} disabled={pending} testid="button-post-transaction" onClick={() => void go("post")}>Post to journal</SubmitBtn>}
            </div>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  );
}

function SettlePreview({ v }: { v: TxValues }) {
  const b = parseCents(v.basis), p = parseCents(v.proceeds), f = parseCents(v.fee) ?? 0;
  if (b == null || p == null || Number.isNaN(b) || Number.isNaN(p) || Number.isNaN(f)) return null;
  const r = p - b - f;
  return (
    <div className="flex items-center justify-between rounded-md bg-card px-3 py-2 font-mono text-xs tnum" data-testid="text-settle-preview">
      <span className="text-muted-foreground">{usd(p)} - {usd(b)} - {usd(f)}</span>
      <span>Realized <b className={r < 0 ? "text-destructive" : "text-[hsl(var(--fresh))]"}>{usd(r, true)}</b></span>
    </div>
  );
}
