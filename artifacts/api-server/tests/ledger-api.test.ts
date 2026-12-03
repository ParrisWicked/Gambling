import { test } from "node:test";
import assert from "node:assert/strict";
import express from "express";
import ExcelJS from "exceljs";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { resolve, join } from "node:path";
import { existsSync } from "node:fs";
import { spawnSync } from "node:child_process";
import ledgerRouter from "../src/routes/ledger";
import type { ScannerPrincipal } from "../src/middlewares/scanner-access";

test("private ledger API records actual positions and exports a safe tax workbook", async () => {
  const dir = await mkdtemp(join(tmpdir(), "parlay-ledger-api-"));
  const db = join(dir, "ledger.db");
  const project = [resolve(process.cwd(), "parlay-nj-arb-scanner"), resolve(process.cwd(), "../../parlay-nj-arb-scanner")]
    .find((path) => existsSync(join(path, "src/positions_ledger.py")));
  assert.ok(project);
  const setup = spawnSync("python", ["-c",
    "import sys; from src.arb_alert_bot import init_db; c=init_db(sys.argv[1],allow_create=True); c.close()", db],
  { cwd: project, encoding: "utf8" });
  assert.equal(setup.status, 0, setup.stderr);

  const previous = process.env.ARB_DB_PATH;
  process.env.ARB_DB_PATH = db;
  let principal: ScannerPrincipal | undefined;
  const app = express();
  app.use(express.json({ limit: "1.2mb" }));
  app.use((_req, res, next) => { res.locals.scannerPrincipal = principal; next(); });
  app.use("/api", ledgerRouter);
  const server = app.listen(0, "127.0.0.1");
  await new Promise<void>((done) => server.on("listening", done));
  const address = server.address();
  assert.ok(address && typeof address !== "string");
  const base = `http://127.0.0.1:${address.port}`;
  try {
    assert.equal((await fetch(`${base}/api/scanner/ledger`)).status, 401);
    principal = { subject: "not-owner", mayScan: false };
    assert.equal((await fetch(`${base}/api/scanner/ledger`)).status, 403);
    principal = { subject: "offline-owner", mayScan: true };
    const read = await fetch(`${base}/api/scanner/ledger`);
    assert.equal(read.status, 200);
    assert.equal(read.headers.get("cache-control"), "no-store");
    assert.equal((await read.json() as { notice: string }).notice.includes("Manual records"), true);

    const post = (body: unknown) => fetch(`${base}/api/scanner/ledger`, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
    });
    const create = await post({ operation: "account", data: {
      name: "Local Book", platform: "sportsbook", openingBalanceCents: 10000,
      openingAt: "2026-01-01T00:00:00Z", cashVerified: true,
      exposureLimitCents: 8000, timezone: "America/New_York", idempotencyKey: "account-key",
    } });
    assert.equal(create.status, 200);
    const accountId = (await create.json() as { id: string }).id;
    const draftResponse = await post({ operation: "position", data: {
      accountId, kind: "sportsbook_bet", event: "Example game", market: "moneyline",
      selection: "Home", placedAt: "2026-06-01T12:00:00Z", stakeCents: 2500, feeCents: 100,
      taxCategory: "unknown", taxReviewed: false, idempotencyKey: "position-key",
    } });
    assert.equal(draftResponse.status, 200);
    const positionId = (await draftResponse.json() as { id: string }).id;
    assert.equal((await post({ operation: "post", data: { positionId } })).status, 200);
    assert.equal((await post({ operation: "settle", data: {
      positionId, outcome: "push", payoutCents: 2500, settledAt: "2026-06-02T12:00:00Z",
    } })).status, 200);
    const current = await (await fetch(`${base}/api/scanner/ledger`)).json() as {
      positions: { id: string; status: string; payout_cents: number }[];
      entries: { id: string; kind: string }[];
      accounts: { cashBalanceCents: number }[];
    };
    assert.equal(current.positions[0].status, "settled");
    assert.equal(current.accounts[0].cashBalanceCents, 9900);
    const stakeEntry = current.entries.find((entry) => entry.kind === "position_stake");
    assert.ok(stakeEntry);
    assert.equal((await post({ operation: "reverse", data: {
      entryId: stakeEntry.id, occurredAt: "2026-06-03T12:00:00Z",
      note: "Corrected from statement", idempotencyKey: "correction-key",
    } })).status, 200);
    const reversed = await (await fetch(`${base}/api/scanner/ledger`)).json() as {
      positions: { status: string }[]; accounts: { cashBalanceCents: number }[]; entries: { kind: string }[];
    };
    assert.equal(reversed.positions[0].status, "reversed");
    assert.equal(reversed.accounts[0].cashBalanceCents, 10000);
    assert.equal(reversed.entries.filter((entry) => entry.kind === "reversal").length, 3);

    const xlsx = await fetch(`${base}/api/export/positions-tax.xlsx?year=2026&timezone=America%2FNew_York`);
    assert.equal(xlsx.status, 200);
    assert.match(xlsx.headers.get("content-type") ?? "", /spreadsheetml/);
    const bytes = Buffer.from(await xlsx.arrayBuffer());
    assert.equal(bytes.subarray(0, 2).toString(), "PK");
    const workbook = new ExcelJS.Workbook();
    await workbook.xlsx.load(bytes);
    assert.deepEqual(workbook.worksheets.map((sheet) => sheet.name), ["Tax preparation"]);
    assert.equal(workbook.getWorksheet("Tax preparation")!.getCell("A4").text, "date");

    const invalid = await fetch(`${base}/api/export/positions-tax.xlsx?year=1800&timezone=UTC`);
    assert.equal(invalid.status, 400);
    const python = spawnSync("python", ["-c",
      "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(c.execute('select count(*) from scan_runs').fetchone()[0]); c.close()", db],
    { encoding: "utf8" });
    assert.equal(python.stdout.trim(), "0");
  } finally {
    await new Promise<void>((done) => server.close(() => done()));
    if (previous === undefined) delete process.env.ARB_DB_PATH;
    else process.env.ARB_DB_PATH = previous;
    await rm(dir, { recursive: true, force: true });
  }
});
