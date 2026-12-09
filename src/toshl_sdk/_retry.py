"""Retry policy, Retry-After parsing and backoff computation."""

import asyncio
import math
import numbers
import random
import re
import time
from calendar import monthrange, timegm
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})

_MONTHS = {
    name: number
    for number, name in enumerate(
        (
            "Jan",
            "Feb",
            "Mar",
            "Apr",
            "May",
            "Jun",
            "Jul",
            "Aug",
            "Sep",
            "Oct",
            "Nov",
            "Dec",
        ),
        start=1,
    )
}
_DAY = r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)"
_LONG_DAY = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
_MONTH = r"(?P<month>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
_TIME = r"(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2})"
# The three HTTP-date formats of RFC 9110 section 5.6.7, matched exactly.
_IMF_FIXDATE = re.compile(
    rf"{_DAY}, (?P<day>[0-9]{{2}}) {_MONTH} (?P<year>[0-9]{{4}}) {_TIME} GMT"
)
_RFC850_DATE = re.compile(
    rf"{_LONG_DAY}, (?P<day>[0-9]{{2}})-{_MONTH}-(?P<year>[0-9]{{2}}) {_TIME} GMT"
)
_ASCTIME_DATE = re.compile(
    rf"{_DAY} {_MONTH} (?P<day>[ 0-9][0-9]) {_TIME} (?P<year>[0-9]{{4}})"
)


def _check_duration(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise TypeError(f"{name} must be a real number of seconds.")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative.")


@dataclass(frozen=True, kw_only=True)
class RetryPolicy:
    """Bounded retries for idempotent reads.

    ``max_retries=0`` makes exactly one request per call. ``sleep`` (used by
    ``ToshlClient``), ``async_sleep`` (used by ``AsyncToshlClient``), ``clock``
    (epoch seconds) and ``jitter`` (a value in [0, 1]) are injectable.
    """

    max_retries: int = 2
    initial_backoff: float = 0.5
    max_backoff: float = 8.0
    wait_budget: float = 30.0
    sleep: Callable[[float], None] = time.sleep
    async_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    clock: Callable[[], float] = time.time
    jitter: Callable[[], float] = random.random

    def __post_init__(self) -> None:
        if isinstance(self.max_retries, bool) or not isinstance(self.max_retries, int):
            raise TypeError("max_retries must be an int.")
        if self.max_retries < 0:
            raise ValueError("max_retries must be non-negative.")
        _check_duration("initial_backoff", self.initial_backoff)
        _check_duration("max_backoff", self.max_backoff)
        _check_duration("wait_budget", self.wait_budget)
        for name in ("sleep", "async_sleep", "clock", "jitter"):
            if not callable(getattr(self, name)):
                raise TypeError(f"{name} must be callable.")


def _is_retryable_status(status_code: int) -> bool:
    return status_code in _RETRYABLE_STATUSES


def _backoff(policy: RetryPolicy, retry_number: int) -> float:
    """Jittered exponential delay before retry ``retry_number`` (from 1)."""
    try:
        base = float(policy.initial_backoff) * 2.0 ** (retry_number - 1)
    except OverflowError:
        base = math.inf if policy.initial_backoff > 0 else 0.0
    return float(policy.jitter()) * min(float(policy.max_backoff), base)


def _strip_ows(value: str) -> str:
    return value.strip(" \t")


def _is_digits(text: str) -> bool:
    return text.isascii() and text.isdigit()


def _parse_non_negative_int(value: str) -> int | None:
    """Parse ``1*DIGIT`` (ASCII), ignoring surrounding optional whitespace."""
    text = _strip_ows(value)
    if not _is_digits(text):
        return None
    try:
        return int(text)
    except ValueError:  # beyond the interpreter's integer string limit
        return None


def _parse_http_date(text: str, now: float) -> float | None:
    """Return the epoch seconds of an RFC 9110 HTTP-date, or None."""
    match = (
        _IMF_FIXDATE.fullmatch(text)
        or _RFC850_DATE.fullmatch(text)
        or _ASCTIME_DATE.fullmatch(text)
    )
    if match is None:
        return None
    year = int(match["year"])
    if len(match["year"]) == 2:
        # RFC 9110: a two-digit year more than 50 years ahead is in the past.
        current = time.gmtime(now).tm_year
        year += current - current % 100
        if year > current + 50:
            year -= 100
    month = _MONTHS[match["month"]]
    day = int(match["day"])
    hour, minute, second = (int(match[key]) for key in ("hour", "minute", "second"))
    if not (
        1 <= day <= monthrange(year, month)[1]
        and hour <= 23
        and minute <= 59
        and second <= 59
    ):
        return None
    return float(timegm((year, month, day, hour, minute, second, 0, 0, 0)))


def _parse_retry_after(value: str | None, clock: Callable[[], float]) -> float | None:
    """Delay in seconds from a Retry-After value; None if absent or invalid."""
    if value is None:
        return None
    text = _strip_ows(value)
    if _is_digits(text):
        try:
            return float(int(text))
        except (ValueError, OverflowError):  # valid but too large to represent
            return math.inf
    if not text.isascii():
        return None
    now = float(clock())
    moment = _parse_http_date(text, now)
    if moment is None:
        return None
    return max(0.0, moment - now)
