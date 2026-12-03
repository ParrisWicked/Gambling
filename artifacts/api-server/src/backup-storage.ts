/**
 * Operator-only byte transport. No HTTP routes, public ACLs, deletion or restore.
 * SQLite verification and scheduling live in src/store_backup_remote.py.
 */
import { Storage } from "@google-cloud/storage";

let phase = "configuration";
const REPLIT_SIDECAR_ENDPOINT = "http://127.0.0.1:1106";
// Same sidecar authentication as the App Storage service template.
const storage = new Storage({
  credentials: {
    audience: "replit",
    subject_token_type: "access_token",
    token_url: `${REPLIT_SIDECAR_ENDPOINT}/token`,
    type: "external_account",
    credential_source: {
      url: `${REPLIT_SIDECAR_ENDPOINT}/credential`,
      format: { type: "json", subject_token_field_name: "access_token" },
    },
    universe_domain: "googleapis.com",
  },
  projectId: "",
});

export function backupLocation(directory = process.env.PRIVATE_OBJECT_DIR) {
  if (!directory || !/^\/[^/]+\/.+/.test(directory)) {
    throw new Error("Private App Storage directory is required");
  }
  const [, bucket, ...parts] = directory.replace(/\/+$/, "").split("/");
  const prefix = `${parts.join("/")}/scanner-backups/`;
  if (!bucket || parts.some((p) => !p || p === "." || p === "..")) {
    throw new Error("Invalid private backup directory");
  }
  // Fail closed if someone points PRIVATE_OBJECT_DIR into a public search path.
  for (const search of (process.env.PUBLIC_OBJECT_SEARCH_PATHS ?? "").split(",")) {
    const publicPath = search.trim().replace(/\/+$/, "");
    const privatePath = `/${bucket}/${prefix}`;
    if (publicPath && (privatePath.startsWith(`${publicPath}/`) ||
        `${publicPath}/`.startsWith(privatePath))) {
      throw new Error("Backup directory overlaps public storage");
    }
  }
  return { bucket, prefix };
}

async function main() {
  const [action, name, local] = process.argv.slice(2);
  const { bucket, prefix } = backupLocation();
  phase = "storage-access";
  if (action === "list" && !name && !local) {
    const [files] = await storage.bucket(bucket).getFiles({ prefix });
    process.stdout.write(JSON.stringify(files.map((file) => file.name.slice(prefix.length))
      .filter((key) => key.endsWith(".verified.json")).sort()) + "\n");
    return;
  }
  if (!name || !/^scanner-\d{8}T\d{12}Z-[a-f0-9]{32}\.sqlite3(?:\.verified\.json)?$/.test(name) || !local) {
    throw new Error("Expected a dated snapshot name and local file");
  }
  const file = storage.bucket(bucket).file(prefix + name);
  if (action === "upload") {
    await storage.bucket(bucket).upload(local, {
      destination: file.name,
      resumable: false,
      validation: "crc32c",
      preconditionOpts: { ifGenerationMatch: 0 }, // Never replace a generation.
      metadata: {
        contentType: name.endsWith(".json") ? "application/json" : "application/vnd.sqlite3",
        cacheControl: "private, no-store",
      },
    });
  } else if (action === "download") {
    await file.download({ destination: local, validation: "crc32c" });
  } else {
    throw new Error("Unknown storage action");
  }
}

// Do not print SDK errors: they can include credential-bearing request details.
main().catch((error: unknown) => {
  const code = (error as { code?: unknown })?.code;
  const safeCode = typeof code === "number" || (typeof code === "string" && /^[A-Z_0-9]{1,40}$/.test(code))
    ? String(code) : "configuration-or-authentication";
  process.stderr.write(`Private backup ${phase} failed (${safeCode}). Check configuration and storage access.\n`);
  process.exitCode = 1;
});
