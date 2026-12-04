import { build } from "esbuild";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";

const dir = await mkdtemp(join(tmpdir(), "manual-scan-tests-"));
try {
  const outfile = join(dir, "test.cjs");
  await build({
    stdin: {
        contents: `import "./tests/manual-scan.test.ts"; import "./tests/hedges.test.ts"; import "./tests/comparison-export.test.ts"; import "./tests/positions-tax-export.test.ts"; import "./tests/backup-health.test.ts"; import "./tests/ledger.test.ts"; import "./tests/promotions.test.ts"; import "./tests/promotions-route.test.ts"; import "./tests/backup-storage.test.ts"; import "./tests/backup-storage-legacy.test.ts";`,
      resolveDir: process.cwd(), sourcefile: "offline-tests.ts",
    }, bundle: true, platform: "node",
    format: "cjs", outfile, logLevel: "warning",
  });
  const result = spawnSync(process.execPath, ["--test", outfile], { stdio: "inherit" });
  process.exitCode = result.status ?? 1;
} finally {
  await rm(dir, { recursive: true, force: true });
}
