import { createElement, useSyncExternalStore, type ReactNode } from "react";

type AuthState = { isLoaded: boolean; isSignedIn: boolean; userId: string | null };

let state: AuthState = { isLoaded: true, isSignedIn: true, userId: "owner-a" };
const authListeners = new Set<() => void>();
const clerkListeners = new Set<(event: { user: { id: string } | null }) => void>();
let clerkProviderProps: Record<string, unknown> | null = null;
let signInProps: Record<string, unknown> | null = null;
let signUpProps: Record<string, unknown> | null = null;
let manualScanReads = 0;

export function setMockAuth(next: AuthState) {
  state = next;
  for (const listener of authListeners) listener();
  for (const listener of clerkListeners) {
    listener({ user: next.userId ? { id: next.userId } : null });
  }
}

export function resetClerkFixture() {
  clerkProviderProps = null;
  signInProps = null;
  signUpProps = null;
  manualScanReads = 0;
}

export function getClerkFixtureState() {
  return { clerkProviderProps, signInProps, signUpProps, manualScanReads };
}

export function useAuth() {
  useSyncExternalStore(
    (listener) => {
      authListeners.add(listener);
      return () => authListeners.delete(listener);
    },
    () => state,
    () => state,
  );
  return state;
}

export function useClerk() {
  return {
    addListener(listener: (event: { user: { id: string } | null }) => void) {
      clerkListeners.add(listener);
      return () => clerkListeners.delete(listener);
    },
    signOut({ redirectUrl }: { redirectUrl: string }) {
      setMockAuth({ isLoaded: true, isSignedIn: false, userId: null });
      window.history.pushState({}, "", redirectUrl);
      window.dispatchEvent(new PopStateEvent("popstate"));
    },
  };
}

export function ClerkProvider({ children, ...props }: { children: ReactNode } & Record<string, unknown>) {
  clerkProviderProps = props;
  return children;
}

export function publishableKeyFromHost(_host: string, key?: string) {
  return key ?? "pk_test_offline_fixture";
}

export function useGetManualScan() {
  manualScanReads += 1;
  const auth = useAuth();
  return {
    isPending: !auth.isLoaded,
    isError: false,
    data: { authorized: auth.userId === "owner-a", message: "Owner access required." },
  };
}

export const shadcn = {};
export function SignIn(props: Record<string, unknown>) {
  signInProps = props;
  return createElement("div", { "data-testid": "clerk-sign-in" }, "Test sign-in fixture");
}
export function SignUp(props: Record<string, unknown>) {
  signUpProps = props;
  return createElement("div", { "data-testid": "clerk-sign-up" }, "Test sign-up fixture");
}
