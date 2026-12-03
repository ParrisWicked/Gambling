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
  // Separate process from the backup loop so a blocked upload cannot delay alerts.
  // This is NOT an external uptime monitor: it stops when this API/host stops.
  const stopNotifications = startBackupNotifications();
  return () => { stop(); stopNotifications?.(); };
}

function startBackupNotifications() {
  // An existing scanner/Discord webhook never implies consent for backup alerts.
  if (process.env.ARB_BACKUP_ALERTS_ENABLED !== "true" || !scannerProject) return;
  let stopped = false;
  let child: ReturnType<typeof spawn> | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const launch = () => {
    child = spawn("python", ["-m", "src.backup_notifications", "schedule"], {
      cwd: scannerProject,
      env: process.env,
      stdio: ["ignore", "pipe", "pipe"],
    });
    child.stdout?.on("data", () => logger.info("Backup operator notification accepted"));
    child.stderr?.on("data", () => logger.error("Backup operator notification check or delivery failed; check notification configuration and private state access."));
    child.on("error", () => logger.error("Could not start backup operator notifications"));
    child.on("close", () => {
      if (!stopped) {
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
