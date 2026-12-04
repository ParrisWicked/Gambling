import assert from "node:assert/strict";
import { test } from "node:test";
import { spawnSync } from "node:child_process";
import { integrationEnvironment } from "../backup-storage-integration.mjs";

const runId = "a".repeat(32);
const config = {
  ARB_BACKUP_STORAGE_INTEGRATION: "1",
  ARB_R2_ACCOUNT_ID: "a".repeat(32),
  ARB_R2_BUCKET: "test-backups",
  ARB_R2_PREFIX: "scanner-backups/",
  ARB_R2_JURISDICTION: "default",
  ARB_R2_ACCESS_KEY_ID: "SYNTHETIC_ACCESS_KEY",
  ARB_R2_SECRET_ACCESS_KEY: "SYNTHETIC_SECRET_KEY",
  PATH: process.env.PATH,
};

test("cloud check refuses absent or inexact opt-in before configuration or cloud access", () => {
  for (const value of [undefined, "", "true", "0"]) {
    assert.throws(() => integrationEnvironment({
      ARB_BACKUP_STORAGE_INTEGRATION: value,
    }, runId), /Opt in/);
  }
  const env = { ...process.env };
  delete env.ARB_BACKUP_STORAGE_INTEGRATION;
  const result = spawnSync(process.execPath, ["backup-storage-integration.mjs"], {
    env, encoding: "utf8", timeout: 10_000,
  });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /^Opt in with /);
  assert.equal(result.stdout, "");
});

test("cloud check isolates each run and drops unrelated live configuration", () => {
  const env = integrationEnvironment({
    ...config, ARB_DB_PATH: "/never-open/live.db", ARB_LOCK_PATH: "/live.lock",
    ARB_BACKUP_TRANSPORT: "/fake.mjs", PARLAY_API_KEY: "not-a-real-key",
    NODE_OPTIONS: "--bad-option", PYTHONPATH: "/fake",
    GOOGLE_APPLICATION_CREDENTIALS: "/credential-file",
  }, runId);
  assert.equal(env.ARB_R2_PREFIX,
    `scanner-backups/backup-storage-integration/${runId}/`);
  assert.equal(env.ARB_R2_ACCESS_KEY_ID, config.ARB_R2_ACCESS_KEY_ID);
  assert.equal(env.ARB_R2_SECRET_ACCESS_KEY, config.ARB_R2_SECRET_ACCESS_KEY);
  assert.equal(env.ARB_R2_BUCKET, config.ARB_R2_BUCKET);
  for (const key of ["ARB_DB_PATH", "ARB_LOCK_PATH", "ARB_BACKUP_TRANSPORT",
    "PARLAY_API_KEY", "NODE_OPTIONS", "PYTHONPATH", "GOOGLE_APPLICATION_CREDENTIALS",
    "PRIVATE_OBJECT_DIR", "PUBLIC_OBJECT_SEARCH_PATHS"]) {
    assert.equal(env[key], undefined);
  }
  assert.notEqual(env.ARB_R2_PREFIX,
    integrationEnvironment(config, "b".repeat(32)).ARB_R2_PREFIX);
});

test("cloud check fails closed for missing or malformed R2 configuration", () => {
  for (const value of [undefined, "", "true", "0"]) {
    assert.throws(() => integrationEnvironment({
      ...config, ARB_BACKUP_STORAGE_INTEGRATION: value,
    }, runId), /Opt in/);
  }
  for (const invalid of [
    { ARB_R2_ACCOUNT_ID: "bad" },
    { ARB_R2_BUCKET: "-bad-bucket" },
    { ARB_R2_PREFIX: "../public/" },
    { ARB_R2_JURISDICTION: "unknown" },
    { ARB_R2_ACCESS_KEY_ID: "" },
    { ARB_R2_SECRET_ACCESS_KEY: "" },
  ]) {
    assert.throws(() => integrationEnvironment({ ...config, ...invalid }, runId), /valid R2/);
  }
  assert.throws(() => integrationEnvironment(config, "../escape"), /identifier/);
});
