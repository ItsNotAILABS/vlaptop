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

Execution is disabled unless VLAPTOP_CONTAINER_IMAGE is an operator-approved, locally available Linux image pinned by SHA256 digest. Each command starts a fresh constrained Docker container without network or host mounts. This is NOT a hypervisor or a security certification; use a dedicated rootless container host, patched kernel and independent isolation tests. No persistent container filesystem yet. Do not use a shared production Docker daemon. SQLite saves board state and notes; one process per seat DB, restrict file permissions, back up offline. Receipts hash results, not a tamper-proof log; denied requests are not yet persisted. Crash between command and receipt remains possible. No autonomous replay.

Run: python -m pytest -q. Real Docker execution needs a separate host certification. NOVA should use only the observer credential. Never expose tokens in frontend code.
