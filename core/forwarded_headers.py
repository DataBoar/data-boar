"""
Trusted-proxy handling for forwarded transport headers.

Security posture:
- Ignore X-Forwarded-* headers by default.
- Trust X-Forwarded-Proto only when the direct client IP matches
  api.trusted_proxy_cidrs.
"""

from __future__ import annotations

from ipaddress import ip_address, ip_network
from typing import Any

from utils.logger import get_logger

_MAX_WARNED_PEERS = 32
_warned_peers: set[str] = set()


def _trusted_proxy_networks(config: dict[str, Any]) -> list[Any]:
    api_cfg = config.get("api")
    if not isinstance(api_cfg, dict):
        return []
    raw = api_cfg.get("trusted_proxy_cidrs")
    if isinstance(raw, str):
        candidates = [raw]
    elif isinstance(raw, list):
        candidates = [str(x) for x in raw]
    else:
        candidates = []
    networks: list[Any] = []
    for item in candidates:
        value = item.strip()
        if not value:
            continue
        try:
            networks.append(ip_network(value, strict=False))
        except ValueError:
            continue
    return networks


def _client_ip_from_request(request: Any):
    client = getattr(request, "client", None)
    host = getattr(client, "host", None) if client is not None else None
    if not host:
        return None
    try:
        return ip_address(str(host))
    except ValueError:
        return None


def forwarded_proto_posture(request: Any, config: dict[str, Any]) -> dict[str, Any]:
    """
    Return trust posture for X-Forwarded-Proto and the effective request scheme.
    """
    networks = _trusted_proxy_networks(config)
    client_ip = _client_ip_from_request(request)
    trusted_proxy_match = bool(
        networks
        and client_ip is not None
        and any(client_ip in network for network in networks)
    )
    raw_header = (request.headers.get("x-forwarded-proto") or "").strip().lower()
    # Proxy chains may send comma-separated values; first entry represents client-facing scheme.
    forwarded_proto = raw_header.split(",", 1)[0].strip() if raw_header else ""
    forwarded_valid = forwarded_proto in {"http", "https"}
    use_forwarded_proto = bool(
        forwarded_proto and forwarded_valid and trusted_proxy_match
    )
    effective_scheme = forwarded_proto if use_forwarded_proto else request.url.scheme
    return {
        "trusted_proxy_configured": bool(networks),
        "trusted_proxy_match": trusted_proxy_match,
        "forwarded_proto_header_present": bool(forwarded_proto),
        "forwarded_proto_header": forwarded_proto or None,
        "forwarded_proto_trusted": use_forwarded_proto,
        "effective_scheme": effective_scheme,
    }


def warn_undeclared_proxy(request: Any, config: dict[str, Any]) -> None:
    """Warn once for each peer that sends forwarded headers and is not declared.

    Without this the headers are ignored in silence, and all users of that proxy
    count as one address. Header values come from the client and are not logged.
    """
    names = [
        name
        for name in ("X-Forwarded-For", "X-Forwarded-Proto")
        if request.headers.get(name)
    ]
    peer = _client_ip_from_request(request) if names else None
    if peer is None or str(peer) in _warned_peers:
        return
    if len(_warned_peers) >= _MAX_WARNED_PEERS:
        return
    if any(peer in network for network in _trusted_proxy_networks(config)):
        return
    # uvicorn applies the header of a proxy on this machine by itself. The peer is
    # then the user, who must not be added to the key.
    sent = request.headers.get("X-Forwarded-For") or ""
    if str(peer) in {part.strip() for part in sent.split(",")}:
        return
    _warned_peers.add(str(peer))
    get_logger().warning(
        "%s received from %s, which is not in api.trusted_proxy_cidrs, and ignored. "
        "If this is your reverse proxy, add its address to that key; until then, all "
        "its users count as one address. If it is not, do not add it.",
        " and ".join(names),
        peer,
    )


def client_host_for_auth(request: Any, config: dict[str, Any]) -> str:
    """Peer address. X-Forwarded-For counts only from a trusted proxy.

    Walk the header from the right and take the first address that is not in
    the trusted networks. A forged left-hand entry does not change the result.
    An invalid entry, or no trusted network, falls back to the direct peer.
    """
    direct = _client_ip_from_request(request)
    direct_s = str(direct) if direct is not None else "unknown"
    networks = _trusted_proxy_networks(config)
    trusted = bool(
        networks and direct is not None and any(direct in net for net in networks)
    )
    if not trusted:
        return direct_s
    raw = (request.headers.get("x-forwarded-for") or "").strip()
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    for item in reversed(parts):
        try:
            addr = ip_address(item)
        except ValueError:
            return direct_s
        if any(addr in net for net in networks):
            continue
        return str(addr)
    return direct_s
