import { Router, type IRouter } from "express";
import healthRouter from "./health";
import scannerRouter from "./scanner";
import manualScanRouter from "./manual-scan";

const router: IRouter = Router();

router.use(healthRouter);
router.use(scannerRouter);
router.use(manualScanRouter);

export default router;
