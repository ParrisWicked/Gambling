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
import { GetScannerDashboardResponse, CalculateScannerHedgeResponse } from "@workspace/api-zod";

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
  try {
    assert.equal((await post({ comparisonId: 1, sportsbookStake: 100, sportsbookOdds: 130 })).status, 401);
    principal = { subject: "not-owner", mayScan: false };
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
    assert.equal(result.sizing.minProfit, 45.83);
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
  } finally {
    await new Promise<void>(done => server.close(() => done()));
    if (previous === undefined) delete process.env.ARB_DB_PATH;
    else process.env.ARB_DB_PATH = previous;
    await rm(dir, { recursive: true, force: true });
  }
});
