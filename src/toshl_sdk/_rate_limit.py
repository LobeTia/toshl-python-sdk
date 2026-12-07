"""Rate-limit metadata parsed from response headers."""

from dataclasses import dataclass

import httpx

from ._retry import _parse_non_negative_int


@dataclass(frozen=True)
class RateLimit:
    """Quota reported by the API; Toshl documents no reset header."""

    limit: int | None
    remaining: int | None


def _optional_count(headers: httpx.Headers, name: str) -> int | None:
    value = headers.get(name)
    return None if value is None else _parse_non_negative_int(value)


def _parse_rate_limit(headers: httpx.Headers) -> RateLimit | None:
    limit = _optional_count(headers, "X-RateLimit-Limit")
    remaining = _optional_count(headers, "X-RateLimit-Remaining")
    if limit is None and remaining is None:
        return None
    return RateLimit(limit=limit, remaining=remaining)
