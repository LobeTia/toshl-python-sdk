"""HTTP transport with bounded read retries and strict JSON decoding."""

import json
from collections.abc import Callable
from decimal import Decimal
from typing import NamedTuple, NoReturn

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
        self.check_open()
        # Construct independently of injected client defaults (URL, query, auth).
        request = httpx.Request(
            "GET",
            "https://api.toshl.com" + path,
            params=params,
            headers={
                "Accept": "application/vnd.toshl+json; version=1, application/json"
            },
            extensions={"timeout": self._timeout.as_dict()},
        )
        try:
            response = self._client.send(
                request, auth=self._auth, follow_redirects=False
            )
        except httpx.TimeoutException as exc:
            raise errors.TimeoutError(
                "Toshl request timed out.", transport_error=exc
            ) from None
        except httpx.RequestError as exc:
            raise errors.ConnectionError(
                "Toshl request failed.", transport_error=exc
            ) from None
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
