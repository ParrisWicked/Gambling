import { build } from "esbuild";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { join, resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";

// Keep temporary compiled tests near package dependencies for ESM resolution.
await mkdir("node_modules/.cache", { recursive: true });
const dir = await mkdtemp(resolve("node_modules/.cache/settlement-tests-"));
try {
  async function compileTest(entry, output, { authFixtures = false, baseUrl = "/" } = {}) {
    await build({
      entryPoints: [entry], bundle: true,
      platform: "node", format: "esm", packages: "external", outfile: output,
      jsx: "automatic",
      define: {
        "import.meta.env": JSON.stringify({
          BASE_URL: baseUrl, VITE_CLERK_PUBLISHABLE_KEY: "pk_test_offline_fixture",
          VITE_CLERK_PROXY_URL: "https://clerk-proxy.test.invalid",
        }),
      },
      plugins: [{
        name: "offline-hook-fixtures",
        setup(build) {
          build.onResolve({ filter: /^@workspace\/api-client-react$/ }, () => ({
            path: resolve(authFixtures ? "tests/clerk-session-fixture.ts" : "tests/review-hook-fixture.ts"),
          }));
          build.onResolve({ filter: /^@clerk\/react(?:\/internal)?$/ }, () => ({
            path: resolve("tests/clerk-session-fixture.ts"),
          }));
          build.onResolve({ filter: /^@clerk\/themes$/ }, () => ({
            path: resolve("tests/clerk-session-fixture.ts"),
          }));
          build.onResolve({ filter: /^@\/lib\/scanner$/ }, () => ({
            path: resolve("tests/scanner-fixture.ts"),
          }));
          build.onResolve({ filter: /^@\/pages\// }, () => ({
            path: resolve("tests/route-page-fixture.tsx"),
          }));
          build.onResolve({ filter: /^@\/components\/(shell|error-boundary|ui\/toaster|ui\/tooltip)$/ }, () => ({
            path: resolve("tests/route-page-fixture.tsx"),
          }));
          build.onResolve({ filter: /^@\// }, args => {
            const base = resolve("src", args.path.slice(2));
            return { path: base + (existsSync(base + ".tsx") ? ".tsx" : ".ts") };
          });
        },
      }],
      logLevel: "warning",
    });
  }
  const settlementOutput = join(dir, "settlement-drafts.test.mjs");
  const authOutput = join(dir, "auth-session.test.mjs");
  const rootRouteOutput = join(dir, "auth-routes-root.test.mjs");
  const nestedRouteOutput = join(dir, "auth-routes-nested.test.mjs");
  await compileTest("tests/settlement-drafts.test.tsx", settlementOutput);
  await compileTest("tests/auth-session.test.tsx", authOutput, { authFixtures: true });
  await compileTest("tests/auth-routes.test.tsx", rootRouteOutput, { authFixtures: true });
  await compileTest("tests/auth-routes.test.tsx", nestedRouteOutput, {
    authFixtures: true,
    baseUrl: "/parlay/",
  });
  const result = spawnSync(process.execPath, [
    "--test",
    settlementOutput,
    authOutput,
    rootRouteOutput,
    nestedRouteOutput,
  ], { stdio: "inherit" });
  process.exitCode = result.status ?? 1;
} finally {
  await rm(dir, { recursive: true, force: true });
}
