import assert from "node:assert/strict";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import * as React from "react";
import { act } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Route, Router, Switch } from "wouter";
import { setMockAuth } from "./clerk-session-fixture";

test("private history is cleared and stays hidden across auth transitions", async () => {
  const dom = new JSDOM("<div id='root'></div>", { url: "https://offline.example/history" });
  Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
  Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
  Object.defineProperty(globalThis, "location", { value: dom.window.location, configurable: true });
  Object.defineProperty(globalThis, "history", { value: dom.window.history, configurable: true });
  Object.defineProperty(globalThis, "PopStateEvent", { value: dom.window.PopStateEvent, configurable: true });
  Object.defineProperty(globalThis, "sessionStorage", { value: dom.window.sessionStorage, configurable: true });
  Object.defineProperty(globalThis, "addEventListener", { value: dom.window.addEventListener.bind(dom.window), configurable: true });
  Object.defineProperty(globalThis, "removeEventListener", { value: dom.window.removeEventListener.bind(dom.window), configurable: true });
  Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", { value: true, configurable: true });

  const { createRoot } = await import("react-dom/client");
  const { AuthCacheBoundary, PrivateDashboard, SignOutButton } = await import("../src/components/auth");
  const container = document.getElementById("root")!;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  let root = createRoot(container);
  let privateUnmounts = 0;

  function PrivateHistory() {
    React.useEffect(() => () => { privateUnmounts += 1; }, []);
    return <main data-testid="private-history">Previous owner's saved history <SignOutButton /></main>;
  }

  function AppHarness() {
    return <Router>
      <QueryClientProvider client={client}>
        <AuthCacheBoundary />
        <Switch>
          <Route path="/"><p data-testid="public-home">Public landing page</p></Route>
          <Route path="/history"><PrivateDashboard><PrivateHistory /></PrivateDashboard></Route>
          <Route><p data-testid="not-found">Not found</p></Route>
        </Switch>
      </QueryClientProvider>
    </Router>;
  }

  async function render() {
    await act(async () => root.render(<AppHarness />));
  }
  function seedPrivateState() {
    client.setQueryData(["/api/scanner/dashboard"], { history: ["private-fixture"] });
    sessionStorage.setItem("manual-scan-request", "offline-request-fixture");
  }
  function assertPrivateStateCleared() {
    assert.equal(client.getQueryData(["/api/scanner/dashboard"]), undefined);
    assert.equal(client.getQueryCache().getAll().length, 0);
    assert.equal(sessionStorage.getItem("manual-scan-request"), null);
  }

  try {
    // Sign-out after an already-loaded owner session must clear even if Clerk
    // did not emit an initial "owner" listener event.
    await render();
    assert.ok(container.querySelector('[data-testid="private-history"]'));
    seedPrivateState();
    await act(async () => {
      (container.querySelector("button") as HTMLButtonElement).click();
    });
    assertPrivateStateCleared();
    assert.equal(container.querySelector('[data-testid="private-history"]'), null);
    assert.ok(container.querySelector('[data-testid="public-home"]'));

    // Browser back to the protected URL and a fresh page load must not restore
    // cached owner data while signed out.
    await act(async () => {
      window.history.replaceState({}, "", "/");
      window.history.pushState({}, "", "/history");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    assert.equal(container.querySelector('[data-testid="private-history"]'), null);
    assertPrivateStateCleared();
    await act(async () => root.unmount());
    window.history.replaceState({}, "", "/history");
    root = createRoot(container);
    await render();
    assert.equal(container.querySelector('[data-testid="private-history"]'), null);
    assertPrivateStateCleared();
    await act(async () => root.unmount());

    // Reload as the owner, then expire the session: private content unmounts
    // and all client-side private state is removed.
    await act(async () => setMockAuth({ isLoaded: true, isSignedIn: true, userId: "owner-a" }));
    window.history.replaceState({}, "", "/history");
    root = createRoot(container);
    await render();
    assert.ok(container.querySelector('[data-testid="private-history"]'));
    seedPrivateState();
    await act(async () => setMockAuth({ isLoaded: true, isSignedIn: false, userId: null }));
    assertPrivateStateCleared();
    assert.equal(container.querySelector('[data-testid="private-history"]'), null);

    // A different signed-in account is not granted owner access and cannot
    // see the previous owner's history, even on the same protected URL.
    await act(async () => {
      setMockAuth({ isLoaded: true, isSignedIn: true, userId: "owner-a" });
      window.history.replaceState({}, "", "/history");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    await render();
    assert.ok(container.querySelector('[data-testid="private-history"]'));
    seedPrivateState();
    await act(async () => setMockAuth({ isLoaded: true, isSignedIn: true, userId: "account-b" }));
    assertPrivateStateCleared();
    assert.equal(container.querySelector('[data-testid="private-history"]'), null);
    assert.match(container.textContent ?? "", /Owner access required/);
    assert.ok(privateUnmounts >= 3);
  } finally {
    await act(async () => root.unmount());
    client.clear();
    dom.window.close();
  }
});
