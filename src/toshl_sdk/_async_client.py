"""Asynchronous client: ``AsyncToshlClient`` mirrors ``ToshlClient``."""

from types import TracebackType
from typing import Self

import httpx

from ._async_resources import (
    _AsyncAccounts,
    _AsyncBudgetHistory,
    _AsyncBudgets,
    _AsyncCategories,
    _AsyncCurrencies,
    _AsyncEntries,
    _AsyncMe,
    _AsyncSummary,
    _AsyncTags,
)
from ._async_transport import _AsyncTransport
from ._client import _check_arguments
from ._oauth import OAuthCredentials
from ._rate_limit import RateLimit
from ._retry import RetryPolicy


class AsyncToshlClient:
    """Reusable asynchronous Toshl client for one event loop.

    Takes the keywords of ``ToshlClient`` with ``httpx.AsyncClient`` and
    ``httpx.AsyncBaseTransport`` in place of the blocking types. Resources have
    the same names and parameters; their methods are coroutines, except
    ``iter_pages``, ``iter_all`` and ``sync``, which return async iterators.
    Injected HTTP clients remain caller-owned. Use ``async with`` or
    ``await client.aclose()``.
    """

    def __init__(
        self,
        *,
        token: str | None = None,
        oauth: OAuthCredentials | None = None,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout | float | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        retry = _check_arguments(token, oauth, http_client, transport, retry)
        if http_client is not None and not isinstance(http_client, httpx.AsyncClient):
            raise TypeError("http_client must be an httpx.AsyncClient or None.")
        if transport is not None and not isinstance(
            transport, httpx.AsyncBaseTransport
        ):
            raise TypeError("transport must be an httpx.AsyncBaseTransport or None.")
        self._transport = _AsyncTransport(
            token, oauth, http_client, transport, timeout, retry
        )
        self.me: _AsyncMe = _AsyncMe(self._transport)
        self.accounts: _AsyncAccounts = _AsyncAccounts(self._transport)
        self.categories: _AsyncCategories = _AsyncCategories(self._transport)
        self.tags: _AsyncTags = _AsyncTags(self._transport)
        self.entries: _AsyncEntries = _AsyncEntries(self._transport)
        self.budgets: _AsyncBudgets = _AsyncBudgets(self._transport)
        self.budget_history: _AsyncBudgetHistory = _AsyncBudgetHistory(self._transport)
        self.currencies: _AsyncCurrencies = _AsyncCurrencies(self._transport)
        self.summary: _AsyncSummary = _AsyncSummary(self._transport)

    @property
    def rate_limit(self) -> RateLimit | None:
        """Quota from the latest HTTP response; None before any or if absent."""
        return self._transport.rate_limit

    async def aclose(self) -> None:
        """Close owned resources; subsequent requests fail locally."""
        await self._transport.aclose()

    async def __aenter__(self) -> Self:
        self._transport.check_open()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()
