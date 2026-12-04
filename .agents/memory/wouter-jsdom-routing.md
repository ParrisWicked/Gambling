---
name: Wouter route tests in jsdom
description: Keep route changes observable when tests mount Wouter across recreated jsdom windows.
---

Wouter's browser-location hook listens through global event functions and patches
the History API once when its module initializes. If a test imports the app
once and then replaces its jsdom window, later windows need their own
`pushState` and `replaceState` notifications routed to the active window.
Otherwise the URL changes while React continues rendering the previous route.

**Why:** Route-level auth tests initially changed the browser path without
causing Wouter to rerender after jsdom windows were replaced.

**How to apply:** In tests that mount the real Wouter app against multiple
jsdom windows, wire global location/history/event functions to each active
window and dispatch history-change events from that window.
