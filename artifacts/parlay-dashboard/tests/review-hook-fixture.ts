import { useMutation } from "@tanstack/react-query";

export const requests: { data: Record<string, unknown>; resolve: (review: unknown) => void }[] = [];
export let reviewHistoryData: Record<number, {
  comparisonId: number;
  currentEvidenceVersion: string;
  history: unknown[];
}> = {};
export const setReviewHistoryData = (data: typeof reviewHistoryData) => { reviewHistoryData = data; };
export const getGetScannerDashboardQueryKey = () => ["/api/scanner/dashboard"];
export const getGetComparisonSheetQueryKey = () => ["/api/scanner/sheet"];
export const getGetSettlementReviewHistoryQueryKey = (id: number) => [`/api/scanner/hedges/${id}/review-history`];
export const useGetSettlementReviewHistory = (id: number) => ({
  data: reviewHistoryData[id],
  isLoading: false,
  isError: false,
  refetch: async () => ({ data: reviewHistoryData[id] }),
});
export const useSaveSettlementReview = () => useMutation({
  mutationFn: ({ data }: { data: Record<string, unknown> }) =>
    new Promise<unknown>(resolve => requests.push({ data, resolve })),
});
export const useCalculateScannerHedge = () => useMutation({
  mutationFn: async () => { throw new Error("Calculation not requested by this regression fixture"); },
});
