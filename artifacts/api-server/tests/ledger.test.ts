import { test } from "node:test";
import assert from "node:assert/strict";
import express from "express";
import ExcelJS from "exceljs";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { existsSync } from "node:fs";
import { spawnSync } from "node:child_process";
import ledgerRouter from "../src/routes/ledger";
import type { ScannerPrincipal } from "../src/middlewares/scanner-access";

test("owner-only ledger commands and explicit CSV/XLSX tax exports", async () => {
  const dir = await mkdtemp(join(tmpdir(), "parlay-ledger-api-"));
  const db = join(dir, "ledger.sqlite3");
  const project = [resolve(process.cwd(), "parlay-nj-arb-scanner"), resolve(process.cwd(), "../../parlay-nj-arb-scanner")]
    .find(p => existsSync(join(p, "src/ledger_data.py")));
  assert.ok(project);
  const init = spawnSync("python", ["-m", "src.ledger_data", "snapshot"], {
    cwd: project, env: { ...process.env, ARB_DB_PATH: db }, encoding: "utf8",
  });
  // Snapshot is read-only and must not initialize a missing database.
  assert.notEqual(init.status, 0);
  const setup = spawnSync("python", ["-m", "src.arb_alert_bot", "--help"], { cwd: project, encoding: "utf8" });
  assert.equal(setup.status, 0, setup.stderr);
  const create = spawnSync("python", ["-m", "src.store_backup", "--database", db, "initialize", "--confirm-empty-history"],
    { cwd: project, encoding: "utf8" });
  assert.equal(create.status, 0, create.stderr);
  const oldDb = process.env.ARB_DB_PATH;
  process.env.ARB_DB_PATH = db;
  let principal: ScannerPrincipal | undefined;
  const app = express();
  app.use(express.json());
  app.use((_req, res, next) => { res.locals.scannerPrincipal = principal; next(); });
  app.use("/api", ledgerRouter);
  const server = app.listen(0, "127.0.0.1");
  await new Promise<void>(done => server.on("listening", done));
  const address = server.address();
  assert.ok(address && typeof address !== "string");
  const base = `http://127.0.0.1:${address.port}`;
  const csvUrl = "/api/export/ledger?year=2026&timezone=America%2FNew_York&format=csv";
  const xlsxUrl = "/api/export/ledger?year=2026&timezone=America%2FNew_York&format=xlsx";
  try {
    for (const url of ["/api/scanner/ledger", csvUrl, xlsxUrl]) {
      assert.equal((await fetch(base + url)).status, 401);
    }
    principal = { subject: "not-owner", mayScan: false };
    assert.equal((await fetch(base + "/api/scanner/ledger")).status, 403);
    principal = { subject: "verified-owner", mayScan: true };
    assert.equal((await fetch(base + "/api/export/ledger?year=2026&timezone=bad%2Fzone&format=csv")).status, 400);
    assert.equal((await fetch(base + "/api/export/ledger?year=2026&timezone=UTC&format=pdf")).status, 400);
    const initial = await fetch(base + "/api/scanner/ledger");
    assert.equal(initial.status, 200);
    assert.deepEqual((await initial.json()).accounts, []);

    const createAccount = {
      action: "account", idempotencyKey: "owner-ledger-account-1",
      data: { name: "=1+1", platform: "sportsbook", openingCents: 10000,
        occurredAt: "2026-01-01T12:00:00-05:00", evidence: "statement" },
    };
    const posted = await fetch(base + "/api/scanner/ledger", {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(createAccount),
    });
    assert.equal(posted.status, 200);
    const result = await posted.json() as { result: { id: string } };
    assert.ok(result.result.id);
    assert.equal((await fetch(base + "/api/scanner/ledger", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ ...createAccount, data: { ...createAccount.data, name: "changed" } }),
    })).status, 400);

    const csvResponse = await fetch(base + csvUrl);
    assert.equal(csvResponse.status, 200);
    assert.match(csvResponse.headers.get("content-type") ?? "", /text\/csv/);
    assert.match(await csvResponse.text(), /'=1\+1/);
    const xlsxResponse = await fetch(base + xlsxUrl);
    assert.equal(xlsxResponse.status, 200);
    const bytes = Buffer.from(await xlsxResponse.arrayBuffer());
    assert.equal(bytes.subarray(0, 2).toString(), "PK");
    const workbook = new ExcelJS.Workbook();
    await workbook.xlsx.load(bytes);
    assert.deepEqual(workbook.worksheets.map(s => s.name),
      ["Read_First", "Actual_Transactions", "Platform_Category_Totals", "Category_Reviews", "Account_History", "Recorded_Accounts"]);
    assert.match(workbook.getWorksheet("Read_First")!.getCell("B3").text, /America\/New_York/);
    const accountSheet = workbook.getWorksheet("Recorded_Accounts")!;
    const nameColumn = accountSheet.getRow(1).values.findIndex(v => v === "name");
    assert.ok(nameColumn > 0);
    assert.equal(accountSheet.getCell(2, nameColumn).text, "'=1+1");
  } finally {
    await new Promise<void>(done => server.close(() => done()));
    if (oldDb === undefined) delete process.env.ARB_DB_PATH;
    else process.env.ARB_DB_PATH = oldDb;
    await rm(dir, { recursive: true, force: true });
  }
});
