import assert from "node:assert/strict";
import { test } from "node:test";
import { build } from "esbuild";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";
import { main as runIntegration } from "../backup-storage-integration.mjs";

const PRIVATE_MARKERS = [
  "SYNTHETIC_ACCESS_KEY",
  "SYNTHETIC_SECRET_KEY",
  "SYNTHETIC_SIGNATURE",
  "storage.invalid",
  "/synthetic/private/database.sqlite3",
  "Authorization:",
  "X-Amz-Signature",
];

const R2_ENV = {
  ARB_R2_ACCOUNT_ID: "a".repeat(32),
  ARB_R2_BUCKET: "synthetic-backups",
  ARB_R2_PREFIX: "scanner-backups/",
  ARB_R2_JURISDICTION: "default",
  ARB_R2_ACCESS_KEY_ID: "SYNTHETIC_ACCESS_KEY",
  ARB_R2_SECRET_ACCESS_KEY: "SYNTHETIC_SECRET_KEY",
};

test("R2 transport hides synthetic SDK details for status and malformed errors", async () => {
  const directory = await mkdtemp(join(tmpdir(), "r2-storage-errors-"));
  try {
    const outfile = join(directory, "backup-storage.mjs");
    const uploadSource = join(directory, "source.sqlite3");
    await writeFile(uploadSource, "synthetic");
    await build({
      entryPoints: ["src/backup-storage.ts"],
      absWorkingDir: new URL("..", import.meta.url).pathname,
      bundle: true,
      platform: "node",
      format: "esm",
      outfile,
      logLevel: "silent",
      plugins: [{
        name: "synthetic-r2-sdk",
        setup(buildApi) {
          buildApi.onResolve({ filter: /^@aws-sdk\/client-s3$/ }, () => ({
            path: "synthetic-r2-sdk",
            namespace: "synthetic",
          }));
          buildApi.onLoad({ filter: /.*/, namespace: "synthetic" }, () => ({
            loader: "js",
            contents: `
              function failure() {
                const detail = "Authorization: Bearer SYNTHETIC_ACCESS_KEY " +
                  "SYNTHETIC_SECRET_KEY X-Amz-Signature=SYNTHETIC_SIGNATURE " +
                  "https://storage.invalid/object " +
                  "/synthetic/private/database.sqlite3";
                const kind = process.env.FAKE_PROVIDER_CODE;
                if (kind === "absent") throw detail;
                const error = new Error(detail);
                if (kind === "numeric") error.$metadata = { httpStatusCode: 412 };
                if (kind === "r2-invalid-request") {
                  error.name = "InvalidRequest";
                  error.$metadata = { httpStatusCode: 400 };
                }
                if (kind === "invalid-argument-checksum") {
                  error.name = "InvalidArgument";
                  error.message = "A checksum request header is not supported.";
                  error.$metadata = { httpStatusCode: 400 };
                }
                if (kind === "invalid-argument-with-reference") {
                  error.name = "InvalidArgument";
                  error.message = "A request failed.";
                  error.$metadata = {
                    httpStatusCode: 400,
                    requestId: "R2REQREF123456789",
                  };
                }
                if (kind === "invalid-argument-untrusted-reference") {
                  error.name = "InvalidArgument";
                  error.message = "A request failed.";
                  error.$metadata = {
                    httpStatusCode: 400,
                    requestId: "SYNTHETIC_SECRET_KEY",
                  };
                }
                if (kind === "invalid-argument-with-message") {
                  error.name = "InvalidArgument";
                  error.message = "InvalidArgument for scanner-20261204T000000000000Z-" +
                    "a".repeat(32) + ".sqlite3 at https://storage.invalid/object " +
                    "using SYNTHETIC_SECRET_KEY and " + "S".repeat(32);
                  error.$metadata = { httpStatusCode: 400 };
                }
                if (kind === "numeric-unlisted") error.$metadata = { httpStatusCode: 987654 };
                if (kind === "unusual") error.$metadata = { httpStatusCode: "SYNTHETIC_TOKEN" };
                if (kind === "throwing-getter") {
                  Object.defineProperty(error, "$metadata", {
                    get() { throw new Error(detail); }
                  });
                }
                throw error;
              }
              class Command { constructor(input) { this.input = input; } }
              export class ListObjectsV2Command extends Command {}
              export class PutObjectCommand extends Command {}
              export class GetObjectCommand extends Command {}
              export class S3Client { async send() { return failure(); } }
            `,
          }));
        },
      }],
    });

    const requests = [
      ["list"],
      ["upload", `scanner-20261203T123456789012Z-${"a".repeat(32)}.sqlite3`, uploadSource],
      ["download", `scanner-20261203T123456789012Z-${"a".repeat(32)}.sqlite3`,
        "/synthetic/private/database.sqlite3"],
    ];
    for (const [providerCode, safeCode] of [
      ["numeric", "412"],
      ["r2-invalid-request", "400-invalid-request"],
      ["invalid-argument-checksum", "400-invalid-argument-checksum"],
      ["invalid-argument-untrusted-reference", "400-invalid-argument"],
      ["invalid-argument-with-message", "400-invalid-argument"],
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
            ...R2_ENV,
            FAKE_PROVIDER_CODE: providerCode,
            ARB_BACKUP_DIAGNOSTICS: "false",
          },
        });
        assert.equal(result.status, 1, `${providerCode} ${request[0]} failure must be nonzero`);
        assert.equal(result.stdout, "");
        assert.equal(
          result.stderr,
          `Private R2 storage-access failed (${safeCode}). Check R2 configuration and scoped bucket access.\n`,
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

    const messageResult = spawnSync(process.execPath, [
      outfile, "upload", `scanner-20261203T123456789012Z-${"a".repeat(32)}.sqlite3`, uploadSource,
    ], {
      encoding: "utf8",
      env: {
        ...process.env,
        ...R2_ENV,
        FAKE_PROVIDER_CODE: "invalid-argument-with-message",
        ARB_BACKUP_DIAGNOSTICS: "true",
      },
    });
    assert.equal(messageResult.status, 1);
    assert.equal(messageResult.stdout, "");
    assert.match(messageResult.stderr, /Private R2 error message: InvalidArgument for OBJECT_REDACTED at URL_REDACTED using VALUE_REDACTED and VALUE_REDACTED\n$/);
    for (const marker of PRIVATE_MARKERS) {
      assert.equal(messageResult.stderr.includes(marker), false);
    }

    const referenceResult = spawnSync(process.execPath, [
      outfile, "upload", `scanner-20261203T123456789012Z-${"a".repeat(32)}.sqlite3`, uploadSource,
    ], {
      encoding: "utf8",
      env: {
        ...process.env,
        ...R2_ENV,
        FAKE_PROVIDER_CODE: "invalid-argument-with-reference",
        ARB_BACKUP_DIAGNOSTICS: "false",
      },
    });
    assert.equal(referenceResult.status, 1);
    assert.equal(referenceResult.stdout, "");
    assert.equal(
      referenceResult.stderr,
      "Private R2 storage-access failed (400-invalid-argument). " +
        "Check R2 configuration and scoped bucket access.\n" +
        "Private R2 request reference R2REQREF123456789.\n",
    );
    for (const marker of PRIVATE_MARKERS) {
      assert.equal(referenceResult.stderr.includes(marker), false);
    }

    const warningResult = spawnSync(process.execPath, [outfile, "list"], {
      encoding: "utf8",
      env: {
        ...process.env,
        ...R2_ENV,
        ARB_R2_ACCESS_KEY_ID: "",
      },
    });
    assert.equal(warningResult.status, 1);
    assert.equal(warningResult.stderr,
      "Private R2 configuration failed (missing-credentials). Check R2 configuration and scoped bucket access.\n");

    for (const [invalid, safeCode] of [
      [{ ARB_R2_ACCOUNT_ID: "bad" }, "invalid-account-id"],
      [{ ARB_R2_BUCKET: "-bad" }, "invalid-bucket-name"],
      [{ ARB_R2_ACCESS_KEY_ID: "" }, "missing-credentials"],
      [{ ARB_R2_JURISDICTION: "Automatic" }, "invalid-jurisdiction"],
      [{ ARB_R2_PREFIX: "../outside/" }, "invalid-prefix"],
    ]) {
      const result = spawnSync(process.execPath, [outfile, "list"], {
        encoding: "utf8",
        env: {
          ...process.env,
          ...R2_ENV,
          ...invalid,
        },
      });
      assert.equal(result.status, 1);
      assert.equal(result.stdout, "");
      assert.equal(
        result.stderr,
        `Private R2 configuration failed (${safeCode}). Check R2 configuration and scoped bucket access.\n`,
      );
      for (const marker of PRIVATE_MARKERS) {
        assert.equal(result.stderr.includes(marker), false);
      }
    }

    for (const [request, safeCode] of [
      [["invalid-action"], "invalid-action"],
      [["upload", "not-a-dated-snapshot.sqlite3", uploadSource], "invalid-object-name"],
    ]) {
      const result = spawnSync(process.execPath, [outfile, ...request], {
        encoding: "utf8",
        env: { ...process.env, ...R2_ENV },
      });
      assert.equal(result.status, 1);
      assert.equal(result.stdout, "");
      assert.equal(
        result.stderr,
        `Private R2 configuration failed (${safeCode}). Check R2 configuration and scoped bucket access.\n`,
      );
    }
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("integration runner filters child output to fixed labels and safe errors", async () => {
  const privateDetails =
    "Authorization: Bearer SYNTHETIC_ACCESS_KEY " +
    "SYNTHETIC_SECRET_KEY X-Amz-Signature=SYNTHETIC_SIGNATURE " +
    "https://storage.invalid/object /synthetic/private/database.sqlite3";
  const stdout = [
    "PASS synthetic wal store initialized with python networking blocked",
    `PASS synthetic access token ${privateDetails}`,
    privateDetails,
    "",
  ].join("\n");
  let capturedOut = "";
  let capturedErr = "";
  const status = await runIntegration({
    ARB_BACKUP_STORAGE_INTEGRATION: "1",
    ARB_R2_ACCOUNT_ID: "a".repeat(32),
    ARB_R2_BUCKET: "synthetic-backups",
    ARB_R2_ACCESS_KEY_ID: "SYNTHETIC_ACCESS_KEY",
    ARB_R2_SECRET_ACCESS_KEY: "SYNTHETIC_SECRET_KEY",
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
    "Private R2 storage integration failed. Check R2 credentials, bucket configuration and connectivity.\n",
  );
  for (const marker of PRIVATE_MARKERS) {
    assert.equal(capturedOut.includes(marker), false, `stdout leaked ${marker}`);
    assert.equal(capturedErr.includes(marker), false, `stderr leaked ${marker}`);
  }
});
