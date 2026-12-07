"""Capability-placeholder substitution — pure and transport-independent.

The proxy (:mod:`vaultgw.proxy`) adapts mitmproxy flows to these helpers, so the
one piece that touches a secret lives here and is tested without a running
proxy. Substitution replaces each ``vlt_…`` placeholder string with the real
value in a header value, a URL/path, or a body; nothing else is rewritten.
"""
from __future__ import annotations

from typing import Mapping

__all__ = ["substitute_bytes", "substitute_text"]


def substitute_bytes(data: bytes, mapping: Mapping[str, str]) -> bytes:
    """Replace every placeholder key in ``data`` with its value."""
    if not data or not mapping:
        return data
    for token, value in mapping.items():
        data = data.replace(token.encode("ascii"), value.encode("utf-8"))
    return data


def substitute_text(text: str, mapping: Mapping[str, str]) -> str:
    """Replace every placeholder key in the string ``text`` with its value."""
    if not text or not mapping:
        return text
    for token, value in mapping.items():
        text = text.replace(token, value)
    return text
