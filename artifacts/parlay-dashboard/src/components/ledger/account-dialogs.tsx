import { useState } from "react";
import { useForm } from "react-hook-form";
import type { LedgerAccount } from "@workspace/api-client-react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Form } from "@/components/ui/form";
import { useToast } from "@/hooks/use-toast";
import { useLedgerAction, errMsg, parseCents, centsToInput, localToIso, isoToLocal, nowLocal, validTz, DEFAULT_TZ, warningsOf } from "@/lib/ledger";
import { TF, TA, SF, CF, WhenField, Notice, SubmitBtn } from "./fields";

type NewAcct = { name: string; platform: string; openingMode: string; opening: string; occurredAt: string; tz: string; evidence: string };

export function CreateAccountDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const { run, pending } = useLedgerAction();
  const { toast } = useToast();
  const [err, setErr] = useState<string | null>(null);
  const form = useForm<NewAcct>({ defaultValues: { name: "", platform: "sportsbook", openingMode: "unknown", opening: "", occurredAt: nowLocal(DEFAULT_TZ), tz: DEFAULT_TZ, evidence: "" } });
  const mode = form.watch("openingMode");

  const submit = async (v: NewAcct) => {
    setErr(null);
    let bad = false;
    if (!v.name.trim()) { form.setError("name", { message: "Name the account as it appears on statements." }); bad = true; }
    if (v.name.length > 80) { form.setError("name", { message: "80 characters max." }); bad = true; }
    if (!validTz(v.tz)) { form.setError("tz", { message: "Use an IANA zone, e.g. America/New_York." }); bad = true; }
    const iso = localToIso(v.occurredAt, v.tz);
    if (!iso) { form.setError("occurredAt", { message: "Pick the as-of date and time." }); bad = true; }
    let openingCents: number | null = null;
    if (v.openingMode === "known") {
      const c = parseCents(v.opening);
      if (c == null || Number.isNaN(c) || c < 0) { form.setError("opening", { message: "Enter dollars like 250.00. Zero is allowed." }); bad = true; }
      else openingCents = c;
    }
    if (bad) return;
    try {
      const r = await run("account", { name: v.name.trim(), platform: v.platform, openingCents, occurredAt: iso, evidence: v.evidence.trim() });
      toast({ title: "Account created", description: openingCents == null ? "Opening balance left unknown. Account stays incomplete." : `Opening entry recorded. ${warningsOf(r).join(" ")}` });
      form.reset({ ...form.getValues(), name: "", opening: "", evidence: "" });
      onOpenChange(false);
    } catch (e) { setErr(errMsg(e)); }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg" data-testid="dialog-create-account">
        <DialogHeader>
          <DialogTitle>New account</DialogTitle>
          <DialogDescription>Owner-entered record of a real sportsbook or prediction market account. Nothing connects to the provider.</DialogDescription>
        </DialogHeader>
        <Form {...form}>
          <form onSubmit={form.handleSubmit(submit)} className="space-y-3">
            <div className="grid grid-cols-[1fr_170px] gap-2">
              <TF form={form} name="name" label="Account name" placeholder="FanDuel NJ main" />
              <SF form={form} name="platform" label="Platform" options={[{ value: "sportsbook", label: "Sportsbook" }, { value: "prediction_market", label: "Prediction market" }]} />
            </div>
            <div>
              <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Opening cash</div>
              <div className="grid grid-cols-2 gap-1 rounded-md bg-muted p-1" role="radiogroup">
                {[{ v: "unknown", l: "Unknown / not established" }, { v: "known", l: "Known from statement" }].map((o) => (
                  <button type="button" key={o.v} role="radio" aria-checked={mode === o.v} data-testid={`toggle-opening-${o.v}`}
                    onClick={() => form.setValue("openingMode", o.v)}
                    className={`rounded px-2 py-1.5 text-xs font-semibold transition-all ${mode === o.v ? "bg-card text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"}`}>{o.l}</button>
                ))}
              </div>
            </div>
            {mode === "known"
              ? <TF form={form} name="opening" label="Opening cash (USD)" prefix="$" mono placeholder="0.00" hint="Enter exactly what the statement shows. 0.00 records an explicit zero opening entry." />
              : <Notice tone="warn" testid="text-opening-unknown">No opening entry is created. Balances shown for this account are partial, and it cannot be marked complete until a known opening is established.</Notice>}
            <WhenField form={form} name="occurredAt" tzName="tz" label="As of" />
            <TF form={form} name="evidence" label="Evidence reference" placeholder="Statement 2026-03 p.1" />
            {err && <Notice tone="error" testid="status-account-error">{err}</Notice>}
            <div className="flex justify-end gap-2 pt-1">
              <SubmitBtn type="button" variant="ghost" pending={false} testid="button-cancel-account" onClick={() => onOpenChange(false)}>Cancel</SubmitBtn>
              <SubmitBtn pending={pending} testid="button-submit-account">{pending ? "Creating..." : "Create account"}</SubmitBtn>
            </div>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  );
}

type Settings = { name: string; complete: boolean; statementAt: string; tz: string; evidence: string; maxPosition: string; maxExposure: string; limitMode: string };

export function AccountSettingsDialog({ account, onClose }: { account: LedgerAccount; onClose: () => void }) {
  const { run, pending } = useLedgerAction();
  const { toast } = useToast();
  const [err, setErr] = useState<string | null>(null);
  const form = useForm<Settings>({ defaultValues: {
    name: account.name, complete: account.complete, statementAt: isoToLocal(account.statementAt, DEFAULT_TZ), tz: DEFAULT_TZ,
    evidence: account.evidence ?? "", maxPosition: centsToInput(account.maxPositionCents), maxExposure: centsToInput(account.maxExposureCents), limitMode: account.limitMode ?? "warn",
  } });
  const complete = form.watch("complete");

  const submit = async (v: Settings) => {
    setErr(null);
    let bad = false;
    if (!v.name.trim()) { form.setError("name", { message: "Required." }); bad = true; }
    if (!validTz(v.tz)) { form.setError("tz", { message: "Invalid IANA zone." }); bad = true; }
    const stmt = v.statementAt ? localToIso(v.statementAt, v.tz) : "";
    if (v.statementAt && !stmt) { form.setError("statementAt", { message: "Invalid date." }); bad = true; }
    const lim = (k: "maxPosition" | "maxExposure") => {
      const c = parseCents(v[k]);
      if (c == null) return null;
      if (Number.isNaN(c) || c <= 0) { form.setError(k, { message: "Positive dollars, or blank for no limit." }); bad = true; return null; }
      return c;
    };
    const maxPositionCents = lim("maxPosition"); const maxExposureCents = lim("maxExposure");
    if (v.complete) {
      if (!account.openingKnown) { form.setError("complete", { message: "Opening balance is unknown; cannot mark complete." }); bad = true; }
      if (!stmt) { form.setError("statementAt", { message: "Completeness requires a statement date." }); bad = true; }
      if (!v.evidence.trim()) { form.setError("evidence", { message: "Completeness requires statement evidence." }); bad = true; }
    }
    if (bad) return;
    try {
      await run("account_update", { accountId: account.id, name: v.name.trim(), complete: v.complete, statementAt: stmt, evidence: v.evidence.trim(), maxPositionCents, maxExposureCents, limitMode: v.limitMode });
      toast({ title: "Settings saved", description: "Recorded as a new settings version. Earlier versions are retained." });
      onClose();
    } catch (e) { setErr(errMsg(e)); }
  };

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg" data-testid="dialog-account-settings">
        <DialogHeader>
          <DialogTitle>Account settings</DialogTitle>
          <DialogDescription>Each save appends a settings version. Reconcile against the statement before marking complete.</DialogDescription>
        </DialogHeader>
        <Form {...form}>
          <form onSubmit={form.handleSubmit(submit)} className="space-y-3">
            <TF form={form} name="name" label="Account name" />
            <WhenField form={form} name="statementAt" tzName="tz" label="Statement date" />
            <TF form={form} name="evidence" label="Statement evidence" placeholder="Statement ID, file name, or archive location" />
            <CF form={form} name="complete" label="Records complete through statement date"
              hint="Only after reviewing every deposit, withdrawal, fill, fee and settlement. Balances remain owner-reported and unverified either way." />
            {complete && !account.openingKnown && <Notice tone="error">This account has an unknown opening balance. Completeness will be rejected.</Notice>}
            <div className="grid grid-cols-2 gap-2">
              <TF form={form} name="maxPosition" label="Max single position" prefix="$" mono placeholder="none" />
              <TF form={form} name="maxExposure" label="Max total exposure" prefix="$" mono placeholder="none" />
            </div>
            <SF form={form} name="limitMode" label="When a limit is exceeded" options={[{ value: "warn", label: "Warn only" }, { value: "block", label: "Block allocation check" }]}
              hint="Applies to the modeled allocation checker. Missing funds or incomplete data always block." />
            {err && <Notice tone="error" testid="status-settings-error">{err}</Notice>}
            <div className="flex justify-end gap-2 pt-1">
              <SubmitBtn type="button" variant="ghost" pending={false} testid="button-cancel-settings" onClick={onClose}>Cancel</SubmitBtn>
              <SubmitBtn pending={pending} testid="button-save-settings">{pending ? "Saving..." : "Save new version"}</SubmitBtn>
            </div>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  );
}
