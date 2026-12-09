"""HTTP transport with bounded read retries and strict JSON decoding."""

import json
from collections.abc import Callable
from decimal import Decimal
from typing import Literal, NamedTuple, NoReturn

import httpx

from . import errors
from ._rate_limit import RateLimit, _parse_rate_limit
from ._retry import RetryPolicy, _backoff, _is_retryable_status, _parse_retry_after


def _reject_constant(value: str) -> NoReturn:
    raise ValueError("Invalid JSON numeric constant.")


def _decode(content: bytes) -> object:
    try:
        result: object = json.loads(
            content, parse_float=Decimal, parse_constant=_reject_constant
        )
        return result
    except (ValueError, UnicodeError, RecursionError):
        raise errors.ResponseDecodeError("Invalid JSON response.") from None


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


class _Transport:
    def __init__(
        self,
        token: str,
        http_client: httpx.Client | None,
        transport: httpx.BaseTransport | None,
        timeout: httpx.Timeout | float | None,
        retry: RetryPolicy,
    ) -> None:
        self._retry = retry
        self.rate_limit: RateLimit | None = None
        self._auth = httpx.BasicAuth(token, "")
        self._timeout = (
            httpx.Timeout(connect=5, pool=5, read=30, write=30)
            if timeout is None
            else httpx.Timeout(timeout)
        )
        self._owned = http_client is None
        self._client = (
            http_client
            if http_client is not None
            else httpx.Client(transport=transport)
        )
        self._closed = False

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            if self._owned:
                self._client.close()

    def check_open(self) -> None:
        if self._closed:
            raise RuntimeError("Toshl client is closed.")

    def get(self, path: str, params: dict[str, str] | None = None) -> object:
        return self.fetch(path, params).data

    def fetch(self, path: str, params: dict[str, str] | None = None) -> _Reply:
        policy = self._retry
        waited = 0.0
        retry_number = 0
        while True:
            try:
                return self._get_once(path, params)
            except errors.ToshlError as error:
                if retry_number >= policy.max_retries or not _is_retryable(error):
                    raise
                retry_number += 1
                retry_after = (
                    error.retry_after if isinstance(error, errors.HTTPError) else None
                )
                delay = (
                    retry_after
                    if retry_after is not None
                    else _backoff(policy, retry_number)
                )
                if waited + delay > policy.wait_budget:
                    raise
                policy.sleep(delay)
                waited += delay

    def _get_once(self, path: str, params: dict[str, str] | None) -> _Reply:
        request = self._request("GET", path, params, None)
        response = self._send(request, None)
        try:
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
        finally:
            response.close()

    def write(
        self,
        method: _WriteMethod,
        path: str,
        content: bytes | None,
        entry_id: str | None,
        *,
        resource_id: str | None = None,
        params: dict[str, str] | None = None,
    ) -> _Written:
        """Send one write request: never retried, never slept on.

        Returns the status, headers and body of a 2xx response. Failures that
        prove the request was not sent raise the read-path transport errors;
        any other transport failure raises ``WriteOutcomeUnknown``.
        """
        request = self._request(method, path, params or None, content)
        response = self._send(request, (method, entry_id, resource_id))
        try:
            self.rate_limit = _parse_rate_limit(response.headers)
            if not 200 <= response.status_code < 300:
                raise _http_error(response, self._retry.clock)
            return _Written(response.status_code, response.headers, response.content)
        finally:
            response.close()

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

    def _send(
        self,
        request: httpx.Request,
        write: tuple[_WriteMethod, str | None, str | None] | None,
    ) -> httpx.Response:
        """Send once without redirects; ``write`` marks a non-idempotent call."""
        try:
            return self._client.send(request, auth=self._auth, follow_redirects=False)
        except httpx.TimeoutException as exc:
            if write is not None and not isinstance(
                exc, (httpx.ConnectTimeout, httpx.PoolTimeout)
            ):
                raise errors.WriteOutcomeUnknown(
                    write[0], write[1], resource_id=write[2], transport_error=exc
                ) from None
            raise errors.TimeoutError(
                "Toshl request timed out.", transport_error=exc
            ) from None
        except httpx.RequestError as exc:
            if write is not None and not isinstance(exc, httpx.ConnectError):
                raise errors.WriteOutcomeUnknown(
                    write[0], write[1], resource_id=write[2], transport_error=exc
                ) from None
            raise errors.ConnectionError(
                "Toshl request failed.", transport_error=exc
            ) from None
        except (httpx.HTTPError, httpx.StreamError, OSError) as exc:
            # Raised while the exchange was under way, so a write may have landed.
            if write is None:
                raise
            raise errors.WriteOutcomeUnknown(
                write[0], write[1], resource_id=write[2], transport_error=exc
            ) from None
