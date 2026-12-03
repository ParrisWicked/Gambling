import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { scannerProject } from "./scanner-process";
import { logger } from "./logger";

/** One supervised backup scheduler, never a scanner or an independent DB replica. */
export function startBackupWorker() {
  if (!scannerProject) {
    logger.error("Backup scheduler unavailable: scanner project missing");
    return;
  }
  const transport = fileURLToPath(new URL("./backup-storage.mjs", import.meta.url));
  let stopped = false;
  let child: ReturnType<typeof spawn> | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const launch = () => {
    child = spawn("python", ["-m", "src.store_backup_remote", "schedule"], {
      cwd: scannerProject,
      env: { ...process.env, ARB_BACKUP_TRANSPORT: transport },
      stdio: ["ignore", "pipe", "pipe"],
    });
    child.stdout?.on("data", () => logger.info("Verified scanner backup stored off-machine"));
    child.stderr?.on("data", () => logger.error("Scanner backup failed; check backup configuration, store and App Storage access. Retrying automatically."));
    child.on("error", () => logger.error("Could not start scanner backup scheduler"));
    child.on("close", () => {
      if (!stopped) {
        logger.error("Backup scheduler exited; retrying in one minute");
        timer = setTimeout(launch, 60_000);
        timer.unref();
      }
    });
  };
  launch();
  const stop = () => {
    stopped = true;
    if (timer) clearTimeout(timer);
    child?.kill("SIGTERM");
  };
  process.once("SIGTERM", stop);
  process.once("SIGINT", stop);
  return stop;
}
