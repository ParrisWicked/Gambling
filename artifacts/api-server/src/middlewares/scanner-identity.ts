import { clerkClient, getAuth } from "@clerk/express";
import type { Request, RequestHandler } from "express";

interface OwnerProfile {
  primaryEmailAddressId: string | null;
  emailAddresses: {
    id: string;
    emailAddress: string;
    verification: { status: string } | null;
  }[];
}

export function isVerifiedOwner(profile: OwnerProfile, configuredOwner: string | undefined): boolean {
  const owner = configuredOwner?.trim().toLowerCase();
  if (!owner) return false;
  return profile.emailAddresses.some((email) =>
    email.id === profile.primaryEmailAddressId &&
    email.verification?.status === "verified" &&
    email.emailAddress.trim().toLowerCase() === owner,
  );
}

/** Authenticated identity comes only from Clerk's verified server middleware.
 * Owner permission uses the canonical verified primary email, not editable
 * client metadata, email hints, forwarded headers, or first-user registration.
 * Check it fresh on every request so revocation also applies to scan POSTs.
 */
export function createScannerIdentity(
  userId: (req: Request) => string | null = (req) => getAuth(req).userId,
  profile: (id: string) => Promise<OwnerProfile> = (id) => clerkClient.users.getUser(id),
  owner: () => string | undefined = () => process.env.SCANNER_OWNER_EMAIL,
): RequestHandler {
  return async (req, res, next): Promise<void> => {
    res.setHeader("Cache-Control", "no-store");
    delete res.locals.scannerPrincipal;
    const subject = userId(req);
    if (!subject) { next(); return; }
    try {
      const user = await profile(subject);
      res.locals.scannerPrincipal = { subject, mayScan: isVerifiedOwner(user, owner()) };
      next();
    } catch {
      req.log?.warn("Unable to verify scanner owner permission");
      res.status(503).json({ error: "Could not verify scan permission. No scan was started." });
    }
  };
}

export const scannerIdentity = createScannerIdentity();
