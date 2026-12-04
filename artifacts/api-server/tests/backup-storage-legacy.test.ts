import assert from "node:assert/strict";
import { test } from "node:test";
import {
  legacyBackupLocation,
  runLegacyBackupStorage,
} from "../src/backup-storage-legacy";

const snapshotName = `scanner-20261203T123456789012Z-${"a".repeat(32)}.sqlite3`;
const environment = {
  PRIVATE_OBJECT_DIR: "/old-private-bucket/private",
  PUBLIC_OBJECT_SEARCH_PATHS: "/old-private-bucket/public",
};

function fakeStorage(listedNames: string[] = []) {
  const calls: Array<{ method: string; args: unknown[] }> = [];
  const storage = {
    bucket(...args: unknown[]) {
      calls.push({ method: "bucket", args });
      return {
        getFiles(...getFilesArgs: unknown[]) {
          calls.push({ method: "getFiles", args: getFilesArgs });
          return Promise.resolve([listedNames.map((name) => ({ name }))] as
            [{ name: string }[], ...unknown[]]);
        },
        file(...fileArgs: unknown[]) {
          calls.push({ method: "file", args: fileArgs });
          return {
            name: String(fileArgs[0]),
            download(...downloadArgs: unknown[]) {
              calls.push({ method: "download", args: downloadArgs });
              return Promise.resolve();
            },
          };
        },
      };
    },
  };
  return { storage, calls };
}

test("legacy App Storage path rejects public overlap", () => {
  assert.deepEqual(
    legacyBackupLocation(
      environment.PRIVATE_OBJECT_DIR,
      environment.PUBLIC_OBJECT_SEARCH_PATHS,
    ),
    { bucket: "old-private-bucket", prefix: "private/scanner-backups/" },
  );
  assert.throws(
    () => legacyBackupLocation("/old-private-bucket/private", "/old-private-bucket"),
    /overlaps public storage/,
  );
});

test("legacy listing reads receipt names without allowing uploads", async () => {
  const prefix = "private/scanner-backups/";
  const storage = fakeStorage([
    `${prefix}scanner-z.sqlite3.verified.json`,
    `${prefix}scanner-a.sqlite3`,
    `${prefix}scanner-a.sqlite3.verified.json`,
  ]);
  const result = await runLegacyBackupStorage(
    "list", undefined, undefined, environment, storage.storage,
  );
  assert.equal(result, JSON.stringify([
    "scanner-a.sqlite3.verified.json",
    "scanner-z.sqlite3.verified.json",
  ]) + "\n");
  assert.deepEqual(storage.calls, [
    { method: "bucket", args: ["old-private-bucket"] },
    { method: "getFiles", args: [{ prefix }] },
  ]);

  const upload = fakeStorage();
  await assert.rejects(
    runLegacyBackupStorage("upload", snapshotName, "/tmp/snapshot.sqlite3",
      environment, upload.storage),
    /read-only/,
  );
  assert.deepEqual(upload.calls, []);
});

test("legacy download accepts only a receipt-backed dated object", async () => {
  const storage = fakeStorage();
  await runLegacyBackupStorage(
    "download", snapshotName, "/tmp/snapshot.sqlite3", environment, storage.storage,
  );
  assert.deepEqual(storage.calls, [
    { method: "bucket", args: ["old-private-bucket"] },
    { method: "file", args: [`private/scanner-backups/${snapshotName}`] },
    {
      method: "download",
      args: [{ destination: "/tmp/snapshot.sqlite3", validation: "crc32c" }],
    },
  ]);
});
