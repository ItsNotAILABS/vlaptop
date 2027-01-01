# Durable virtual seat operation continuity

The original virtual seat stopped accepting all new durable controls once its SQLite `operations` table reached 2,048 rows, even if every old action had finished successfully. Continuously used agent workstations need a bounded journal that keeps their receipt history without turning that active-row limit into a lifetime lockout.

The original `GovernedKernel`, Fleet authentication, board, screen and workspace controls now keep up to 2,048 active operation records and move the oldest eligible **completed** response into the same seat database's immutable `operations_archive`, before reserving a new operation. Archive move and new reservation occur in the same SQLite transaction. The compressed exact original response is hash-checked and bounded when restored; its original scope, request digest, status and timestamps are kept. There is no response substitution and no operation ID reuse. A same-request retry returns the exact original response; a different request under that operation ID remains refused. Existing principal/seat scope, credential rotation, frame guard and observer read-only rules are unchanged.

- An unresolved operation is never archived or silently removed. It remains visible in the unresolved discovery lane. Existing archive scope and recent receipt discovery remain private to the authorized principal.
- An older executable that does not know this archive cannot reinsert an already archived operation ID: the database rejects the reservation before acting. Older reads cannot retrieve archived receipts; **use the upgraded version for reconciliation**. This is a specific old-write guard, not a claim that mixed executables or simultaneous processes are otherwise safe. The additional [virtual writer authority](WRITER-FENCE.md) guards a coordinated update and supersedes stale upgraded writers. Drain the old process before migration; never rely on mixed versions for physical or external actions.
- Storage is bounded to 100,000 archived rows and 64 MiB of compressed archived responses (not a total database or disk-size limit). Each raw response must be at most 1 MiB to archive. Notes, audit receipts and SQLite overhead remain separate; monitor actual disk/backup use. No automatic deletion or recycling of operation identifiers occurs. At the archive or unresolved active limit, the host returns a named HTTP 507 with an exact `not_started` admission. Prior receipts and reads remain accessible. The UI retains typed drafts and pauses writes for that session. A managed replacement seat or explicitly reviewed storage extension is required for further use; no hidden auto-retry or destructive eviction.
- Compression/checksum are not encryption or proof against a privileged storage administrator. Keep the original seat database private and back it up as one unit. No data is copied outside the original seat database by archiving.

The owner-local physical desktop is deliberately **not** enrolled in this archive. Its explicit Windows/loopback opt-in, foreground binding, native journal limits, and hold on ambiguous physical effects remain unchanged. Chart-only accounts and read-only grants are unchanged.

## Local verification

```sh
python -m pytest -q
VLAPTOP_CHROMIUM=/path/to/chromium PYTHONPATH=. python tests/portal_archive_browser.py
VLAPTOP_PREDECESSOR_ROOT=/path/to/exact-53ffaa8-checkout PYTHONPATH=. \
  python tests/operation_archive_certification.py
```

The real browser regression tests 1280px and 390px through the original local Fleet: another authenticated agent advances the same virtual seat until a browser's lost-response receipt has been archived, the browser recovers its exact receipt without another mutation, and storage-full refusal preserves both drafts and read access. The independent default boundary test commits 2,052 local virtual operations (2,048 active, four archived), reopens the database and replays the first receipt exactly. The actual predecessor's attempted archived-ID replay is refused before mutation, and the upgraded host resumes continued operation. These are isolated synthetic seats; no physical desktop, external computer, deployment, or user credentials are involved.
