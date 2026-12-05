import { test } from "node:test";
import assert from "node:assert/strict";
import express from "express";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { resolve, join } from "node:path";
import { existsSync } from "node:fs";
import { spawnSync } from "node:child_process";
import scannerRouter from "../src/routes/scanner";
import type { ScannerPrincipal } from "../src/middlewares/scanner-access";
import { GetScannerDashboardResponse, CalculateScannerHedgeResponse, SaveSettlementReviewResponse, GetSettlementReviewHistoryResponse } from "@workspace/api-zod";

test("saved hedge API enforces owner access and calculates without changing data", async () => {
  const dir = await mkdtemp(join(tmpdir(), "parlay-hedge-test-"));
  const db = join(dir, "fixture.db");
  const root = [resolve(process.cwd(), "parlay-nj-arb-scanner"), resolve(process.cwd(), "../../parlay-nj-arb-scanner")]
    .find(p => existsSync(join(p, "src/kalshi_scan.py")));
  assert.ok(root);
  const setup = spawnSync("python", ["-c", `
import sys, contextlib, io, sqlite3
sys.path.insert(0, 'tests')
from test_kalshi import fixture_event, FakeKalshi, NOW, SPORT
from src.arb_alert_bot import init_db
from src.kalshi_scan import scan_sport
c=init_db(sys.argv[1])
with contextlib.redirect_stdout(io.StringIO()):
    scan_sport(FakeKalshi(),c,SPORT,[fixture_event()],now=NOW)
c.close()
`, db], { cwd: root, encoding: "utf8" });
  assert.equal(setup.status, 0, setup.stderr);
  const before = await readFile(db);
  const previous = process.env.ARB_DB_PATH;
  process.env.ARB_DB_PATH = db; // Isolated test process only, never a workspace setting.
  let principal: ScannerPrincipal | undefined;
  const app = express();
  app.use(express.json());
  app.use((_req, res, next) => {
    res.locals.scannerPrincipal = principal;
    next();
  });
  app.use("/api", scannerRouter);
  const server = app.listen(0, "127.0.0.1");
  await new Promise<void>(done => server.on("listening", done));
  const address = server.address();
  assert.ok(address && typeof address !== "string");
  const base = `http://127.0.0.1:${address.port}`;
  const post = (body: unknown) => fetch(`${base}/api/scanner/hedges/calculate`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const postReview = (body: unknown) => fetch(`${base}/api/scanner/hedges/review`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const reviewHistory = (comparisonId: string | number) =>
    fetch(`${base}/api/scanner/hedges/${comparisonId}/review-history`);
  try {
    assert.equal((await postReview({})).status, 401);
    assert.equal((await reviewHistory(1)).status, 401);
    assert.equal((await post({ comparisonId: 1, sportsbookStake: 100, sportsbookOdds: 130 })).status, 401);
    principal = { subject: "not-owner", mayScan: false };
    assert.equal((await postReview({})).status, 403);
    assert.equal((await reviewHistory(1)).status, 403);
    assert.equal((await post({ comparisonId: 1, sportsbookStake: 100, sportsbookOdds: 130 })).status, 403);
    principal = { subject: "offline-owner", mayScan: true };
    const snapshot = await fetch(`${base}/api/scanner/dashboard`);
    assert.equal(snapshot.status, 200);
    const dashboard = GetScannerDashboardResponse.parse(await snapshot.json());
    assert.equal(dashboard.comparisons.length, 2);
    const comparison = dashboard.comparisons.find(c => c.sportsbookTeam === "New York Knicks");
    assert.ok(comparison);
    const response = await post({ comparisonId: comparison.id, sportsbookStake: 100, sportsbookOdds: 130 });
    assert.equal(response.status, 200);
    const result = CalculateScannerHedgeResponse.parse(await response.json());
    assert.equal(result.sizing.contracts, 230);
    assert.equal(result.sizing.minProfit, 45.81); // Conservative fragmentation/balance-rounding reserve.
    assert.equal(result.sizing.requestedContracts, 230);
    assert.equal(result.sizing.unfilledContracts, 0);
    assert.ok(result.sizing.allocations?.length);
    assert.ok(result.riskAudit?.some(r => r.net < 0));
    assert.equal(result.americanOdds, 130);
    assert.equal(response.headers.get("cache-control"), "no-store");
    for (const body of [
      { comparisonId: 1, sportsbookStake: 100.001, sportsbookOdds: 130 },
      { comparisonId: 1, sportsbookStake: 100, sportsbookOdds: 0 },
      { comparisonId: 1, sportsbookStake: -1, sportsbookOdds: 130 },
      { comparisonId: 1, sportsbookStake: 100001, sportsbookOdds: 130 },
      { comparisonId: 999999, sportsbookStake: 100, sportsbookOdds: 130 },
    ]) {
      assert.equal((await post(body)).status, 400);
    }
    assert.deepEqual(await readFile(db), before);
    // Writes require the same verified owner guard. Reviewer identity is server-derived.
    const evidence = Object.fromEntries(
      ["sportsbookTermsUrl", "sportsbookTerms", "eventOutcomes", "overtime", "draw", "push", "void", "cancellation", "postponement"]
        .map(key => [key, key === "sportsbookTermsUrl" ? "https://example.com/offline-terms" : "Both source terms and comparison explanation."]));
    const input = { comparisonId: comparison.id, evidenceVersion: comparison.evidenceVersion,
      evidence, compatible: true, approve: true, reviewer: "forged-reviewer" };
    const savedResponse = await postReview(input);
    assert.equal(savedResponse.status, 200);
    const saved = SaveSettlementReviewResponse.parse(await savedResponse.json());
    assert.equal(saved.reviewer, "offline-owner");
    assert.equal(saved.approved, true);
    const firstHistoryResponse = await reviewHistory(comparison.id);
    assert.equal(firstHistoryResponse.status, 200);
    assert.equal(firstHistoryResponse.headers.get("cache-control"), "no-store");
    const firstHistory = GetSettlementReviewHistoryResponse.parse(await firstHistoryResponse.json());
    assert.equal(firstHistory.history.length, 1);
    assert.equal(firstHistory.history[0].reviewer, "offline-owner");
    assert.equal(firstHistory.history[0].review.approved, true);
    const reloaded = GetScannerDashboardResponse.parse(await (await fetch(`${base}/api/scanner/dashboard`)).json());
    assert.equal(reloaded.comparisons.find(c => c.id === comparison.id)?.review?.approved, true);
    evidence.push = "New push evidence must invalidate approval.";
    const changed = SaveSettlementReviewResponse.parse(await (await postReview(input)).json());
    assert.equal(changed.approved, false);
    const history = GetSettlementReviewHistoryResponse.parse(await (await reviewHistory(comparison.id)).json());
    assert.deepEqual(history.history.map(entry => entry.event), [
      "saved", "approval_invalidated", "saved",
    ]);
    assert.equal(history.history[1].reason, "review_evidence_changed");
    assert.equal(history.history[1].review.approved, true);
    assert.equal(history.history[2].review.approved, false);
    assert.equal((await reviewHistory("1.5")).status, 400);
    assert.equal((await reviewHistory(999999)).status, 404);
    assert.equal((await postReview({ ...input, evidenceVersion: "changed-source" })).status, 400);
    assert.equal((await post({ comparisonId: comparison.id, sportsbookStake: 100, sportsbookOdds: 130,
      requestedContracts: 10001 })).status, 400);
    const partial = CalculateScannerHedgeResponse.parse(await (await post({
      comparisonId: comparison.id, sportsbookStake: 100, sportsbookOdds: 130, requestedContracts: 800,
    })).json());
    assert.equal(partial.sizing.filledContracts, 500);
    assert.equal(partial.sizing.unfilledContracts, 300);
    assert.equal(partial.sizing.fullySized, false);
    // Near-limit Unicode must not report failure after committing a valid save.
    const unicodeEvidence = Object.fromEntries(Object.entries(evidence).map(([key, value]) =>
      [key, key === "sportsbookTermsUrl" ? value : "界".repeat(2900)]));
    const unicodeResponse = await postReview({ ...input, evidence: unicodeEvidence, approve: false });
    assert.equal(unicodeResponse.status, 200);
    const unicodeSaved = SaveSettlementReviewResponse.parse(await unicodeResponse.json());
    assert.equal(unicodeSaved.evidence.push, unicodeEvidence.push);
    // The old 4 MiB bridge limit failed with large valid review collections.
    const expand = spawnSync("python", ["-c", `
import json,sqlite3,sys
c=sqlite3.connect(sys.argv[1])
raw=c.execute("SELECT payload FROM hedge_comparisons WHERE id=?",(int(sys.argv[2]),)).fetchone()[0]
review=c.execute("SELECT payload FROM settlement_reviews WHERE comparison_id=?",(int(sys.argv[2]),)).fetchone()[0]
for i in range(220):
    cid=c.execute("INSERT INTO hedge_comparisons(fingerprint,sport,observed_at,payload) VALUES(?,?,?,?)",
        ("boundary-"+str(i),"basketball_nba","2026-12-03T00:00:00Z",raw)).lastrowid
    c.execute("INSERT INTO settlement_reviews(comparison_id,payload) VALUES(?,?)",(cid,review))
c.commit()
`, db, String(comparison.id)], { encoding: "utf8" });
    assert.equal(expand.status, 0, expand.stderr);
    const largeResponse = await fetch(`${base}/api/scanner/dashboard`);
    assert.equal(largeResponse.status, 200);
    const large = GetScannerDashboardResponse.parse(await largeResponse.json());
    assert.equal(large.kalshi.comparisonsTotal, 222);
    assert.equal(large.kalshi.comparisonLimitReached, true);
    assert.equal(large.kalshi.comparisonsShown, large.comparisons.length);
    assert.match(large.kalshi.message, /showing .* of 222/);
  } finally {
    await new Promise<void>(done => server.close(() => done()));
    if (previous === undefined) delete process.env.ARB_DB_PATH;
    else process.env.ARB_DB_PATH = previous;
    await rm(dir, { recursive: true, force: true });
  }
});
