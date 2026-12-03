import { Router, type IRouter } from "express";
import { execFile } from "node:child_process";
import { resolve } from "node:path";
import { existsSync } from "node:fs";
import { GetPositionsLedgerResponse, UpdatePositionsLedgerBody, UpdatePositionsLedgerResponse } from "@workspace/api-zod";
import { requireScannerAccess } from "../middlewares/scanner-access";
import { positionsTaxWorkbook } from "../lib/positions-tax-export";

const router: IRouter = Router();
const project = [
  resolve(process.cwd(), "parlay-nj-arb-scanner"),
  resolve(process.cwd(), "../../parlay-nj-arb-scanner"),
].find((candidate) => existsSync(resolve(candidate, "src/positions_ledger.py")));
const operations = new Set([
  "account", "position", "edit-draft", "post", "settle", "cash-entry",
  "reverse", "import-preview", "import-confirm", "export", "refresh",
]);

function invoke(operation: string, data: Record<string, unknown>): Promise<unknown> {
  return new Promise((resolveResult, reject) => {
    if (!project) return reject(new Error("Scanner project is unavailable"));
    const child = execFile("python", ["-m", "src.positions_ledger", operation], {
      cwd: project, timeout: 15000, maxBuffer: 12 * 1024 * 1024,
    }, (error, stdout) => {
      if (error) {
        const parsed = (() => {
          try { return JSON.parse(stdout) as { error?: string }; } catch { return {}; }
        })();
        if ((error as { code?: number }).code === 2 && parsed.error) {
          reject(Object.assign(new Error(parsed.error), { invalidInput: true }));
        } else reject(error);
        return;
      }
      try { resolveResult(JSON.parse(stdout)); } catch { reject(new Error("Ledger response was invalid")); }
    });
    child.stdin?.on("error", () => { /* Completion callback handles child errors. */ });
    child.stdin?.end(JSON.stringify(data));
  });
}

router.get("/scanner/ledger", requireScannerAccess, async (req, res): Promise<void> => {
  res.setHeader("Cache-Control", "no-store");
  try {
    res.json(GetPositionsLedgerResponse.parse(await invoke("snapshot", {})));
  } catch {
    req.log.error("Unable to read owner ledger");
    res.status(503).json({ error: "The positions ledger is unavailable. Migrate the scanner store offline if needed." });
  }
});

router.post("/scanner/ledger", requireScannerAccess, async (req, res): Promise<void> => {
  res.setHeader("Cache-Control", "no-store");
  const parsed = UpdatePositionsLedgerBody.safeParse(req.body);
  if (!parsed.success || !operations.has(parsed.data.operation) ||
      JSON.stringify(parsed.data.data).length > 1_100_000) {
    res.status(400).json({ error: "Ledger operation is invalid or exceeds the 1 MB limit." });
    return;
  }
  try {
    const result = parsed.data.operation === "refresh"
      ? await invoke("snapshot", {})
      : await invoke(parsed.data.operation, parsed.data.data);
    res.json(UpdatePositionsLedgerResponse.parse(result));
  } catch (error) {
    if ((error as { invalidInput?: boolean }).invalidInput) {
      res.status(400).json({ error: (error as Error).message });
      return;
    }
    req.log.error("Unable to update owner ledger");
    res.status(503).json({ error: "Ledger action could not be completed. Refresh the ledger and retry." });
  }
});

router.get("/export/positions-tax.xlsx", requireScannerAccess, async (req, res): Promise<void> => {
  res.setHeader("Cache-Control", "no-store");
  const yearText = req.query.year;
  const timezone = req.query.timezone;
  const year = typeof yearText === "string" && /^\d{4}$/.test(yearText) ? Number(yearText) : NaN;
  if (!Number.isInteger(year) || year < 2000 || year > 2100 ||
      typeof timezone !== "string" || !timezone.trim() || timezone.length > 80) {
    res.status(400).json({ error: "Select a year from 2000 through 2100 and a valid report timezone." });
    return;
  }
  try {
    const result = await invoke("export", { year, timezone });
    if (!result || typeof result !== "object" || typeof (result as { csv?: unknown }).csv !== "string") {
      throw new Error("Export data is invalid");
    }
    const workbook = await positionsTaxWorkbook((result as { csv: string }).csv, year, timezone);
    res.setHeader("Content-Disposition", `attachment; filename="positions-tax-preparation-${year}.xlsx"`);
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.type("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").send(workbook);
  } catch {
    req.log.error("Unable to create positions tax workbook");
    res.status(503).json({ error: "Tax-preparation workbook is unavailable. No scan or account connection was attempted." });
  }
});

export default router;
