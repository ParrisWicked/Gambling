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
  const schedulerEnabled = process.env.ARB_BACKUP_SCHEDULER_ENABLED !== "false";
  const transport = fileURLToPath(new URL("./backup-storage.mjs", import.meta.url));
  let stopped = false;
  let child: ReturnType<typeof spawn> | undefined;
  let recoveryExportChild: ReturnType<typeof spawn> | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  if (process.env.ARB_BACKUP_RECOVERY_EXPORT_ONCE === "true") {
    recoveryExportChild = spawn("python", ["-m", "src.store_backup_remote", "export-latest"], {
      cwd: scannerProject,
      env: { ...process.env, ARB_BACKUP_TRANSPORT: transport },
      stdio: ["ignore", "pipe", "pipe"],
    });
    recoveryExportChild.stdout?.on("data", () => {
      logger.info("Receipt-backed R2 recovery export downloaded and verified");
    });
    recoveryExportChild.stderr?.on("data", () => {
      logger.error("R2 recovery export failed; check private storage access and local export space");
    });
    recoveryExportChild.on("error", () => {
      logger.error("Could not start the one-time R2 recovery export");
    });
  }
  const launch = () => {
    let stderrBuffer = "";
    child = spawn("python", ["-m", "src.store_backup_remote", "schedule"], {
      cwd: scannerProject,
      env: { ...process.env, ARB_BACKUP_TRANSPORT: transport },
      stdio: ["ignore", "pipe", "pipe"],
    });
    child.stdout?.on("data", () => logger.info("Verified scanner backup stored off-machine"));
    child.stderr?.on("data", (chunk) => {
      stderrBuffer += chunk.toString("utf8");
      const lines = stderrBuffer.split("\n");
      stderrBuffer = lines.pop() ?? "";
      for (const line of lines) {
        const match = /^Backup failed \((verification-failed|storage-copy-failed)(?:; R2 (list|upload|download) (configuration|client-initialization|storage-access|unrecognized-output) code (400|401|403|404|408|409|412|429|500|502|503|504|(?:400|401|403|404|408|409|412|429|500|502|503|504)-(?:bad-request|invalid-request|invalid-argument|access-denied|signature-does-not-match|invalid-access-key-id|no-such-bucket|not-implemented|precondition-failed|operation-aborted|entity-too-large|request-timeout|slow-down|internal-error)(?:-(?:checksum|conditional|content-metadata))?|invalid-account-id|invalid-bucket-name|missing-credentials|invalid-jurisdiction|invalid-prefix|invalid-action|invalid-object-name|invalid-list-arguments|runtime-type-error|runtime-reference-error|runtime-error|client-initialization-error|configuration-or-authentication|unclassified-output)(?:; R2 request reference ([A-Za-z0-9-]{16,64}))?(?:; R2 message ([A-Za-z0-9 .,;:()/_-]{1,160}))?)?\); retrying in 300 seconds\. Previous remote generations retained\.$/.exec(line);
        if (match) {
          logger.error({
            failureStage: match[1],
            ...(match[2] ? {
              r2Operation: match[2],
              r2Phase: match[3],
              r2Code: match[4],
              ...(match[5] ? { r2RequestId: match[5] } : {}),
              ...(match[6] ? { r2Message: match[6] } : {}),
            } : {}),
          }, "Scanner backup failed; retrying with previous verified generations retained.");
        } else {
          logger.error("Scanner backup failed; check backup configuration, store and R2 access. Retrying automatically.");
        }
      }
    });
    child.on("error", () => logger.error("Could not start scanner backup scheduler"));
    child.on("close", () => {
      if (!stopped) {
        logger.error("Backup scheduler exited; retrying in one minute");
        timer = setTimeout(launch, 60_000);
        timer.unref();
      }
    });
  };
  if (schedulerEnabled) {
    launch();
  } else {
    logger.warn("Scanner backup scheduler paused by configuration; existing backup health is unchanged.");
  }
  const stop = () => {
    stopped = true;
    if (timer) clearTimeout(timer);
    child?.kill("SIGTERM");
    recoveryExportChild?.kill("SIGTERM");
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
