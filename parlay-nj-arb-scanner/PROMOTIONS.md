# Owner-reviewed promotions

The Promotions page stores original public offer text, structured drafts,
immutable review decisions, and deterministic calculations in the same SQLite
store as the scanner. It never claims an offer, accesses an account, places a
wager, or posts to the actual-transactions ledger.

## Review process

1. Paste the complete original terms and save a draft. Do not paste personal
   account statements or private account data.
2. Either fill the structured fields and exact evidence excerpts yourself, or
   explicitly confirm the Gemini usage notice and press **Extract with Gemini**.
   Nothing calls Gemini on page load. Gemini output is a draft only; each
   non-null extracted field must have a verbatim quote and exact offsets into
   the saved source.
3. Resolve contradictions and unknown values against the complete original
   terms. Unknown values remain null. Every required condition must be present
   with evidence before the owner can approve that exact version.
4. Recheck personal eligibility, opt-in, deadlines, exclusions, caps, and the
   current full terms yourself. Approval records that review; it is not proof
   that an offer is eligible, profitable, or executable.
5. Only the supported bonus-bet model produces a numerical estimate. It
   requires a non-returned bonus stake and explicitly zero qualifying cash
   deposit and stake. Other types or multi-stage requirements return an
   explanation without ROI. The calculator uses a fresh saved orderbook
   ladder, an owner-approved settlement review, and a completed prediction-
   market ledger account to check available capital and configured limits.
   Balances are owner-reported, not provider-verified; the model reserves no
   funds. Verify the actual price, contract depth, venue fees, and settlement
   equivalence separately.
6. Editing any saved terms creates a new draft version, invalidates approval,
   and makes earlier calculations stale. Earlier review decisions remain in
   the audit history.

## Gemini setup and spending

Gemini uses Replit AI Integrations and the supported `gemini-3.8-flash` model.
The app does not request a personal API key. Replit AI Integration use is billed
to Replit credits. The model/account connection must be enabled in the Replit
workspace before extraction is available; when the integration variables are
missing, the app keeps manual entry available and sends no request.

Gemini requests are disabled by default. Before enabling them, the owner must
set conservative values in the workspace environment based on current model
pricing and the intended budget:

- `ARB_GEMINI_MONTHLY_REQUEST_LIMIT`
- `ARB_GEMINI_MONTHLY_TOKEN_LIMIT`
- `ARB_GEMINI_ESTIMATED_COST_MICROS_PER_CALL`
- `ARB_GEMINI_MONTHLY_ESTIMATED_COST_MICROS`

The maximum model output is 8,192 tokens. Each user-triggered call reserves its
request, a conservative prompt-plus-output token estimate, and the configured
estimated cost before network I/O. Automatic retries are disabled; a retry
requires another deliberate action and reservation. The shared SQLite spending
ledger counts failed or interrupted attempts conservatively. After setting
limits, reconcile Gemini usage using the same shared ledger:

```bash
cd parlay-nj-arb-scanner
python -m src.spending reconcile --provider gemini --confirm \
  --observed-at "<time-with-timezone>" \
  --requests-used <verified-monthly-requests> \
  --credits-used <estimated-cost-in-USD-millionths> \
  --tokens-used <verified-monthly-tokens> \
  --evidence "Replit AI usage review"
```

Verify usage after the most recent recorded request. The estimate is not an
invoice cap and cannot see other Replit AI usage.

No live Gemini call is made by the offline test suite. Manual structured entry
works when Gemini is unavailable or the shared budget is blocked.
