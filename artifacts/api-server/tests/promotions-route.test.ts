import { test } from "node:test";
import assert from "node:assert/strict";
import express from "express";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { existsSync } from "node:fs";
import { spawnSync } from "node:child_process";
import promotionsRouter from "../src/routes/promotions";
import type { ScannerPrincipal } from "../src/middlewares/scanner-access";

test("promotion routes are owner-only and missing Gemini configuration spends nothing", async () => {
  const directory = await mkdtemp(join(tmpdir(), "parlay-promotions-route-"));
  const database = join(directory, "promotions.sqlite3");
  const project = [
    resolve(process.cwd(), "parlay-nj-arb-scanner"),
    resolve(process.cwd(), "../../parlay-nj-arb-scanner"),
  ].find(candidate => existsSync(join(candidate, "src/promotions.py")));
  assert.ok(project);
  const initialized = spawnSync("python", [
    "-m", "src.store_backup", "--database", database, "initialize", "--confirm-empty-history",
  ], { cwd: project, encoding: "utf8" });
  assert.equal(initialized.status, 0, initialized.stderr);

  const previousDatabase = process.env.ARB_DB_PATH;
  const previousLock = process.env.ARB_LOCK_PATH;
  delete process.env.AI_INTEGRATIONS_GEMINI_BASE_URL;
  delete process.env.AI_INTEGRATIONS_GEMINI_API_KEY;
  process.env.ARB_DB_PATH = database;
  process.env.ARB_LOCK_PATH = join(directory, "promotions.lock");
  let principal: ScannerPrincipal | undefined;
  const app = express();
  app.use(express.json());
  app.use((_request, response, next) => {
    response.locals.scannerPrincipal = principal;
    next();
  });
  app.use("/api", promotionsRouter);
  const server = app.listen(0, "127.0.0.1");
  await new Promise<void>(resolveListening => server.on("listening", resolveListening));
  const address = server.address();
  assert.ok(address && typeof address !== "string");
  const base = `http://127.0.0.1:${address.port}`;
  const getPromotions = () => fetch(`${base}/api/scanner/promotions`);
  const exportPromotion = (id: string) =>
    fetch(`${base}/api/scanner/promotions/${id}/export`);
  const post = (id: string, headers: Record<string, string>, body: unknown) =>
    fetch(`${base}/api/scanner/promotions/${id}/extract`, {
      method: "POST",
      headers: { "content-type": "application/json", ...headers },
      body: JSON.stringify(body),
    });

  try {
    assert.equal((await getPromotions()).status, 401);
    assert.equal((await exportPromotion("untrusted-id")).status, 401);
    principal = { subject: "other-user", mayScan: false };
    assert.equal((await getPromotions()).status, 403);
    assert.equal((await exportPromotion("untrusted-id")).status, 403);

    principal = { subject: "promotion-owner", mayScan: true };
    const sourceText = '=HYPERLINK("https://example.invalid","synthetic terms")';
    const created = await fetch(`${base}/api/scanner/promotions`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ sourceText }),
    });
    assert.equal(created.status, 201);
    const promotion = await created.json() as { id: string; version: number };
    assert.ok(promotion.id);

    principal = { subject: "different-owner", mayScan: true };
    assert.equal((await exportPromotion(promotion.id)).status, 404);
    principal = { subject: "promotion-owner", mayScan: true };
    const entriesBefore = spawnSync("python", ["-c", `
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
print(c.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0])
`, database], { encoding: "utf8" });
    assert.equal(entriesBefore.status, 0, entriesBefore.stderr);
    const exported = await exportPromotion(promotion.id);
    assert.equal(exported.status, 200);
    assert.match(exported.headers.get("content-type") ?? "", /text\/csv/i);
    assert.match(exported.headers.get("content-disposition") ?? "", /attachment; filename="promotion-audit-/);
    const csv = await exported.text();
    assert.match(csv, /promotion_audit_packet/);
    assert.match(csv, /"'=HYPERLINK/);
    assert.match(csv, /historical estimate only/);
    assert.match(csv, /not a live quote/);
    const entriesAfter = spawnSync("python", ["-c", `
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
print(c.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0])
`, database], { encoding: "utf8" });
    assert.equal(entriesAfter.status, 0, entriesAfter.stderr);
    assert.equal(entriesAfter.stdout.trim(), entriesBefore.stdout.trim());

    const body = {
      version: promotion.version, requestId: "45fd4091-ab83-4c02-bb3d-4d4a9bff69cc",
      confirmAiUse: true,
    };
    assert.equal((await post(promotion.id, {}, body)).status, 403);
    const originHeaders = {
      Origin: base,
      "X-Promotion-Intent": "extract-gemini",
    };
    assert.equal((await post(promotion.id, originHeaders, { ...body, confirmAiUse: false })).status, 400);
    const unavailable = await post(promotion.id, originHeaders, body);
    assert.equal(unavailable.status, 503);
    assert.match((await unavailable.json()).error, /manual structured entry remains available/i);

    const check = spawnSync("python", ["-c", `
import json, sqlite3, sys
c = sqlite3.connect(sys.argv[1])
print(json.dumps({
  "extractions": c.execute("SELECT COUNT(*) FROM promotion_extractions").fetchone()[0],
  "geminiRequests": c.execute("SELECT COUNT(*) FROM spend_requests WHERE provider='gemini'").fetchone()[0],
}))
`, database], { encoding: "utf8" });
    assert.equal(check.status, 0, check.stderr);
    assert.deepEqual(JSON.parse(check.stdout), { extractions: 0, geminiRequests: 0 });
  } finally {
    await new Promise<void>(resolveClose => server.close(() => resolveClose()));
    if (previousDatabase === undefined) delete process.env.ARB_DB_PATH;
    else process.env.ARB_DB_PATH = previousDatabase;
    if (previousLock === undefined) delete process.env.ARB_LOCK_PATH;
    else process.env.ARB_LOCK_PATH = previousLock;
    await rm(directory, { recursive: true, force: true });
  }
});
