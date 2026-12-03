import { Router, type IRouter } from "express";
import { GetLedgerResponse, CommandLedgerBody, CommandLedgerResponse, ExportLedgerQueryParams } from "@workspace/api-zod";
import { requireScannerAccess } from "../middlewares/scanner-access";
import { ledgerBridge, LedgerValidationError } from "../lib/ledger-bridge";
import { ledgerCsv, ledgerWorkbook, type LedgerReport } from "../lib/ledger-export";

const router: IRouter = Router();

router.get("/scanner/ledger", requireScannerAccess, async (req, res): Promise<void> => {
  try {
    res.json(GetLedgerResponse.parse(await ledgerBridge("snapshot")));
  } catch {
    req.log.error("Unable to read actual transaction ledger");
    res.status(503).json({ error: "Ledger unavailable. Verify the store and run its offline migration. No scan or trade was attempted." });
  }
});

router.post("/scanner/ledger", requireScannerAccess, async (req, res): Promise<void> => {
  const parsed = CommandLedgerBody.safeParse(req.body);
  if (!parsed.success || Buffer.byteLength(JSON.stringify(parsed.data)) > 100000) {
    res.status(400).json({ error: "Provide a supported ledger action, retry key and bounded object payload." });
    return;
  }
  try {
    res.json(CommandLedgerResponse.parse(await ledgerBridge("command", parsed.data, res.locals.scannerPrincipal.subject)));
  } catch (error) {
    if (error instanceof LedgerValidationError) {
      res.status(400).json({ error: error.message });
      return;
    }
    req.log.error("Unable to apply actual transaction ledger command");
    res.status(503).json({ error: "Ledger command could not be confirmed. Retry with the same key; do not create a duplicate entry." });
  }
});

router.get("/export/ledger", requireScannerAccess, async (req, res): Promise<void> => {
  const parsed = ExportLedgerQueryParams.safeParse(req.query);
  if (!parsed.success) {
    res.status(400).json({ error: "Choose an explicit year, IANA timezone and csv or xlsx format." });
    return;
  }
  try {
    const params = parsed.data;
    const report = await ledgerBridge("report", { year: params.year, timezone: params.timezone }) as LedgerReport;
    res.setHeader("Content-Disposition", `attachment; filename="actual-ledger-${params.year}.${params.format}"`);
    if (params.format === "csv") {
      res.type("text/csv; charset=utf-8").send(ledgerCsv(report));
    } else {
      res.type("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").send(await ledgerWorkbook(report));
    }
  } catch (error) {
    if (error instanceof LedgerValidationError) {
      res.status(400).json({ error: error.message });
      return;
    }
    req.log.error("Unable to export tax preparation ledger");
    res.status(503).json({ error: "Tax-preparation export unavailable. No return was prepared or filed." });
  }
});

export default router;
