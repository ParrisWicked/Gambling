import { useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useCommandLedger, useGetLedger, getGetLedgerQueryKey } from "@workspace/api-client-react";
import type { LedgerCommandAction } from "@workspace/api-client-react";

/** Finite polling; private data is dropped by AuthCacheBoundary (queryClient.clear) on sign-out. */
export function useLedger() {
  return useGetLedger({ query: { queryKey: getGetLedgerQueryKey(), refetchInterval: 30000, refetchIntervalInBackground: false, retry: 1 } });
}

export function errMsg(e: unknown): string {
  const x = e as { data?: { error?: string; message?: string } | null; message?: string };
  return x?.data?.error ?? x?.data?.message ?? x?.message ?? "Request failed.";
}

export type LedgerResultData = Record<string, unknown>;

/**
 * Runs a ledger command. The idempotency key is stable across retries of the
 * exact same payload and rotates whenever the payload changes or after success.
 */
export function useLedgerAction() {
  const qc = useQueryClient();
  const m = useCommandLedger();
  const last = useRef<{ sig: string; key: string } | null>(null);
  const run = async (action: LedgerCommandAction, data: Record<string, unknown>): Promise<LedgerResultData> => {
    const sig = JSON.stringify([action, data]);
    if (!last.current || last.current.sig !== sig) last.current = { sig, key: crypto.randomUUID() };
    const res = await m.mutateAsync({ data: { action, idempotencyKey: last.current.key, data } });
    last.current = null;
    await qc.invalidateQueries({ queryKey: getGetLedgerQueryKey() });
    return (res?.result ?? {}) as LedgerResultData;
  };
  return { run, pending: m.isPending };
}

export const warningsOf = (r: LedgerResultData): string[] => Array.isArray(r.warnings) ? (r.warnings as unknown[]).map(String) : [];

/* ---------- integer cents, no floating point ---------- */
const MONEY = /^\s*(-)?\$?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\s*$/;
/** "1,234.5" -> 123450. Returns null for blank, NaN for invalid. */
export function parseCents(s: string | undefined | null): number | null {
  if (s == null || s.trim() === "") return null;
  const m = MONEY.exec(s);
  if (!m) return NaN;
  const whole = m[2].replace(/,/g, "");
  if (whole.length > 11) return NaN;
  const frac = (m[3] ?? "").padEnd(2, "0");
  const v = parseInt(whole, 10) * 100 + parseInt(frac, 10);
  return m[1] ? -v : v;
}
export function centsToInput(c: number | null | undefined): string {
  if (c == null || !Number.isFinite(c)) return "";
  const neg = c < 0; const a = Math.abs(Math.trunc(c));
  return `${neg ? "-" : ""}${Math.floor(a / 100)}.${String(a % 100).padStart(2, "0")}`;
}
export function usd(c: number | null | undefined, signed = false): string {
  if (c == null || !Number.isFinite(c)) return "--";
  const a = Math.abs(Math.trunc(c));
  const whole = Math.floor(a / 100).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const s = `$${whole}.${String(a % 100).padStart(2, "0")}`;
  return c < 0 ? `-${s}` : signed && c > 0 ? `+${s}` : s;
}

/* ---------- timezone-aware dates ---------- */
export const DEFAULT_TZ = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "America/New_York"; } catch { return "America/New_York"; } })();
export const COMMON_TZ = ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "UTC", "Europe/London"];
export function validTz(tz: string) { try { new Intl.DateTimeFormat("en-US", { timeZone: tz }); return tz.trim().length > 0; } catch { return false; } }
function parts(ms: number, tz: string) {
  const p = new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }).formatToParts(new Date(ms));
  const g = (t: string) => Number(p.find((x) => x.type === t)?.value ?? 0);
  return { y: g("year"), mo: g("month"), d: g("day"), h: g("hour"), mi: g("minute"), s: g("second") };
}
const offsetMs = (ms: number, tz: string) => { const p = parts(ms, tz); return Date.UTC(p.y, p.mo - 1, p.d, p.h, p.mi, p.s) - ms; };
/** "2026-03-14T19:05" wall time in tz -> ISO UTC ("...Z"). Empty string if invalid. */
export function localToIso(local: string, tz: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(local ?? "");
  if (!m || !validTz(tz)) return "";
  const naive = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
  let utc = naive - offsetMs(naive, tz);
  utc = naive - offsetMs(utc, tz);
  return new Date(utc).toISOString();
}
export function isoToLocal(iso: string | undefined | null, tz: string): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (isNaN(ms) || !validTz(tz)) return "";
  const p = parts(ms, tz); const z = (n: number) => String(n).padStart(2, "0");
  return `${p.y}-${z(p.mo)}-${z(p.d)}T${z(p.h)}:${z(p.mi)}`;
}
export const nowLocal = (tz: string) => isoToLocal(new Date().toISOString(), tz);
export function when(iso: string | null | undefined): string {
  if (!iso) return "--";
  const d = new Date(iso);
  return isNaN(+d) ? iso : d.toLocaleString("en-US", { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
}

export const KIND_LABEL: Record<string, string> = {
  deposit: "Deposit", withdrawal: "Withdrawal", fee: "Fee", adjustment: "Adjustment",
  sportsbook_bet: "Sportsbook bet", kalshi_fill: "Kalshi fill", settlement: "Settlement",
};
export const KINDS = Object.keys(KIND_LABEL);
export const OUTCOMES = ["win", "loss", "push", "void", "partial"] as const;
export const isFill = (k: string) => k === "sportsbook_bet" || k === "kalshi_fill";
export const shortId = (id: string) => (id.length > 10 ? `${id.slice(0, 8)}` : id);
