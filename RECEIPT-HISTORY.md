# Scoped receipt history

The original Fleet portal previously let an operator reconcile only its last
action. Earlier committed receipts, including archived operations, were
available through the existing API but not through the workspace screen.
The new **Action history** panel uses that same authenticated recent-discovery
and exact-receipt API. Up to 20 metadata entries are shown, with an explicit
refresh, operation identity, state, timestamp and exact inspection of the
selected receipt. It displays only receipt identity and outcome, not the
stored transaction response, text or notes.

This is a read-only convenience, not a new recovery authority. Inspecting a
historical receipt never changes the current unresolved operation, draft,
frame guard, pending-action lock or recovery target. Use the original
**Recover last action receipt** button to reconcile the current unresolved
action. Historical inspection issues only the existing scoped GET request,
never a mutation or retry. History remains a labelled snapshot; a write or
background suspension marks it stale, and an unavailable refresh does not
invent a new status.

History is operator-only in this portal, not exposed to chart or observer
roles. Its list and selected result live only in memory, clear on disconnect,
credential fence, writer fence, failed or changed session, and cannot be
updated by a late previous-session response. No backend permissions,
operation archive, native host, remote transport or trading routes change.

## Verification

The independent actual Fleet browser regression creates isolated synthetic
seats, advances actual archived receipts, inspects an older exact receipt
without clearing a deliberately lost-response draft, reconciles that
current action once, switches principal during a delayed history read,
verifies scope isolation and revocation, and checks phone/desktop overflow.

```sh
VLAPTOP_CHROMIUM=/path/to/chromium PYTHONPATH=. python tests/portal_receipt_history_browser.py
python -m pytest -q
```

The browser test uses only isolated loopback fixtures. No physical desktop,
live user, external host, financial action, or deployment is certified.
