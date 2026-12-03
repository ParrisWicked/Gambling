/**
 * Operator-only byte transport. No HTTP routes, public ACLs, deletion or restore.
 * SQLite verification and scheduling live in src/store_backup_remote.py.
 */
type BackupFile = {
  name: string;
  download(options: { destination: string; validation: "crc32c" }): Promise<unknown>;
};

type BackupBucket = {
  getFiles(options: { prefix: string }): Promise<[{ name: string }[], ...unknown[]]>;
  file(name: string): BackupFile;
  upload(local: string, options: {
    destination: string;
    resumable: false;
    validation: "crc32c";
    preconditionOpts: { ifGenerationMatch: 0 };
    metadata: { contentType: string; cacheControl: "private, no-store" };
  }): Promise<unknown>;
};

type BackupStorage = {
  bucket(name: string): BackupBucket;
};

type BackupEnvironment = Readonly<Record<string, string | undefined>>;
type ValidatedRequest = {
  action: "list" | "upload" | "download";
  bucket: string;
  prefix: string;
  name?: string;
  local?: string;
};

let phase: "configuration" | "storage-access" = "configuration";
const SAFE_PROVIDER_CODES = new Set([
  400, 401, 403, 404, 408, 409, 412, 429, 500, 502, 503, 504,
]);

export function backupLocation(
  directory = process.env.PRIVATE_OBJECT_DIR,
  publicSearchPaths = process.env.PUBLIC_OBJECT_SEARCH_PATHS ?? "",
) {
  if (!directory || !/^\/[^/]+\/.+/.test(directory)) {
    throw new Error("Private App Storage directory is required");
  }
  const [, bucket, ...parts] = directory.replace(/\/+$/, "").split("/");
  const prefix = `${parts.join("/")}/scanner-backups/`;
  if (!bucket || bucket === "." || bucket === ".." ||
      parts.some((part) => !part || part === "." || part === "..")) {
    throw new Error("Invalid private backup directory");
  }
  // Fail closed if someone points PRIVATE_OBJECT_DIR into a public search path.
  for (const search of publicSearchPaths.split(",")) {
    const publicPath = search.trim().replace(/\/+$/, "");
    const privatePath = `/${bucket}/${parts.join("/")}`;
    if (publicPath && (privatePath === publicPath ||
        privatePath.startsWith(`${publicPath}/`) ||
        publicPath.startsWith(`${privatePath}/`))) {
      throw new Error("Backup directory overlaps public storage");
    }
  }
  return { bucket, prefix };
}

function validateRequest(
  action: string | undefined,
  name: string | undefined,
  local: string | undefined,
  environment: BackupEnvironment,
): ValidatedRequest {
  const { bucket, prefix } = backupLocation(
    environment.PRIVATE_OBJECT_DIR ?? "",
    environment.PUBLIC_OBJECT_SEARCH_PATHS ?? "",
  );

  if (action === "list") {
    if (name || local) throw new Error("List does not accept a name or local file");
    return { action, bucket, prefix };
  }
  if (action !== "upload" && action !== "download") {
    throw new Error("Unknown storage action");
  }
  if (!isValidObjectName(name) || !local) {
    throw new Error("Expected a dated snapshot name and local file");
  }

  return { action, bucket, prefix, name, local };
}

function isValidObjectName(name: string | undefined): name is string {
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

async function performRequest(request: ValidatedRequest, storage: BackupStorage) {
  phase = "storage-access";
  const bucket = storage.bucket(request.bucket);
  if (request.action === "list") {
    const [files] = await bucket.getFiles({ prefix: request.prefix });
    return JSON.stringify(files.filter((file) => file.name.startsWith(request.prefix))
      .map((file) => file.name.slice(request.prefix.length))
      .filter((key) => key.endsWith(".verified.json"))
      .sort()) + "\n";
  }

  const file = bucket.file(request.prefix + request.name);
  if (request.action === "upload") {
    await bucket.upload(request.local!, {
      destination: file.name,
      resumable: false,
      validation: "crc32c",
      preconditionOpts: { ifGenerationMatch: 0 }, // Never replace a generation.
      metadata: {
        contentType: request.name!.endsWith(".json")
          ? "application/json" : "application/vnd.sqlite3",
        cacheControl: "private, no-store",
      },
    });
  } else {
    await file.download({ destination: request.local!, validation: "crc32c" });
  }
  return undefined;
}

/**
 * Validates the complete transport request before invoking any SDK method.
 * The SDK-shaped parameter keeps the input boundary testable without cloud access.
 */
export async function runBackupStorage(
  action: string | undefined,
  name: string | undefined,
  local: string | undefined,
  environment: BackupEnvironment,
  storage: BackupStorage,
) {
  return performRequest(validateRequest(action, name, local, environment), storage);
}

async function main() {
  const [action, name, local] = process.argv.slice(2);
  const request = validateRequest(action, name, local, process.env);
  const sidecarEndpoint = "http://127.0.0.1:1106";
  // Same sidecar authentication as the App Storage service template.
  const { Storage } = await import("@google-cloud/storage");
  const storage = new Storage({
    credentials: {
      audience: "replit",
      subject_token_type: "access_token",
      token_url: `${sidecarEndpoint}/token`,
      type: "external_account",
      credential_source: {
        url: `${sidecarEndpoint}/credential`,
        format: { type: "json", subject_token_field_name: "access_token" },
      },
      universe_domain: "googleapis.com",
    },
    projectId: "",
  });
  const output = await performRequest(request, storage);
  if (output !== undefined) process.stdout.write(output);
}

// Do not print SDK errors: they can include credential-bearing request details.
if (process.argv[1]?.split(/[\\/]/).at(-1) === "backup-storage.mjs") {
  main().catch((error: unknown) => {
    let code: unknown;
    try {
      code = (error as { code?: unknown } | null)?.code;
    } catch {
      // Malformed SDK error objects must not break the sanitizer itself.
    }
    const safeCode = typeof code === "number" && SAFE_PROVIDER_CODES.has(code)
      ? String(code) : "configuration-or-authentication";
    process.stderr.write(`Private backup ${phase} failed (${safeCode}). Check configuration and storage access.\n`);
    process.exitCode = 1;
  });
}
