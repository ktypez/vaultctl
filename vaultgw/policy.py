"""Tier policy — coarse and default-deny (``docs/gateway.md`` §7).

Tiers, weakest to strongest: ``none < service < agent < trusted``. An entry
declares ``tier_min`` — the minimum principal tier allowed to use it. A
principal may use an entry when its tier ranks at or above that minimum.
Anything unrecognised ranks below ``none`` and is therefore denied.
"""
from __future__ import annotations

TIER_ORDER = ("none", "service", "agent", "trusted")

__all__ = ["TIER_ORDER", "tier_rank", "tier_allows", "valid_tier",
           "normalize_host", "host_allowed"]


def tier_rank(tier) -> int:
    try:
        return TIER_ORDER.index(tier)
    except ValueError:
        return -1


def valid_tier(tier) -> bool:
    return tier in TIER_ORDER


def tier_allows(principal_tier, entry_tier_min) -> bool:
    """True when `principal_tier` is strong enough for `entry_tier_min`."""
    if not valid_tier(principal_tier) or not valid_tier(entry_tier_min):
        return False
    return TIER_ORDER.index(principal_tier) >= TIER_ORDER.index(entry_tier_min)


def normalize_host(host) -> str:
    """Lower-case host, dropping any port, IPv6 brackets and trailing dot."""
    h = (host or "").strip().lower()
    if h.startswith("["):                      # [::1]:443
        h = h[1:].split("]", 1)[0]
    elif h.count(":") == 1:                    # host:port (not bare IPv6)
        h = h.split(":", 1)[0]
    return h.rstrip(".")


def host_allowed(pattern, host) -> bool:
    """True if ``host`` matches the entry's pinned ``pattern``.

    The pattern is one host, or several comma-separated hosts, and may use a
    leading ``*.`` wildcard for subdomains (``*.example.com`` also matches the
    apex ``example.com``). Anything empty or unrecognised matches nothing.
    """
    host = normalize_host(host)
    if not host:
        return False
    for part in str(pattern or "").split(","):
        part = normalize_host(part)
        if not part:
            continue
        if part.startswith("*."):
            base = part[2:]
            if base and (host == base or host.endswith("." + base)):
                return True
        elif part == host:
            return True
    return False
