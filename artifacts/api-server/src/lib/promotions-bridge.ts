import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { resolve } from "node:path";

const project = [
  resolve(process.cwd(), "parlay-nj-arb-scanner"),
  resolve(process.cwd(), "../../parlay-nj-arb-scanner"),
].find((candidate) => existsSync(resolve(candidate, "src/promotions.py")));

export class PromotionBridgeError extends Error {
  readonly status: number;
  constructor(message: string, status = 503) {
    super(message);
    this.status = status;
  }
}

export function promotionsBridge(
  action: string,
  args: Record<string, string | number | boolean | undefined> = {},
  data?: unknown,
): Promise<unknown> {
  if (!project) return Promise.reject(new PromotionBridgeError("Promotion store is unavailable."));
  const argv = ["-m", "src.promotions", action];
  for (const [key, value] of Object.entries(args)) {
    if (value !== undefined) argv.push(`--${key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)}`, String(value));
  }
  return new Promise((accept, reject) => {
    const child = execFile("python", argv, {
      cwd: project,
      timeout: 30000,
      maxBuffer: 1024 * 1024,
    }, (error, stdout) => {
      let response: unknown;
      try {
        response = JSON.parse(stdout);
      } catch {
        reject(new PromotionBridgeError("Promotion store returned an invalid response."));
        return;
      }
      if (error) {
        const parsed = response as { error?: unknown };
        const message = typeof parsed.error === "string" && parsed.error.length <= 600
          ? parsed.error : "Promotion store is unavailable.";
        const code = (error as { code?: number }).code;
        const status = code === 2 ? 400 :
          typeof code === "number" && code >= 400 && code <= 599 ? code : 503;
        reject(new PromotionBridgeError(message, status));
        return;
      }
      accept(response);
    });
    child.stdin?.on("error", () => { /* The process callback owns error handling. */ });
    child.stdin?.end(data === undefined ? "" : JSON.stringify(data));
  });
}
