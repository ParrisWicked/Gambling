import assert from "node:assert/strict";
import { test } from "node:test";
import { backupLocation, runBackupStorage } from "../src/backup-storage";

const directory = "/test-bucket/private";
const environment = {
  PRIVATE_OBJECT_DIR: directory,
  PUBLIC_OBJECT_SEARCH_PATHS: "/test-bucket/public",
};
const snapshotName = `scanner-20261203T123456789012Z-${"a".repeat(32)}.sqlite3`;

function fakeStorage(listedNames: string[] = []) {
  const calls: Array<{ method: string; args: unknown[] }> = [];
  const storage = {
    bucket(...args: unknown[]) {
      calls.push({ method: "bucket", args });
      return {
        getFiles(...getFilesArgs: unknown[]) {
          calls.push({ method: "getFiles", args: getFilesArgs });
          return Promise.resolve(
            [listedNames.map((name) => ({ name }))] as [{ name: string }[], ...unknown[]],
          );
        },
        file(...fileArgs: unknown[]) {
          calls.push({ method: "file", args: fileArgs });
          const [name] = fileArgs as [string];
          return {
            name,
            download(...downloadArgs: unknown[]) {
              calls.push({ method: "download", args: downloadArgs });
              return Promise.resolve();
            },
          };
        },
        upload(...uploadArgs: unknown[]) {
          calls.push({ method: "upload", args: uploadArgs });
          return Promise.resolve();
        },
      };
    },
  };
  return { storage, calls };
}

test("backup location rejects public parents and children of the private directory", () => {
  for (const publicPaths of [
    "/test-bucket",
    "/test-bucket/private",
    "/test-bucket/private/child",
    " /other/public, /test-bucket/private/child/ ",
  ]) {
    assert.throws(
      () => backupLocation(directory, publicPaths),
      /overlaps public storage/,
      `expected overlap rejection for ${publicPaths}`,
    );
  }
  assert.deepEqual(backupLocation(directory, "/test-bucket/public"), {
    bucket: "test-bucket",
    prefix: "private/scanner-backups/",
  });
});

test("malformed directories are rejected before any SDK method is called", async () => {
  const invalidDirectories = [
    undefined, "", "/", "/bucket", "bucket/private", "/bucket//private",
    "/bucket/../private", "/bucket/./private", "/../private",
  ];

  for (const privateDirectory of invalidDirectories) {
    const { storage, calls } = fakeStorage();
    await assert.rejects(
      runBackupStorage("list", undefined, undefined, {
        ...environment,
        PRIVATE_OBJECT_DIR: privateDirectory,
      }, storage),
    );
    assert.deepEqual(calls, [], `SDK was called for ${String(privateDirectory)}`);
  }
});

test("traversal and malformed dated object names never reach the SDK", async () => {
  const malformedNames = [
    `../${snapshotName}`,
    snapshotName.replace("T123456789012Z", "T12345678901Z"),
    snapshotName.replace("20261203", "2026-12-03"),
    snapshotName.replace("20261203", "20260230"),
    snapshotName.replace("T123456789012Z", "T246099789012Z"),
    snapshotName.replace("a".repeat(32), "A".repeat(32)),
    `${snapshotName}/../../private.sqlite3`,
    `scanner-20261203T123456789012Z-${"a".repeat(32)}.verified.json`,
  ];

  for (const name of malformedNames) {
    const { storage, calls } = fakeStorage();
    await assert.rejects(
      runBackupStorage("download", name, "/tmp/snapshot.sqlite3", environment, storage),
    );
    assert.deepEqual(calls, [], `SDK was called for ${name}`);
  }
});

test("unsupported actions and invalid list arguments never reach the SDK", async () => {
  for (const request of [
    ["restore", snapshotName, "/tmp/snapshot.sqlite3"],
    ["list", snapshotName, "/tmp/snapshot.sqlite3"],
    ["list", undefined, "/tmp/receipt.json"],
  ] as const) {
    const { storage, calls } = fakeStorage();
    await assert.rejects(
      runBackupStorage(request[0], request[1], request[2], environment, storage),
    );
    assert.deepEqual(calls, []);
  }
});

test("listing returns only sorted verification receipts under the private prefix", async () => {
  const prefix = "private/scanner-backups/";
  const { storage, calls } = fakeStorage([
    `${prefix}scanner-z.sqlite3.verified.json`,
    `${prefix}scanner-a.sqlite3`,
    `${prefix}scanner-a.sqlite3.verified.json`,
    "private/other/scanner-outside.sqlite3.verified.json",
  ]);

  const result = await runBackupStorage("list", undefined, undefined, environment, storage);

  assert.equal(result, JSON.stringify([
    "scanner-a.sqlite3.verified.json",
    "scanner-z.sqlite3.verified.json",
  ]) + "\n");
  assert.deepEqual(calls, [
    { method: "bucket", args: ["test-bucket"] },
    { method: "getFiles", args: [{ prefix }] },
  ]);
});

test("snapshot upload keeps the create-only generation precondition", async () => {
  const { storage, calls } = fakeStorage();

  const result = await runBackupStorage(
    "upload", snapshotName, "/tmp/snapshot.sqlite3", environment, storage,
  );

  assert.equal(result, undefined);
  assert.deepEqual(calls, [
    { method: "bucket", args: ["test-bucket"] },
    { method: "file", args: [`private/scanner-backups/${snapshotName}`] },
    {
      method: "upload",
      args: [
        "/tmp/snapshot.sqlite3",
        {
          destination: `private/scanner-backups/${snapshotName}`,
          resumable: false,
          validation: "crc32c",
          preconditionOpts: { ifGenerationMatch: 0 },
          metadata: {
            contentType: "application/vnd.sqlite3",
            cacheControl: "private, no-store",
          },
        },
      ],
    },
  ]);
});

test("receipt and snapshot operations retain their expected object contract", async () => {
  const receiptName = `${snapshotName}.verified.json`;
  const uploadFake = fakeStorage();
  await runBackupStorage(
    "upload", receiptName, "/tmp/receipt.json", environment, uploadFake.storage,
  );
  const receiptUpload = uploadFake.calls.find((call) => call.method === "upload");
  assert.ok(receiptUpload);
  assert.deepEqual(receiptUpload.args[1], {
    destination: `private/scanner-backups/${receiptName}`,
    resumable: false,
    validation: "crc32c",
    preconditionOpts: { ifGenerationMatch: 0 },
    metadata: {
      contentType: "application/json",
      cacheControl: "private, no-store",
    },
  });

  const receiptDownloadFake = fakeStorage();
  await runBackupStorage(
    "download", receiptName, "/tmp/receipt-copy.json", environment, receiptDownloadFake.storage,
  );
  assert.deepEqual(receiptDownloadFake.calls, [
    { method: "bucket", args: ["test-bucket"] },
    { method: "file", args: [`private/scanner-backups/${receiptName}`] },
    {
      method: "download",
      args: [{ destination: "/tmp/receipt-copy.json", validation: "crc32c" }],
    },
  ]);

  const snapshotDownloadFake = fakeStorage();
  await runBackupStorage(
    "download", snapshotName, "/tmp/restored.sqlite3", environment, snapshotDownloadFake.storage,
  );
  assert.deepEqual(snapshotDownloadFake.calls, [
    { method: "bucket", args: ["test-bucket"] },
    { method: "file", args: [`private/scanner-backups/${snapshotName}`] },
    {
      method: "download",
      args: [{ destination: "/tmp/restored.sqlite3", validation: "crc32c" }],
    },
  ]);
});
