import { Router, type IRouter } from "express";
import healthRouter from "./health";
import scannerRouter from "./scanner";
import manualScanRouter from "./manual-scan";
import comparisonSheetRouter from "./comparison-sheet";
import ledgerRouter from "./ledger";

const router: IRouter = Router();

router.use(healthRouter);
router.use(scannerRouter);
router.use(manualScanRouter);
router.use(comparisonSheetRouter);
router.use(ledgerRouter);

export default router;
