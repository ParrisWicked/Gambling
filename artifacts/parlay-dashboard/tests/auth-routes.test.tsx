import assert from "node:assert/strict";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import * as React from "react";
import { act } from "react";
import {
  getClerkFixtureState,
  resetClerkFixture,
  setMockAuth,
} from "./clerk-session-fixture";

const basePath = import.meta.env.BASE_URL.replace(/\/$/, "");

function artifactPath(path: string) {
  return `${basePath}${path}` || "/";
}

function installDom(path: string) {
  const dom = new JSDOM("<div id='root'></div>", {
    url: `https://offline.example${path}`,
  });
  for (const method of ["pushState", "replaceState"] as const) {
    const original = dom.window.history[method].bind(dom.window.history);
    dom.window.history[method] = (...args) => {
      const result = original(...args);
      dom.window.dispatchEvent(new dom.window.Event(method));
      return result;
    };
  }
  Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
  Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
  Object.defineProperty(globalThis, "location", { value: dom.window.location, configurable: true });
  Object.defineProperty(globalThis, "history", { value: dom.window.history, configurable: true });
  Object.defineProperty(globalThis, "PopStateEvent", { value: dom.window.PopStateEvent, configurable: true });
  Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
  Object.defineProperty(globalThis, "sessionStorage", { value: dom.window.sessionStorage, configurable: true });
  Object.defineProperty(globalThis, "addEventListener", {
    value: dom.window.addEventListener.bind(dom.window),
    configurable: true,
  });
  Object.defineProperty(globalThis, "removeEventListener", {
    value: dom.window.removeEventListener.bind(dom.window),
    configurable: true,
  });
  Object.defineProperty(globalThis, "dispatchEvent", {
    value: dom.window.dispatchEvent.bind(dom.window),
    configurable: true,
  });
  Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", { value: true, configurable: true });
  return dom;
}

async function mountApp(path: string) {
  const dom = installDom(path);
  const { createRoot } = await import("react-dom/client");
  const { default: App } = await import("../src/App");
  const container = dom.window.document.getElementById("root")!;
  const root = createRoot(container);
  await act(async () => root.render(<App />));
  return {
    dom,
    container,
    async unmount() {
      await act(async () => root.unmount());
      dom.window.close();
    },
  };
}

test("bare sign-in and sign-up routes render at the artifact base path", async () => {
  for (const [route, testId, getProps, expectedPath, partnerProp, partnerPath] of [
    [
      "/sign-in",
      "clerk-sign-in",
      () => getClerkFixtureState().signInProps,
      artifactPath("/sign-in"),
      "signUpUrl",
      artifactPath("/sign-up"),
    ],
    [
      "/sign-up",
      "clerk-sign-up",
      () => getClerkFixtureState().signUpProps,
      artifactPath("/sign-up"),
      "signInUrl",
      artifactPath("/sign-in"),
    ],
  ] as const) {
    resetClerkFixture();
    setMockAuth({ isLoaded: true, isSignedIn: false, userId: null });
    const app = await mountApp(artifactPath(route));
    try {
      assert.ok(app.container.querySelector(`[data-testid="${testId}"]`), `${route} should render Clerk`);
      assert.equal(getProps()?.path, expectedPath);
      assert.equal(getProps()?.[partnerProp], partnerPath);
    } finally {
      await app.unmount();
    }
  }
});

test("nested OAuth callback paths remain on the matching Clerk route", async () => {
  for (const [route, testId, getProps, expectedPath] of [
    [
      "/sign-in/sso-callback?state=test-state",
      "clerk-sign-in",
      () => getClerkFixtureState().signInProps,
      artifactPath("/sign-in"),
    ],
    [
      "/sign-up/sso-callback?state=test-state",
      "clerk-sign-up",
      () => getClerkFixtureState().signUpProps,
      artifactPath("/sign-up"),
    ],
  ] as const) {
    resetClerkFixture();
    setMockAuth({ isLoaded: true, isSignedIn: false, userId: null });
    const expectedLocation = artifactPath(route.split("?")[0]!);
    const app = await mountApp(`${expectedLocation}?${route.split("?")[1]}`);
    try {
      assert.ok(app.container.querySelector(`[data-testid="${testId}"]`), `${route} should match its Clerk route`);
      assert.equal(app.dom.window.location.pathname, expectedLocation);
      assert.equal(app.dom.window.location.search, "?state=test-state");
      assert.equal(getProps()?.path, expectedPath);
    } finally {
      await app.unmount();
    }
  }
});

test("Clerk full paths keep one artifact prefix and return owners to the dashboard", async () => {
  resetClerkFixture();
  setMockAuth({ isLoaded: true, isSignedIn: false, userId: null });
  const app = await mountApp(artifactPath("/sign-in"));
  try {
    const { clerkProviderProps, signInProps } = getClerkFixtureState();
    const expectedPrefix = basePath;
    assert.equal(clerkProviderProps?.signInUrl, `${expectedPrefix}/sign-in`);
    assert.equal(clerkProviderProps?.signUpUrl, `${expectedPrefix}/sign-up`);
    assert.equal(clerkProviderProps?.signInFallbackRedirectUrl, `${expectedPrefix}/dashboard`);
    assert.equal(clerkProviderProps?.signUpFallbackRedirectUrl, `${expectedPrefix}/dashboard`);
    assert.equal(signInProps?.path, `${expectedPrefix}/sign-in`);
    assert.equal(signInProps?.signUpUrl, `${expectedPrefix}/sign-up`);
    assert.equal(clerkProviderProps?.proxyUrl, "https://clerk-proxy.test.invalid");

    const routerPush = clerkProviderProps?.routerPush as (path: string) => void;
    await act(async () => {
      setMockAuth({ isLoaded: true, isSignedIn: true, userId: "owner-a" });
      routerPush(`${expectedPrefix}/dashboard`);
    });
    assert.equal(app.dom.window.location.pathname, artifactPath("/dashboard"));
    assert.ok(
      app.container.querySelector('[data-testid="private-dashboard-page"]'),
      `expected owner dashboard, rendered: ${app.container.textContent}`,
    );

    const routerReplace = clerkProviderProps?.routerReplace as (path: string) => void;
    await act(async () => routerReplace(`${expectedPrefix}/sign-up`));
    assert.equal(app.dom.window.location.pathname, artifactPath("/sign-up"));
    assert.ok(app.container.querySelector('[data-testid="clerk-sign-up"]'));
  } finally {
    await app.unmount();
  }
});

test("signed-out private deep links show the public introduction without private API reads", async () => {
  resetClerkFixture();
  setMockAuth({ isLoaded: true, isSignedIn: false, userId: null });
  const app = await mountApp(artifactPath("/history/season/2026"));
  try {
    assert.match(app.container.textContent ?? "", /Your private observation desk\./);
    assert.equal(app.dom.window.location.pathname, artifactPath("/"));
    assert.equal(app.container.querySelector('[data-testid="private-dashboard-page"]'), null);
    assert.equal(getClerkFixtureState().manualScanReads, 0);
  } finally {
    await app.unmount();
  }
});
