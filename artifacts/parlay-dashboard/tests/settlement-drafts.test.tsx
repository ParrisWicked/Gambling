import { test } from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import { act } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ComparisonSheetRow, HedgeComparison } from "@workspace/api-client-react";
import { WhatIfPanel } from "../src/components/sheet-what-if";
import { requests, setReviewHistoryData } from "./review-hook-fixture";

const fields = ["sportsbookTermsUrl", "sportsbookTerms", "eventOutcomes", "overtime",
  "draw", "push", "void", "cancellation", "postponement"];
function comparison(id: number): HedgeComparison {
  return {
    id, evidenceVersion: `version-${id}`, matchup: `Game ${id}`,
    americanOdds: 130, researchState: "candidate",
    review: {
      evidenceVersion: `version-${id}`, evidence: Object.fromEntries(fields.map(f =>
        [f, f === "sportsbookTermsUrl" ? "https://example.com/terms" : `Game ${id} evidence`])),
      compatible: true, approved: false, reviewer: "offline-owner",
      reviewedAt: "2026-12-03T00:00:00Z", status: "candidate",
    },
  } as HedgeComparison;
}
function row(id: number): ComparisonSheetRow {
  return { id: `kalshi:${id}`, eventId: `event-${id}`, sport: "basketball_nba",
    kind: "kalshi", freshness: "UNKNOWN",
    values: { leg_a_stake: 10, leg_a_decimal: 2.3 }, comparison: comparison(id) };
}

test("row switches isolate unsaved and pending settlement drafts", async () => {
  const dom = new JSDOM("<div id='root'></div>", { url: "https://offline.example/" });
  Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
  Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
  Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", { value: true, configurable: true });
  const { createRoot } = await import("react-dom/client");
  const container = document.getElementById("root")!;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const root = createRoot(container);
  const earlier = (id: number) => ({
    id, event: "saved", evidenceVersion: `version-${id}`, recordedAt: "2026-12-03T00:00:00Z",
    reviewer: "offline-owner", review: comparison(id).review!,
  });
  setReviewHistoryData({
    1: { comparisonId: 1, currentEvidenceVersion: "version-1", history: [earlier(1)] },
    2: { comparisonId: 2, currentEvidenceVersion: "version-2", history: [earlier(2)] },
  });
  const render = async (selected: ComparisonSheetRow) => {
    // Deliberately reuse WhatIfPanel too: its nested identity boundary must hold.
    await act(async () => root.render(
      <QueryClientProvider client={client}><WhatIfPanel row={selected} /></QueryClientProvider>));
  };
  const input = (field: string) => container.querySelector(`[data-testid="input-evidence-${field}"]`) as HTMLInputElement | HTMLTextAreaElement;
  const change = async (field: string, value: string) => {
    const element = input(field);
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value")!.set!;
      setter.call(element, value);
      element.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
      element.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
    });
  };
  try {
    await render(row(1));
    assert.ok(container.querySelector('[data-testid="row-review-revision-1"]'));
    assert.match(container.textContent ?? "", /Game 1 evidence/);
    await change("push", "Unsaved draft for game A");
    assert.equal(input("push").value, "Unsaved draft for game A");
    await render(row(2));
    assert.equal(input("push").value, "Game 2 evidence");
    assert.equal(container.querySelector('[data-testid="panel-review-1"]'), null);
    await render(row(1));
    await change("push", "Pending save for game A");
    await act(async () => {
      (container.querySelector('[data-testid="button-save-review-1"]') as HTMLButtonElement).click();
    });
    assert.equal(requests.length, 1);
    assert.equal(requests[0].data.comparisonId, 1);
    await render(row(2));
    await change("push", "Draft for game B");
    await act(async () => {
      requests[0].resolve({ ...comparison(1).review, evidence: {
        ...comparison(1).review!.evidence, push: "Pending save for game A",
      } });
      await new Promise(resolve => setTimeout(resolve, 0));
    });
    assert.equal(input("push").value, "Draft for game B");
    assert.ok(container.querySelector('[data-testid="panel-review-2"]'));
    await act(async () => {
      (container.querySelector('[data-testid="button-save-review-2"]') as HTMLButtonElement).click();
    });
    assert.equal(requests.length, 2);
    assert.equal(requests[1].data.comparisonId, 2);
    assert.equal(requests[1].data.evidenceVersion, "version-2");
    assert.equal((requests[1].data.evidence as Record<string, string>).push, "Draft for game B");
    await act(async () => requests[1].resolve(comparison(2).review));
  } finally {
    await act(async () => root.unmount());
    setReviewHistoryData({});
    client.clear();
    dom.window.close();
  }
});
