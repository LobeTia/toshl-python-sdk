"""Safe SDK failures; structured HTTP details require explicit inspection."""

from typing import Literal

__all__ = [
    "AuthenticationError",
    "CheckpointError",
    "ConflictError",
    "ConnectionError",
    "HTTPError",
    "InvalidGrantError",
    "NotFoundError",
    "PaginationError",
    "PermissionDeniedError",
    "RateLimitError",
    "ResponseDecodeError",
    "ServerError",
    "TimeoutError",
    "TokenRefreshError",
    "ToshlError",
    "TransportError",
    "UnsupportedEntryError",
    "UnsupportedResourceError",
    "ValidationError",
    "WriteOutcomeUnknown",
    "WriteResponseError",
]


class ToshlError(Exception):
    """Base class for Toshl SDK failures."""


class TransportError(ToshlError):
    """The request failed in the HTTP transport, before any response arrived.

    Base of ``ConnectionError`` and ``TimeoutError``. ``transport_error``
    holds the underlying HTTPX exception for explicit inspection (None if
    constructed without one). Its ``request`` carries the Authorization
    header, so never log it wholesale. On a write, these errors mean the
    request was never sent; an ambiguous outcome raises
    ``WriteOutcomeUnknown`` instead, which is not a ``TransportError``.
    """

    def __init__(
        self, message: str, *, transport_error: Exception | None = None
    ) -> None:
        self.transport_error = transport_error
        super().__init__(message)


class ConnectionError(TransportError):
    """The HTTP transport failed.

    ``transport_error`` holds the underlying HTTPX exception for explicit
    inspection. Its ``request`` carries the Authorization header, so never log
    it wholesale. It is not chained as ``__cause__``, so tracebacks stay free
    of request details.
    """


class TimeoutError(TransportError):
    """An HTTP operation timed out.

    ``transport_error`` holds the underlying HTTPX exception for explicit
    inspection. Its ``request`` carries the Authorization header, so never log
    it wholesale. It is not chained as ``__cause__``, so tracebacks stay free
    of request details.
    """


class ResponseDecodeError(ToshlError):
    """A successful response did not contain a valid profile."""


_PAGINATION_MESSAGES = {
    "malformed": "Toshl pagination stopped: malformed Link header or target.",
    "unsafe": "Toshl pagination stopped: unsafe next link target.",
    "repeated": "Toshl pagination stopped: next link repeats a requested page.",
    "limit": "Toshl pagination stopped: page limit reached with a next link.",
}


class PaginationError(ResponseDecodeError):
    """Pagination stopped before following a next link; no request was sent.

    ``reason`` is ``"malformed"``, ``"unsafe"``, ``"repeated"`` or ``"limit"``.
    The message is fixed text and never contains link, header or item data.
    """

    def __init__(
        self, reason: Literal["malformed", "unsafe", "repeated", "limit"]
    ) -> None:
        if reason not in _PAGINATION_MESSAGES:
            raise ValueError("Unknown pagination failure reason.")
        self.reason = reason
        super().__init__(_PAGINATION_MESSAGES[reason])


class CheckpointError(ResponseDecodeError):
    """The first page of a sync run carried no usable ``Toshl-Modified`` value.

    The message is fixed text and never contains header or item data.
    """

    def __init__(self) -> None:
        super().__init__("Toshl sync stopped: first page has no usable checkpoint.")


class WriteResponseError(ResponseDecodeError):
    """A write succeeded (2xx) but its response was unusable.

    The change was applied; only the response or its ``Location`` could not be
    used. ``status_code`` is the HTTP status and ``resource_id`` the written
    record's ID when it is verified, otherwise None. The message is fixed text
    and never contains response data.
    """

    def __init__(self, status_code: int, *, resource_id: str | None = None) -> None:
        self.status_code = status_code
        self.resource_id = resource_id
        super().__init__("Toshl write was applied but its response was unusable.")


class UnsupportedResourceError(ToshlError):
    """A resource cannot be updated or deleted safely; no write was sent."""


class UnsupportedEntryError(UnsupportedResourceError):
    """The entry cannot be updated or deleted safely by this SDK.

    Raised before any write request is sent, for example for deleted entries,
    entries without ``modified``, entries with unknown fields, a repeating
    entry without a scope, or a transfer delete without
    ``confirm_linked_effects=True``. The message is fixed text and never
    contains entry data.
    """


class WriteOutcomeUnknown(ToshlError):
    """A write request may or may not have been applied.

    ``method`` is ``"POST"``, ``"PUT"`` or ``"DELETE"``, ``resource_id`` the
    written record's ID (None for create) and ``transport_error`` the
    underlying HTTPX or OS exception, which is not chained. Its ``request``
    carries the Authorization header, so never log it wholesale. The write is
    never retried: re-read the record before acting. This is deliberately not a ``ConnectionError`` or
    ``TimeoutError``, so read-retry handlers cannot swallow it.
    """

    def __init__(
        self,
        method: Literal["POST", "PUT", "DELETE"],
        *,
        transport_error: Exception,
        resource_id: str | None = None,
    ) -> None:
        self.method = method
        self.resource_id = resource_id
        self.transport_error = transport_error
        super().__init__("Toshl write outcome is unknown; re-read before acting.")


class HTTPError(ToshlError):
    """An unsuccessful HTTP status with optional API details.

    ``error_id``, ``description`` and ``fields`` are untrusted server data,
    deliberately omitted from default exception rendering. ``retry_after`` is
    the response's parsed ``Retry-After`` delay in seconds, or None when the
    header is absent or invalid.
    """

    def __init__(
        self,
        status_code: int,
        *,
        error_id: str | None = None,
        description: str | None = None,
        fields: list[dict[str, object]] | None = None,
        retry_after: float | None = None,
    ) -> None:
        self.status_code = status_code
        self.error_id = error_id
        self.description = description
        self.fields: list[dict[str, object]] = fields if fields is not None else []
        self.retry_after = retry_after
        super().__init__(f"Toshl API returned HTTP {status_code}.")


class AuthenticationError(HTTPError):
    """Authentication failed (401)."""


class PermissionDeniedError(HTTPError):
    """The token lacks permission (403)."""


class NotFoundError(HTTPError):
    """The resource was not found (404)."""


class ValidationError(HTTPError):
    """The request was invalid (400)."""


class ConflictError(HTTPError):
    """The request conflicted with server state (409).

    After a conflicting write, re-read the resource, then rebuild the request
    with ``EntryUpdate.from_entry``, ``CategoryUpdate.from_category`` or
    ``TagUpdate.from_tag``.
    """


class RateLimitError(HTTPError):
    """The API rate limit was reached (429)."""


class ServerError(HTTPError):
    """The API returned a server failure (5xx).

    On a write (create, update or delete) a 5xx is not proof that
    nothing was applied: re-read before deciding whether to repeat it.
    """


class TokenRefreshError(ToshlError):
    """An OAuth access token could not be refreshed.

    ``status_code`` is the token endpoint's HTTP status (None when no response
    arrived), ``error_code`` its OAuth ``error`` value when it sent one, and
    ``transport_error`` the underlying HTTPX or OS exception for failures with
    no response. Its ``request`` carries the client credentials, so never log
    it wholesale. The message is fixed text and never contains response data;
    the exception is not chained.
    """

    def __init__(
        self,
        message: str = "Toshl OAuth token refresh failed.",
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        transport_error: Exception | None = None,
    ) -> None:
        self.status_code = status_code
        self.error_code = error_code
        self.transport_error = transport_error
        super().__init__(message)


class InvalidGrantError(TokenRefreshError):
    """The refresh token is invalid, expired or revoked: re-authorize.

    The client does not try to refresh again after this error.
    """

    def __init__(
        self, *, status_code: int | None = None, error_code: str | None = None
    ) -> None:
        super().__init__(
            "Toshl refresh token is no longer valid; re-authorize.",
            status_code=status_code,
            error_code=error_code,
        )
