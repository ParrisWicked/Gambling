import { Router, type IRouter } from "express";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { resolve } from "node:path";
import { existsSync } from "node:fs";
import { GetScannerDashboardResponse } from "@workspace/api-zod";

const router: IRouter = Router();
const execute = promisify(execFile);
const project = [
  resolve(process.cwd(), "parlay-nj-arb-scanner"),
  resolve(process.cwd(), "../../parlay-nj-arb-scanner"),
].find((candidate) => existsSync(resolve(candidate, "src/dashboard_data.py")));

// Coalesce concurrent readers, and cache only briefly. No endpoint can initiate
// paid scans, mutate data, expose secrets, or deliver a Discord message.
let cached: { at: number; data: unknown } | undefined;
let pending: Promise<unknown> | undefined;
async function snapshot(): Promise<unknown> {
  if (cached && Date.now() - cached.at < 3000) return cached.data;
  if (!project) throw new Error("Scanner project is unavailable");
  if (!pending) {
    pending = execute("python", ["-m", "src.dashboard_data"], {
      cwd: project,
      timeout: 10000,
      maxBuffer: 4 * 1024 * 1024,
    }).then(({ stdout }) => {
      const data = GetScannerDashboardResponse.parse(JSON.parse(stdout));
      cached = { at: Date.now(), data };
      return data;
    }).finally(() => { pending = undefined; });
  }
  return pending;
}

router.get("/scanner/dashboard", async (req, res): Promise<void> => {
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

export default router;
