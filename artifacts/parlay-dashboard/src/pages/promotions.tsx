import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Archive, BadgeCheck, Brain, Check, CircleDollarSign, Download, FileText, Loader2, Save, ShieldAlert, X } from "lucide-react";
import type { HedgeComparison, LedgerAccount, PromotionCollection, PromotionPayload, PromotionRecord } from "@workspace/api-client-react";
import { PageHead } from "@/components/shell";
import { useLedger } from "@/lib/ledger";
import { useScanner } from "@/lib/scanner";
import { cn } from "@/lib/utils";

const API = "/api/scanner/promotions";
const KEYS = [
  "promotionType", "amountCents", "qualifyingDepositCents", "qualifyingStakeCents",
  "minimumOddsAmerican", "stakeReturn", "optIn", "deadline", "wageringRequirement",
  "exclusions", "applicableCapCents", "capNotes",
] as const;
type FieldKey = typeof KEYS[number];
type EvidenceText = Record<FieldKey, string>;
type Payload = PromotionPayload;
type Promotion = PromotionRecord;
type Collection = PromotionCollection;
type ErrorShape = { error?: string };

const LABELS: Record<FieldKey, string> = {
  promotionType: "Promotion type",
  amountCents: "Promotion amount",
  qualifyingDepositCents: "Qualifying deposit",
  qualifyingStakeCents: "Qualifying stake",
  minimumOddsAmerican: "Minimum American odds",
  stakeReturn: "Stake return treatment",
  optIn: "Opt-in requirement",
  deadline: "Deadline or explicit no-deadline statement",
  wageringRequirement: "Wagering requirement",
  exclusions: "Exclusions or explicit no-exclusions statement",
  applicableCapCents: "Applicable cap",
  capNotes: "Cap details or explicit no-cap statement",
};
const emptyPayload = (): Payload => ({
  promotionType: null, amountCents: null, qualifyingDepositCents: null,
  qualifyingStakeCents: null, minimumOddsAmerican: null, stakeReturn: null,
  optIn: null, deadline: null, wageringRequirement: null, exclusions: null,
  applicableCapCents: null, capNotes: null,
  evidence: Object.fromEntries(KEYS.map((key) => [key, null])),
  contradictions: [],
});
const emptyEvidence = (): EvidenceText => Object.fromEntries(KEYS.map((key) => [key, ""])) as EvidenceText;
const dollars = (cents: number | null | undefined) => cents == null ? "" : (cents / 100).toFixed(2);
const money = (cents: number) => (cents / 100).toLocaleString("en-US", { style: "currency", currency: "USD" });
const usdMicros = (micros: number | undefined) => micros == null ? "not configured" : `$${(micros / 1_000_000).toFixed(4)}`;

async function api<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    credentials: "same-origin",
    cache: "no-store",
    headers: { "content-type": "application/json", ...init?.headers },
  });
  const body = await response.json().catch(() => ({})) as T & ErrorShape;
  if (!response.ok) throw new Error(body?.error ?? `Request failed (${response.status}).`);
  return body;
}

function evidenceFromRecord(payload: Payload): EvidenceText {
  return Object.fromEntries(KEYS.map((key) => [key, payload.evidence[key]?.quote ?? ""])) as EvidenceText;
}

function payloadWithEvidence(payload: Payload, evidenceText: EvidenceText, sourceText: string): {
  payload: Payload; invalidEvidence: FieldKey[];
} {
  const evidence: Payload["evidence"] = {};
  const invalidEvidence: FieldKey[] = [];
  for (const key of KEYS) {
    const quote = evidenceText[key].trim();
    if (!quote) {
      evidence[key] = null;
      continue;
    }
    const start = sourceText.indexOf(quote);
    if (start < 0) {
      evidence[key] = null;
      invalidEvidence.push(key);
    } else {
      evidence[key] = { quote, start, end: start + quote.length };
    }
  }
  return { payload: { ...payload, evidence }, invalidEvidence };
}

function initialFieldValue(payload: Payload, key: FieldKey): string {
  const value = payload[key];
  if (value == null) return "";
  if (key === "amountCents" || key === "qualifyingDepositCents" ||
      key === "qualifyingStakeCents" || key === "applicableCapCents") {
    return dollars(value as number);
  }
  return String(value);
}

function missingConditions(payload: Payload) {
  return KEYS.filter((key) => payload[key] == null || payload[key] === "");
}

function hasNoWageringRequirement(value: string | null) {
  const normalized = (value ?? "").trim().toLocaleLowerCase().replace(/[.!]+$/, "").replace(/\s+/g, " ");
  return new Set([
    "no wagering requirement",
    "no playthrough requirement",
    "no rollover requirement",
    "no wagering or playthrough requirement",
    "no wagering/playthrough requirement",
    "zero wagering requirement",
    "zero playthrough requirement",
    "0x wagering requirement",
    "0x playthrough requirement",
    "0x rollover requirement",
  ]).has(normalized);
}

export default function PromotionsPage() {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: [API],
    queryFn: () => api<Collection>(API),
    refetchInterval: 30_000,
    retry: 1,
  });
  const scannerQuery = useScanner();
  const ledgerQuery = useLedger();
  const [sourceToCreate, setSourceToCreate] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [sourceText, setSourceText] = useState("");
  const [payload, setPayload] = useState<Payload>(emptyPayload);
  const [evidenceText, setEvidenceText] = useState<EvidenceText>(emptyEvidence);
  const [confirmAiUse, setConfirmAiUse] = useState(false);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [calcOdds, setCalcOdds] = useState("");
  const [comparisonId, setComparisonId] = useState("");
  const [ledgerAccountId, setLedgerAccountId] = useState("");
  const [capitalBudget, setCapitalBudget] = useState("");

  const promotions = query.data?.promotions ?? [];
  const selected = promotions.find((item) => item.id === selectedId) ?? promotions[0] ?? null;
  const comparisons = (scannerQuery.data?.comparisons ?? []) as HedgeComparison[];
  const eligibleComparisons = comparisons.filter((comparison) =>
    comparison.settlementStatus === "owner_rules_reviewed" &&
    comparison.quoteStatus === "snapshot" && comparison.ladder?.complete === true);
  const predictionAccounts = (ledgerQuery.data?.accounts ?? []).filter((account: LedgerAccount) =>
    account.platform === "prediction_market");
  const selectedComparison = eligibleComparisons.find((item) => String(item.id) === comparisonId);
  const selectedLedgerAccount = predictionAccounts.find((item: LedgerAccount) => item.id === ledgerAccountId);
  const needsMarketInputs = selected?.payload.promotionType === "bonus_bet" &&
    (selected.payload.stakeReturn === "returned_as_cash" || selected.payload.stakeReturn === "not_returned") &&
    selected.payload.qualifyingDepositCents === 0 &&
    selected.payload.qualifyingStakeCents === 0 &&
    hasNoWageringRequirement(selected.payload.wageringRequirement);
  const geminiBudget = query.data?.budget.providers.find((item) => item.provider === "gemini");
  const editing = Boolean(selected && (
    JSON.stringify(payload) !== JSON.stringify(selected.payload) ||
    JSON.stringify(evidenceText) !== JSON.stringify(evidenceFromRecord(selected.payload)) ||
    sourceText !== selected.sourceText
  ));
  const unresolved = useMemo(() => missingConditions(payload), [payload]);
  const readyPayload = payloadWithEvidence(payload, evidenceText, sourceText);
  const missingEvidence = KEYS.filter((key) => payload[key] != null && readyPayload.payload.evidence[key] == null);
  const canApprove = unresolved.length === 0 && missingEvidence.length === 0 && payload.contradictions.length === 0;

  useEffect(() => {
    if (!selected) {
      setSourceText("");
      setPayload(emptyPayload());
      setEvidenceText(emptyEvidence());
      return;
    }
    setSelectedId(selected.id);
    setSourceText(selected.sourceText);
    setPayload(selected.payload);
    setEvidenceText(evidenceFromRecord(selected.payload));
    setCalcOdds(selected.payload.minimumOddsAmerican?.toString() ?? "");
  }, [selected?.id, selected?.version]);

  useEffect(() => {
    if (!comparisonId && eligibleComparisons.length) setComparisonId(String(eligibleComparisons[0].id));
  }, [comparisonId, eligibleComparisons]);

  useEffect(() => {
    if (!ledgerAccountId && predictionAccounts.length) setLedgerAccountId(predictionAccounts[0].id);
  }, [ledgerAccountId, predictionAccounts]);

  const refresh = async (record?: Promotion) => {
    await qc.invalidateQueries({ queryKey: [API] });
    if (record) setSelectedId(record.id);
  };

  async function createDraft() {
    setNotice("");
    setBusy(true);
    try {
      const record = await api<Promotion>(API, {
        method: "POST",
        body: JSON.stringify({ sourceText: sourceToCreate }),
      });
      setSourceToCreate("");
      setSelectedId(record.id);
      await refresh(record);
      setNotice("Draft saved. No Gemini request was made.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Could not save the draft.");
    } finally {
      setBusy(false);
    }
  }

  async function saveDraft() {
    if (!selected) return;
    setNotice("");
    const prepared = payloadWithEvidence(payload, evidenceText, sourceText);
    if (prepared.invalidEvidence.length) {
      setNotice(`These evidence excerpts are not exact text in the saved source: ${prepared.invalidEvidence.map((key) => LABELS[key]).join(", ")}.`);
      return;
    }
    setBusy(true);
    try {
      const record = await api<Promotion>(`${API}/${selected.id}`, {
        method: "PATCH",
        body: JSON.stringify({ version: selected.version, sourceText, payload: prepared.payload }),
      });
      setPayload(record.payload);
      setEvidenceText(evidenceFromRecord(record.payload));
      await refresh(record);
      setNotice("Draft saved as a new version. Any earlier approval and calculation are no longer current.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Could not save the draft.");
    } finally {
      setBusy(false);
    }
  }

  async function extract() {
    if (!selected || editing || !confirmAiUse) return;
    setNotice("");
    setBusy(true);
    try {
      const record = await api<Promotion>(`${API}/${selected.id}/extract`, {
        method: "POST",
        headers: { "X-Promotion-Intent": "extract-gemini" },
        body: JSON.stringify({
          version: selected.version,
          requestId: crypto.randomUUID(),
          confirmAiUse: true,
        }),
      });
      setPayload(record.payload);
      setEvidenceText(evidenceFromRecord(record.payload));
      setConfirmAiUse(false);
      await refresh(record);
      setNotice("Gemini returned a draft. Verify every excerpt and condition before approval.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Gemini extraction failed.");
    } finally {
      setBusy(false);
    }
  }

  async function review(decision: "approve" | "reject" | "archive") {
    if (!selected || editing) return;
    setNotice("");
    setBusy(true);
    try {
      const record = await api<Promotion>(`${API}/${selected.id}/review`, {
        method: "POST",
        body: JSON.stringify({ version: selected.version, decision }),
      });
      await refresh(record);
      setNotice(decision === "approve" ? "Reviewed version approved." : decision === "reject" ? "Promotion rejected." : "Promotion archived.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Review action failed.");
    } finally {
      setBusy(false);
    }
  }

  async function calculate() {
    if (!selected || editing) return;
    const odds = Number(calcOdds);
    const budget = capitalBudget.trim() ? Math.round(Number(capitalBudget) * 100) : undefined;
    if (!Number.isInteger(odds) || odds === 0 ||
        (needsMarketInputs && (!selectedComparison || !selectedLedgerAccount)) ||
        (budget !== undefined && (!Number.isSafeInteger(budget) || budget <= 0))) {
      setNotice(needsMarketInputs
        ? "Choose a fresh, owner-reviewed saved market and a complete prediction-market ledger account."
        : "Enter whole-number sportsbook odds and a valid optional capital limit.");
      return;
    }
    setNotice("");
    setBusy(true);
    try {
      const record = await api<Promotion>(`${API}/${selected.id}/calculate`, {
        method: "POST",
        body: JSON.stringify({
          version: selected.version,
          inputs: {
            sportsbookOddsAmerican: odds,
            ...(selectedComparison ? { comparisonId: selectedComparison.id } : {}),
            ...(selectedLedgerAccount ? { ledgerAccountId: selectedLedgerAccount.id } : {}),
            ...(budget === undefined ? {} : { capitalBudgetCents: budget }),
          },
        }),
      });
      await refresh(record);
      setNotice("Calculation saved for this approved version. No funds were reserved or posted.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Could not calculate this promotion.");
    } finally {
      setBusy(false);
    }
  }

  async function exportAuditPacket() {
    if (!selected) return;
    setNotice("");
    setBusy(true);
    try {
      const response = await fetch(`${API}/${selected.id}/export`, {
        credentials: "same-origin",
        cache: "no-store",
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({})) as ErrorShape;
        throw new Error(body.error ?? `Request failed (${response.status}).`);
      }
      const downloadUrl = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = downloadUrl;
      link.download = `promotion-audit-${selected.id}.csv`;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(downloadUrl), 0);
      setNotice("Historical promotion audit packet downloaded. It contains no live quote or ledger entry.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Could not export this promotion.");
    } finally {
      setBusy(false);
    }
  }

  function setField(key: FieldKey, raw: string) {
    setPayload((current) => {
      if (key === "amountCents" || key === "qualifyingDepositCents" ||
          key === "qualifyingStakeCents" || key === "applicableCapCents") {
        const cents = raw.trim() === "" ? null : Number.isFinite(Number(raw)) ? Math.round(Number(raw) * 100) : null;
        return { ...current, [key]: cents };
      }
      if (key === "minimumOddsAmerican") {
        return { ...current, [key]: raw.trim() === "" ? null : Number.isInteger(Number(raw)) ? Number(raw) : null };
      }
      return { ...current, [key]: raw || null };
    });
  }

  if (query.isLoading) return <div className="rounded-lg border bg-card p-6 text-sm">Loading saved promotion reviews…</div>;
  if (query.isError || !query.data) return (
    <section className="max-w-2xl rounded-lg border border-destructive/30 bg-card p-6">
      <AlertTriangle className="mb-2 h-5 w-5 text-destructive" />
      <h2 className="text-xl font-bold">Promotions are unavailable</h2>
      <p className="mt-2 text-sm text-muted-foreground">No AI request or calculation was started. Confirm the private scanner store is available, then retry.</p>
      <button className="mt-4 rounded border px-3 py-2 text-sm" onClick={() => void query.refetch()}>Retry</button>
    </section>
  );

  const providerReady = geminiBudget?.state === "ready" && geminiBudget.blocked === false;
  const calc = selected?.calculation?.result;

  return (
    <>
      <PageHead kicker="Owner review · SQLite" title="Promotions"
        sub="Save complete offer terms, verify source evidence, and review a version before using deterministic estimates. No offer is claimed and no wager is placed." />

      <section className="mb-5 rounded-lg border border-accent/30 bg-accent/[0.06] p-4" data-testid="panel-promotion-usage">
        <div className="flex items-start gap-3">
          <Brain className="mt-0.5 h-5 w-5 shrink-0 text-accent" />
          <div className="min-w-0 flex-1">
            <h2 className="font-bold">Optional Gemini extraction</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Gemini uses Replit AI Integrations; it does not need your personal API key, and requests are billed to Replit credits.
              Only the pasted promotion text is sent. Never paste private account statements. No extraction runs until you confirm and press the button.
            </p>
            <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 font-mono text-xs" data-testid="panel-gemini-budget">
              <span>Provider: <b>{geminiBudget?.state ?? "unavailable"}</b></span>
              <span>Requests this month: {geminiBudget?.requestsUsed ?? 0} / {geminiBudget?.requestsLimit ?? 0}</span>
              <span>Reserved tokens: {geminiBudget?.tokensReserved ?? 0}</span>
              <span>Estimated cost used: {usdMicros(geminiBudget?.estimatedCostUsedMicros)}</span>
              <span>Estimated cost reserved: {usdMicros(geminiBudget?.estimatedCostReservedMicros)}</span>
              <span>Estimated cost / call: {usdMicros(geminiBudget?.estimatedCostPerCallMicros)}</span>
              <span>Estimated monthly cap: {usdMicros(geminiBudget?.estimatedCostLimitMicros)}</span>
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              Calls stay disabled until the owner configures and reconciles shared monthly request, token, and estimated-cost limits.
              Estimates are not an invoice cap; spending outside this app is not counted. There are no automatic retries.
            </p>
          </div>
        </div>
      </section>

      <div className="grid min-w-0 gap-5 xl:grid-cols-[minmax(250px,0.72fr)_minmax(0,1.7fr)]">
        <aside className="space-y-4">
          <section className="rounded-lg border bg-card p-4">
            <h2 className="flex items-center gap-2 font-bold"><FileText className="h-4 w-4" /> Save original terms</h2>
            <p className="mt-1 text-xs text-muted-foreground">Paste the complete public offer text. It stays in the existing private SQLite store.</p>
            <textarea
              aria-label="Original promotion terms"
              value={sourceToCreate}
              onChange={(event) => setSourceToCreate(event.target.value)}
              maxLength={20_000}
              rows={7}
              className="mt-3 w-full rounded-md border bg-background p-3 text-sm"
              placeholder="Paste the full offer terms here…"
            />
            <div className="mt-2 flex items-center justify-between text-xs text-muted-foreground">
              <span>{sourceToCreate.length.toLocaleString()} / 20,000 characters</span>
              <button disabled={busy} onClick={() => void createDraft()}
                className="rounded-md bg-primary px-3 py-2 font-semibold text-primary-foreground disabled:opacity-50">
                Save draft
              </button>
            </div>
          </section>

          <section className="rounded-lg border bg-card p-4">
            <h2 className="font-bold">Saved promotions</h2>
            {!promotions.length ? (
              <p className="mt-2 text-sm text-muted-foreground">No promotions saved yet.</p>
            ) : (
              <ul className="mt-3 space-y-2">
                {promotions.map((promotion) => (
                  <li key={promotion.id}>
                    <button onClick={() => setSelectedId(promotion.id)}
                      className={cn("w-full rounded-md border p-3 text-left transition-colors hover:border-accent",
                        selected?.id === promotion.id && "border-accent bg-accent/5")}
                      data-testid={`promotion-${promotion.id}`}>
                      <span className="block truncate text-sm font-semibold">{promotion.payload.promotionType?.replaceAll("_", " ") ?? "Unclassified promotion"}</span>
                      <span className="mt-1 block font-mono text-[11px] text-muted-foreground">
                        v{promotion.version} · {promotion.status} · {promotion.payload.amountCents == null ? "amount unknown" : money(promotion.payload.amountCents)}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </aside>

        <main className="min-w-0 space-y-4">
          {!selected ? (
            <div className="rounded-lg border border-dashed bg-card p-8 text-center text-sm text-muted-foreground">
              Save a promotion to begin manual review. Structured entry works even when Gemini is unavailable.
            </div>
          ) : (
            <>
              <section className="rounded-lg border bg-card p-4" data-testid="panel-promotion-editor">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">Promotion version {selected.version}</div>
                    <h2 className="mt-1 text-xl font-bold capitalize">{selected.payload.promotionType?.replaceAll("_", " ") ?? "Unclassified promotion"}</h2>
                  </div>
                  <Status state={editing ? "draft — unsaved changes" : selected.status} />
                </div>
                {selected.status === "approved" && editing && (
                  <p role="status" className="mt-3 rounded-md border border-amber-500/30 bg-amber-500/5 p-3 text-sm">
                    Saving edits creates a new draft version and invalidates this approval and its calculation.
                  </p>
                )}

                <label className="mt-4 block text-sm font-semibold">Original terms
                  <textarea value={sourceText} onChange={(event) => setSourceText(event.target.value)}
                    maxLength={20_000} rows={6} className="mt-1.5 w-full rounded-md border bg-background p-3 font-normal" />
                </label>

                <div className="mt-4 grid gap-3 md:grid-cols-2">
                  {KEYS.map((key) => <Field key={key} field={key} value={initialFieldValue(payload, key)}
                    evidence={evidenceText[key]} onValue={(value) => setField(key, value)}
                    onEvidence={(value) => setEvidenceText((current) => ({ ...current, [key]: value }))}
                    sourceText={sourceText} />)}
                </div>

                {!!payload.contradictions.length && (
                  <div className="mt-4 rounded-md border border-destructive/40 bg-destructive/5 p-3" role="alert">
                    <h3 className="font-semibold text-destructive">Contradictory source terms</h3>
                    <ul className="mt-1 space-y-3 pl-1 text-sm">{payload.contradictions.map((item, i) => <li key={i}>
                      <p>{item.description}</p>
                      <ul className="mt-1 list-disc space-y-1 pl-5 text-xs text-muted-foreground">
                        {item.sourceEvidence.map((excerpt, j) => <li key={j}>“{excerpt.quote}”</li>)}
                      </ul>
                    </li>)}</ul>
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <p className="text-xs">Check both excerpts against the complete original terms. Clear the flag only if the conflict was a false positive.</p>
                      <button className="rounded border px-2 py-1 text-xs" onClick={() => setPayload((current) => ({ ...current, contradictions: [] }))}>
                        Mark conflict resolved
                      </button>
                    </div>
                  </div>
                )}

                <div className="mt-4 flex flex-wrap items-center gap-2">
                  <button disabled={busy || !editing} onClick={() => void saveDraft()}
                    className="inline-flex items-center gap-2 rounded-md bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-50">
                    {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />} Save reviewed fields
                  </button>
                  <label className="flex items-center gap-2 rounded-md border px-3 py-2 text-xs">
                    <input type="checkbox" checked={confirmAiUse} onChange={(event) => setConfirmAiUse(event.target.checked)} />
                    I understand this sends these terms to Gemini and uses Replit credits.
                  </label>
                  <button disabled={busy || editing || !confirmAiUse || !providerReady}
                    onClick={() => void extract()}
                    title={!providerReady ? geminiBudget?.message ?? "Gemini budget is not ready." : undefined}
                    className="inline-flex items-center gap-2 rounded-md border px-3 py-2 text-sm font-semibold disabled:opacity-50">
                    {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Brain className="h-4 w-4" />} Extract with Gemini
                  </button>
                </div>
                {!providerReady && <p className="mt-2 text-xs text-muted-foreground">
                  Gemini is currently unavailable or its shared budget is blocked. You can still fill every field and evidence excerpt manually.
                </p>}
              </section>

              <section className="rounded-lg border bg-card p-4">
                <h2 className="font-bold">Review this exact version</h2>
                <p className="mt-1 text-xs text-muted-foreground">Every condition and exact source excerpt must be complete. Unknowns and contradictions cannot be approved.</p>
                {unresolved.length > 0 && <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">
                  Still missing: {unresolved.map((key) => LABELS[key]).join(", ")}
                </p>}
                <div className="mt-3 flex flex-wrap gap-2">
                  <button disabled={busy || editing || !canApprove}
                    onClick={() => void review("approve")}
                    className="inline-flex items-center gap-2 rounded-md bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-50">
                    <BadgeCheck className="h-4 w-4" /> Approve reviewed version
                  </button>
                  <button disabled={busy || editing || selected.status === "archived"}
                    onClick={() => void review("reject")} className="inline-flex items-center gap-2 rounded-md border px-3 py-2 text-sm">
                    <X className="h-4 w-4" /> Reject
                  </button>
                  <button disabled={busy || editing || selected.status === "archived"}
                    onClick={() => void review("archive")} className="inline-flex items-center gap-2 rounded-md border px-3 py-2 text-sm">
                    <Archive className="h-4 w-4" /> Archive
                  </button>
                  <button disabled={busy} onClick={() => void exportAuditPacket()}
                    className="inline-flex items-center gap-2 rounded-md border px-3 py-2 text-sm">
                    <Download className="h-4 w-4" /> Download audit packet
                  </button>
                </div>
                {missingEvidence.length > 0 && <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">
                  Add an exact source excerpt for: {missingEvidence.map((key) => LABELS[key]).join(", ")}
                </p>}
                {selected.reviews.length > 0 && <details className="mt-4 rounded-md border p-3">
                  <summary className="cursor-pointer text-sm font-semibold">Review history ({selected.reviews.length})</summary>
                  <ul className="mt-3 space-y-2 text-xs">
                    {selected.reviews.map((review) => <li key={review.id} className="border-t pt-2">
                      Version {review.version}: {review.decision} · {new Date(review.reviewedAt).toLocaleString()}
                    </li>)}
                  </ul>
                </details>}
              </section>

              <section className="rounded-lg border bg-card p-4" data-testid="panel-promotion-calculator">
                <h2 className="flex items-center gap-2 font-bold"><CircleDollarSign className="h-4 w-4" /> Deterministic estimate</h2>
                {selected.status !== "approved" ? (
                  <p className="mt-2 text-sm text-muted-foreground">Approve a complete, evidence-backed version before calculating.</p>
                ) : (
                  <>
                    <p className="mt-1 text-xs text-muted-foreground">
                      Models bonus bets only when the terms explicitly say the stake is returned as cash or not returned, require no cash deposit, qualifying cash stake, or wagering, and fit the reviewed cap. It uses a fresh saved orderbook ladder, an owner-approved settlement review, and a completed prediction-market ledger account. Other offer types and multi-stage terms receive an explanation, not an ROI.
                    </p>
                    <div className="mt-3 grid gap-3 sm:grid-cols-2">
                      <label className="block text-xs font-semibold text-muted-foreground">Fresh, rules-reviewed saved market
                        <select aria-label="Fresh, rules-reviewed saved market" value={comparisonId}
                          onChange={(event) => setComparisonId(event.target.value)}
                          className="mt-1 w-full rounded border bg-background px-2 py-2 text-sm font-normal text-foreground">
                          <option value="">Select a saved market</option>
                          {eligibleComparisons.map((comparison) => <option key={comparison.id} value={comparison.id}>
                            {comparison.matchup} · {comparison.sportsbook} / {comparison.contractQuestion}
                          </option>)}
                        </select>
                      </label>
                      <label className="block text-xs font-semibold text-muted-foreground">Completed prediction-market ledger account
                        <select aria-label="Completed prediction-market ledger account" value={ledgerAccountId}
                          onChange={(event) => setLedgerAccountId(event.target.value)}
                          className="mt-1 w-full rounded border bg-background px-2 py-2 text-sm font-normal text-foreground">
                          <option value="">Select a ledger account</option>
                          {predictionAccounts.map((account: LedgerAccount) => <option key={account.id} value={account.id}>
                            {account.name} · {money(account.availableCents)} recorded cash
                          </option>)}
                        </select>
                      </label>
                      <Input label="Current sportsbook odds" value={calcOdds} onChange={setCalcOdds} placeholder="e.g. +150" />
                      <Input label="Optional capital limit in USD" value={capitalBudget} onChange={setCapitalBudget} placeholder="Leave blank for no extra limit" />
                    </div>
                    {scannerQuery.isError && <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">Saved market data is unavailable; no calculation can run.</p>}
                    {ledgerQuery.isError && <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">Ledger data is unavailable; no calculation can run.</p>}
                    {!eligibleComparisons.length && <p className="mt-2 text-xs text-muted-foreground">No fresh, complete ladder with a current owner-approved settlement review is available. Refresh saved data and review a comparison first; this page does not start a scan.</p>}
                    {!predictionAccounts.length && <p className="mt-2 text-xs text-muted-foreground">A completed prediction-market ledger account is required to check recorded capital and limits. The tool will not create or reserve funds.</p>}
                    <button disabled={busy || editing || (needsMarketInputs && (
                      !selectedComparison || !selectedLedgerAccount || scannerQuery.isLoading || ledgerQuery.isLoading))}
                      onClick={() => void calculate()}
                      className="mt-3 rounded-md bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-50">Calculate this version</button>
                    {calc && <Calculation result={calc} />}
                  </>
                )}
              </section>
            </>
          )}

          {notice && <p role="status" className="rounded-md border bg-card p-3 text-sm" data-testid="status-promotion-notice">{notice}</p>}
        </main>
      </div>

      <section className="mt-5 rounded-lg border border-amber-500/30 bg-amber-500/[0.04] p-4" data-testid="panel-completion-checklist">
        <h2 className="flex items-center gap-2 font-bold"><ShieldAlert className="h-4 w-4" /> Before you act on an offer</h2>
        <ul className="mt-2 grid gap-2 text-sm sm:grid-cols-2">
          <li>Check that you are personally eligible; this tool does not decide eligibility.</li>
          <li>Confirm whether opt-in is required and complete it yourself if applicable.</li>
          <li>Read the complete original terms, current exclusions, deadlines, and caps.</li>
          <li>Verify current odds, fees, liquidity, and exact settlement rules at both venues.</li>
          <li>Owner approval is an audit step, not a promise of profit or permission to wager.</li>
          <li>Before enabling Gemini, approve the managed model/account configuration and set conservative shared spending limits. Reconcile usage yourself.</li>
        </ul>
      </section>
    </>
  );
}

function Field({ field, value, evidence, sourceText, onValue, onEvidence }: {
  field: FieldKey; value: string; evidence: string; sourceText: string;
  onValue: (value: string) => void; onEvidence: (value: string) => void;
}) {
  const moneyField = ["amountCents", "qualifyingDepositCents", "qualifyingStakeCents", "applicableCapCents"].includes(field);
  const longText = ["deadline", "wageringRequirement", "exclusions", "capNotes"].includes(field);
  const selectOptions = field === "promotionType"
    ? [["", "Unknown"], ["risk_free_bet", "Risk-free bet"], ["bonus_bet", "Bonus bet"], ["deposit_match", "Deposit match"], ["odds_boost", "Odds boost"], ["other", "Other"]]
    : field === "stakeReturn"
      ? [["", "Unknown"], ["returned", "Returned (cash treatment unclear)"], ["returned_as_cash", "Returned as cash"], ["not_returned", "Not returned"]]
      : field === "optIn"
        ? [["", "Unknown"], ["required", "Required"], ["not_required", "Not required"]]
        : null;
  const found = evidence.trim() ? sourceText.includes(evidence.trim()) : true;
  return (
    <div className="rounded-md border p-3">
      <label className="block text-xs font-semibold text-muted-foreground">{LABELS[field]}
        {selectOptions ? (
          <select value={value} onChange={(event) => onValue(event.target.value)} className="mt-1 w-full rounded border bg-background px-2 py-2 text-sm font-normal text-foreground">
            {selectOptions.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        ) : (
          <input type={moneyField || field === "minimumOddsAmerican" ? "number" : "text"}
            step={moneyField ? "0.01" : field === "minimumOddsAmerican" ? "1" : undefined}
            min={moneyField ? "0" : undefined}
            value={value} onChange={(event) => onValue(event.target.value)}
            placeholder={moneyField ? "0.00" : field === "minimumOddsAmerican" ? "e.g. -110" : "Unknown until verified"}
            className="mt-1 w-full rounded border bg-background px-2 py-2 text-sm font-normal text-foreground" />
        )}
      </label>
      <label className="mt-2 block text-[11px] font-medium text-muted-foreground">
        Exact supporting source excerpt
        <textarea value={evidence} onChange={(event) => onEvidence(event.target.value)} rows={longText ? 2 : 1}
          placeholder="Paste the matching words from the original terms"
          className="mt-1 w-full rounded border bg-background px-2 py-1.5 text-xs font-normal text-foreground" />
      </label>
      {evidence.trim() && !found && <p className="mt-1 text-[11px] text-destructive">This excerpt is not present exactly in the original terms.</p>}
      {evidence.trim() && found && <p className="mt-1 flex items-center gap-1 text-[10px] text-[hsl(var(--fresh))]"><Check className="h-3 w-3" /> Exact source excerpt</p>}
    </div>
  );
}

function Input({ label, value, onChange, placeholder }: {
  label: string; value: string; onChange: (value: string) => void; placeholder?: string;
}) {
  return <label className="block text-xs font-semibold text-muted-foreground">{label}
    <input value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder}
      className="mt-1 w-full rounded border bg-background px-2 py-2 text-sm font-normal text-foreground" />
  </label>;
}

function Status({ state }: { state: string }) {
  return <span className="rounded-full border px-2 py-1 font-mono text-[10px] uppercase tracking-wider">{state}</span>;
}

function Calculation({ result }: { result: Record<string, unknown> }) {
  if (result.supported !== true) {
    return <div className="mt-4 rounded-md border border-amber-500/30 bg-amber-500/5 p-3 text-sm" data-testid="status-calculation-unsupported">
      <p className="font-semibold">No ROI shown</p>
      <p className="mt-1 text-muted-foreground">{String(result.explanation ?? "This promotion is outside the supported calculation model.")}</p>
    </div>;
  }
  const rows: [string, unknown][] = [
    ["Bonus stake treatment", result.stakeReturn === "returned_as_cash" ? "Returned as cash" : "Not returned"],
    ["Required capital", result.requiredCapitalCents],
    ["Contract cost", result.contractCostCents],
    ["Estimated fee", result.feeEstimateCents],
    ["Net if sportsbook wins", result.netIfSportsbookWinsCents],
    ["Net if exchange wins", result.netIfExchangeWinsCents],
    ["Worst-case modeled net", result.worstCaseNetCents],
    ["Saved market comparison", result.comparisonId],
    ["Ledger account", result.ledgerAccountId],
    ["Exchange contracts", result.exchangeContracts],
    ["Contract price average", result.contractPrice],
  ];
  const allocations = Array.isArray(result.ladderAllocations)
    ? result.ladderAllocations as Record<string, unknown>[] : [];
  const ledgerWarnings = Array.isArray(result.ledgerWarnings)
    ? result.ledgerWarnings.map(String) : [];
  return <div className="mt-4 rounded-md border p-3" data-testid="panel-calculation-result">
    <h3 className="font-semibold">Conditional estimate · {String(result.roiPct)}% modeled ROI</h3>
    <dl className="mt-2 grid gap-2 sm:grid-cols-2">
      {rows.map(([label, value]) => <div key={label} className="rounded bg-muted/40 p-2">
        <dt className="text-[10px] text-muted-foreground">{label}</dt>
        <dd className="font-mono text-sm">{typeof value === "number" ? money(value) : String(value)}</dd>
      </div>)}
    </dl>
    <p className="mt-3 text-xs font-semibold text-amber-700 dark:text-amber-300">Settlement assumptions — verify before any decision:</p>
    <ul className="mt-1 list-disc space-y-1 pl-5 text-xs text-muted-foreground">
      {(Array.isArray(result.settlementAssumptions) ? result.settlementAssumptions : []).map((item, i) => <li key={i}>{String(item)}</li>)}
    </ul>
    {allocations.length > 0 && <div className="mt-3 rounded bg-muted/40 p-2 text-xs">
      <p className="font-semibold">Saved ladder allocations</p>
      <ul className="mt-1 space-y-1 font-mono">{allocations.map((level, i) =>
        <li key={i}>{String(level.contracts)} contracts at {String(level.ask)} · {money(Math.round(Number(level.cost) * 100))} cost</li>)}</ul>
      <p className="mt-2">{String(result.feeNote ?? "")}</p>
    </div>}
    {ledgerWarnings.length > 0 && <ul className="mt-3 list-disc space-y-1 pl-5 text-xs text-muted-foreground">
      {ledgerWarnings.map((warning, i) => <li key={i}>{warning}</li>)}
    </ul>}
    <p className="mt-2 text-[11px] text-muted-foreground">The result is not a current quote, ledger allocation, tax conclusion, or instruction to wager.</p>
  </div>;
}
