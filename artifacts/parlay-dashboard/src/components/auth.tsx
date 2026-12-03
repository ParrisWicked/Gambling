import { useEffect, useRef, type ReactNode } from "react";
import { ClerkProvider, SignIn, SignUp, useAuth, useClerk } from "@clerk/react";
import { publishableKeyFromHost } from "@clerk/react/internal";
import { shadcn } from "@clerk/themes";
import { useQueryClient } from "@tanstack/react-query";
import { Link, Redirect, useLocation } from "wouter";
import { useGetManualScan } from "@workspace/api-client-react";

const clerkPubKey = publishableKeyFromHost(
  window.location.hostname,
  import.meta.env.VITE_CLERK_PUBLISHABLE_KEY,
);
const clerkProxyUrl = import.meta.env.VITE_CLERK_PROXY_URL;
const basePath = import.meta.env.BASE_URL.replace(/\/$/, "");

function stripBase(path: string) {
  return basePath && path.startsWith(basePath) ? path.slice(basePath.length) || "/" : path;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [, setLocation] = useLocation();
  return (
    <ClerkProvider publishableKey={clerkPubKey} proxyUrl={clerkProxyUrl}
      signInUrl={`${basePath}/sign-in`} signUpUrl={`${basePath}/sign-up`}
      signInFallbackRedirectUrl={`${basePath}/dashboard`} signUpFallbackRedirectUrl={`${basePath}/dashboard`}
      routerPush={(to) => setLocation(stripBase(to))}
      routerReplace={(to) => setLocation(stripBase(to), { replace: true })}
      localization={{
        signIn: { start: { title: "Welcome to Parlay", subtitle: "Sign in to your private observation desk" } },
        signUp: { start: { title: "Create your sign-in", subtitle: "Paid scans are restricted to the verified owner" } },
      }}
      appearance={{
        theme: shadcn,
        cssLayerName: "clerk",
        options: { logoPlacement: "inside", logoLinkUrl: basePath || "/", logoImageUrl: `${window.location.origin}${basePath}/logo.svg` },
        variables: {
          colorPrimary: "#19323c", colorForeground: "#19323c", colorMutedForeground: "#53656b",
          colorBackground: "#faf9f5", colorInput: "#ffffff", colorInputForeground: "#19323c",
          colorDanger: "#b43c2c", colorNeutral: "#19323c", borderRadius: "0.5rem",
          fontFamily: "Inter, sans-serif",
        },
        elements: {
          rootBox: "w-full flex justify-center",
          cardBox: "bg-[#faf9f5] rounded-xl w-[440px] max-w-full overflow-hidden border border-[#19323c]/20",
          card: "!shadow-none !border-0 !bg-transparent !rounded-none",
          footer: "!shadow-none !border-0 !bg-transparent !rounded-none",
          headerTitle: "text-[#19323c]", headerSubtitle: "text-[#53656b]",
          socialButtonsBlockButtonText: "text-[#19323c]", formFieldLabel: "text-[#19323c]",
          footerActionLink: "text-[#19323c]", footerActionText: "text-[#53656b]",
          dividerText: "text-[#53656b]", identityPreviewEditButton: "text-[#19323c]",
          formFieldSuccessText: "text-[#245942]", alertText: "text-[#19323c]",
          formButtonPrimary: "!bg-[#19323c] !text-[#faf9f5]",
        },
      }}>
      {children}
    </ClerkProvider>
  );
}

export function AuthCacheBoundary() {
  const { addListener } = useClerk();
  const queryClient = useQueryClient();
  const previous = useRef<string | null | undefined>(undefined);
  useEffect(() => addListener(({ user }) => {
    const id = user?.id ?? null;
    if (previous.current !== undefined && previous.current !== id) {
      queryClient.clear();
      sessionStorage.removeItem("manual-scan-request");
    }
    previous.current = id;
  }), [addListener, queryClient]);
  return null;
}

export function SignOutButton() {
  const { signOut } = useClerk();
  return <button className="rounded-md border px-3 py-2 text-xs font-semibold"
    onClick={() => void signOut({ redirectUrl: basePath || "/" })}>Sign out</button>;
}

function AuthFrame({ children }: { children: ReactNode }) {
  return <main className="flex min-h-[100dvh] flex-col items-center justify-center gap-6 bg-background p-6">
    <Link href="/" className="font-mono text-xs uppercase tracking-widest text-muted-foreground">Parlay / NJ / observation only</Link>
    {children}
  </main>;
}

export function SignInPage() {
  return <AuthFrame><SignIn routing="path" path={`${basePath}/sign-in`} signUpUrl={`${basePath}/sign-up`} /></AuthFrame>;
}
export function SignUpPage() {
  return <AuthFrame><SignUp routing="path" path={`${basePath}/sign-up`} signInUrl={`${basePath}/sign-in`} /></AuthFrame>;
}

export function Landing() {
  const { isLoaded, isSignedIn } = useAuth();
  if (!isLoaded) return <AuthFrame><p>Loading sign-in…</p></AuthFrame>;
  if (isSignedIn) return <Redirect to="/dashboard" />;
  return <AuthFrame>
    <section className="max-w-xl rounded-xl border bg-card p-8 md:p-10">
      <h1 className="text-4xl font-extrabold tracking-tight">Your private observation desk.</h1>
      <p className="mt-4 text-muted-foreground">Review saved New Jersey odds observations and scan history. Only the verified owner can run a scan, and every run requires a clear paid-credit confirmation.</p>
      <p className="mt-4 text-sm text-muted-foreground">No wagers. No automatic paid scans. Discord disabled for dashboard scans.</p>
      <Link href="/sign-in" className="mt-6 inline-block rounded-md bg-primary px-5 py-3 font-semibold text-primary-foreground">Sign in</Link>
    </section>
  </AuthFrame>;
}

function OwnerGate({ children }: { children: ReactNode }) {
  const access = useGetManualScan({ query: { retry: 1, refetchInterval: 30000 } });
  if (access.isPending) return <AuthFrame><p>Checking owner access…</p><SignOutButton /></AuthFrame>;
  // A failed scan-status read is not an authorization decision. Every data API
  // still verifies the Clerk session and owner permission before returning data.
  // Keep the signed-in dashboard available; the scan control reports its own
  // status failure and remains disabled until the server confirms permission.
  if (access.isError) return children;
  if (!access.data?.authorized) return <AuthFrame>
    <section className="max-w-lg rounded-xl border bg-card p-8">
      <h1 className="text-2xl font-bold">Owner access required</h1>
      <p className="my-4 text-muted-foreground">{access.data?.message ?? "No scan was started. Try checking access again."}</p>
      <div className="flex gap-3"><button className="rounded border px-3 py-2 text-xs" onClick={() => void access.refetch()}>Check access again</button><SignOutButton /></div>
    </section>
  </AuthFrame>;
  return children;
}

export function PrivateDashboard({ children }: { children: ReactNode }) {
  const { isLoaded, isSignedIn } = useAuth();
  if (!isLoaded) return <AuthFrame><p>Loading sign-in…</p></AuthFrame>;
  if (!isSignedIn) return <Redirect to="/" />;
  return <OwnerGate>{children}</OwnerGate>;
}
