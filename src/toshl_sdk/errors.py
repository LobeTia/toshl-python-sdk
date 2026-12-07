"""Safe SDK failures; structured HTTP details require explicit inspection."""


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


class HTTPError(ToshlError):
    """An unsuccessful HTTP status with optional API details.

    ``error_id``, ``description`` and ``fields`` are untrusted server data,
    deliberately omitted from default exception rendering.
    """

    def __init__(
        self,
        status_code: int,
        *,
        error_id: str | None = None,
        description: str | None = None,
        fields: list[dict[str, object]] | None = None,
    ) -> None:
        self.status_code = status_code
        self.error_id = error_id
        self.description = description
        self.fields = fields if fields is not None else []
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
