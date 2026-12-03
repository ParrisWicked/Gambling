import { useMutation } from "@tanstack/react-query";

export const requests: { data: Record<string, unknown>; resolve: (review: unknown) => void }[] = [];
export const getGetScannerDashboardQueryKey = () => ["/api/scanner/dashboard"];
export const getGetComparisonSheetQueryKey = () => ["/api/scanner/sheet"];
export const useSaveSettlementReview = () => useMutation({
  mutationFn: ({ data }: { data: Record<string, unknown> }) =>
    new Promise<unknown>(resolve => requests.push({ data, resolve })),
});
export const useCalculateScannerHedge = () => useMutation({
  mutationFn: async () => { throw new Error("Calculation not requested by this regression fixture"); },
});
