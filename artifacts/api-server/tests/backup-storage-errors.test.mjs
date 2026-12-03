import assert from "node:assert/strict";
import { test } from "node:test";
import { build } from "esbuild";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";
import { main as runIntegration } from "../backup-storage-integration.mjs";

const PRIVATE_MARKERS = [
  "SYNTHETIC_ACCESS_TOKEN",
  "SYNTHETIC_SIGNATURE",
  "SYNTHETIC_CREDENTIAL",
  "storage.invalid",
  "/synthetic/private/database.sqlite3",
  "Authorization:",
  "X-Goog-Signature",
];

test("storage CLI hides synthetic SDK details for numeric, unusual and missing codes", async () => {
  const directory = await mkdtemp(join(tmpdir(), "backup-storage-errors-"));
  try {
    const outfile = join(directory, "backup-storage.mjs");
    await build({
      entryPoints: ["src/backup-storage.ts"],
      absWorkingDir: new URL("..", import.meta.url).pathname,
      bundle: true,
      platform: "node",
      format: "esm",
      outfile,
      logLevel: "silent",
      plugins: [{
        name: "synthetic-storage-sdk",
        setup(buildApi) {
          buildApi.onResolve({ filter: /^@google-cloud\/storage$/ }, () => ({
            path: "synthetic-storage-sdk",
            namespace: "synthetic",
          }));
          buildApi.onLoad({ filter: /.*/, namespace: "synthetic" }, () => ({
            loader: "js",
            contents: `
              function failure() {
                const detail = "Authorization: Bearer SYNTHETIC_ACCESS_TOKEN " +
                  "X-Goog-Signature=SYNTHETIC_SIGNATURE " +
                  "https://storage.invalid/object?X-Goog-Credential=SYNTHETIC_CREDENTIAL " +
                  "/synthetic/private/database.sqlite3";
                const kind = process.env.FAKE_PROVIDER_CODE;
                if (kind === "absent") throw detail;
                const error = new Error(detail);
                if (kind === "numeric") error.code = 412;
                if (kind === "numeric-unlisted") error.code = 987654;
                if (kind === "unusual") error.code = "SYNTHETIC_TOKEN";
                if (kind === "throwing-getter") {
                  Object.defineProperty(error, "code", {
                    get() { throw new Error(detail); }
                  });
                }
                throw error;
              }
              export class Storage {
                bucket() {
                  return {
                    getFiles: async () => failure(),
                    file: () => ({ download: async () => failure() }),
                    upload: async () => failure(),
                  };
                }
              }
            `,
          }));
        },
      }],
    });

    const snapshotName = `scanner-20261203T123456789012Z-${"a".repeat(32)}.sqlite3`;
    const requests = [
      ["list"],
      ["upload", snapshotName, "/synthetic/private/database.sqlite3"],
      ["download", snapshotName, "/synthetic/private/database.sqlite3"],
    ];
    for (const [providerCode, safeCode] of [
      ["numeric", "412"],
      ["numeric-unlisted", "configuration-or-authentication"],
      ["unusual", "configuration-or-authentication"],
      ["absent", "configuration-or-authentication"],
      ["throwing-getter", "configuration-or-authentication"],
    ]) {
      for (const request of requests) {
        const result = spawnSync(process.execPath, [outfile, ...request], {
          encoding: "utf8",
          env: {
            ...process.env,
            PRIVATE_OBJECT_DIR: "/synthetic-bucket/private",
            PUBLIC_OBJECT_SEARCH_PATHS: "/synthetic-bucket/public",
            FAKE_PROVIDER_CODE: providerCode,
          },
        });
        assert.equal(result.status, 1, `${providerCode} ${request[0]} failure must be nonzero`);
        assert.equal(result.stdout, "");
        assert.equal(
          result.stderr,
          `Private backup storage-access failed (${safeCode}). Check configuration and storage access.\n`,
        );
        for (const marker of PRIVATE_MARKERS) {
          assert.equal(
            result.stderr.includes(marker),
            false,
            `${providerCode} ${request[0]} leaked ${marker}`,
          );
        }
      }
    }
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("integration runner filters child output to fixed labels and safe errors", async () => {
  const privateDetails =
    "Authorization: Bearer SYNTHETIC_ACCESS_TOKEN " +
    "X-Goog-Signature=SYNTHETIC_SIGNATURE " +
    "https://storage.invalid/object?X-Goog-Credential=SYNTHETIC_CREDENTIAL " +
    "/synthetic/private/database.sqlite3";
  const stdout = [
    "PASS synthetic wal store initialized with python networking blocked",
    `PASS synthetic access token ${privateDetails}`,
    privateDetails,
    "",
  ].join("\n");
  let capturedOut = "";
  let capturedErr = "";
  let status;
  status = await runIntegration({
    ARB_BACKUP_STORAGE_INTEGRATION: "1",
    PRIVATE_OBJECT_DIR: "/synthetic-bucket/private",
    PUBLIC_OBJECT_SEARCH_PATHS: "/synthetic-bucket/public",
    PATH: process.env.PATH,
  }, {
    build: async () => {},
    spawnSync: () => ({
      status: 17,
      stdout,
      stderr: `child failure ${privateDetails}`,
      error: new Error(`spawn failure ${privateDetails}`),
    }),
    writeStdout: (text) => { capturedOut += text; },
    writeStderr: (text) => { capturedErr += text; },
  });

  assert.equal(status, 1);
  assert.equal(
    capturedOut,
    "PASS synthetic wal store initialized with python networking blocked\n",
  );
  assert.equal(
    capturedErr,
    "Private storage integration failed. Check sidecar access, installed SDK compatibility and private storage configuration.\n",
  );
  for (const marker of PRIVATE_MARKERS) {
    assert.equal(capturedOut.includes(marker), false, `stdout leaked ${marker}`);
    assert.equal(capturedErr.includes(marker), false, `stderr leaked ${marker}`);
  }
});
