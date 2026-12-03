/**
 * Explicit operator check, never imported by the API or ordinary test runner.
 * Build only the real transport; do not build/start index.ts or its scheduler.
 */
import { randomUUID } from "node:crypto";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { spawnSync } from "node:child_process";

const here = dirname(fileURLToPath(import.meta.url));
const SAFE_PASS_LABELS = new Set([
  "PASS synthetic wal store initialized with python networking blocked",
  "PASS isolated private prefix starts empty",
  "PASS real crc32c upload readback and receipt listing",
  "PASS create only rejects snapshot and receipt overwrite",
  "PASS sha256 size manifest and offline sqlite integrity",
  "PASS digest and sqlite tampering fail closed",
  "PASS synthetic source unchanged and no scan jobs created",
]);
const SAFE_FAILURE_MESSAGES = new Set([
  "Opt in with ARB_BACKUP_STORAGE_INTEGRATION=1; this check writes small private synthetic cloud objects.",
  "Invalid integration run identifier.",
  "A valid private App Storage directory is required.",
  "Integration directory overlaps public storage.",
  "Private storage integration failed. Check sidecar access, installed SDK compatibility and private storage configuration.",
]);

export function integrationEnvironment(env, runId) {
  if (env.ARB_BACKUP_STORAGE_INTEGRATION !== "1") {
    throw new Error("Opt in with ARB_BACKUP_STORAGE_INTEGRATION=1; this check writes small private synthetic cloud objects.");
  }
  if (!/^[a-f0-9]{32}$/.test(runId)) {
    throw new Error("Invalid integration run identifier.");
  }
  const directory = env.PRIVATE_OBJECT_DIR?.replace(/\/+$/, "");
  if (!directory || !/^\/[^/]+\/.+/.test(directory) ||
      directory.slice(1).split("/").some((part) => !part || part === "." || part === "..")) {
    throw new Error("A valid private App Storage directory is required.");
  }
  // Reject even a public parent/child overlap before importing any cloud code.
  for (const search of (env.PUBLIC_OBJECT_SEARCH_PATHS ?? "").split(",")) {
    const publicPath = search.trim().replace(/\/+$/, "");
    if (publicPath && (`${directory}/`.startsWith(`${publicPath}/`) ||
        `${publicPath}/`.startsWith(`${directory}/`))) {
      throw new Error("Integration directory overlaps public storage.");
    }
  }
  // Deliberately do not inherit live DB/lock paths, transport overrides, paid
  // API keys, webhook URLs, NODE_OPTIONS, PYTHONPATH or Google auth overrides.
  return {
    PATH: env.PATH,
    ARB_BACKUP_STORAGE_INTEGRATION: "1",
    PRIVATE_OBJECT_DIR: `${directory}/backup-storage-integration/${runId}`,
    PUBLIC_OBJECT_SEARCH_PATHS: env.PUBLIC_OBJECT_SEARCH_PATHS ?? "",
    ARB_BACKUP_INTERVAL_SECONDS: "3600",
    PYTHONNOUSERSITE: "1",
    PYTHONDONTWRITEBYTECODE: "1",
  };
}

export async function main(env = process.env, testDependencies = {}) {
  let buildDir;
  let dataDir;
  const writeStdout = testDependencies.writeStdout ?? ((text) => process.stdout.write(text));
  const writeStderr = testDependencies.writeStderr ?? ((text) => process.stderr.write(text));
  try {
    const childEnv = integrationEnvironment(env, randomUUID().replaceAll("-", ""));
    // Keep the SDK external exactly as in build.mjs. Put the transient bundle
    // beside node_modules so Node resolves the candidate installed SDK.
    const build = testDependencies.build ?? (await import("esbuild")).build;
    buildDir = await mkdtemp(join(here, "node_modules/.backup-storage-check-"));
    dataDir = await mkdtemp(join(tmpdir(), "parlay-backup-storage-check-"));
    const outfile = join(buildDir, "backup-storage.mjs");
    await build({
      entryPoints: [join(here, "src/backup-storage.ts")],
      bundle: true, platform: "node", format: "esm", outfile,
      external: ["@google-cloud/*"], logLevel: "silent",
    });
    childEnv.ARB_BACKUP_TRANSPORT = outfile;
    childEnv.ARB_DB_PATH = join(dataDir, "source.sqlite3");
    const scanner = resolve(here, "../../parlay-nj-arb-scanner");
    const runChild = testDependencies.spawnSync ?? spawnSync;
    const result = runChild("python", [
      "-m", "integration.backup_storage", dataDir,
    ], {
      cwd: scanner, env: childEnv, encoding: "utf8", timeout: 900_000,
      maxBuffer: 64 * 1024,
    });
    // Never relay arbitrary Python/SDK errors or environment values.
    const checks = (result.stdout ?? "").split("\n")
      .filter((line) => SAFE_PASS_LABELS.has(line));
    for (const check of checks) writeStdout(`${check}\n`);
    if (result.status !== 0 || result.error) {
      throw new Error("Private storage integration failed. Check sidecar access, installed SDK compatibility and private storage configuration.");
    }
    writeStdout("PASS private synthetic storage integration\n");
    return 0;
  } catch (error) {
    // Only our own fixed messages are safe; never print a provider error object.
    const message = error instanceof Error && SAFE_FAILURE_MESSAGES.has(error.message)
      ? error.message : "Private storage integration could not start. Check Python, Node and build dependencies.";
    writeStderr(`${message}\n`);
    return 1;
  } finally {
    if (dataDir) await rm(dataDir, { recursive: true, force: true });
    if (buildDir) await rm(buildDir, { recursive: true, force: true });
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  process.exitCode = await main();
}
