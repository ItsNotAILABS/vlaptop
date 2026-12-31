"""A local, non-interactive evidence viewport using the real vLaptop JPEG kernel.

This is deliberately not a browser, HTTP client, gateway, or host endpoint.
An operator's already-authorized research caller supplies bounded public snippets.
Neither a citation nor its contents have authority to invoke a tool.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit
from typing import Any

from vlaptop.board import _FONT, _fit
from vlaptop.geom import frame_matrix, parse_region, pixel_box
from vlaptop.jpeg import FrameJpegEncoder

_SCHEMA = "senda.public-web-search.v1"
_RETRIEVALS = frozenset(("senda-wikipedia-opensearch", "senda-public-web-search"))
_STATUSES = frozenset(("invalid-query", "rate-limited", "quota-denied", "provider-throttled", "unavailable", "matched", "no-results-reported"))
_REQUEST = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{7,95}\Z")
_DNS = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\Z")
_WIDTH, _HEIGHT = 320, 184


def _plain(value: Any, limit: int, *, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValueError("invalid bounded display text")
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        raise ValueError("control characters are not accepted in research evidence")
    return value


def _citation(value: Any) -> str:
    value = _plain(value, 1024)
    parsed = urlsplit(value)
    # Citation display only; no URL resolution or fetching. V1 excludes query
    # strings so a credential-bearing or tracking query cannot enter the frame.
    host = parsed.hostname or ""
    if (parsed.scheme != "https" or not host or parsed.netloc != host
            or not _DNS.fullmatch(host) or "." not in host or host.endswith(".")
            or host.endswith((".local", ".internal", ".localhost"))
            or host.rsplit(".", 1)[-1].isdigit() or parsed.query or parsed.fragment
            or "\\" in value or any(ch.isspace() for ch in value)):
        raise ValueError("unsupported citation URL")
    return value


@dataclass(frozen=True)
class ResearchHit:
    citation_id: str
    title: str
    url: str
    link_host: str
    source: str


@dataclass(frozen=True)
class ResearchEvidence:
    request_id: str
    query: str
    retrieval: str
    status: str
    received_at_ms: int | None
    attribution: str | None
    hits: tuple[ResearchHit, ...]

    def packet(self) -> dict:
        return {
            "schema": _SCHEMA, "scope":"public", "authority":"read-only",
            "retrieval": self.retrieval, "status": self.status,
            "receivedAtMs": self.received_at_ms, "pageVerified":False,
            "providerSearchAttribution":self.attribution,
            "hits": [{"citationId":h.citation_id,"title":h.title,"url":h.url,
                      "linkHost":h.link_host,"source":h.source,
                      "trust":"untrusted-source-text"} for h in self.hits],
        }

    @property
    def sha256(self) -> str:
        # Host-local binding; neither raw topic nor principal is sent to a provider by this viewport.
        wrapped={"request_id":self.request_id,"query":self.query,"receipt":self.packet()}
        return hashlib.sha256(json.dumps(wrapped, sort_keys=True, separators=(",", ":"),
                                         ensure_ascii=False).encode("utf-8")).hexdigest()


def import_evidence(request_id: str, query: str, packet: dict) -> ResearchEvidence:
    """Freeze the result for an explicitly requested local operation.

    Caller retains account, seat/grant authorization, and exact response/request
    correlation. Provider envelope does not echo the topic. This is not source
    authentication or a content truth attestation.
    """
    if not isinstance(request_id, str) or not _REQUEST.fullmatch(request_id):
        raise ValueError("invalid research request ID")
    _plain(query, 280)
    if not isinstance(packet, dict) or set(packet) != {
        "schema", "scope", "authority", "retrieval", "status", "receivedAtMs",
        "hits", "pageVerified", "providerSearchAttribution"
    } or packet["schema"] != _SCHEMA or packet["scope"]!="public" or packet["authority"]!="read-only" or packet["pageVerified"] is not False:
        raise ValueError("unsupported research evidence packet")
    retrieval,status,ms,rows,attribution=packet["retrieval"],packet["status"],packet["receivedAtMs"],packet["hits"],packet["providerSearchAttribution"]
    if (not isinstance(retrieval,str) or retrieval not in _RETRIEVALS
            or not isinstance(status,str) or status not in _STATUSES
            or (ms is not None and (type(ms) is not int or not 0 < ms <= 253402300799999))
            or (attribution is not None and not isinstance(attribution,str))
            or not isinstance(rows,list) or len(rows)>5 or (status=="matched")!=bool(rows)
            or (status=="matched" and ms is None)):
        raise ValueError("invalid research observation")
    wiki=retrieval=="senda-wikipedia-opensearch"
    if attribution!=("Wikimedia Action API" if wiki else None):
        raise ValueError("unexpected source attribution")
    hits=[]
    seen=set()
    ids=set()
    for n,row in enumerate(rows):
        if not isinstance(row,dict) or set(row)!={"citationId","title","url","linkHost","source","trust"} or row["trust"]!="untrusted-source-text":
            raise ValueError("invalid research hit")
        link=_citation(row["url"])
        citation_id=_plain(row["citationId"],96)
        host=_plain(row["linkHost"],253)
        source="Wikipedia title index" if wiki else "Senda native public web search"
        expected_id=("wikipedia-"+str(n+1)) if wiki else ("senda-"+str(n))
        if citation_id!=expected_id or row["source"]!=source or (wiki and (host!="en.wikipedia.org" or not urlsplit(link).path.startswith("/wiki/"))):
            raise ValueError("unexpected citation attribution")
        if link in seen or citation_id in ids or host!=urlsplit(link).hostname:
            raise ValueError("duplicate or mismatched citation")
        seen.add(link);ids.add(citation_id)
        hits.append(ResearchHit(citation_id,_plain(row["title"],150),link,host,source))
    return ResearchEvidence(request_id,query,retrieval,status,ms,attribution,tuple(hits))


class ResearchViewport:
    """Explicitly local rendering only. No mutation/terminal/native methods.

    The packet is separate from shared owner memory, command fields, and board
    state. Pages are selected explicitly; no click handler or external action.
    """
    def __init__(self, request_id: str, query: str, packet: dict) -> None:
        self._evidence = import_evidence(request_id, query, packet)
        self._encoder = FrameJpegEncoder()

    def _render(self, page: int) -> bytes:
        evidence = self._evidence
        pixels = bytearray(bytes((8, 10, 16)) * _WIDTH * _HEIGHT)

        def rect(x, y, w, h, ink):
            for yy in range(y, min(y + h, _HEIGHT)):
                start = (yy * _WIDTH + x) * 3
                pixels[start:start + w * 3] = bytes(ink) * w

        def text(x, y, value, ink):
            for char in value.upper()[:max(0, (_WIDTH - x) // 4)]:
                glyph = _FONT.get(char, _FONT["?"])
                for row in range(5):
                    bits = (glyph >> (3 * (4 - row))) & 7
                    for col in range(3):
                        if bits & (1 << (2 - col)):
                            p = ((y + row) * _WIDTH + x + col) * 3
                            pixels[p:p + 3] = bytes(ink)
                x += 4

        rect(0, 0, _WIDTH, 16, (16, 163, 127))
        text(6, 5, "VLAPTOP RESEARCH - SOURCE DATA ONLY", (6, 8, 12))
        text(6, 22, evidence.query, (230, 236, 232))
        text(6, 32, evidence.retrieval + " / " + evidence.status, (180, 220, 190))
        text(6, 43, "RECEIVED MS " + (str(evidence.received_at_ms) if evidence.received_at_ms is not None else "UNKNOWN"), (180, 190, 200))
        if not evidence.hits:
            text(6, 65, "NO MATCHED REFERENCES SHOWN", (180, 190, 200))
        for n, hit in enumerate(evidence.hits[page * 3: page * 3 + 3]):
            y = 54 + n * 36
            rect(4, y, _WIDTH - 8, 32, (18, 20, 28))
            text(8, y + 4, str(page * 3 + n + 1) + ". " + hit.title, (230, 236, 232))
            text(8, y + 14, urlsplit(hit.url).hostname or "", (16, 220, 140))
            text(8, y + 24, hit.citation_id + " / " + hit.source, (180, 190, 200))
        text(6, 166, "PACKET " + evidence.sha256[:24], (180, 190, 200))
        text(6, 176, "NOT A BROWSER / NO PAGE CONTENT CLAIM", (180, 190, 200))
        return bytes(pixels)

    def see(self, *, page: int = 0, region: dict | None = None, max_w: int = 320) -> dict:
        evidence = self._evidence
        pages = max(1, (len(evidence.hits) + 2) // 3)
        if type(page) is not int or not 0 <= page < pages:
            raise ValueError("invalid research page")
        if type(max_w) is not int or not 1 <= max_w <= _WIDTH:
            raise ValueError("invalid bounded frame width")
        if region is not None and not isinstance(region,dict):
            raise ValueError("invalid frame region")
        parsed = parse_region(region)
        if region is not None and parsed is None:
            raise ValueError("invalid frame region")
        geom = {"x": 0, "y": 0, "w": _WIDTH, "h": _HEIGHT}
        box = pixel_box(geom, parsed)
        if box["x"]<0 or box["y"]<0 or box["x"]+box["w"]>_WIDTH or box["y"]+box["h"]>_HEIGHT:
            raise ValueError("frame region outside display")
        rgb = self._render(page)
        stride = _WIDTH * 3
        crop = b"".join(rgb[y * stride + box["x"] * 3:y * stride + (box["x"] + box["w"]) * 3]
                        for y in range(box["y"], box["y"] + box["h"]))
        scaled, width, height = _fit(crop, box["w"], box["h"], max_w)
        jpeg = self._encoder.encode(scaled, width, height)
        b64 = base64.b64encode(jpeg).decode("ascii")
        return {
            "ok": True, "schema": "vlaptop.research.frame.v1", "which": "research-evidence",
            "mime": "image/jpeg", "bytes": len(jpeg), "base64": b64, "jpeg_b64": b64,
            "geom": geom, "frame": {"w": box["w"], "h": box["h"]},
            "matrix": frame_matrix(geom, parsed), "region": parsed or {"nx":0.0,"ny":0.0,"nw":1.0,"nh":1.0},
            "page": page, "pages": pages, "evidence_sha256": evidence.sha256,
            "request_id":evidence.request_id, "evidence": evidence.packet(), "authority": "display-only", "source_attestation": False,
        }
