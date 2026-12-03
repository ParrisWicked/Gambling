import { build } from "esbuild";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { join, resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";

// Keep temporary compiled tests near package dependencies for ESM resolution.
await mkdir("node_modules/.cache", { recursive: true });
const dir = await mkdtemp(resolve("node_modules/.cache/settlement-tests-"));
try {
  const output = join(dir, "test.mjs");
  await build({
    entryPoints: ["tests/settlement-drafts.test.tsx"], bundle: true,
    platform: "node", format: "esm", packages: "external", outfile: output,
    jsx: "automatic",
    plugins: [{
      name: "offline-hook-fixtures",
      setup(build) {
        build.onResolve({ filter: /^@workspace\/api-client-react$/ }, () => ({
          path: resolve("tests/review-hook-fixture.ts"),
        }));
        build.onResolve({ filter: /^@\/lib\/scanner$/ }, () => ({
          path: resolve("tests/scanner-fixture.ts"),
        }));
        build.onResolve({ filter: /^@\// }, args => {
          const base = resolve("src", args.path.slice(2));
          return { path: base + (existsSync(base + ".tsx") ? ".tsx" : ".ts") };
        });
      },
    }],
    logLevel: "warning",
  });
  const result = spawnSync(process.execPath, ["--test", output], { stdio: "inherit" });
  process.exitCode = result.status ?? 1;
} finally {
  await rm(dir, { recursive: true, force: true });
}
