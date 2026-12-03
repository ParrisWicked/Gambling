import { Router, type IRouter } from "express";
import healthRouter from "./health";
import scannerRouter from "./scanner";
import manualScanRouter from "./manual-scan";
import comparisonSheetRouter from "./comparison-sheet";
import ledgerRouter from "./ledger";
import promotionsRouter from "./promotions";

const router: IRouter = Router();

router.use(healthRouter);
router.use(scannerRouter);
router.use(manualScanRouter);
router.use(comparisonSheetRouter);
router.use(ledgerRouter);
router.use(promotionsRouter);

export default router;
