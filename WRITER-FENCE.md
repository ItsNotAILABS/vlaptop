# Virtual seat writer authority and admission continuity

A seat is an existing private SQLite database. Two independent virtual host processes previously could each acknowledge a write while the later process overwrote the earlier committed screen. A separate race allowed an admitted request to mutate after another Fleet process had acknowledged revocation.

The reviewed local virtual seat now uses an additive durable writer generation. Opening an upgraded kernel acquires the generation in an immediate transaction after an in-flight effect has completed. A superseded kernel cannot reserve or apply new virtual mutations; it returns a named conflict and never silently reclaims ownership. If a reservation exists without an effect receipt, uncertainty is preserved rather than retried. Exact prior operation results remain available to the authorized principal. A transaction-local database write guard protects state, notes, receipts and operation journals against stale/older persistence paths. Do not open an additional kernel merely to observe a seat: startup is a writer takeover.

The Fleet database serializes virtual effect admission and revocation across local processes. It persists the per-grant minute quota and observed clock/expiry state. Revocation acknowledges only after a previously admitted virtual effect has left its transaction. A grant expiring between reservation and execution stores a refusal instead of applying an effect. A previously observed expired grant cannot be revived by moving the clock backward. Quota resets do not use a backwards observed clock. Trustworthy host UTC and private database ownership remain operational prerequisites. Chart read admission and post-render credential checks retain their original separate flow, without holding the Fleet transaction during external chart requests.

A stale host screen is hidden on an exact writer-refusal proof. The browser retains same-scope drafts, stops live polling and requires explicit reconnection to a current host. It never silently resends the rejected action. The [archive record and byte caps](OPERATION-ARCHIVE.md) remain intact; exact scoped receipts survive the writer transition.

## Rollout boundary

This is a local virtual-seat change, not distributed consensus. Coordinate migration: drain the older processes before starting an upgraded writer, preserve the original database, and use the upgraded executable for reconciliation. Tests with both exact older virtual binaries confirm refusal of new durable reservations/unkeyed notes and no repeated archived operation; they cannot prove arbitrary old external effects or already-started older work safe. Do not mix versions in production. The original owner-local physical desktop, explicit native opt-in and native ambiguity safeguards are unchanged. No physical-device certification or hosted deployment is implied.

## Reproduce locally

```sh
python -m pytest -q
VLAPTOP_CHROMIUM=/path/to/chromium PYTHONPATH=. python tests/portal_writer_fence_browser.py
VLAPTOP_PREDECESSOR_ROOT=/path/to/exact-53ffaa8-checkout \
VLAPTOP_ARCHIVE_PREDECESSOR_ROOT=/path/to/exact-d1e358d-tree \
PYTHONPATH=. python tests/writer_fence_predecessor.py
```

The regression suite covers independent-host state persistence, startup racing a committed effect, interrupted reservation, revocation order, post-reservation expiry, persisted quota, backward observed clock, archive byte capacity and concurrent grant issuance. Actual local browser checks at 390/1280 verify hidden stale screen, retained unsent drafts, exact receipt recovery and explicit non-duplicated action. The independent archive boundary runs 2,052 actual local virtual operations. Test data and credentials are isolated synthetic values, not live users or remote computers.
