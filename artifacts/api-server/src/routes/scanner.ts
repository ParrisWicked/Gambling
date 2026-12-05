import { Router, type IRouter } from "express";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { resolve } from "node:path";
import { existsSync } from "node:fs";
import { GetScannerDashboardResponse, CalculateScannerHedgeBody, CalculateScannerHedgeResponse, GetBackupHealthResponse, SaveSettlementReviewBody, SaveSettlementReviewResponse, GetSettlementReviewHistoryResponse } from "@workspace/api-zod";
import { requireScannerAccess } from "../middlewares/scanner-access";

const router: IRouter = Router();
const execute = promisify(execFile);
const project = [
  resolve(process.cwd(), "parlay-nj-arb-scanner"),
  resolve(process.cwd(), "../../parlay-nj-arb-scanner"),
].find((candidate) => existsSync(resolve(candidate, "src/dashboard_data.py")));

// Coalesce concurrent readers without caching completed snapshots. This GET cannot initiate
// paid scans, mutate data, expose secrets, or deliver a Discord message.
let pending: Promise<unknown> | undefined;
async function snapshot(): Promise<unknown> {
  if (!project) throw new Error("Scanner project is unavailable");
  if (!pending) {
    pending = execute("python", ["-m", "src.dashboard_data"], {
      cwd: project,
      timeout: 10000,
      // Comparison evidence is independently bounded to 8 MiB by Python.
      // Leave room for the pre-existing opportunity/scanner projections.
      maxBuffer: 16 * 1024 * 1024,
    }).then(({ stdout }) => {
      const data = GetScannerDashboardResponse.parse(JSON.parse(stdout));
      return data;
    }).finally(() => { pending = undefined; });
  }
  return pending;
}

router.get("/scanner/dashboard", requireScannerAccess, async (req, res): Promise<void> => {
  res.setHeader("Cache-Control", "no-store");
  try {
    res.json(await snapshot());
  } catch {
    req.log.error("Unable to read scanner dashboard data");
    res.status(503).json({
      error: "Saved scanner data is unavailable. Run the updated scanner once, then refresh.",
    });
  }
});

// Independent of the dashboard snapshot: lost/corrupt stores must not hide backup warnings.
router.get("/scanner/backup-health", requireScannerAccess, async (req, res): Promise<void> => {
  res.setHeader("Cache-Control", "no-store");
  try {
    if (!project) throw new Error("Scanner unavailable");
    const { stdout } = await execute("python", ["-m", "src.store_backup", "health"], {
      cwd: project, timeout: 10000, maxBuffer: 16 * 1024,
    });
    res.json(GetBackupHealthResponse.parse(JSON.parse(stdout)));
  } catch {
    req.log.error("Unable to read scanner backup health");
    res.status(503).json({ error: "Backup health is unavailable. No backup, restore or scan was requested." });
  }
});

router.post("/scanner/hedges/calculate", requireScannerAccess, async (req, res): Promise<void> => {
  res.setHeader("Cache-Control", "no-store");
  const parsed = CalculateScannerHedgeBody.safeParse(req.body);
  if (!parsed.success || !Number.isSafeInteger(parsed.data.comparisonId) || parsed.data.sportsbookOdds === 0 ||
      Math.abs(parsed.data.sportsbookStake * 100 - Math.round(parsed.data.sportsbookStake * 100)) > 1e-7) {
    res.status(400).json({ error: "Choose a saved comparison and a stake from $0.01 to $100,000 with at most two decimals." });
    return;
  }
  try {
    if (!project) throw new Error("Scanner unavailable");
    const args = [
      "-m", "src.cross_platform_data", "--comparison-id", String(parsed.data.comparisonId),
      "--stake", String(parsed.data.sportsbookStake), "--odds", String(parsed.data.sportsbookOdds),
    ];
    if (parsed.data.requestedContracts !== undefined) args.push("--contracts", String(parsed.data.requestedContracts));
    const { stdout } = await execute("python", args, { cwd: project, timeout: 10000, maxBuffer: 128 * 1024 });
    res.json(CalculateScannerHedgeResponse.parse(JSON.parse(stdout)));
  } catch (error) {
    if ((error as { code?: number }).code === 2) {
      res.status(400).json({ error: "Saved comparison is unavailable or the stake is invalid. Refresh saved data and try again." });
      return;
    }
    req.log.error("Unable to calculate saved-snapshot hedge");
    res.status(503).json({ error: "Hedge calculator is unavailable. No scan or trade was attempted." });
  }
});

router.post("/scanner/hedges/review", requireScannerAccess, async (req, res): Promise<void> => {
  const parsed = SaveSettlementReviewBody.safeParse(req.body);
  if (!parsed.success || !Number.isSafeInteger(parsed.data.comparisonId) ||
      JSON.stringify(parsed.data).length > 60000) {
    res.status(400).json({ error: "Complete the settlement checklist within the evidence limits." });
    return;
  }
  try {
    if (!project) throw new Error("Scanner unavailable");
    // Evidence travels on stdin, not a shell command or command-line argument.
    const stdout = await new Promise<string>((accept, reject) => {
      const child = execFile("python", ["-m", "src.settlement_review", "--reviewer",
        res.locals.scannerPrincipal.subject], {
        cwd: project, timeout: 10000, maxBuffer: 256 * 1024,
      }, (error, output) => error ? reject(error) : accept(output));
      child.stdin?.on("error", () => { /* Process failure is handled by callback. */ });
      child.stdin?.end(JSON.stringify(parsed.data));
    });
    res.json(SaveSettlementReviewResponse.parse(JSON.parse(stdout)));
  } catch (error) {
    if ((error as { code?: number }).code === 2) {
      res.status(400).json({ error: "Evidence is incomplete or changed. Reload and review every rule." });
      return;
    }
    req.log.error("Unable to save settlement review");
    res.status(503).json({ error: "Settlement review could not be saved. No scan or trade was attempted." });
  }
});

router.get("/scanner/hedges/:comparisonId/review-history", requireScannerAccess, async (req, res): Promise<void> => {
  res.setHeader("Cache-Control", "no-store");
  const comparisonId = Number(req.params.comparisonId);
  if (!Number.isSafeInteger(comparisonId) || comparisonId < 1 ||
      String(comparisonId) !== req.params.comparisonId) {
    res.status(400).json({ error: "Choose a valid saved comparison." });
    return;
  }
  try {
    if (!project) throw new Error("Scanner unavailable");
    const { stdout } = await execute("python", [
      "-m", "src.settlement_review", "--history-for", String(comparisonId),
    ], { cwd: project, timeout: 10000, maxBuffer: 1024 * 1024 });
    res.json(GetSettlementReviewHistoryResponse.parse(JSON.parse(stdout)));
  } catch (error) {
    if ((error as { code?: number }).code === 2) {
      res.status(404).json({ error: "Saved comparison not found." });
      return;
    }
    req.log.error("Unable to read settlement review history");
    res.status(503).json({ error: "Review history is unavailable. No scan or trade was attempted." });
  }
});

export default router;
