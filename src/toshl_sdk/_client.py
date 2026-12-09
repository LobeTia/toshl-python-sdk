"""Synchronous client and authenticated profile resource."""

from types import TracebackType
from typing import Self

import httpx

from ._budgets import _BudgetHistory, _Budgets
from ._currencies import _Currencies
from ._entries import _Entries
from ._oauth import OAuthCredentials
from ._profile import Profile, _parse_profile
from ._rate_limit import RateLimit
from ._resources import _Accounts, _Categories, _Tags
from ._retry import RetryPolicy
from ._summary import _Summary
from ._transport import _Transport


class _MeResource:
    def __init__(self, transport: _Transport) -> None:
        self._transport = transport

    def get(self) -> Profile:
        """Read the authenticated profile; requires Toshl permission ``user:r``."""
        return _parse_profile(self._transport.get("/me"))


def _check_arguments(
    token: object,
    oauth: object,
    http_client: object,
    transport: object,
    retry: RetryPolicy | None,
) -> RetryPolicy:
    """Validate the constructor arguments both clients share; return the policy."""
    if token is not None and oauth is not None:
        raise ValueError("Supply either token or oauth, not both.")
    if oauth is not None:
        if not isinstance(oauth, OAuthCredentials):
            raise TypeError("oauth must be OAuthCredentials or None.")
    elif token is None:
        raise TypeError("Supply a personal token or oauth credentials.")
    elif not isinstance(token, str):
        raise TypeError("Token must be a string.")
    elif not token.strip():
        raise ValueError("Token must not be blank.")
    if http_client is not None and transport is not None:
        raise ValueError("Supply either http_client or transport, not both.")
    if retry is None:
        return RetryPolicy()
    if not isinstance(retry, RetryPolicy):
        raise TypeError("retry must be a RetryPolicy or None.")
    return retry


class ToshlClient:
    """Reusable Toshl client. Injected HTTP clients remain caller-owned.

    Reads are retried according to ``retry``; None means ``RetryPolicy()``.
    Pass exactly one of ``token`` (a personal token) and ``oauth`` (caller-owned
    OAuth tokens, refreshed on demand).
    """

    def __init__(
        self,
        *,
        token: str | None = None,
        oauth: OAuthCredentials | None = None,
        http_client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: httpx.Timeout | float | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        retry = _check_arguments(token, oauth, http_client, transport, retry)
        self._transport = _Transport(
            token, oauth, http_client, transport, timeout, retry
        )
        self.me: _MeResource = _MeResource(self._transport)
        self.accounts: _Accounts = _Accounts(self._transport)
        self.categories: _Categories = _Categories(self._transport)
        self.tags: _Tags = _Tags(self._transport)
        self.entries: _Entries = _Entries(self._transport)
        self.budgets: _Budgets = _Budgets(self._transport)
        self.budget_history: _BudgetHistory = _BudgetHistory(self._transport)
        self.currencies: _Currencies = _Currencies(self._transport)
        self.summary: _Summary = _Summary(self._transport)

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
