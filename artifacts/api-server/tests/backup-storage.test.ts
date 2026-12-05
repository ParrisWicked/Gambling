import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { mkdtemp, readFile, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Readable } from "node:stream";
import {
  GetObjectCommand,
  ListObjectsV2Command,
  PutObjectCommand,
} from "@aws-sdk/client-s3";
import {
  isValidObjectName,
  r2Configuration,
  runBackupStorage,
} from "../src/backup-storage";

const snapshotName = `scanner-20261203T123456789012Z-${"a".repeat(32)}.sqlite3`;
const environment = {
  ARB_R2_ACCOUNT_ID: "a".repeat(32),
  ARB_R2_BUCKET: "parlay-backups",
  ARB_R2_PREFIX: "scanner-backups/",
  ARB_R2_ACCESS_KEY_ID: "SYNTHETIC_ACCESS_KEY",
  ARB_R2_SECRET_ACCESS_KEY: "SYNTHETIC_SECRET_KEY",
};

class FakeClient {
  calls: Array<{ command: unknown; input: Record<string, unknown> }> = [];
  responses: unknown[] = [];

  async send(command: unknown) {
    const typed = command as { input: Record<string, unknown> };
    this.calls.push({ command, input: typed.input });
    return this.responses.shift();
  }
}

test("R2 configuration validates credentials, bucket, prefix and endpoint", () => {
  assert.deepEqual(
    {
      ...r2Configuration(environment),
      accessKeyId: "redacted",
      secretAccessKey: "redacted",
    },
    {
      accountId: "a".repeat(32),
      bucket: "parlay-backups",
      prefix: "scanner-backups/",
      endpoint: `https://${"a".repeat(32)}.r2.cloudflarestorage.com`,
      accessKeyId: "redacted",
      secretAccessKey: "redacted",
    },
  );
  assert.equal(
    r2Configuration({ ...environment, ARB_R2_JURISDICTION: "us" }).endpoint,
    `https://${"a".repeat(32)}.us.r2.cloudflarestorage.com`,
  );

  for (const invalid of [
    { ...environment, ARB_R2_ACCOUNT_ID: "not-an-account" },
    { ...environment, ARB_R2_BUCKET: "-bad-name" },
    { ...environment, ARB_R2_BUCKET: "BadName" },
    { ...environment, ARB_R2_PREFIX: "../public/" },
    { ...environment, ARB_R2_PREFIX: "/scanner-backups/" },
    { ...environment, ARB_R2_JURISDICTION: "unknown" },
    { ...environment, ARB_R2_ACCESS_KEY_ID: "" },
    { ...environment, ARB_R2_SECRET_ACCESS_KEY: "" },
  ]) {
    assert.throws(() => r2Configuration(invalid));
  }
});

test("dated object names reject traversal and malformed timestamps", () => {
  assert.equal(isValidObjectName(snapshotName), true);
  assert.equal(isValidObjectName(`${snapshotName}.verified.json`), true);
  for (const name of [
    `../${snapshotName}`,
    snapshotName.replace("T123456789012Z", "T12345678901Z"),
    snapshotName.replace("20261203", "20260230"),
    snapshotName.replace("T123456789012Z", "T246099789012Z"),
    snapshotName.replace("a".repeat(32), "A".repeat(32)),
    `${snapshotName}/../../private.sqlite3`,
    `scanner-20261203T123456789012Z-${"a".repeat(32)}.verified.json`,
  ]) {
    assert.equal(isValidObjectName(name), false);
  }
});

test("invalid actions and malformed requests never reach R2", async () => {
  for (const request of [
    ["restore", snapshotName, "/tmp/snapshot.sqlite3"],
    ["delete", snapshotName, "/tmp/snapshot.sqlite3"],
    ["prune", snapshotName, "/tmp/snapshot.sqlite3"],
    ["list", snapshotName, "/tmp/snapshot.sqlite3"],
    ["list", undefined, "/tmp/receipt.json"],
    ["download", "../snapshot.sqlite3", "/tmp/snapshot.sqlite3"],
  ] as const) {
    const client = new FakeClient();
    await assert.rejects(
      runBackupStorage(request[0], request[1], request[2], environment, client),
    );
    assert.deepEqual(client.calls, []);
  }
});

test("listing follows every page and returns only sorted receipt keys", async () => {
  const olderReceipt =
    `scanner-20261201T010203000001Z-${"a".repeat(32)}.sqlite3.verified.json`;
  const middleReceipt =
    `scanner-20261202T010203000002Z-${"b".repeat(32)}.sqlite3.verified.json`;
  const newerReceipt =
    `scanner-20261203T010203000003Z-${"c".repeat(32)}.sqlite3.verified.json`;
  const snapshot =
    `scanner-20261202T010203000002Z-${"b".repeat(32)}.sqlite3`;
  assert.ok([olderReceipt, middleReceipt, newerReceipt, snapshot].every(isValidObjectName));
  const client = new FakeClient();
  client.responses = [
    {
      Contents: [
        { Key: `scanner-backups/${olderReceipt}` },
        { Key: `scanner-backups/${snapshot}` },
      ],
      IsTruncated: true,
      NextContinuationToken: "page-two",
    },
    {
      Contents: [{ Key: `scanner-backups/${middleReceipt}` }],
      IsTruncated: true,
      NextContinuationToken: "page-three",
    },
    {
      Contents: [
        { Key: `scanner-backups/${newerReceipt}` },
        { Key: `scanner-backups/${olderReceipt}` },
        { Key: "other-prefix/scanner-outside.sqlite3.verified.json" },
      ],
      IsTruncated: false,
    },
  ];

  const result = await runBackupStorage("list", undefined, undefined, environment, client);

  assert.equal(result, JSON.stringify([
    olderReceipt,
    middleReceipt,
    newerReceipt,
  ]) + "\n");
  assert.equal(client.calls.length, 3);
  assert.ok(client.calls[0].command instanceof ListObjectsV2Command);
  assert.deepEqual(client.calls[0].input, {
    Bucket: "parlay-backups",
    Prefix: "scanner-backups/",
    MaxKeys: 1000,
    ContinuationToken: undefined,
  });
  assert.equal(client.calls[1].input.ContinuationToken, "page-two");
  assert.equal(client.calls[2].input.ContinuationToken, "page-three");
});

test("uploads use create-only writes and private object metadata", async () => {
  const directory = await mkdtemp(join(tmpdir(), "r2-backup-upload-"));
  try {
    const snapshotPath = join(directory, "snapshot.sqlite3");
    await writeFile(snapshotPath, "synthetic snapshot");
    const client = new FakeClient();
    const result = await runBackupStorage(
      "upload", snapshotName, snapshotPath, environment, client,
    );

    assert.equal(result, undefined);
    assert.equal(client.calls.length, 1);
    assert.ok(client.calls[0].command instanceof PutObjectCommand);
    assert.deepEqual(
      { ...client.calls[0].input, Body: "stream" },
      {
        Bucket: "parlay-backups",
        Key: `scanner-backups/${snapshotName}`,
        Body: "stream",
        ContentLength: Buffer.byteLength("synthetic snapshot"),
        ContentType: "application/vnd.sqlite3",
        CacheControl: "private, no-store",
        ContentMD5: createHash("md5").update("synthetic snapshot").digest("base64"),
        IfNoneMatch: "*",
      },
    );
    assert.ok(client.calls[0].input.Body instanceof Readable);
    assert.equal(
      client.calls[0].input.ContentMD5,
      createHash("md5").update("synthetic snapshot").digest("base64"),
    );

    const receiptPath = join(directory, "receipt.json");
    await writeFile(receiptPath, "{}");
    const receiptClient = new FakeClient();
    await runBackupStorage(
      "upload", `${snapshotName}.verified.json`, receiptPath, environment, receiptClient,
    );
    assert.equal(receiptClient.calls[0].input.ContentType, "application/json");
    assert.equal(
      receiptClient.calls[0].input.ContentMD5,
      createHash("md5").update("{}").digest("base64"),
    );
    assert.equal(receiptClient.calls[0].input.IfNoneMatch, "*");
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("downloads stream the object into the supplied private file", async () => {
  const directory = await mkdtemp(join(tmpdir(), "r2-backup-download-"));
  try {
    const local = join(directory, "download.sqlite3");
    await writeFile(local, "", { mode: 0o600 });
    const client = new FakeClient();
    client.responses = [{ Body: Readable.from(Buffer.from("synthetic object")) }];

    await runBackupStorage("download", snapshotName, local, environment, client);

    assert.ok(client.calls[0].command instanceof GetObjectCommand);
    assert.deepEqual(client.calls[0].input, {
      Bucket: "parlay-backups",
      Key: `scanner-backups/${snapshotName}`,
    });
    assert.equal(await readFile(local, "utf8"), "synthetic object");
    assert.equal((await stat(local)).mode & 0o777, 0o600);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("incomplete and looping R2 listings fail closed", async () => {
  const noToken = new FakeClient();
  noToken.responses = [{ IsTruncated: true }];
  await assert.rejects(
    runBackupStorage("list", undefined, undefined, environment, noToken),
  );

  const loop = new FakeClient();
  loop.responses = [
    { IsTruncated: true, NextContinuationToken: "repeat" },
    { IsTruncated: true, NextContinuationToken: "repeat" },
  ];
  await assert.rejects(
    runBackupStorage("list", undefined, undefined, environment, loop),
  );
});
