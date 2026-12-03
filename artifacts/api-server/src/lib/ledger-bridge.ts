import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { resolve } from "node:path";

const project = [
  resolve(process.cwd(), "parlay-nj-arb-scanner"),
  resolve(process.cwd(), "../../parlay-nj-arb-scanner"),
].find(p => existsSync(resolve(p, "src/ledger_data.py")));

export class LedgerValidationError extends Error {}

export function ledgerBridge(action: "snapshot" | "command" | "report", data?: unknown, actor?: string): Promise<unknown> {
  if (!project) return Promise.reject(new Error("Ledger unavailable"));
  return new Promise((accept, reject) => {
    const args = ["-m", "src.ledger_data", action];
    if (actor) args.push("--actor", actor);
    const child = execFile("python", args, { cwd: project, timeout: 30000, maxBuffer: 32 * 1024 * 1024 },
      (error, stdout) => {
        if (error) {
          if ((error as { code?: number }).code === 2) {
            try {
              const parsed = JSON.parse(stdout);
              if (typeof parsed.error === "string" && parsed.error.length <= 500) {
                reject(new LedgerValidationError(parsed.error));
                return;
              }
            } catch { /* Storage/process errors remain sanitized. */ }
          }
          reject(new Error("Ledger store unavailable"));
          return;
        }
        try { accept(JSON.parse(stdout)); } catch { reject(new Error("Invalid ledger response")); }
      });
    child.stdin?.on("error", () => { /* execFile callback handles failure. */ });
    child.stdin?.end(data === undefined ? "" : JSON.stringify(data));
  });
}
