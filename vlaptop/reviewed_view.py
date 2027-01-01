"""Read-only interoperability review for already-authenticated native responses.

This module does not issue a network request, carry a grant, acquire a writer,
mount a remote browser, or grant input. A caller must use its existing trusted
host transport and obtain a fresh response; this projection is not authority.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

NATIVE_PROTOCOL = "SCREEN-KERNEL/1.2"
NATIVE_SCHEMA = "pocket.screen.kernel.v1"
MAX_OBSERVATION_NS = 15_000_000_000

@dataclass(frozen=True)
class ReviewedView:
    protocol: str
    product_version: str
    role: str
    expires: int
    compact_frame: bool
    input_authority: bool = False
    live_view_url: None = None

def review_fleet_view(session, kernel, *, expected_seat, expected_principal, now_ns):
    """Return a native view-only capability projection, never a grant.

    Validates the existing Fleet session and existing kernel receipt together.
    The receipt hash is integrity metadata, not a signature or proof of host
    identity. Both inputs must originate from one trusted authorized session.
    """
    if type(now_ns) is not int or now_ns <= 0 or not isinstance(session, dict) or not isinstance(kernel, dict):
        return None
    if not isinstance(expected_seat, str) or not re.fullmatch(r"[0-9a-f]{32}", expected_seat) or not isinstance(expected_principal, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", expected_principal):
        return None
    role, expires = session.get("role"), session.get("expires")
    if (session.get("ok") is not True or role not in ("observer", "operator")
        or type(expires) is not int or not now_ns < expires*1_000_000_000
        or session.get("seat") != expected_seat or session.get("principal") != expected_principal
        or session.get("surface") != "virtual-framebuffer" or session.get("native_desktop") is not False
        or session.get("execution") != "disabled"):
        return None
    if role == "observer" and "frame_guard" in session:
        return None
    if (kernel.get("ok") is not True or kernel.get("protocol") != NATIVE_PROTOCOL
        or kernel.get("schema") != NATIVE_SCHEMA or kernel.get("product") != "vLaptop"
        or kernel.get("version") != "1.3.0"
        or kernel.get("seat") != expected_seat or kernel.get("principal") != expected_principal):
        return None
    receipt, hw = kernel.get("receipt"), kernel.get("hardware")
    if not isinstance(receipt, dict) or not isinstance(hw, dict):
        return None
    observed = receipt.get("time_ns")
    if (receipt.get("schema") != "vlaptop.receipt.v1" or receipt.get("role") != role
        or receipt.get("seat") != expected_seat or receipt.get("method") != "GET"
        or receipt.get("path") != "/v1/screen/kernel" or receipt.get("status") != 200
        or receipt.get("ok") is not True or type(observed) is not int
        or not 0 <= now_ns-observed <= MAX_OBSERVATION_NS):
        return None
    if (hw.get("schema") != "vlaptop.hardware.v1" or hw.get("native_desktop") is not False
        or hw.get("display") != {"w":320,"h":184,"kind":"framebuffer"}):
        return None
    # Fleet appends seat/principal after GovernedKernel builds its receipt.
    try:
        content = {k:v for k,v in kernel.items() if k not in ("receipt","seat","principal")}
        raw = json.dumps(content, sort_keys=True, separators=(",",":"), ensure_ascii=True).encode()
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return None
    if len(raw)>65536 or receipt.get("result_sha256") != sha256(raw).hexdigest():
        return None
    # No inheritance of verbs or frame guard: even an operator is view-only here.
    return ReviewedView(NATIVE_PROTOCOL, "1.3.0", role, expires, session.get("compact_frame") == "vlaptop.compact-frame.v1")

def hosted_live_view_state(url):
    """Classify an opaque URL supplied by an existing owner-reviewed provider UI.

    No raw URL, session ID, path, query, or credential is returned. A classified
    URL is NOT authorized, authenticated, safe to dereference, or wire-compatible.
    Actual navigation remains with the provider's human owner UI.
    """
    if url is None or url == "":
        return "unavailable"
    if not isinstance(url,str) or len(url)>4096 or any(ord(c)<=32 or ord(c)==127 for c in url) or "\\" in url:
        return "unverified"
    try:
        parsed=urlsplit(url)
        if parsed.scheme!="https" or parsed.netloc!="live.browser.run" or parsed.hostname!="live.browser.run" or parsed.username or parsed.password or parsed.port or not parsed.path.startswith("/"):
            return "unverified"
    except (ValueError, UnicodeError):
        return "unverified"
    return "owner-provider-ui-only"
