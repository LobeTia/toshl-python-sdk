"""HTTP transports with bounded read retries and strict JSON decoding.

``_Transport`` (blocking) and ``_AsyncTransport`` (``_async_transport``) share
everything but the I/O: request building, response handling, error mapping and
retry decisions live here.
"""

from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from typing import Literal, NamedTuple

import httpx

from . import errors
from ._json import _decode
from ._oauth import TOKEN_URL, OAuthCredentials, _OAuthSession
from ._rate_limit import RateLimit, _parse_rate_limit
from ._retry import RetryPolicy, _backoff, _is_retryable_status, _parse_retry_after


def _http_error(
    response: httpx.Response, clock: Callable[[], float]
) -> errors.HTTPError:
    error_id = None
    description = None
    fields: list[dict[str, object]] = []
    try:
        data = _decode(response.content)
    except errors.ResponseDecodeError:
        data = None
    if isinstance(data, dict):
        identifier = data.get("id")
        if isinstance(identifier, str):
            error_id = identifier
        text = data.get("description")
        if isinstance(text, str):
            description = text
        raw_fields = data.get("fields")
        if isinstance(raw_fields, list):
            fields = [item for item in raw_fields if isinstance(item, dict)]
    status = response.status_code
    error_type = {
        400: errors.ValidationError,
        401: errors.AuthenticationError,
        403: errors.PermissionDeniedError,
        404: errors.NotFoundError,
        409: errors.ConflictError,
        429: errors.RateLimitError,
    }.get(status, errors.ServerError if 500 <= status < 600 else errors.HTTPError)
    return error_type(
        status,
        error_id=error_id,
        description=description,
        fields=fields,
        retry_after=_parse_retry_after(response.headers.get("Retry-After"), clock),
    )


def _is_retryable(error: errors.ToshlError) -> bool:
    if isinstance(error, errors.HTTPError):
        return _is_retryable_status(error.status_code)
    return isinstance(error, (errors.ConnectionError, errors.TimeoutError))


_WriteMethod = Literal["POST", "PUT", "DELETE"]


class _Written(NamedTuple):
    """Status, headers and body of a successful write response."""

    status: int
    headers: httpx.Headers
    content: bytes


class _Reply(NamedTuple):
    """Decoded body and headers of a call's final response, and its query."""

    data: object
    headers: httpx.Headers
    query: str


class _WritePlan(NamedTuple):
    """What a write sends; the transport never retries it."""

    method: _WriteMethod
    path: str
    content: bytes | None
    entry_id: str | None = None
    resource_id: str | None = None
    params: dict[str, str] | None = None

    @property
    def marker(self) -> tuple[_WriteMethod, str | None, str | None]:
        return self.method, self.entry_id, self.resource_id


_Marker = tuple[_WriteMethod, str | None, str | None]


class _Bearer(httpx.Auth):
    """Sets the bearer header of a request."""

    def __init__(self, access_token: str) -> None:
        self._header = "Bearer " + access_token

    def auth_flow(
        self, request: httpx.Request
    ) -> Generator[httpx.Request, httpx.Response, None]:
        request.headers["Authorization"] = self._header
        yield request

    def __repr__(self) -> str:
        return "_Bearer(<redacted>)"


class _Call:
    """State shared by the attempts of one SDK request."""

    __slots__ = ("reauthorized", "refresh_failed")

    def __init__(self) -> None:
        # Set once the request used its single refresh or replay.
        self.reauthorized = False
        # Set when a refresh or its callback raised: read retries never apply.
        self.refresh_failed = False

    @contextmanager
    def refreshing(self) -> Iterator[None]:
        try:
            yield
        except BaseException:
            self.refresh_failed = True
            raise


def _retry_delay(
    policy: RetryPolicy,
    call: _Call,
    error: errors.ToshlError,
    retries: int,
    waited: float,
) -> float | None:
    """Seconds to wait before the next read attempt; None means raise ``error``."""
    if call.refresh_failed or retries >= policy.max_retries or not _is_retryable(error):
        return None
    retry_after = error.retry_after if isinstance(error, errors.HTTPError) else None
    delay = retry_after if retry_after is not None else _backoff(policy, retries + 1)
    return None if waited + delay > policy.wait_budget else delay


def _must_replay(response: httpx.Response, call: _Call, can_refresh: bool) -> bool:
    """True when a 401 is answered by one refresh and one replay."""
    return not (
        response.status_code != 401
        or call.reauthorized
        or not can_refresh
        or "X-Toshl-OTP" in response.headers
    )


def _send_failure(exc: Exception, write: _Marker | None) -> errors.ToshlError | None:
    """The SDK error for a failed send; None means the original is re-raised."""
    if isinstance(exc, httpx.TimeoutException):
        if write is not None and not isinstance(
            exc, (httpx.ConnectTimeout, httpx.PoolTimeout)
        ):
            return errors.WriteOutcomeUnknown(
                write[0], write[1], resource_id=write[2], transport_error=exc
            )
        return errors.TimeoutError("Toshl request timed out.", transport_error=exc)
    if isinstance(exc, httpx.RequestError):
        if write is not None and not isinstance(exc, httpx.ConnectError):
            return errors.WriteOutcomeUnknown(
                write[0], write[1], resource_id=write[2], transport_error=exc
            )
        return errors.ConnectionError("Toshl request failed.", transport_error=exc)
    if write is None:
        return None
    # Raised while the exchange was under way, so a write may have landed.
    return errors.WriteOutcomeUnknown(
        write[0], write[1], resource_id=write[2], transport_error=exc
    )


def _token_failure(exc: Exception) -> errors.ToshlError:
    """The SDK error for a failed token POST."""
    if isinstance(exc, (httpx.ConnectTimeout, httpx.PoolTimeout)):
        return errors.TimeoutError("Toshl request timed out.", transport_error=exc)
    if isinstance(exc, httpx.ConnectError):
        return errors.ConnectionError("Toshl request failed.", transport_error=exc)
    return errors.TokenRefreshError(transport_error=exc)


# What a send may raise that the SDK maps; cancellation is never among them.
_SEND_ERRORS = (httpx.HTTPError, httpx.StreamError, OSError)


class _TransportBase:
    """Configuration, request building and response handling of both transports."""

    def __init__(
        self,
        token: str | None,
        timeout: httpx.Timeout | float | None,
        retry: RetryPolicy,
    ) -> None:
        self._retry = retry
        self.rate_limit: RateLimit | None = None
        self._basic = httpx.BasicAuth(token, "") if token is not None else None
        self._timeout = (
            httpx.Timeout(connect=5, pool=5, read=30, write=30)
            if timeout is None
            else httpx.Timeout(timeout)
        )
        self._closed = False

    def check_open(self) -> None:
        if self._closed:
            raise RuntimeError("Toshl client is closed.")

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, str] | None,
        content: bytes | None,
    ) -> httpx.Request:
        self.check_open()
        headers = {"Accept": "application/vnd.toshl+json; version=1, application/json"}
        if content is not None:
            headers["Content-Type"] = "application/json"
        # Construct independently of injected client defaults (URL, query, auth).
        return httpx.Request(
            method,
            "https://api.toshl.com" + path,
            params=params,
            headers=headers,
            content=content,
            extensions={"timeout": self._timeout.as_dict()},
        )

    def _token_request(self, form: dict[str, str]) -> httpx.Request:
        self.check_open()
        return httpx.Request(
            "POST",
            TOKEN_URL,
            data=form,
            headers={"Accept": "application/json"},
            extensions={"timeout": self._timeout.as_dict()},
        )

    def _read_reply(self, response: httpx.Response, request: httpx.Request) -> _Reply:
        self.rate_limit = _parse_rate_limit(response.headers)
        if not 200 <= response.status_code < 300:
            raise _http_error(response, self._retry.clock)
        if response.status_code != 200:
            raise errors.ResponseDecodeError("Expected HTTP 200 for resource.")
        return _Reply(
            _decode(response.content),
            response.headers,
            request.url.query.decode("ascii", "replace"),
        )

    def _written(self, response: httpx.Response) -> _Written:
        self.rate_limit = _parse_rate_limit(response.headers)
        if not 200 <= response.status_code < 300:
            raise _http_error(response, self._retry.clock)
        return _Written(response.status_code, response.headers, response.content)


class _Transport(_TransportBase):
    rate_limit: RateLimit | None

    def __init__(
        self,
        token: str | None,
        oauth: OAuthCredentials | None,
        http_client: httpx.Client | None,
        transport: httpx.BaseTransport | None,
        timeout: httpx.Timeout | float | None,
        retry: RetryPolicy,
    ) -> None:
        super().__init__(token, timeout, retry)
        self._oauth = (
            _OAuthSession(oauth, retry.clock, self._post_token)
            if oauth is not None
            else None
        )
        self._owned = http_client is None
        self._client = (
            http_client
            if http_client is not None
            else httpx.Client(transport=transport)
        )

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            if self._owned:
                self._client.close()

    def get(self, path: str, params: dict[str, str] | None = None) -> object:
        return self.fetch(path, params).data

    def fetch(self, path: str, params: dict[str, str] | None = None) -> _Reply:
        policy = self._retry
        call = _Call()
        waited = 0.0
        retries = 0
        while True:
            try:
                return self._get_once(path, params, call)
            except errors.ToshlError as error:
                delay = _retry_delay(policy, call, error, retries, waited)
                if delay is None:
                    raise
                retries += 1
                policy.sleep(delay)
                waited += delay

    def _get_once(
        self, path: str, params: dict[str, str] | None, call: _Call
    ) -> _Reply:
        response, request = self._exchange(
            lambda: self._request("GET", path, params, None), None, call
        )
        try:
            return self._read_reply(response, request)
        finally:
            response.close()

    def write(self, plan: _WritePlan) -> _Written:
        """Send one write request: never retried, never slept on.

        Returns the status, headers and body of a 2xx response. Failures that
        prove the request was not sent raise the read-path transport errors;
        any other transport failure raises ``WriteOutcomeUnknown``.
        """
        response, _ = self._exchange(
            lambda: self._request(
                plan.method, plan.path, plan.params or None, plan.content
            ),
            plan.marker,
            _Call(),
        )
        try:
            return self._written(response)
        finally:
            response.close()

    def _exchange(
        self,
        build: Callable[[], httpx.Request],
        write: _Marker | None,
        call: _Call,
    ) -> tuple[httpx.Response, httpx.Request]:
        """Send one attempt with credentials; replay once after a 401.

        Returns the final response, unclosed, with the request that produced
        it. A 401 without a two-factor challenge is answered by one refresh
        (or the token another thread already adopted) and one replay per SDK
        request; ``call`` records that it was used. Nothing else replays, so
        ambiguous write outcomes never reach the refresh path.
        """
        request = build()
        session = self._oauth
        if session is None:
            assert self._basic is not None
            return self._send(request, write, self._basic), request
        with call.refreshing():
            grant, refreshed = session.authorize(not call.reauthorized)
        if refreshed:
            call.reauthorized = True
        response = self._send(request, write, _Bearer(grant.access_token))
        if not _must_replay(response, call, session.can_refresh):
            return response, request
        self.rate_limit = _parse_rate_limit(response.headers)
        response.close()
        call.reauthorized = True
        with call.refreshing():
            grant = session.reauthorize(grant)
        request = build()
        return self._send(request, write, _Bearer(grant.access_token)), request

    def _post_token(
        self, form: dict[str, str], client_id: str, client_secret: str
    ) -> tuple[int, bytes]:
        """One token POST: never retried, slept on or redirected."""
        request = self._token_request(form)
        try:
            response = self._client.send(
                request,
                auth=httpx.BasicAuth(client_id, client_secret),
                follow_redirects=False,
            )
        except _SEND_ERRORS as exc:
            raise _token_failure(exc) from None
        try:
            return response.status_code, response.content
        finally:
            response.close()

    def _send(
        self,
        request: httpx.Request,
        write: _Marker | None,
        auth: httpx.Auth,
    ) -> httpx.Response:
        """Send once without redirects; ``write`` marks a non-idempotent call."""
        try:
            return self._client.send(request, auth=auth, follow_redirects=False)
        except _SEND_ERRORS as exc:
            mapped = _send_failure(exc, write)
            if mapped is None:
                raise
            raise mapped from None
