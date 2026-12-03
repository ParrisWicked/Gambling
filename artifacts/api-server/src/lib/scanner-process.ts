import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { resolve } from "node:path";
import { existsSync } from "node:fs";

export const scannerProject = [
  resolve(process.cwd(), "parlay-nj-arb-scanner"),
  resolve(process.cwd(), "../../parlay-nj-arb-scanner"),
].find((candidate) => existsSync(resolve(candidate, "src/dashboard_data.py")));

const execute = promisify(execFile);
export async function manualScanCommand(action: "status" | "start", requestId?: string) {
  if (!scannerProject) throw new Error("Scanner project unavailable");
  const { stdout } = await execute("python", [
    "-m", "src.manual_scan", action, ...(requestId ? ["--request-id", requestId] : []),
  ], { cwd: scannerProject, timeout: 10000, maxBuffer: 1024 * 1024 });
  return JSON.parse(stdout) as { code: number; data: unknown };
}
