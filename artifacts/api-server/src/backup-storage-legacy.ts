/**
 * Read-only access to historical Replit App Storage generations.
 * New backups must use the Cloudflare R2 transport in backup-storage.ts.
 */
type BackupFile = {
  name: string;
  download(options: { destination: string; validation: "crc32c" }): Promise<unknown>;
};

type BackupBucket = {
  getFiles(options: { prefix: string }): Promise<[{ name: string }[], ...unknown[]]>;
  file(name: string): BackupFile;
};

type BackupStorage = {
  bucket(name: string): BackupBucket;
};

type Environment = Readonly<Record<string, string | undefined>>;
type Request = {
  action: "list" | "download";
  bucket: string;
  prefix: string;
  name?: string;
  local?: string;
};

const SAFE_PROVIDER_CODES = new Set([
  400, 401, 403, 404, 408, 409, 412, 429, 500, 502, 503, 504,
]);
let phase: "configuration" | "storage-access" = "configuration";

export function legacyBackupLocation(
  directory = process.env.PRIVATE_OBJECT_DIR,
  publicSearchPaths = process.env.PUBLIC_OBJECT_SEARCH_PATHS ?? "",
) {
  if (!directory || !/^\/[^/]+\/.+/.test(directory)) {
    throw new Error("Private App Storage directory is required.");
  }
  const [, bucket, ...parts] = directory.replace(/\/+$/, "").split("/");
  if (!bucket || bucket === "." || bucket === ".." ||
      parts.some((part) => !part || part === "." || part === "..")) {
    throw new Error("Invalid private backup directory.");
  }
  for (const search of publicSearchPaths.split(",")) {
    const publicPath = search.trim().replace(/\/+$/, "");
    const privatePath = `/${bucket}/${parts.join("/")}`;
    if (publicPath && (privatePath === publicPath ||
        privatePath.startsWith(`${publicPath}/`) ||
        publicPath.startsWith(`${privatePath}/`))) {
      throw new Error("Backup directory overlaps public storage.");
    }
  }
  return { bucket, prefix: `${parts.join("/")}/scanner-backups/` };
}

export function isValidLegacyObjectName(name: string | undefined): name is string {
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
      hour > 23 || minute > 59 || second > 59) return false;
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
): Request {
  const { bucket, prefix } = legacyBackupLocation(
    environment.PRIVATE_OBJECT_DIR ?? "",
    environment.PUBLIC_OBJECT_SEARCH_PATHS ?? "",
  );
  if (action === "list") {
    if (name || local) throw new Error("List does not accept a name or local file.");
    return { action, bucket, prefix };
  }
  if (action !== "download" || !isValidLegacyObjectName(name) || !local) {
    throw new Error("Legacy App Storage is read-only; expected list or download.");
  }
  return { action, bucket, prefix, name, local };
}

async function performRequest(request: Request, storage: BackupStorage) {
  const bucket = storage.bucket(request.bucket);
  if (request.action === "list") {
    const [files] = await bucket.getFiles({ prefix: request.prefix });
    return JSON.stringify(files
      .filter((file) => file.name.startsWith(request.prefix))
      .map((file) => file.name.slice(request.prefix.length))
      .filter((name) => name.endsWith(".verified.json"))
      .sort()) + "\n";
  }
  await bucket.file(request.prefix + request.name!).download({
    destination: request.local!,
    validation: "crc32c",
  });
  return undefined;
}

export async function runLegacyBackupStorage(
  action: string | undefined,
  name: string | undefined,
  local: string | undefined,
  environment: Environment,
  storage?: BackupStorage,
) {
  const request = validateRequest(action, name, local, environment);
  let client = storage;
  if (!client) {
    const { Storage } = await import("@google-cloud/storage");
    client = new Storage({
      credentials: {
        audience: "replit",
        subject_token_type: "access_token",
        token_url: "http://127.0.0.1:1106/token",
        type: "external_account",
        credential_source: {
          url: "http://127.0.0.1:1106/credential",
          format: { type: "json", subject_token_field_name: "access_token" },
        },
        universe_domain: "googleapis.com",
      },
      projectId: "",
    }) as unknown as BackupStorage;
  }
  return performRequest(request, client);
}

function safeProviderCode(error: unknown): string {
  try {
    const code = (error as { code?: unknown } | null)?.code;
    return typeof code === "number" && SAFE_PROVIDER_CODES.has(code)
      ? String(code) : "configuration-or-authentication";
  } catch {
    return "configuration-or-authentication";
  }
}

async function main() {
  try {
    const [action, name, local] = process.argv.slice(2);
    const request = validateRequest(action, name, local, process.env);
    phase = "storage-access";
    const output = await runLegacyBackupStorage(
      request.action, request.name, request.local, process.env,
    );
    if (output !== undefined) process.stdout.write(output);
  } catch (error) {
    const code = phase === "storage-access"
      ? safeProviderCode(error) : "configuration-or-authentication";
    process.stderr.write(
      `Legacy App Storage ${phase} failed (${code}). Check private storage access.\n`,
    );
    process.exitCode = 1;
  }
}

if (process.argv[1]?.split(/[\\/]/).at(-1) === "backup-storage-legacy.mjs") {
  main().catch(() => {
    process.stderr.write("Legacy App Storage access failed. Check private storage access.\n");
    process.exitCode = 1;
  });
}
