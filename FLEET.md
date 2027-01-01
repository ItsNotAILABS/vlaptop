# vLaptop Fleet developer preview

A private seat can be shared explicitly with human operators and read-only observer agents. Each credential is scoped to exactly one seat, has an expiration, and can be revoked. The fleet is intentionally shell-disabled; the separate single-seat container host is not exposed.

Start on a trusted local host:
```sh
export VLAPTOP_ADMIN_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python -m vlaptop.fleet
```
Loopback port 8790. Use Authorization: Bearer with the admin token for POST /v2/admin/seats ({"name":"my-seat"}), POST /v2/admin/grants ({"seat":"returned-id","principal":"my-agent","role":"observer","ttl":3600}), and POST /v2/admin/revoke ({"grant_id":"returned-id"}). Tokens are returned only on issue. GET /v2/admin/seats lists provisioned seats. Seat tokens work with existing Screen client and GET /v2/session. Keep the admin credential server-side.

The fleet is a single-process preview with local SQLite, a global serialization lock, 128 seats, 32 active grants per seat and 120 requests per minute per grant. Separate seat DBs and hashed high-entropy credentials survive restart. Current releases persist per-grant minute counters and observed expiry/clock rollback state in the Fleet database; see [writer authority and admission continuity](WRITER-FENCE.md). Older preview builds do not establish the same behavior. Audit is local, not tamper-proof. No anonymous signup, TLS termination, horizontal scaling, persistent container filesystem, storage quota or public production security certification yet. Use only a trusted operator and loopback until deployment gates are met. Do not expose the legacy host.

## Recover after a disconnected portal or agent

The operator's touch, type and note-save actions now carry a caller-generated
operation ID. The portal retains the most recent opaque ID per seat/principal
in the browser's session storage (never the credential or payload). Reconnect
with a valid operator seat credential and choose **Recover last action receipt**.
A committed response returns its original receipt; an uncertain result must
not be repeated blindly. See [governed operation recovery](PRODUCTION.md).
The observer has no operation access, and the fleet shell remains disabled.
