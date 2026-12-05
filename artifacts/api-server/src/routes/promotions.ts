import { Router, type IRouter, type Request, type Response } from "express";
import {
  GetPromotionsResponse,
  CreatePromotionBody,
  CreatePromotionResponse,
  UpdatePromotionBody,
  UpdatePromotionResponse,
  ExtractPromotionBody,
  ExtractPromotionResponse,
  ReviewPromotionBody,
  ReviewPromotionResponse,
  CalculatePromotionBody,
  CalculatePromotionResponse,
} from "@workspace/api-zod";
import { requireScannerAccess } from "../middlewares/scanner-access";
import { getClerkProxyHost } from "../middlewares/clerkProxyMiddleware";
import { PromotionBridgeError, promotionsBridge } from "../lib/promotions-bridge";
import { buildPromotionAuditCsv } from "../lib/promotion-audit-export";
import {
  extractPromotionTerms,
  geminiPromotionsConfigured,
  GEMINI_OUTPUT_TOKEN_LIMIT,
} from "../lib/gemini-promotions";

const router: IRouter = Router();
const MAX_REQUEST_BYTES = 64_000;
const OWNER = (res: Response) =>
  (res.locals.scannerPrincipal as { subject: string }).subject;
const PROMOTION_ID = (req: Request) =>
  Array.isArray(req.params.promotionId) ? req.params.promotionId[0] : req.params.promotionId;

function bridgeError(error: unknown): { status: number; message: string } {
  if (error instanceof PromotionBridgeError) return { status: error.status, message: error.message };
  return { status: 503, message: "Promotion service is unavailable. No wager or ledger entry was made." };
}

router.get("/scanner/promotions", requireScannerAccess, async (req, res): Promise<void> => {
  try {
    res.json(GetPromotionsResponse.parse(await promotionsBridge("list", { owner: OWNER(res) })));
  } catch (error) {
    const failure = bridgeError(error);
    req.log.error("Unable to read owner promotion drafts");
    res.status(failure.status).json({ error: failure.message });
  }
});

router.get("/scanner/promotions/:promotionId/export", requireScannerAccess, async (req, res): Promise<void> => {
  try {
    const packet = await promotionsBridge("export", {
      owner: OWNER(res), promotionId: PROMOTION_ID(req),
    });
    const csv = buildPromotionAuditCsv(packet as Parameters<typeof buildPromotionAuditCsv>[0]);
    const id = PROMOTION_ID(req).replace(/[^a-zA-Z0-9-]/g, "-");
    res.setHeader("Content-Type", "text/csv; charset=utf-8");
    res.setHeader("Content-Disposition", `attachment; filename="promotion-audit-${id}.csv"`);
    res.setHeader("Cache-Control", "private, no-store");
    res.send(csv);
  } catch (error) {
    const failure = bridgeError(error);
    const status = failure.message === "Promotion draft was not found." ? 404 : failure.status;
    res.status(status).json({ error: failure.message });
  }
});

router.post("/scanner/promotions", requireScannerAccess, async (req, res): Promise<void> => {
  const parsed = CreatePromotionBody.safeParse(req.body);
  if (!parsed.success || Buffer.byteLength(JSON.stringify(parsed.data ?? {})) > MAX_REQUEST_BYTES) {
    res.status(400).json({ error: "Paste original promotion terms within the 20,000-character evidence limit." });
    return;
  }
  try {
    const promotion = await promotionsBridge(
      "create", { owner: OWNER(res) }, parsed.data,
    );
    res.status(201).json(CreatePromotionResponse.parse(promotion));
  } catch (error) {
    const failure = bridgeError(error);
    res.status(failure.status).json({ error: failure.message });
  }
});

router.patch("/scanner/promotions/:promotionId", requireScannerAccess, async (req, res): Promise<void> => {
  const parsed = UpdatePromotionBody.safeParse(req.body);
  if (!parsed.success || Buffer.byteLength(JSON.stringify(parsed.data ?? {})) > MAX_REQUEST_BYTES) {
    res.status(400).json({ error: "Provide a complete draft revision with source-matched evidence." });
    return;
  }
  try {
    const promotion = await promotionsBridge("save", {
      owner: OWNER(res), promotionId: PROMOTION_ID(req),
      version: parsed.data.version,
    }, { sourceText: parsed.data.sourceText, payload: parsed.data.payload });
    res.json(UpdatePromotionResponse.parse(promotion));
  } catch (error) {
    const failure = bridgeError(error);
    res.status(failure.status).json({ error: failure.message });
  }
});

router.post("/scanner/promotions/:promotionId/extract", requireScannerAccess, async (req, res): Promise<void> => {
  const parsed = ExtractPromotionBody.safeParse(req.body);
  if (!parsed.success || parsed.data.confirmAiUse !== true) {
    res.status(400).json({ error: "Confirm the Gemini usage notice and supply a unique request ID." });
    return;
  }
  let sameOrigin = false;
  try {
    const origin = req.get("origin");
    sameOrigin = Boolean(origin && new URL(origin).host === getClerkProxyHost(req));
  } catch { /* Invalid origins fail closed. */ }
  if (req.get("X-Promotion-Intent") !== "extract-gemini" || !sameOrigin ||
      (req.get("sec-fetch-site") && req.get("sec-fetch-site") !== "same-origin")) {
    res.status(403).json({ error: "A same-origin owner confirmation is required before Gemini usage can be reserved." });
    return;
  }
  // Check readiness before creating an attempt or reserving usage. No secret is
  // returned to the client or logged.
  if (!geminiPromotionsConfigured()) {
    res.status(503).json({ error: "Gemini is unavailable. Manual structured entry remains available; no AI usage was reserved." });
    return;
  }
  let begun: { replay: boolean; state?: string; promotion?: unknown; sourceText?: string };
  try {
    begun = await promotionsBridge("begin-extraction", {
      owner: OWNER(res), promotionId: PROMOTION_ID(req),
      version: parsed.data.version, requestId: parsed.data.requestId,
    }) as typeof begun;
    if (begun.replay) {
      if (begun.state === "succeeded") {
        res.json(ExtractPromotionResponse.parse(begun.promotion));
      } else {
        res.status(409).json({ error: "That extraction request was already used. No duplicate Gemini request was sent." });
      }
      return;
    }
  } catch (error) {
    const failure = bridgeError(error);
    res.status(failure.status).json({ error: failure.message });
    return;
  }

  const sourceText = begun.sourceText ?? "";
  const promptChars = sourceText.length + 1800;
  // Reserve one input token per UTF-16 code unit as a conservative upper
  // bound for this size-limited prompt, plus the complete output allowance.
  const estimatedTokens = promptChars + GEMINI_OUTPUT_TOKEN_LIMIT;
  let reservation: { requestId: string; estimatedCostMicros: number };
  try {
    reservation = await promotionsBridge("reserve-gemini", { estimatedTokens }) as typeof reservation;
  } catch (error) {
    try {
      await promotionsBridge("finish-extraction", { requestId: parsed.data.requestId }, { payload: null });
    } catch { /* Preserve the original sanitized budget failure. */ }
    const failure = bridgeError(error);
    res.status(failure.status).json({ error: failure.message });
    return;
  }

  let modelSucceeded = false;
  let actualTokens: number | null = null;
  try {
    const extraction = await extractPromotionTerms(sourceText);
    modelSucceeded = true;
    actualTokens = extraction.totalTokens;
    const result = await promotionsBridge(
      "finish-extraction", { requestId: parsed.data.requestId },
      { payload: extraction.payload },
    ) as { promotion?: unknown };
    await promotionsBridge("settle-gemini", {
      requestId: reservation.requestId, succeeded: true, actualTokens: actualTokens ?? undefined,
    });
    if (extraction.malformedJson || !result.promotion) {
      res.status(502).json({ error: "Gemini output could not be validated against the saved source. Review the draft manually; the request remains counted." });
      return;
    }
    res.json(ExtractPromotionResponse.parse(result.promotion));
  } catch (error) {
    try {
      await promotionsBridge("finish-extraction", { requestId: parsed.data.requestId }, { payload: null });
    } catch { /* The request is already marked or remains safely in flight. */ }
    try {
      await promotionsBridge("settle-gemini", {
        requestId: reservation.requestId, succeeded: modelSucceeded,
        actualTokens: actualTokens ?? undefined,
      });
    } catch { /* An unsettled reservation stays visible to the shared budget. */ }
    req.log.warn("Gemini promotion extraction did not produce a saved draft");
    res.status(modelSucceeded ? 502 : 503).json({
      error: modelSucceeded
        ? "Gemini output could not be validated against the saved source. Review the draft manually; the request remains counted."
        : "Gemini could not complete this request. Its allowance remains counted; reconcile usage before another attempt.",
    });
  }
});

router.post("/scanner/promotions/:promotionId/review", requireScannerAccess, async (req, res): Promise<void> => {
  const parsed = ReviewPromotionBody.safeParse(req.body);
  if (!parsed.success) {
    res.status(400).json({ error: "Choose a supported review action for the current version." });
    return;
  }
  try {
    const promotion = await promotionsBridge("review", {
      owner: OWNER(res), promotionId: PROMOTION_ID(req),
      version: parsed.data.version, decision: parsed.data.decision,
    }, { reviewer: OWNER(res) });
    res.json(ReviewPromotionResponse.parse(promotion));
  } catch (error) {
    const failure = bridgeError(error);
    res.status(failure.status).json({ error: failure.message });
  }
});

router.post("/scanner/promotions/:promotionId/calculate", requireScannerAccess, async (req, res): Promise<void> => {
  const parsed = CalculatePromotionBody.safeParse(req.body);
  if (!parsed.success || Buffer.byteLength(JSON.stringify(parsed.data ?? {})) > MAX_REQUEST_BYTES) {
    res.status(400).json({ error: "Provide valid hedge inputs for the current reviewed promotion." });
    return;
  }
  try {
    const promotion = await promotionsBridge("calculate", {
      owner: OWNER(res), promotionId: PROMOTION_ID(req), version: parsed.data.version,
    }, { inputs: parsed.data.inputs });
    res.json(CalculatePromotionResponse.parse(promotion));
  } catch (error) {
    const failure = bridgeError(error);
    res.status(failure.status).json({ error: failure.message });
  }
});

export default router;
