import { Router, type IRouter } from "express";
import { GetManualScanResponse, StartManualScanBody } from "@workspace/api-zod";
import { requireScannerAccess } from "../middlewares/scanner-access";
import { manualScanCommand } from "../lib/scanner-process";
import { getClerkProxyHost } from "../middlewares/clerkProxyMiddleware";

type Command = typeof manualScanCommand;

// Dependency injection is for offline tests, not an HTTP-accessible bypass.
export function createManualScanRouter(command: Command = manualScanCommand): IRouter {
  const router = Router();
  router.use("/scanner/manual-scan", (_req, res, next) => {
    res.setHeader("Cache-Control", "no-store");
    next();
  });
  router.get("/scanner/manual-scan", async (req, res): Promise<void> => {
    if (!res.locals.scannerPrincipal?.subject || res.locals.scannerPrincipal.mayScan !== true) {
      res.json(GetManualScanResponse.parse({
        authorized: false,
        message: res.locals.scannerPrincipal?.subject
          ? "This account is not the verified scanner owner. Paid scans are locked."
          : "Sign in with the verified owner account to run a paid scan.",
        cooldownSeconds: 900, dailyLimit: 3, attemptsRemaining: 0, nextAllowedAt: null, job: null,
        credits: null, budget: null,
      }));
      return;
    }
    try {
      const result = await command("status");
      res.json(GetManualScanResponse.parse(result.data));
    } catch {
      req.log?.error("Manual scan status unavailable");
      res.status(503).json({ error: "Scan status is unavailable. No scan was started." });
    }
  });
  router.post("/scanner/manual-scan", requireScannerAccess, async (req, res): Promise<void> => {
    // A non-simple header plus same-origin checks prevent cookie-authenticated
    // cross-site forms/fetches from triggering spending. No GET starts scans.
    const origin = req.get("origin");
    let sameOrigin = true;
    try {
      if (origin) sameOrigin = new URL(origin).host === getClerkProxyHost(req);
    } catch { sameOrigin = false; }
    if (req.get("X-Scanner-Intent") !== "manual-scan" || !sameOrigin ||
        (req.get("sec-fetch-site") && req.get("sec-fetch-site") !== "same-origin")) {
      res.status(403).json({ error: "A same-origin manual scan confirmation is required." });
      return;
    }
    const parsed = StartManualScanBody.strict().safeParse(req.body);
    if (!parsed.success || parsed.data.confirmCredits !== true) {
      res.status(400).json({ error: "Confirm paid credit use and provide a UUID request ID." });
      return;
    }
    try {
      const result = await command("start", parsed.data.requestId);
      if (result.code === 202) {
        res.status(202).json(GetManualScanResponse.parse(result.data));
      } else if ([409, 429, 503].includes(result.code)) {
        if (!result.data || typeof result.data !== "object" ||
            !("error" in result.data) || typeof result.data.error !== "string") {
          throw new Error("Unexpected controller error");
        }
        res.status(result.code).json({ error: result.data.error });
      } else {
        throw new Error("Unexpected controller status");
      }
    } catch {
      req.log?.error("Manual scan submission failed");
      res.status(503).json({ error: "Could not confirm scan submission. Refresh status before retrying; credits may have been consumed." });
    }
  });
  return router;
}

export default createManualScanRouter();
