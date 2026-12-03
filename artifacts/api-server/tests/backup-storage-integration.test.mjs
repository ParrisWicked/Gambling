import assert from "node:assert/strict";
import { test } from "node:test";
import { spawnSync } from "node:child_process";
import { integrationEnvironment } from "../backup-storage-integration.mjs";

const runId = "a".repeat(32);
const config = {
  ARB_BACKUP_STORAGE_INTEGRATION: "1",
  PRIVATE_OBJECT_DIR: "/test-bucket/private",
  PUBLIC_OBJECT_SEARCH_PATHS: "/test-bucket/public",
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

test("cloud check isolates each run and drops live paths, credentials and transport overrides", () => {
  const env = integrationEnvironment({
    ...config, ARB_DB_PATH: "/never-open/live.db", ARB_LOCK_PATH: "/live.lock",
    ARB_BACKUP_TRANSPORT: "/fake.mjs", PARLAY_API_KEY: "not-a-real-key",
    NODE_OPTIONS: "--bad-option", PYTHONPATH: "/fake",
    GOOGLE_APPLICATION_CREDENTIALS: "/credential-file",
  }, runId);
  assert.equal(env.PRIVATE_OBJECT_DIR,
    `/test-bucket/private/backup-storage-integration/${runId}`);
  assert.equal(env.PUBLIC_OBJECT_SEARCH_PATHS, config.PUBLIC_OBJECT_SEARCH_PATHS);
  for (const key of ["ARB_DB_PATH", "ARB_LOCK_PATH", "ARB_BACKUP_TRANSPORT",
    "PARLAY_API_KEY", "NODE_OPTIONS", "PYTHONPATH", "GOOGLE_APPLICATION_CREDENTIALS"]) {
    assert.equal(env[key], undefined);
  }
  assert.notEqual(env.PRIVATE_OBJECT_DIR,
    integrationEnvironment(config, "b".repeat(32)).PRIVATE_OBJECT_DIR);
});

test("cloud check fails closed for missing, malformed or public-overlapping prefixes", () => {
  for (const directory of [undefined, "", "/", "/bucket", "bucket/private",
    "/bucket//private", "/bucket/../private", "/bucket/./private"]) {
    assert.throws(() => integrationEnvironment({
      ...config, PRIVATE_OBJECT_DIR: directory,
    }, runId), /valid private/);
  }
  for (const publicPath of ["/test-bucket/private", "/test-bucket",
    "/test-bucket/private/child", " /other/public, /test-bucket/private/ "]) {
    assert.throws(() => integrationEnvironment({
      ...config, PUBLIC_OBJECT_SEARCH_PATHS: publicPath,
    }, runId), /overlaps public/);
  }
  assert.throws(() => integrationEnvironment(config, "../escape"), /identifier/);
  assert.equal(integrationEnvironment({
    ...config, PRIVATE_OBJECT_DIR: "/test-bucket/private///",
  }, runId).PRIVATE_OBJECT_DIR,
  `/test-bucket/private/backup-storage-integration/${runId}`);
});
