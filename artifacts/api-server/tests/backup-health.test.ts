import { test } from "node:test";
import assert from "node:assert/strict";
import express from "express";
import { mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import scannerRouter from "../src/routes/scanner";
import type { ScannerPrincipal } from "../src/middlewares/scanner-access";
import { GetBackupHealthResponse } from "@workspace/api-zod";

test("backup health is private, sanitized, no-store and independent of a missing live store", async () => {
  const dir = await mkdtemp(join(tmpdir(), "parlay-backup-health-"));
  const db = join(dir, "missing.db");
  const previousDb = process.env.ARB_DB_PATH;
  const previousPython = process.env.PYTHONPATH;
  const previousInterval = process.env.ARB_BACKUP_INTERVAL_SECONDS;
  process.env.ARB_DB_PATH = db;
  process.env.ARB_BACKUP_INTERVAL_SECONDS = "3600";
  // All Python subprocesses in this test are prevented from making network calls.
  process.env.PYTHONPATH = resolve("tests/offline-python");
  let principal: ScannerPrincipal | undefined;
  const app = express();
  app.use((_req, res, next) => { res.locals.scannerPrincipal = principal; next(); });
  app.use("/api", scannerRouter);
  const server = app.listen(0, "127.0.0.1");
  await new Promise<void>(done => server.on("listening", done));
  const address = server.address();
  assert.ok(address && typeof address !== "string");
  const get = () => fetch(`http://127.0.0.1:${address.port}/api/scanner/backup-health`);
  try {
    assert.equal((await get()).status, 401);
    principal = { subject: "not-owner", mayScan: false };
    assert.equal((await get()).status, 403);
    assert.deepEqual(await readdir(dir), []);
    principal = { subject: "offline-owner", mayScan: true };
    const missing = await get();
    assert.equal(missing.status, 200);
    assert.equal(missing.headers.get("cache-control"), "no-store");
    const missingHealth = GetBackupHealthResponse.parse(await missing.json());
    assert.equal(missingHealth.state, "missing");
    assert.equal(missingHealth.offsiteCopy.state, "missing");
    assert.deepEqual(await readdir(dir), [], "Read must not create a replacement store or metadata");
    const metadata = `${db}.backup-health.json`;
    await writeFile(metadata, "secret-provider-error");
    const corrupt = GetBackupHealthResponse.parse(await (await get()).json());
    assert.equal(corrupt.state, "verification-failed");
    assert.ok(!JSON.stringify(corrupt).includes("secret-provider-error"));
    assert.ok(!JSON.stringify(corrupt).includes(dir));
    assert.equal(await readFile(metadata, "utf8"), "secret-provider-error");
    const verified = new Date(Date.now() - 5000).toISOString();
    await writeFile(metadata, JSON.stringify({
      format: 1, lastAttemptAt: verified, failure: null,
      lastSuccess: { verifiedAt: verified, snapshotCreatedAt: verified },
    }));
    assert.equal(GetBackupHealthResponse.parse(await (await get()).json()).state, "healthy");
    const old = new Date(Date.now() - 7200_000).toISOString();
    await writeFile(metadata, JSON.stringify({
      format: 1, lastAttemptAt: old, failure: null,
      lastSuccess: { verifiedAt: old, snapshotCreatedAt: old },
    }));
    assert.equal(GetBackupHealthResponse.parse(await (await get()).json()).state, "stale");
  } finally {
    await new Promise<void>(done => server.close(() => done()));
    for (const [key, value] of Object.entries({
      ARB_DB_PATH: previousDb, PYTHONPATH: previousPython, ARB_BACKUP_INTERVAL_SECONDS: previousInterval,
    })) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    await rm(dir, { recursive: true, force: true });
  }
});
