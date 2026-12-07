"""Synchronous client and authenticated profile resource."""

from types import TracebackType
from typing import Self

import httpx

from ._budgets import _BudgetHistory, _Budgets, _Currencies, _Summary
from ._entries import _Entries
from ._profile import Profile, _parse_profile
from ._rate_limit import RateLimit
from ._resources import _Accounts, _Categories, _Tags
from ._retry import RetryPolicy
from ._transport import _Transport


class _MeResource:
    def __init__(self, transport: _Transport) -> None:
        self._transport = transport

    def get(self) -> Profile:
        """Read the authenticated profile; requires Toshl permission ``user:r``."""
        return _parse_profile(self._transport.get("/me"))


class ToshlClient:
    """Reusable Toshl client. Injected HTTP clients remain caller-owned.

    Reads are retried according to ``retry``; None means ``RetryPolicy()``.
    """

    def __init__(
        self,
        *,
        token: str,
        http_client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: httpx.Timeout | float | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        if not isinstance(token, str):
            raise TypeError("Token must be a string.")
        if not token.strip():
            raise ValueError("Token must not be blank.")
        if http_client is not None and transport is not None:
            raise ValueError("Supply either http_client or transport, not both.")
        if retry is None:
            retry = RetryPolicy()
        elif not isinstance(retry, RetryPolicy):
            raise TypeError("retry must be a RetryPolicy or None.")
        self._transport = _Transport(token, http_client, transport, timeout, retry)
        self.me = _MeResource(self._transport)
        self.accounts = _Accounts(self._transport)
        self.categories = _Categories(self._transport)
        self.tags = _Tags(self._transport)
        self.entries = _Entries(self._transport)
        self.budgets = _Budgets(self._transport)
        self.budget_history = _BudgetHistory(self._transport)
        self.currencies = _Currencies(self._transport)
        self.summary = _Summary(self._transport)

    @property
    def rate_limit(self) -> RateLimit | None:
        """Quota from the latest HTTP response; None before any or if absent."""
        return self._transport.rate_limit

    def close(self) -> None:
        """Close owned resources; subsequent requests fail locally."""
        self._transport.close()

    def __enter__(self) -> Self:
        self._transport.check_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
