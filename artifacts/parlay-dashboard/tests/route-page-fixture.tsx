import type { ReactNode } from "react";

export default function RoutePageFixture() {
  return <main data-testid="private-dashboard-page">Private dashboard route</main>;
}

export function Shell({ children }: { children: ReactNode }) {
  return <div data-testid="dashboard-shell">{children}</div>;
}

export function ErrorBoundary({ children }: { children: ReactNode }) {
  return children;
}

export function Toaster() {
  return null;
}

export function TooltipProvider({ children }: { children: ReactNode }) {
  return children;
}
