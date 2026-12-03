import { test } from "node:test";
import assert from "node:assert/strict";
import express from "express";
import { createManualScanRouter } from "../src/routes/manual-scan";
import type { ScannerPrincipal } from "../src/middlewares/scanner-access";
import { createScannerIdentity, isVerifiedOwner } from "../src/middlewares/scanner-identity";
import { clerkMiddleware, getAuth } from "@clerk/express";
import { generateKeyPairSync, sign } from "node:crypto";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { spawnSync } from "node:child_process";
import scannerRouter from "../src/routes/scanner";
import { GetScannerDashboardResponse } from "@workspace/api-zod";
import "./hedges.test";
import "./comparison-export.test";
import "./backup-health.test";

const id = "fd84778c-7da8-4e69-bd21-76bf20bb107d";
const response = {
  authorized: true, message: "Ready",
  credits: {
    state: "ok", remaining: 500, recordedAt: new Date().toISOString(), ageSeconds: 0,
    warningThreshold: 100, reserveThreshold: 20, estimatedScanCredits: 8,
    estimatedRemainingAfterScan: 492, maxAgeSeconds: 86400, blocked: false, message: "Saved balance",
  },
  job: { id, state: "queued", startedAt: new Date().toISOString(), finishedAt: null, message: "Queued" },
};

async function fixture(principal?: ScannerPrincipal, result: { code: number; data: unknown } = { code: 202, data: response }) {
  let calls = 0;
  const app = express();
  app.use(express.json());
  if (principal) app.use((_req, res, next) => { res.locals.scannerPrincipal = principal; next(); });
  app.use("/api", createManualScanRouter(async () => {
    calls++;
    return result;
  }));
  const server = app.listen(0, "127.0.0.1");
  await new Promise<void>((done) => server.on("listening", done));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("No test listener");
  const base = `http://127.0.0.1:${address.port}`;
  return {
    calls: () => calls,
    get: () => fetch(`${base}/api/scanner/manual-scan`),
    post: (body: unknown = { requestId: id, confirmCredits: true }, headers = { "X-Scanner-Intent": "manual-scan" }) =>
      fetch(`${base}/api/scanner/manual-scan`, {
        method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(body),
      }),
    close: () => new Promise<void>((done) => server.close(() => done())),
  };
}

test("anonymous GET is locked and POST is 401 without invoking Python", async () => {
  const f = await fixture();
  try {
    const locked = await (await f.get()).json();
    assert.equal(locked.authorized, false);
    assert.equal(locked.credits, null);
    assert.equal((await f.post()).status, 401);
    assert.equal(f.calls(), 0);
  } finally { await f.close(); }
});

test("a forged identity in headers or body grants no access", async () => {
  const f = await fixture();
  try {
    assert.equal((await f.post({ requestId: id, confirmCredits: true, mayScan: true },
      { "X-Scanner-Intent": "manual-scan", ...{ "X-User-Id": "owner" } })).status, 401);
    assert.equal(f.calls(), 0);
  } finally { await f.close(); }
});

test("authenticated accounts without scan permission cannot spend credits", async () => {
  const f = await fixture({ subject: "viewer", mayScan: false });
  try {
    assert.equal((await f.post()).status, 403);
    assert.equal(f.calls(), 0);
  } finally { await f.close(); }
});

test("confirmation, UUID, same-origin intent, and strict body are mandatory", async () => {
  const f = await fixture({ subject: "operator", mayScan: true });
  try {
    assert.equal((await f.post({ requestId: id, confirmCredits: false })).status, 400);
    assert.equal((await f.post({ requestId: "not-a-uuid", confirmCredits: true })).status, 400);
    assert.equal((await f.post({ requestId: id, confirmCredits: true, alerts: true })).status, 400);
    assert.equal((await f.post(undefined, {} as { "X-Scanner-Intent": string })).status, 403);
    assert.equal((await f.post(undefined, { "X-Scanner-Intent": "manual-scan", ...{ Origin: "https://evil.example" } })).status, 403);
    assert.equal(f.calls(), 0);
  } finally { await f.close(); }
});

test("an authorized confirmed request is accepted with real controller contract", async () => {
  const f = await fixture({ subject: "operator", mayScan: true });
  try {
    const result = await f.post();
    assert.equal(result.status, 202);
    const body = await result.json();
    assert.equal(body.job.id, id);
    assert.deepEqual(body.credits, response.credits);
    assert.equal(f.calls(), 1);
  } finally { await f.close(); }
});

test("all saved credit warning states survive the status response contract", async () => {
  for (const state of ["ok", "low", "reserve", "missing", "stale"]) {
    const credits = {
      ...response.credits, state,
      blocked: ["reserve", "missing", "stale"].includes(state),
      ...(state === "missing" ? { remaining: null, recordedAt: null, ageSeconds: null, estimatedRemainingAfterScan: null } : {}),
    };
    const f = await fixture({ subject: "operator", mayScan: true }, {
      code: 200, data: { ...response, job: null, credits },
    });
    try {
      const status = await f.get();
      assert.equal(status.status, 200);
      assert.equal(status.headers.get("cache-control"), "no-store");
      const body = await status.json();
      assert.deepEqual(body.credits, credits);
      assert.ok(!("cooldownSeconds" in body));
      assert.ok(!("dailyLimit" in body));
      assert.ok(!("attemptsRemaining" in body));
    } finally { await f.close(); }
  }
});

test("reserve rejection reaches the confirmed caller without becoming an accepted job", async () => {
  const message = "Credit reserve protected. No scan was started.";
  const f = await fixture({ subject: "operator", mayScan: true }, { code: 409, data: { error: message } });
  try {
    const rejected = await f.post();
    assert.equal(rejected.status, 409);
    assert.deepEqual(await rejected.json(), { error: message });
    assert.equal(f.calls(), 1);
  } finally { await f.close(); }
});

const ownerProfile = {
  primaryEmailAddressId: "email_owner",
  emailAddresses: [{
    id: "email_owner", emailAddress: "owner@example.test", verification: { status: "verified" },
  }],
};

test("only the configured verified primary email grants owner permission", () => {
  assert.equal(isVerifiedOwner(ownerProfile, " OWNER@example.test "), true);
  assert.equal(isVerifiedOwner(ownerProfile, undefined), false);
  assert.equal(isVerifiedOwner(ownerProfile, "viewer@example.test"), false);
  assert.equal(isVerifiedOwner({ ...ownerProfile, primaryEmailAddressId: "other" }, "owner@example.test"), false);
  assert.equal(isVerifiedOwner({
    ...ownerProfile, emailAddresses: [{ ...ownerProfile.emailAddresses[0], verification: { status: "unverified" } }],
  }, "owner@example.test"), false);
});

test("a signed Clerk session cookie reaches real identity middleware; forged cookies do not", async () => {
  const dir = await mkdtemp(join(tmpdir(), "parlay-dashboard-auth-"));
  const db = join(dir, "fixture.db");
  const previousDb = process.env.ARB_DB_PATH;
  const previousPython = process.env.PYTHONPATH;
  const offlinePython = resolve("tests/offline-python");
  const setup = spawnSync("python", ["-c", `
import sys
from src.arb_alert_bot import init_db
c = init_db(sys.argv[1])
c.execute("""INSERT INTO scan_runs
    (ran_at, sport, status, events_found, arbs_detected)
    VALUES ('2026-01-01T00:00:00+00:00', 'private-history-fixture', 'ok', 7, 0)""")
c.commit()
c.close()
`, db], {
    cwd: resolve("../../parlay-nj-arb-scanner"), encoding: "utf8",
    env: { ...process.env, PYTHONPATH: offlinePython },
  });
  assert.equal(setup.status, 0, setup.stderr);
  const before = await readFile(db);
  process.env.ARB_DB_PATH = db;
  process.env.PYTHONPATH = offlinePython;
  const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const app = express();
  app.use(express.json());
  app.use(clerkMiddleware({
    publishableKey: `pk_test_${Buffer.from("offline.clerk.accounts.dev$").toString("base64")}`,
    secretKey: "sk_test_offline_no_network",
    jwtKey: publicKey.export({ type: "spki", format: "pem" }).toString(),
  }));
  app.use((req, res, next) => {
    const debug = getAuth(req).debug();
    res.setHeader("X-Test-Auth-Reason", String(debug.reason ?? "none"));
    next();
  });
  let profileReads = 0;
  let configuredOwner: string | undefined = "owner@example.test";
  let profileUnavailable = false;
  app.use(createScannerIdentity(undefined, async (subject) => {
    profileReads++;
    if (profileUnavailable) throw new Error("private-provider-error-must-not-leak");
    return subject === "user_owner" ? ownerProfile : {
      ...ownerProfile, emailAddresses: [{ ...ownerProfile.emailAddresses[0], emailAddress: "viewer@example.test" }],
    };
  }, () => configuredOwner));
  let starts = 0;
  app.use("/api", scannerRouter);
  app.use("/api", createManualScanRouter(async () => { starts++; return { code: 202, data: response }; }));
  const server = app.listen(0, "127.0.0.1");
  await new Promise<void>((done) => server.on("listening", done));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("No test listener");
  const base = `http://127.0.0.1:${address.port}`;
  function cookie(subject: string, tamper = false) {
    const now = Math.floor(Date.now() / 1000);
    // Clerk's current verifier requires the session category in addition to a
    // valid RS256 signature; a generic JWT is intentionally not a session.
    const header = Buffer.from(JSON.stringify({
      alg: "RS256", typ: "JWT", kid: "offline", cat: "cl_B7d4PD111AAA",
    })).toString("base64url");
    const payload = Buffer.from(JSON.stringify({
      sub: subject, sid: "sess_offline", iss: "https://offline.clerk.accounts.dev",
      iat: now, nbf: now - 5, exp: now + 120, azp: base,
    })).toString("base64url");
    const data = `${header}.${payload}`;
    const signature = sign("RSA-SHA256", Buffer.from(data), privateKey).toString("base64url");
    return `__session=${data}.${tamper ? "forged" : signature}; __client_uat=${now - 5}; __clerk_db_jwt=offline`;
  }
  async function submit(session?: string) {
    return fetch(`${base}/api/scanner/manual-scan`, {
      method: "POST", headers: {
        "Content-Type": "application/json", "X-Scanner-Intent": "manual-scan",
        ...(session ? { Cookie: session } : {}),
      }, body: JSON.stringify({ requestId: id, confirmCredits: true }),
    });
  }
  try {
    const dashboard = (session?: string, headers: Record<string, string> = {}) =>
      fetch(`${base}/api/scanner/dashboard`, {
        headers: { ...headers, ...(session ? { Cookie: session } : {}) },
      });
    for (const [session, headers, expected] of [
      [undefined, {}, 401],
      [undefined, { "X-User-Id": "user_owner", "X-Scanner-Owner": "true" }, 401],
      [cookie("user_owner", true), {}, 401],
      [cookie("user_viewer"), {}, 403],
    ] as const) {
      const denied = await dashboard(session, headers);
      assert.equal(denied.status, expected);
      assert.equal(denied.headers.get("cache-control"), "no-store");
      const body = await denied.json();
      assert.deepEqual(Object.keys(body), ["error"]);
      assert.ok(!JSON.stringify(body).includes("private-history-fixture"));
    }
    const saved = await dashboard(cookie("user_owner"));
    assert.equal(saved.status, 200);
    assert.equal(saved.headers.get("cache-control"), "no-store");
    const snapshot = GetScannerDashboardResponse.parse(await saved.json());
    assert.ok(JSON.stringify(snapshot).includes("private-history-fixture"));
    assert.deepEqual(await readFile(db), before, "Reading history must not mutate the store");
    assert.equal(starts, 0, "Reading history must never start a paid scan");

    configuredOwner = undefined;
    assert.equal((await dashboard(cookie("user_owner"))).status, 403);
    configuredOwner = "owner@example.test";
    profileUnavailable = true;
    const unavailable = await dashboard(cookie("user_owner"));
    assert.equal(unavailable.status, 503);
    assert.ok(!JSON.stringify(await unavailable.json()).includes("private-provider-error"));
    profileUnavailable = false;
    assert.equal((await dashboard()).status, 401, "A previous owner request grants no anonymous access");
    // Count the manual-scan checks independently from the read-only checks above.
    profileReads = 0;
    assert.equal((await submit()).status, 401);
    assert.equal((await submit(cookie("user_owner", true))).status, 401);
    const viewer = await submit(cookie("user_viewer"));
    assert.equal(viewer.status, 403, viewer.headers.get("x-test-auth-reason") ?? "unknown auth reason");
    const accepted = await submit(cookie("user_owner"));
    assert.equal(accepted.status, 202);
    assert.equal((await accepted.json()).job.id, id);
    assert.equal(starts, 1);
    assert.equal(profileReads, 2);
  } finally {
    await new Promise<void>((done) => server.close(() => done()));
    if (previousDb === undefined) delete process.env.ARB_DB_PATH;
    else process.env.ARB_DB_PATH = previousDb;
    if (previousPython === undefined) delete process.env.PYTHONPATH;
    else process.env.PYTHONPATH = previousPython;
    await rm(dir, { recursive: true, force: true });
  }
});
