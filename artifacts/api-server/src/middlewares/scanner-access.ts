import type { RequestHandler } from "express";

/**
 * Access-control integration point. Only verified server-side authentication
 * middleware may set this local; never populate it from headers or request data.
 * scanner-identity grants this only after Clerk verifies a session and the
 * canonical verified primary email matches the configured owner.
 */
export interface ScannerPrincipal {
  subject: string;
  mayScan: boolean;
}

export const requireScannerAccess: RequestHandler = (_req, res, next) => {
  const principal = res.locals.scannerPrincipal as ScannerPrincipal | undefined;
  if (!principal?.subject) {
    res.status(401).json({ error: "Sign in to access the private scanner." });
    return;
  }
  if (principal.mayScan !== true) {
    res.status(403).json({ error: "Your account does not have permission to spend scanner credits." });
    return;
  }
  next();
};
