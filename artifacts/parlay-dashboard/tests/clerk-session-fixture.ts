import { useSyncExternalStore, type ReactNode } from "react";

type AuthState = { isLoaded: boolean; isSignedIn: boolean; userId: string | null };

let state: AuthState = { isLoaded: true, isSignedIn: true, userId: "owner-a" };
const authListeners = new Set<() => void>();
const clerkListeners = new Set<(event: { user: { id: string } | null }) => void>();

export function setMockAuth(next: AuthState) {
  state = next;
  for (const listener of authListeners) listener();
  for (const listener of clerkListeners) {
    listener({ user: next.userId ? { id: next.userId } : null });
  }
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

export function ClerkProvider({ children }: { children: ReactNode }) {
  return children;
}

export function publishableKeyFromHost(_host: string, key?: string) {
  return key ?? "pk_test_offline_fixture";
}

export function useGetManualScan() {
  const auth = useAuth();
  return {
    isPending: !auth.isLoaded,
    isError: false,
    data: { authorized: auth.userId === "owner-a", message: "Owner access required." },
  };
}

export const shadcn = {};
export function SignIn() { return null; }
export function SignUp() { return null; }
