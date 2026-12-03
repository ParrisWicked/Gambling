import { PageHead } from "@/components/shell";
import { ManualScan } from "@/components/manual-scan";

export default function ScanPage() {
  return (
    <>
      <PageHead kicker="Owner action" title="Controlled scan" sub="Review saved status and budget before requesting a single paid scan. This page never runs a scan automatically." />
      <ManualScan />
      <p className="mt-4 max-w-2xl border-l-2 border-accent/50 pl-4 text-xs leading-relaxed text-muted-foreground">
        A scan is an observation request, not a wager. Saved odds and comparisons still require independent verification at their source.
      </p>
    </>
  );
}
