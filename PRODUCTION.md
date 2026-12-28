# Governed vLaptop preview

Run a separate single-seat authenticated service, without exposing the legacy host:
```sh
export VLAPTOP_OPERATOR_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export VLAPTOP_OBSERVER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export VLAPTOP_STATE=/private/path/seat.sqlite3
export VLAPTOP_SEAT=main
python -m vlaptop.governed
```
Loopback port 8789. Existing Screen/Laptop clients accept bearer tokens. Observer can capture virtual pixels, sense, and read notes; operator can mutate state. No native desktop. The legacy 8788 host is unchanged and must not be exposed or used for untrusted execution.

Execution is disabled unless VLAPTOP_CONTAINER_IMAGE is an operator-approved, locally available Linux image pinned by SHA256 digest. Each command starts a fresh constrained Docker container without network or host mounts. This is NOT a hypervisor or a security certification; use a dedicated rootless container host, patched kernel and independent isolation tests. No persistent container filesystem yet. Do not use a shared production Docker daemon. SQLite saves board state and notes; one process per seat DB, restrict file permissions, back up offline. Receipts hash results, not a tamper-proof log; denied requests are not yet persisted. Crash between command and receipt remains possible. Unkeyed requests have no durable intent; keyed requests report ambiguity as documented below. No autonomous replay.

Run: python -m pytest -q. Real Docker execution needs a separate host certification. NOVA should use only the observer credential. Never expose tokens in frontend code.

## Recoverable action receipts (review increment)

The governed host advertises an opt-in `vlaptop.operation.v1` contract through
`GET /v1/screen/kernel`. A caller must save an operation ID before dispatch,
send it as `operation_id` on an advertised mutation, and keep that exact ID
and request for recovery. The SDK checks the host's advertised capability so
it will not send a supposedly idempotent mutation to the old standalone host.

```python
from uuid import uuid4
from vlaptop import Screen, NetworkError, HostError

pc = Screen("http://127.0.0.1:8789", token=operator_token)
operation_id = uuid4().hex  # persist in the caller's own task checkpoint first
try:
    receipt = pc.type("one mutation", click_first=False, operation_id=operation_id)
except (NetworkError, HostError):
    recovered = pc.operation(operation_id)  # authenticated query with the SAME ID
    # committed -> recovered["response"] is the original response/receipt
    # uncertain -> reconcile outside the host; never blindly repeat
```

The service durably reserves the operation ID and request hash **before** invoking
the action. Local board state, notes, original HTTP response and receipt then
commit together in SQLite. A repeated same-ID/same-request returns its original
response and receipt. A different request using the same ID is refused. An
interrupted reservation with no final commit is reported as `uncertain` and
cannot be replayed through that ID. This is not exactly-once external execution:
a container process or other external side effect may already have run. Never
issue a fresh ID merely to work around an ambiguous result; reconcile and let an
authorized operator decide. A `committed` operation means the response was
durably recorded, not necessarily successful: inspect its `ok` result and
receipt.

The operation key scope is one seat and operator authority; in Fleet it is
the admin-assigned principal within a seat. New valid grants for that same
principal can recover receipts. Observer, revoked, and other-principal
credentials cannot retrieve them. The existing read/write roles remain unchanged.
Request IDs are 1–128 ASCII letters, digits, dots, underscores, colons or dashes.
The journal admits 2,048 IDs per seat and does not evict them silently; reaching
the cap refuses new keyed operations while prior receipts remain recoverable.
Plan an operator-controlled archival/tombstone policy before a high-volume
release. Do not delete deduplication records to regain capacity. Older unkeyed
mutations still work but have no retry guarantee. No multi-process seat writer
certification, live container isolation, external transaction idempotency,
tamper-resistant audit, or public production readiness is claimed.

### Portal recovery follow-up
The operator portal retains the opaque pending operation ID and blocks new
mutations after a lost or ambiguous acknowledgement. A committed receipt can
unlock the same tab, but an unresolved record cannot be replayed. Authenticated
operators can discover their own last 20 operation metadata rows via
`GET /v1/vcomp/operation?recent=1`, with the latest unresolved ID returned
separately even if older than the list. The scope is the authorized seat and
principal; no response payloads, tokens, or note text are in this list.
A fresh authenticated portal uses discovery to recover the latest receipt.
This is not a cross-browser distributed exactly-once guarantee: a request
lost before the server records it is only known to the originating session.
Do not generate replacement IDs for unresolved operations.

### Phone screen/control review increment

The private Fleet portal now offers on-demand screen captures plus an opt-in
Live view (one authenticated JPEG request after each 1.5-second interval;
never overlaps another UI API request). The poll pauses while the tab is
hidden or the seat is disconnected. Polling is off by default. The browser
displays the returned frame geometry, updates timestamp after successful
image decode, and disables touch after a failed refresh until a new frame is
decoded. Expand screen uses browser fullscreen when available, or a local
expanded panel (Safari fallback). Text input supports the phone Enter/send
key but never submits commands; the existing durable receipt gating remains
unchanged. Operators may tap the displayed image; observer seats may view and
refresh, not mutate. Touch coordinates are normalized against the rendered
image content area (excluding its border). The screen is the 320×184 software
framebuffer; it is not a native OS desktop, camera, WebRTC streaming, or a
physical phone screen. No host shell, live wallet, or production network
exposure is enabled by this patch. An independent browser/device certification
and a secure paired transport are required before remote access from a phone.

Run `node tests/portal_mobile_fixture.cjs` for JS behavior fixtures, and
`python -m pytest tests/test_mobile_frame.py -q` for real authenticated loopback
JPEG/touch/type tests. The latter captures a synthetic frame to the test temp
directory. Real browser smoke still requires working Chromium.

### Virtual workstation input

The shared Fleet portal exposes authenticated virtual-seat controls. It is not
a remote desktop service: neither a native OS desktop nor host shell is
available in Fleet. Standalone Screen Kernel/Pocket remain separate host
surfaces. Operator grants enable editor/console focus, cursor movement, drag
selection within the editor, bounded scrolling of console history, keyboard
navigation/editing, and text input. Observer grants see frames and memory only.
Session identity and expiry come from the grant, never from a client-chosen seat.
The pointer and editor selection persist in the seat database; old databases
default selection to the end of the saved text. All new control mutations
require durable operation identifiers and reuse existing receipt recovery.
There is no arbitrary key sequence, native mouse injection, or command launch
through the new route.

`POST /v2/seat/control` uses a seat operator grant and an `operation_id`.
Accepted bodies (plus operation ID) are:
- `{"action":"move","nx":0.5,"ny":0.2}` (normalised 0 <= x,y < 1)
- `{"action":"select","nx":0.04,"ny":0.22,"end_nx":0.10,"end_ny":0.22}` (both points within the virtual editor)
- `{"action":"scroll","lines":5}` (signed integer magnitude 1–20)
- `{"action":"focus","target":"Field"}` (Field or Console)
- `{"action":"key","key":"Backspace"}` (ArrowLeft, ArrowRight, Home, End,
  Backspace, Delete, SelectAll, Escape, Tab; no Enter execution)
The response includes workspace state and durable receipt. Read
`POST /v1/vcomp/sense` to inspect supported controls and current editor state.
Recover uncertain actions with the existing operation-status route; never
retry with a new identity until the outcome is known.

Virtual editor is bounded to 180 characters, console history to 800, and
glyph rendering remains the existing virtual framebuffer font. Desktop and
390px touch-emulated phone browser tests exercise the same local host.

### Owner-local native desktop (optional, Windows only)

The new *separate* service is disabled by default. An owner explicitly launches
it on the Windows host they intend to control; do not expose its port through
a reverse proxy, tunnel, LAN listener or hosted Fleet. It binds only 127.0.0.1
and rejects foreign Host/Origin. The existing standalone SCREEN-KERNEL/Pocket
contract is unchanged; shared Fleet cannot route to this service.

Before starting, choose the one application's process ID locally (for example,
from Task Manager), and set `VLAPTOP_LOCAL_APPROVED_PID`. The service pins the
process's creation time as well as its ID, so PID reuse does not grant input.
A restart and explicit new local selection are required to change apps.
Do not approve the browser showing the control portal.
This is an application-scoped native control lane, not general desktop control.

Set distinct, private, >=32-character `VLAPTOP_LOCAL_OPERATOR_TOKEN` and
`VLAPTOP_LOCAL_OBSERVER_TOKEN` environment variables locally; set
`VLAPTOP_ENABLE_OWNER_LOCAL_DESKTOP=YES`. Run
`python -m vlaptop.local_desktop`. The portal is
`http://127.0.0.1:8791/` (optional `VLAPTOP_LOCAL_PORT`). Journal location
is `VLAPTOP_LOCAL_JOURNAL` (default vlaptop-local-native.sqlite3); protect it
using local OS access controls. Do not share credentials or use a shared
directory. Operator can view/input; observer sees only screen, no input or
receipt details. Stop the local process to remove access. To rotate tokens,
stop/restart with new distinct values; do not delete the journal to clear an
uncertain physical outcome.

API:
- GET /v2/local/session: advertises actual adapter capabilities, surface
  owner-local-primary, current process session, role, no shell.
- POST /v2/local/frame {}: bounded primary JPEG, geometry, unique frame ID,
  capture timestamp, sequence, exact SHA256 and an input_available flag.
- POST /v2/local/control: operation_id, surface, frame_id, action plus
  normalized nx,ny (tap/move), end_nx,end_ny (drag), signed lines 1–10
  (scroll, alongside nx,ny), or text (printable ASCII 1–256 characters).
- GET /v2/local/operation?id=<id> or ?recent=1: operator-only receipt
  recovery. An acknowledged receipt means the OS adapter returned, not that
  a particular application performed the intended action.

Input is bound to the latest operator frame, recaptured and compared with
the original pixel hash and geometry, and refused when stale (>15 seconds),
superseded, or changed. The adapter also binds OS foreground window, focused
child window, thread, approved process ID and process creation time. None of
these raw OS handles are exported to clients. Target state must be stable
across capture and again before input. Coordinate targets must resolve to
the approved foreground root window; drag path segments checked throughout.
Literal keyboard input is sent directly as bounded Unicode input packets, with
focus rechecked before each ASCII character. No asynchronous SendKeys in
this owner-local adapter. One input consumes the frame. The journal persists a
request hash and receipt metadata, not text, images or credentials. Duplicate
operation IDs return the same committed receipt; conflicting or uncertain
operations never replay. After uncertain physical input, no further mutations
are allowed until owner review (no automatic clear). A human or animation can
still change the display between validation and OS input; this is not a
transactional application action protocol.

Currently only primary display at 100% scaling is supported by the new Windows
adapter, to avoid ambiguous DPI coordinate mappings. Native click, move,
drag, scroll and literal Unicode keyboard packets are implemented but **Windows
physical integration certification is pending**. Local HTTP and real
Chromium desktop/phone viewport tests exercise a synthetic adapter only.
The local endpoint cannot be reached from a separate phone by design; future
owner-approved secure paired-device transport is a separate release.
No shell, named UI automation, arbitrary key macro or remote desktop selector
is exposed by this service. Do not confuse this with a deployed native VM.

Native Windows API reference used for this candidate:
[GetGUIThreadInfo](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getguithreadinfo),
[GetWindowThreadProcessId](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getwindowthreadprocessid),
[WindowFromPoint](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-windowfrompoint),
[GetAncestor](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getancestor),
[GetProcessTimes](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesstimes).
When native foreground/focus cannot be verified, the screen remains view-only.
Even between directly guarded input packets the OS or a human can change
focus; no transactional app-level effect is promised. Browser loopback
certification is a synthetic adapter only, and an actual Windows owner
fixture plus a secure paired-device transport remains required before broad
native desktop use.

### Virtual portal return-to-app input freshness

The existing virtual Fleet portal invalidates the displayed frame's input
readiness on `visibilitychange`, `pagehide`, and a persisted `pageshow`
restoration. An old displayed image is explicitly stale; touch, keyboard
send, pointer moves, and drag selection stay disabled. Old gestures are
discarded and any held selection pointer capture released. Live view on
requests a fresh frame immediately on visible return (after any already
in-flight receipt or image work settles); Live view off requires a deliberate
Refresh and does not start polling. A response or image decode started in a
different connection/lifecycle cannot reopen input. Failed refresh remains
blocked, and a tap made during the wait is never replayed.

This is client-side lifecycle freshness only. Existing virtual API endpoints,
normalized coordinate bodies, scoped operation receipts and the original
layout remain unchanged. It does not provide server-side frame identity
validation against concurrent actors changing a freshly displayed screen.
The optional owner-local native desktop portal and chart host are separate
and not modified. Fixture results use real loopback Chromium at desktop and
mobile viewport sizes with controlled visibility/decode events; actual
physical iPhone/Pocket app-switch, lock/unlock and served-version acceptance
remain to be certified before deployment.

### Optional read-only market workstation (same Fleet; default off)

The canonical virtual portal and native opt-in separation are preserved. With no
setting, Fleet creates the original tables only, does not mount chart contract
issuance/reads, and refuses previously issued chart-role credentials. Operator
and observer sessions retain their existing responses, durable controls and
receipt paths. The owner-local native service is not involved.

The optional module is a **public market observation surface**, not financial
authority or proof of ownership of an Arena account. A Fleet administrator binds
one existing seat ID and principal to one exact account label and explicit market
IDs (or an explicit all-current-public catalog scope). Issue a separate chart-role
credential with the existing grant TTL and revoke it with the existing admin
revocation route. Chart grants cannot access the virtual desktop, input, private
notes, shell, native service, financial order paths, or grant creation. Operator
and observer grants cannot access chart routes. Requests are scoped to the exact
seat, principal and immutable account label; revocation is checked again after
network/render work. No new source of private account information or trading
credentials exists.

Install the optional chart dependency (`pip install 'vlaptop[charts]'`) only when
reviewing the feature. Startup opt-in is `VLAPTOP_CHART_READ_ONLY=1` on the
existing Fleet application; do not set on a hosted service until asset/data rights,
isolated end-to-end host availability, per-IP distributed quota enforcement and
owner-approved release are verified. Internal Coinbase fallback stays disabled
at startup and only exists for the previous programmatic double opt-in research
path. No provider is called merely by constructing the extension. The test suite
injects synthetic catalog and candle/depth data; no live market data is fetched.

A chart-authenticated session opens the existing portal in a read-only market
view. Select exact authorized symbols from the searchable current catalog, or the
multi-timeframe 1h/15m/5m composite; the displayed JPEG is the actual server-rendered
frame from the same structured snapshot. The agent receives the underlying
candles/indicators and provenance via the existing scoped chart endpoints
`/v2/chart/frame` and `/v2/chart/workstation`; the standard portal validates frame
identity, increasing sequence, exact market/catalog revision and JPEG hash.
No TradingView script is added to the canonical host; this is a server-rendered
market framebuffer. The separate existing interactive chart renderer remains
available in the isolated chart research build and is not silently substituted.

The existing session epoch, visibility lifecycle and frame tickets now also
protect chart sessions: when backgrounded, chart display is hidden; Live resumes
with a current frame, manual mode requires explicit Refresh. A late decode from
a disconnected session cannot present another seat's display. A failed or revoked
chart request shows no verified frame. Credential revocation is not push-based;
an already displayed read-only observation can remain visible until a refresh,
disconnect or lifecycle invalidation. Browser clients must not treat prior
market observations as executable quotes. The scheduler remains process-local;
it is not suitable for distributed hosting without additional admission control.

Catalog revision continuity: a stale client revision returns HTTP 409 with
`code: "catalog_revision_changed"` (the prior human-readable error remains).
The portal performs at most one scoped catalog read and one frame retry in that
refresh cycle. It compares the previous exact ID, symbol, kind, venues, reported
mint, requestability, ambiguity count, catalog mode, quote and scope. The same
market and timeframe are preserved only if those fields match; unrelated
catalog changes no longer force a manual refresh. The latest response is checked
against that identity again. Removed, remapped, or ambiguous markets hide the
frame and stop Live until the user explicitly selects a market; loading a new
catalog never silently chooses another asset after initial connection.

Catalog unavailability returns a typed 409 and a retry-after hint; shared
catalog caching and provider governor remain in force. Repeated revision changes
and temporary 429/outage defer further requests for at least 60 seconds (or the
longer provider window); no repeated refresh burst from Live, manual Refresh,
or app resume. Revoked / denied chart authorization and mismatched scope stop
the chart and require reconnect rather than retrying. Existing session epoch,
lifecycle and frame tickets reject delayed previous-seat responses. This is
read-only observation resilience, not a trading or private data capability.

### Owner-local desktop return-to-app and reconnect safety

The optional owner-local native portal now invalidates its display and any
captured pointer gesture when the browser is hidden, restored from history or
returned to the foreground. It never auto-sends input or resumes an old drag.
The operator must explicitly get a current, decoded frame before a fresh
trusted gesture or text submission. The client binds frames to the authenticated
host session, increasing sequence and lifecycle/request generation; a host
restart requires reconnect. The client starts its monotonic 15-second
freshness allowance before the request, counting transport and decode delay,
and stale/failed frames cannot reauthorize input. The unchanged server still
enforces actual frame ID, pixel hash, geometry, approved foreground/focus,
journal and capability constraints.

A disconnected or replaced session cannot be unlocked by an old pending
response. An authorized input already accepted before interruption is never
replayed: the portal keeps the exact unresolved operation ID in the local
receipt record, recovers committed adapter receipts and checks for other
unresolved operations before re-enabling controls. Unreadable local receipt
state fails closed. An adapter receipt still does not certify application
effects, and an uncertain effect still requires owner review. The general Fleet,
market chart extension and Pocket protocol remain unchanged, and native mode
remains strictly loopback-only, explicit owner-local opt-in, default off.
Browser continuity was verified with a disposable synthetic adapter, not a
physical Windows desktop or actual iPhone.

### Shared virtual seat frame-bound input (negotiated, compatible)

The original Fleet operator session now advertises `frame_guard:
"vlaptop.frame-guard.v1"`. New portal operators fetch the full virtual display
with `POST /v1/screen/see {"which":"machine","guarded_input":true}`.
The response includes the workspace state from the same locked capture, an
opaque frame guard ID, seat, state generation, 30-second TTL and JPEG SHA-256.
The browser verifies the JPEG digest and decodes it before enabling input,
counting elapsed transport/decode against its conservative monotonic allowance.

For a guarded screen touch, literal type or bounded workspace-control mutation,
send the existing durable `operation_id` plus the exact `frame_guard` ID. The
host checks and consumes it under the existing seat lock: exact authenticated
grant, current state generation, state and pixel digest, process-local
freshness, and single use. Other operators' changes invalidate outstanding
tickets, including A-to-B-to-A changes through the governed host. A restart
never restores tickets. The in-memory pool is bounded to 128, and evicted or
expired tickets require a new capture. This applies to virtual full-screen
input only; no shell or alternate/native surface authority is added.

A stale guard is a durable HTTP 409 `frame_guard_stale`, `not_started:true`
refusal. It follows the existing exact operation receipt/recovery mechanism,
including replay of the same receipt without mutation. There is no automatic
input retry. The portal retains a refused text draft, labels the input as not
applied, and requires a fresh frame and deliberate new action. Live mode may
refresh the read-only display, not replay the prior action. Existing hidden /
resume, reconnect, scope and receipt controls remain. The optional chart
workstation and separately owner-local native portal are unchanged. Older
clients/servers that do not negotiate the guard keep their historical API
behavior; the new guard is not a claim of frame binding for legacy control
clients. No device or production deployment is implied.

### Live virtual display and deliberate pointer gestures

The original Live screen refresh no longer tears down a deliberate selection
drag when its 1.5-second poll arrives during pointer-down. The timer defers
only the read-only refresh while a current gesture is held, with a monotonic
10-second maximum gesture window and at most one second of post-release tap
grace. Abandoned gestures, mode switches, cancellation, hidden/history return,
reconnect and expiry release pointer capture and cancel intent. Polling
continues after the bounded hold; no catch-up actions or gesture replay occur.
An explicit manual Refresh still invalidates a gesture. The existing
frame-bound server control remains mandatory for a negotiated operator:
an independent operator changing the seat during a long gesture causes the
old frame input to be durably refused. Chart observation and owner-local
native paths are unchanged. The real loopback browser regression exercises
mouse input and mobile-emulated CDP touch, not a physical phone.

### Portal draft reconciliation

A committed response or recovered receipt may clear only the exact revision
of the associated note or keyboard input submitted by this tab. The portal
tracks the field, revision, value, operation identity and scope only in
memory; receipt storage remains operation ID and pending status. Unrelated
drafts, edited/re-entered drafts, and inputs whose association is unknown
after reload remain intact. Touch and workspace-control receipts never clear
text drafts, and committed refusals preserve them. Explicit Disconnect
still clears displayed drafts and in-memory associations. Recovery remains
read-only and never resends the operation. Keyboard send continues to use
`submit:false` and does not act on IME composition Enter.

### Authenticated draft handoff

Direct Connect clears displayed note and keyboard inputs before any
credential request. At most one previous operator's drafts are temporarily
held in tab memory, never persisted. A verified reconnect to the exact
same seat and principal as an operator can restore them after session and
receipt discovery, including a pending association only if its operation
ID and submitted revision still match. A different seat, principal, or
role discards the handoff; failed authentication keeps it hidden for a
possible same-operator reconnect. Explicit Disconnect destroys both the
display drafts and handoff, and an out-of-date authentication response
cannot restore them. Input fields are disabled while connecting and for
non-operators. No operation is resent, and the original frame freshness
and committed-receipt gates remain in force.

### Shared Fleet transport liveness and authorization

The original general portal bounds each virtual request including response
body reading: eight seconds for observations/session/receipt reads and
fifteen seconds for mutations. A timed-out read releases the busy state
without enabling stale-frame input. A timed-out mutation remains uncertain
with its existing durable operation ID; only receipt discovery/recovery
can reconcile it, never automatic resend. Explicit Disconnect aborts
outstanding virtual requests and fences late responses.

A 401 from the current authenticated virtual operator or observer stops
Live polling, hides the previous framebuffer and notes, removes the
authenticated session indicator and disables controls until a fresh
credential is supplied. Unsent operator drafts are held only by the
existing exact-scope handoff; pending receipt metadata is retained for
same-operator reconnect. Old-session failures cannot invalidate a newer
session. This is an observed-authorization fence, not a remote instantaneous
revocation signal when no requests run. Chart-specific scheduling and
the separate native desktop are unchanged.

### Explicit pre-admission refusal

The Fleet's 401 credential and 429 quota gates run before mutation
dispatch. For a valid durable POST they can echo a typed
`vlaptop.operation-admission.v1` proof containing only the caller's own
operation ID, route, `not_started` state and reason. This describes that
particular request, not a receipt or a claim about any earlier request.
The original portal uses it only for its own one-shot, current in-flight
ID, exact route and matching status/reason. It restores the prior
receipt pointer and retains the draft instead of locking on a
never-admitted operation. Credential refusal still fences the view;
the operator must reconnect and explicitly choose a new operation.
No automatic retry occurs. Missing, malformed or lost proof and a
generic 404 remain uncertain and fail closed; absence alone cannot
disprove a delayed mutation. No account data is emitted in an
unauthenticated refusal.

### Responsive pointer geometry

A virtual selection/move/tap or explicitly owner-local pointer gesture is
bound to the rendered image's exact CSS content rectangle at pointer-down,
as well as its existing frame/session/lifecycle checks. Native contain
letterboxing is excluded from the active pixel rectangle; fractional
CSS sizing is used rather than rounded client dimensions. Layout changes,
viewport resize/orientation/scroll, fullscreen and observed image size
changes cancel a held gesture or delayed tap, requiring a deliberate new
gesture. Press and release outside actual pixels never clamp to an edge.
This does not change the host's durable operation, frame freshness, scope,
or native opt-in policy. The desktop fixture renders a synthetic tall
image with real browser pointer events; no physical native device or
iPhone hardware certification is implied.
In the owner-local portal, Tap mode also rejects a swipe or an excursion that
returns to its starting point. A small hand movement is tolerated. A canceled
tap sends no input and preserves the previous receipt. Explicit Drag, Move and
Scroll modes and the loopback-only authorization boundary are unchanged.

### Virtual Fleet quota continuity

An actual scoped Fleet request-quota 429 includes a bounded
`retry_after_seconds` hint to the next server minute. The existing general
operator/observer portal uses a current-session monotonic cooldown:
Live observation waits rather than repeatedly polling, read controls
and mutations stay paused, and stale visual input remains blocked until
a new decoded frame after reset. Manual refresh and app hide/return do
not bypass cooldown. Drafts and prior receipts remain available for
reconciliation; a mutation with a valid pre-admission proof is still
definitely not started, while missing/malformed proof remains uncertain
and never retries. Explicit disconnect/re-authentication remains
available; stale responses from earlier sessions cannot pause a new
session. No chart scheduler/native-portal authority or server quota
limit is changed. A local cooldown is not a distributed admission
system; the Fleet server remains authoritative across viewers.

### Virtual keyboard duplicate-send guard
Held Enter repeats are ignored, including after a receipt re-enables input. Empty keyboard drafts do not issue a mutation; literal whitespace remains valid text. IME composition stays local. This retains the existing frame, quota, receipt and operator scope gates, and does not change native desktop or chart authority.

### Virtual touch release and tap discrimination
Some mobile browsers deliver pointerdown/move/up but omit a compatibility click after tiny movement. Virtual touch taps now use an exact short (under 400 ms), primary trusted release within six CSS pixels, rejecting excursion/coalesced movement, multi-touch, cancellation, geometry changes, stale frame and lifecycle changes. A deferred exact-intent check after the release event also rejects same-turn layout changes; compatibility click never consumes the touch intent or duplicates the action. Mouse taps retain the verified click path; native owner-local input, chart read-only authority, selection and frame/receipt guards are unchanged. Physical-device behavior still requires testing.

Owner-local display touch parity: in Tap / click mode only a touch contact shorter than 400 ms is eligible for an adapter tap, matching the virtual portal. A long press is refused before action intent, even when the position and frame remain unchanged. A second touch anywhere in the document cancels the held touch gesture before release. Single-pointer Move, Drag and Scroll modes and desktop mouse behavior remain unchanged. This was tested against the synthetic loopback adapter only, not physical Windows hardware.
