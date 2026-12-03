import { Router, type IRouter, type Request, type Response } from "express";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { resolve } from "node:path";
import { existsSync } from "node:fs";
import { GetComparisonSheetQueryParams, GetComparisonSheetResponse } from "@workspace/api-zod";
import { requireScannerAccess } from "../middlewares/scanner-access";
import { comparisonCsv, comparisonWorkbook } from "../lib/comparison-export";

const router: IRouter = Router();
const execute = promisify(execFile);
const project = [
  resolve(process.cwd(), "parlay-nj-arb-scanner"),
  resolve(process.cwd(), "../../parlay-nj-arb-scanner"),
].find(p => existsSync(resolve(p, "src/comparison_sheet.py")));
// One expensive read/export at a time per API process. No persisted files.
let busy = false;

async function serve(req: Request, res: Response, format: "json" | "xlsx" | "csv"): Promise<void> {
  res.setHeader("Cache-Control", "no-store");
  const eventId = req.query.eventId;
  const params = GetComparisonSheetQueryParams.safeParse(req.query);
  if (!params.success || (eventId !== undefined &&
      (typeof eventId !== "string" || !eventId.trim() || eventId.length > 200))) {
    res.status(400).json({ error: "eventId must be a single nonempty value of at most 200 characters." });
    return;
  }
  if (busy) {
    res.status(503).json({ error: "Another sheet export is running. Retry shortly." });
    return;
  }
  busy = true;
  try {
    if (!project) throw new Error("Scanner unavailable");
    const args = ["-m", "src.comparison_sheet"];
    if (params.data?.eventId) args.push("--event-id", params.data.eventId);
    const { stdout } = await execute("python", args, { cwd: project, timeout: 15000, maxBuffer: 24 * 1024 * 1024 });
    const data = GetComparisonSheetResponse.parse(JSON.parse(stdout));
    if (format === "json") {
      res.json(data);
      return;
    }
    const name = `nj_arb_kalshi_comparison_${data.generatedAt.slice(0, 10)}.${format}`;
    res.setHeader("Content-Disposition", `attachment; filename="${name}"`);
    res.setHeader("X-Content-Type-Options", "nosniff");
    if (format === "csv") {
      res.type("text/csv; charset=utf-8").send(comparisonCsv(data));
    } else {
      res.type("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        .send(await comparisonWorkbook(data));
    }
  } catch {
    req.log?.error("Unable to read/export saved comparison sheet");
    res.removeHeader("Content-Disposition");
    res.status(503).type("application/json").json({ error: "Saved sheet is unavailable or too large. Try a selected event; migrate an older store offline if needed. No scan was attempted." });
  } finally {
    busy = false;
  }
}

router.get("/scanner/sheet", requireScannerAccess, (req, res) => serve(req, res, "json"));
router.get("/export/comparison.xlsx", requireScannerAccess, (req, res) => serve(req, res, "xlsx"));
router.get("/export/comparison.csv", requireScannerAccess, (req, res) => serve(req, res, "csv"));
export default router;
