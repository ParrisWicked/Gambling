/**
 * Operator-only Cloudflare R2 byte transport.
 * SQLite verification and scheduling live in src/store_backup_remote.py.
 * There is deliberately no delete action; retention cleanup needs explicit owner approval.
 */
import { createReadStream, createWriteStream } from "node:fs";
import { createHash } from "node:crypto";
import { stat } from "node:fs/promises";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import {
  GetObjectCommand,
  ListObjectsV2Command,
  PutObjectCommand,
  S3Client,
} from "@aws-sdk/client-s3";

type Environment = Readonly<Record<string, string | undefined>>;
type R2Configuration = {
  accountId: string;
  bucket: string;
  prefix: string;
  endpoint: string;
  accessKeyId: string;
  secretAccessKey: string;
};
type ValidatedRequest = {
  action: "list" | "upload" | "download";
  configuration: R2Configuration;
  name?: string;
  local?: string;
};
type R2Client = Pick<S3Client, "send">;

const SAFE_CONFIGURATION_CODES = new Set([
  "invalid-account-id",
  "invalid-bucket-name",
  "missing-credentials",
  "invalid-jurisdiction",
  "invalid-prefix",
  "invalid-action",
  "invalid-object-name",
  "invalid-list-arguments",
  "runtime-type-error",
  "runtime-reference-error",
  "runtime-error",
  "client-initialization-error",
]);
const SAFE_PROVIDER_CODES = new Set([
  400, 401, 403, 404, 408, 409, 412, 429, 500, 502, 503, 504,
]);
const SAFE_PROVIDER_ERROR_NAMES = new Map([
  ["BadRequest", "bad-request"],
  ["InvalidRequest", "invalid-request"],
  ["InvalidArgument", "invalid-argument"],
  ["AccessDenied", "access-denied"],
  ["SignatureDoesNotMatch", "signature-does-not-match"],
  ["InvalidAccessKeyId", "invalid-access-key-id"],
  ["NoSuchBucket", "no-such-bucket"],
  ["NotImplemented", "not-implemented"],
  ["PreconditionFailed", "precondition-failed"],
  ["OperationAborted", "operation-aborted"],
  ["EntityTooLarge", "entity-too-large"],
  ["RequestTimeout", "request-timeout"],
  ["SlowDown", "slow-down"],
  ["InternalError", "internal-error"],
]);
const MAX_SINGLE_PUT_BYTES = 5 * 1024 * 1024 * 1024;

async function contentMd5(path: string): Promise<string> {
  const digest = createHash("md5");
  for await (const chunk of createReadStream(path)) digest.update(chunk);
  return digest.digest("base64");
}

class R2ConfigurationError extends Error {
  readonly safeCode: string;

  constructor(safeCode: string, message: string) {
    super(message);
    this.safeCode = safeCode;
  }
}

export function r2Configuration(environment: Environment): R2Configuration {
  const accountId = environment.ARB_R2_ACCOUNT_ID ?? "";
  const bucket = environment.ARB_R2_BUCKET ?? "";
  const accessKeyId = environment.ARB_R2_ACCESS_KEY_ID ?? "";
  const secretAccessKey = environment.ARB_R2_SECRET_ACCESS_KEY ?? "";
  const prefix = environment.ARB_R2_PREFIX ?? "scanner-backups/";
  const jurisdiction = environment.ARB_R2_JURISDICTION ?? "default";

  if (!/^[a-fA-F0-9]{32}$/.test(accountId)) {
    throw new R2ConfigurationError("invalid-account-id", "A valid R2 account identifier is required.");
  }
  if (!/^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])$/.test(bucket)) {
    throw new R2ConfigurationError("invalid-bucket-name", "A valid R2 bucket name is required.");
  }
  if (!accessKeyId || !secretAccessKey) {
    throw new R2ConfigurationError("missing-credentials", "R2 object credentials are required.");
  }
  if (!["default", "us", "eu", "fedramp"].includes(jurisdiction)) {
    throw new R2ConfigurationError("invalid-jurisdiction", "The R2 jurisdiction is invalid.");
  }
  if (!prefix.endsWith("/") || prefix.startsWith("/") ||
      prefix.split("/").some((part, index, parts) => {
        if (index === parts.length - 1) return part !== "";
        return !/^[a-z0-9][a-z0-9-]*$/.test(part);
      })) {
    throw new R2ConfigurationError("invalid-prefix", "The R2 object prefix is invalid.");
  }

  const endpointHost = jurisdiction === "default"
    ? `${accountId.toLowerCase()}.r2.cloudflarestorage.com`
    : `${accountId.toLowerCase()}.${jurisdiction}.r2.cloudflarestorage.com`;

  return {
    accountId: accountId.toLowerCase(),
    bucket,
    prefix,
    endpoint: `https://${endpointHost}`,
    accessKeyId,
    secretAccessKey,
  };
}

export function isValidObjectName(name: string | undefined): name is string {
  if (!name) return false;
  const match = /^scanner-(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})\d{6}Z-[a-f0-9]{32}\.sqlite3(?:\.verified\.json)?$/
    .exec(name);
  if (!match) return false;

  const [, yearText, monthText, dayText, hourText, minuteText, secondText] = match;
  const year = Number(yearText);
  const month = Number(monthText);
  const day = Number(dayText);
  const hour = Number(hourText);
  const minute = Number(minuteText);
  const second = Number(secondText);
  if (year < 1 || month < 1 || month > 12 || day < 1 || day > 31 ||
      hour > 23 || minute > 59 || second > 59) {
    return false;
  }

  const timestamp = new Date(0);
  timestamp.setUTCFullYear(year, month - 1, day);
  timestamp.setUTCHours(hour, minute, second, 0);
  return timestamp.getUTCFullYear() === year &&
    timestamp.getUTCMonth() === month - 1 &&
    timestamp.getUTCDate() === day;
}

function validateRequest(
  action: string | undefined,
  name: string | undefined,
  local: string | undefined,
  environment: Environment,
): ValidatedRequest {
  const configuration = r2Configuration(environment);
  if (action === "list") {
    if (name || local) throw new Error("List does not accept a name or local file.");
    return { action, configuration };
  }
  if (action !== "upload" && action !== "download") {
    throw new Error("Unknown storage action.");
  }
  if (!isValidObjectName(name) || !local) {
    throw new Error("Expected a dated snapshot name and local file.");
  }
  return { action, configuration, name, local };
}

function createR2Client(configuration: R2Configuration): S3Client {
  return new S3Client({
    endpoint: configuration.endpoint,
    region: "auto",
    forcePathStyle: true,
    credentials: {
      accessKeyId: configuration.accessKeyId,
      secretAccessKey: configuration.secretAccessKey,
    },
    // Keep SDK checksums opt-in for R2 operations that do not require them.
    requestChecksumCalculation: "WHEN_REQUIRED",
    responseChecksumValidation: "WHEN_REQUIRED",
    maxAttempts: 3,
  });
}

async function listReceiptNames(
  client: R2Client,
  configuration: R2Configuration,
): Promise<string[]> {
  const names: string[] = [];
  const seenTokens = new Set<string>();
  let continuationToken: string | undefined;

  do {
    const page = await client.send(new ListObjectsV2Command({
      Bucket: configuration.bucket,
      Prefix: configuration.prefix,
      MaxKeys: 1000,
      ContinuationToken: continuationToken,
    }));
    const contents = (page as { Contents?: Array<{ Key?: string }> }).Contents ?? [];
    for (const object of contents) {
      const key = object.Key;
      if (key?.startsWith(configuration.prefix)) {
        const relative = key.slice(configuration.prefix.length);
        if (relative.endsWith(".verified.json")) names.push(relative);
      }
    }

    const isTruncated = (page as { IsTruncated?: boolean }).IsTruncated === true;
    const nextToken = (page as { NextContinuationToken?: string }).NextContinuationToken;
    if (!isTruncated) break;
    if (!nextToken || seenTokens.has(nextToken)) {
      throw new Error("R2 returned an invalid list continuation.");
    }
    seenTokens.add(nextToken);
    continuationToken = nextToken;
  } while (true);

  return [...new Set(names)].sort();
}

async function performRequest(request: ValidatedRequest, client: R2Client) {
  const { configuration } = request;
  if (request.action === "list") {
    return JSON.stringify(await listReceiptNames(client, configuration)) + "\n";
  }

  const key = configuration.prefix + request.name!;
  if (request.action === "upload") {
    const fileInfo = await stat(request.local!);
    if (!fileInfo.isFile()) throw new Error("Upload source must be a regular file.");
    if (fileInfo.size > MAX_SINGLE_PUT_BYTES) {
      throw new Error("Snapshot exceeds the R2 single-upload size limit.");
    }
    const contentMD5 = await contentMd5(request.local!);
    const command = new PutObjectCommand({
      Bucket: configuration.bucket,
      Key: key,
      Body: createReadStream(request.local!),
      ContentLength: fileInfo.size,
      ContentType: request.name!.endsWith(".verified.json")
        ? "application/json" : "application/vnd.sqlite3",
      CacheControl: "private, no-store",
      // R2 supports Content-MD5; read-back SHA-256 remains the integrity authority.
      ContentMD5: contentMD5,
      IfNoneMatch: "*",
    });
    await client.send(command);
    return undefined;
  }

  const response = await client.send(new GetObjectCommand({
    Bucket: configuration.bucket,
    Key: key,
  }));
  const body = (response as { Body?: unknown }).Body;
  if (!body || typeof (body as { pipe?: unknown }).pipe !== "function") {
    throw new Error("R2 download returned no readable body.");
  }
  await pipeline(
    body as Readable,
    createWriteStream(request.local!, { flags: "w", mode: 0o600 }),
  );
  return undefined;
}

export async function runBackupStorage(
  action: string | undefined,
  name: string | undefined,
  local: string | undefined,
  environment: Environment,
  client?: R2Client,
) {
  const request = validateRequest(action, name, local, environment);
  return performRequest(request, client ?? createR2Client(request.configuration));
}

function safeProviderCode(error: unknown): string {
  try {
    const providerError = error as {
      name?: unknown;
      message?: unknown;
      $metadata?: { httpStatusCode?: unknown };
    } | null;
    const metadata = providerError?.$metadata;
    const status = metadata?.httpStatusCode;
    if (typeof status !== "number" || !SAFE_PROVIDER_CODES.has(status)) {
      return "configuration-or-authentication";
    }
    const label = typeof providerError?.name === "string"
      ? SAFE_PROVIDER_ERROR_NAMES.get(providerError.name)
      : undefined;
    const message = typeof providerError?.message === "string"
      ? providerError.message.toLowerCase()
      : "";
    const detail = /checksum|content-md5/.test(message) ? "checksum"
      : /if-none-match|if-match|conditional/.test(message) ? "conditional"
        : /content-length|content-type|cache-control/.test(message) ? "content-metadata"
          : undefined;
    return label ? `${status}-${label}${detail ? `-${detail}` : ""}` : String(status);
  } catch {
    return "configuration-or-authentication";
  }
}

function safeProviderRequestId(error: unknown): string | undefined {
  try {
    const metadata = (error as {
      $metadata?: { requestId?: unknown; cfId?: unknown };
    } | null)?.$metadata;
    const requestId = metadata?.requestId ?? metadata?.cfId;
    return typeof requestId === "string" && /^[A-Za-z0-9-]{16,64}$/.test(requestId)
      ? requestId
      : undefined;
  } catch {
    return undefined;
  }
}

function safeProviderMessage(error: unknown): string | undefined {
  try {
    const message = (error as { message?: unknown } | null)?.message;
    if (typeof message !== "string") return undefined;
    const safe = message
      .slice(0, 512)
      .replace(/https?:\/\/[^\s"'<>]+/gi, "URL_REDACTED")
      .replace(/scanner-[A-Za-z0-9._-]+\.(?:sqlite3|verified\.json)\b/gi, "OBJECT_REDACTED")
      .replace(/\b[0-9a-f]{32}\b/gi, "ACCOUNT_ID_REDACTED")
      .replace(/\b[A-Z0-9_]{16,}\b/g, "VALUE_REDACTED")
      .replace(/\b[A-Za-z0-9_+/=-]{24,}\b/g, "VALUE_REDACTED")
      .replace(/[^A-Za-z0-9 .,;:()/_-]/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 160);
    return safe || undefined;
  } catch {
    return undefined;
  }
}

function safeConfigurationCode(error: unknown): string {
  const failure = error as { safeCode?: unknown; message?: unknown; name?: unknown } | null;
  const code = failure?.safeCode;
  if (typeof code === "string" && SAFE_CONFIGURATION_CODES.has(code)) return code;
  if (failure?.message === "Unknown storage action.") return "invalid-action";
  if (failure?.message === "Expected a dated snapshot name and local file.") return "invalid-object-name";
  if (failure?.message === "List does not accept a name or local file.") return "invalid-list-arguments";
  if (failure?.name === "TypeError") return "runtime-type-error";
  if (failure?.name === "ReferenceError") return "runtime-reference-error";
  if (failure?.name === "Error") return "runtime-error";
  return "configuration-or-authentication";
}

async function main() {
  let phase: "configuration" | "client-initialization" | "storage-access" = "configuration";
  try {
    const [action, name, local] = process.argv.slice(2);
    const request = validateRequest(action, name, local, process.env);
    phase = "client-initialization";
    const client = createR2Client(request.configuration);
    phase = "storage-access";
    const output = await performRequest(request, client);
    if (output !== undefined) process.stdout.write(output);
  } catch (error) {
    const code = phase === "storage-access"
      ? safeProviderCode(error) : "configuration-or-authentication";
    const safeCode = phase === "storage-access" ? code
      : phase === "configuration" ? safeConfigurationCode(error)
        : error instanceof TypeError ? "runtime-type-error"
          : error instanceof ReferenceError ? "runtime-reference-error"
            : error instanceof Error ? "client-initialization-error" : code;
    const requestId = phase === "storage-access" ? safeProviderRequestId(error) : undefined;
    const requestReference = requestId ? `\nPrivate R2 request reference ${requestId}.` : "";
    const providerMessage = phase === "storage-access"
      && process.env.ARB_BACKUP_DIAGNOSTICS === "true"
      ? safeProviderMessage(error)
      : undefined;
    const providerMessageLine = providerMessage
      ? `\nPrivate R2 error message: ${providerMessage}`
      : "";
    process.stderr.write(
      `Private R2 ${phase} failed (${safeCode}). Check R2 configuration and scoped bucket access.${requestReference}${providerMessageLine}\n`,
    );
    process.exitCode = 1;
  }
}

if (process.argv[1]?.split(/[\\/]/).at(-1) === "backup-storage.mjs") {
  main().catch(() => {
    process.stderr.write("Private R2 storage failed. Check R2 configuration and scoped bucket access.\n");
    process.exitCode = 1;
  });
}
