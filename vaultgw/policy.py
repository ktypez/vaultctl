"""Tier policy — coarse and default-deny (``docs/gateway.md`` §7).

Tiers, weakest to strongest: ``none < service < agent < trusted``. An entry
declares ``tier_min`` — the minimum principal tier allowed to use it. A
principal may use an entry when its tier ranks at or above that minimum.
Anything unrecognised ranks below ``none`` and is therefore denied.
"""
from __future__ import annotations

TIER_ORDER = ("none", "service", "agent", "trusted")

__all__ = ["TIER_ORDER", "tier_rank", "tier_allows", "valid_tier"]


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
