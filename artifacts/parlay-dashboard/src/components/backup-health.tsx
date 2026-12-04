import { useGetBackupHealth } from "@workspace/api-client-react";

const LABELS = {
  healthy: "Verified",
  missing: "Missing",
  stale: "Overdue",
  "verification-failed": "Verification failed",
  "storage-copy-failed": "Storage copy failed",
  unavailable: "Unavailable",
};

function date(value: string | null) {
  return value ? new Date(value).toLocaleString() : "Not recorded";
}

/** A separate read-only query so scanner data failures cannot conceal this warning. */
export function BackupHealthNotice() {
  const query = useGetBackupHealth({ query: { refetchInterval: 30000, retry: false } });
  const data = query.data;
  // Never show a cached green status after a failed refresh.
  const failed = query.isError;
  const healthy = !failed && data?.state === "healthy";
  const offsiteCopy = data?.offsiteCopy;
  const offsiteNeedsAttention = offsiteCopy?.state === "missing" ||
    offsiteCopy?.state === "stale" || offsiteCopy?.state === "unavailable";
  return (
    <section aria-label="Backup health" data-testid="backup-health"
      role={healthy || query.isLoading ? "status" : "alert"}
      className={`mb-5 rounded-md border p-3 text-sm ${healthy ? "text-muted-foreground" : "border-amber-500/50 text-amber-700 dark:text-amber-400"}`}>
      <h2 className="font-semibold">Backup health · {failed ? "Unavailable" : data ? LABELS[data.state] : "Checking…"}</h2>
      <p className="mt-1">{failed
        ? "Backup health could not be refreshed. The last known status is not current."
        : data?.message ?? "Reading saved backup metadata only."}</p>
      {data && <dl className="mt-2 grid gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
        <div><dt className="inline font-semibold">Last verified: </dt><dd className="inline">{date(data.lastVerifiedAt)}</dd></div>
        <div><dt className="inline font-semibold">Snapshot created: </dt><dd className="inline">{date(data.snapshotCreatedAt)}</dd></div>
        <div><dt className="inline font-semibold">Expected interval: </dt><dd className="inline">{data.expectedIntervalSeconds === null ? "Invalid configuration" : `${data.expectedIntervalSeconds / 60} minutes`} · {data.graceSeconds / 60}-minute grace</dd></div>
        <div><dt className="inline font-semibold">Next expected: </dt><dd className="inline">{date(data.nextExpectedAt)}</dd></div>
        <div><dt className="inline font-semibold">Last attempt: </dt><dd className="inline">{date(data.lastAttemptAt)}</dd></div>
        <div><dt className="inline font-semibold">Status checked: </dt><dd className="inline">{date(data.checkedAt)}{failed ? " (previous check)" : ""}</dd></div>
      </dl>}
      {data?.overdue && data.state !== "stale" && <p className="mt-1 font-semibold">The previous successful backup is also overdue.</p>}
      {!healthy && !query.isLoading && <p className="mt-2 text-xs">Check the API backup scheduler and private storage access. Follow BACKUPS.md to create and verify a new off-machine backup; never initialize a replacement store.</p>}
      <p className="mt-2 text-xs">No odds requests or API credits. This reports the last backup verification, not a live storage check.</p>
      {offsiteCopy && <div
        aria-label="Off-site recovery copy"
        data-testid="offsite-copy-health"
        role={offsiteNeedsAttention ? "alert" : "status"}
        className={`mt-3 rounded border p-2 ${offsiteNeedsAttention ? "border-amber-500/50 text-amber-700 dark:text-amber-400" : "text-muted-foreground"}`}
      >
        <h3 className="font-semibold">Off-site recovery copy · {
          offsiteCopy.state === "missing" ? "No off-site copy" :
          offsiteCopy.state === "stale" ? "Overdue" :
          offsiteCopy.state === "unavailable" ? "Unavailable" : "Verified"
        }</h3>
        <p className="mt-1">{offsiteCopy.message}</p>
        {offsiteCopy.verifiedOn && <p className="mt-1 text-xs">
          Verified {offsiteCopy.verifiedOn} for snapshot {offsiteCopy.snapshotDate}
        </p>}
      </div>}
      {failed && <button type="button" className="mt-2 text-xs font-semibold underline"
        onClick={() => void query.refetch()}>Check backup health again</button>}
    </section>
  );
}
