"""Safe SDK failures; structured HTTP details require explicit inspection."""

from typing import Literal


class ToshlError(Exception):
    """Base class for Toshl SDK failures."""


class _TransportFailure(ToshlError):
    def __init__(
        self, message: str, *, transport_error: Exception | None = None
    ) -> None:
        self.transport_error = transport_error
        super().__init__(message)


class ConnectionError(_TransportFailure):
    """The HTTP transport failed.

    ``transport_error`` holds the underlying HTTPX exception for explicit
    inspection. Its ``request`` carries the Authorization header, so never log
    it wholesale. It is not chained as ``__cause__``, so tracebacks stay free
    of request details.
    """


class TimeoutError(_TransportFailure):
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
        self.fields = fields if fields is not None else []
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
    """The request conflicted with server state (409)."""


class RateLimitError(HTTPError):
    """The API rate limit was reached (429)."""


class ServerError(HTTPError):
    """The API returned a server failure (5xx)."""
