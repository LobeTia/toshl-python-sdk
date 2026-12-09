"""Asynchronous HTTP transport: the I/O twin of ``_transport._Transport``.

Everything that is not I/O (request building, response handling, error mapping,
retry and replay decisions, the OAuth state machine) is shared with the
blocking transport. Nothing here blocks the event loop, and cancellation is
never caught: ``asyncio.CancelledError`` always propagates.
"""

from collections.abc import Callable

import httpx

from . import errors
from ._oauth import OAuthCredentials, _AsyncOAuthSession
from ._rate_limit import RateLimit, _parse_rate_limit
from ._retry import RetryPolicy
from ._transport import (
    _SEND_ERRORS,
    _Bearer,
    _Call,
    _Marker,
    _must_replay,
    _Reply,
    _retry_delay,
    _send_failure,
    _token_failure,
    _TransportBase,
    _WritePlan,
    _Written,
)


class _AsyncTransport(_TransportBase):
    rate_limit: RateLimit | None

    def __init__(
        self,
        token: str | None,
        oauth: OAuthCredentials | None,
        http_client: httpx.AsyncClient | None,
        transport: httpx.AsyncBaseTransport | None,
        timeout: httpx.Timeout | float | None,
        retry: RetryPolicy,
    ) -> None:
        super().__init__(token, timeout, retry)
        self._oauth = (
            _AsyncOAuthSession(oauth, retry.clock, self._post_token)
            if oauth is not None
            else None
        )
        self._owned = http_client is None
        self._client = (
            http_client
            if http_client is not None
            else httpx.AsyncClient(transport=transport)
        )

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            if self._owned:
                await self._client.aclose()

    async def get(self, path: str, params: dict[str, str] | None = None) -> object:
        return (await self.fetch(path, params)).data

    async def fetch(self, path: str, params: dict[str, str] | None = None) -> _Reply:
        policy = self._retry
        call = _Call()
        waited = 0.0
        retries = 0
        while True:
            try:
                return await self._get_once(path, params, call)
            except errors.ToshlError as error:
                delay = _retry_delay(policy, call, error, retries, waited)
                if delay is None:
                    raise
                retries += 1
                await policy.async_sleep(delay)
                waited += delay

    async def _get_once(
        self, path: str, params: dict[str, str] | None, call: _Call
    ) -> _Reply:
        response, request = await self._exchange(
            lambda: self._request("GET", path, params, None), None, call
        )
        try:
            return self._read_reply(response, request)
        finally:
            await response.aclose()

    async def write(self, plan: _WritePlan) -> _Written:
        """Send one write request: never retried, never slept on."""
        response, _ = await self._exchange(
            lambda: self._request(
                plan.method, plan.path, plan.params or None, plan.content
            ),
            plan.marker,
            _Call(),
        )
        try:
            return self._written(response)
        finally:
            await response.aclose()

    async def _exchange(
        self,
        build: Callable[[], httpx.Request],
        write: _Marker | None,
        call: _Call,
    ) -> tuple[httpx.Response, httpx.Request]:
        """Send one attempt with credentials; replay once after a 401."""
        request = build()
        session = self._oauth
        if session is None:
            assert self._basic is not None
            return await self._send(request, write, self._basic), request
        with call.refreshing():
            grant, refreshed = await session.authorize(not call.reauthorized)
        if refreshed:
            call.reauthorized = True
        response = await self._send(request, write, _Bearer(grant.access_token))
        if not _must_replay(response, call, session.can_refresh):
            return response, request
        self.rate_limit = _parse_rate_limit(response.headers)
        await response.aclose()
        call.reauthorized = True
        with call.refreshing():
            grant = await session.reauthorize(grant)
        request = build()
        return await self._send(request, write, _Bearer(grant.access_token)), request

    async def _post_token(
        self, form: dict[str, str], client_id: str, client_secret: str
    ) -> tuple[int, bytes]:
        """One token POST: never retried, slept on or redirected."""
        request = self._token_request(form)
        try:
            response = await self._client.send(
                request,
                auth=httpx.BasicAuth(client_id, client_secret),
                follow_redirects=False,
            )
        except _SEND_ERRORS as exc:
            raise _token_failure(exc) from None
        try:
            return response.status_code, response.content
        finally:
            await response.aclose()

    async def _send(
        self,
        request: httpx.Request,
        write: _Marker | None,
        auth: httpx.Auth,
    ) -> httpx.Response:
        """Send once without redirects; ``write`` marks a non-idempotent call."""
        try:
            return await self._client.send(request, auth=auth, follow_redirects=False)
        except _SEND_ERRORS as exc:
            mapped = _send_failure(exc, write)
            if mapped is None:
                raise
            raise mapped from None
