"""Synchronous client and authenticated profile resource."""

from types import TracebackType
from typing import Self

import httpx

from ._profile import Profile, _parse_profile
from ._transport import _Transport


class _MeResource:
    def __init__(self, transport: _Transport) -> None:
        self._transport = transport

    def get(self) -> Profile:
        """Read the authenticated profile; requires Toshl permission ``user:r``."""
        return _parse_profile(self._transport.get_profile())


class ToshlClient:
    """Reusable Toshl client. Injected HTTP clients remain caller-owned."""

    def __init__(
        self,
        *,
        token: str,
        http_client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: httpx.Timeout | float | None = None,
    ) -> None:
        if not isinstance(token, str):
            raise TypeError("Token must be a string.")
        if not token.strip():
            raise ValueError("Token must not be blank.")
        if http_client is not None and transport is not None:
            raise ValueError("Supply either http_client or transport, not both.")
        self._transport = _Transport(token, http_client, transport, timeout)
        self.me = _MeResource(self._transport)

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
