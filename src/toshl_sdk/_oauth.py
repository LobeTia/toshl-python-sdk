"""OAuth bearer tokens: models, refresh state machine and single-flight session.

The state machine (``_OAuthState``, ``_token_form``, ``_parse_token_response``)
does no I/O and holds no lock. ``_OAuthSession`` adds a blocking lock around it
and ``_AsyncOAuthSession`` an event-loop lock; the transport supplies the token
POST.
"""

import asyncio
import inspect
import math
import numbers
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from . import errors
from ._json import _decode
from ._retry import _check_duration

TOKEN_URL = "https://toshl.com/oauth2/token"


def _check_text(name: str, value: object) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string.")
    if not value.strip():
        raise ValueError(f"{name} must not be blank.")


def _check_optional_text(name: str, value: object) -> None:
    if value is not None:
        _check_text(name, value)


@dataclass(frozen=True, kw_only=True, repr=False)
class OAuthToken:
    """A caller-provided OAuth token. ``expires_at`` is epoch seconds."""

    access_token: str
    refresh_token: str | None = None
    expires_at: float | None = None
    scope: str | None = None

    def __post_init__(self) -> None:
        _check_text("access_token", self.access_token)
        _check_optional_text("refresh_token", self.refresh_token)
        _check_optional_text("scope", self.scope)
        expires_at = self.expires_at
        if expires_at is not None:
            if isinstance(expires_at, bool) or not isinstance(expires_at, numbers.Real):
                raise TypeError("expires_at must be a real number of seconds.")
            if not math.isfinite(expires_at):
                raise ValueError("expires_at must be finite.")

    def __repr__(self) -> str:
        return "OAuthToken(<redacted>)"


@dataclass(frozen=True, kw_only=True, repr=False)
class OAuthCredentials:
    """An OAuth token plus what the client needs to refresh it.

    Refreshing needs a refresh token and both client credentials.
    ``on_token_update`` receives each refreshed token, after the client has
    adopted it and before any waiting thread or task continues; the caller owns
    storage. ``AsyncToshlClient`` also accepts a callback that returns an
    awaitable and awaits it. ``ToshlClient`` needs a synchronous callback: it
    raises TypeError for a coroutine function, and for a callback that returns
    an awaitable (closed unawaited). ``refresh_skew`` is how many seconds
    before ``expires_at`` a request refreshes first.
    """

    token: OAuthToken
    client_id: str | None = None
    client_secret: str | None = None
    on_token_update: Callable[[OAuthToken], Awaitable[None] | None] | None = None
    refresh_skew: float = 60.0

    def __post_init__(self) -> None:
        if not isinstance(self.token, OAuthToken):
            raise TypeError("token must be an OAuthToken.")
        _check_optional_text("client_id", self.client_id)
        _check_optional_text("client_secret", self.client_secret)
        if (self.client_id is None) != (self.client_secret is None):
            raise ValueError("Supply both client_id and client_secret, or neither.")
        if self.on_token_update is not None and not callable(self.on_token_update):
            raise TypeError("on_token_update must be callable or None.")
        _check_duration("refresh_skew", self.refresh_skew)

    def __repr__(self) -> str:
        return "OAuthCredentials(<redacted>)"


def _token_form(token: OAuthToken) -> dict[str, str]:
    """Form fields of a refresh request; the caller checked the capability."""
    assert token.refresh_token is not None
    form = {"grant_type": "refresh_token", "refresh_token": token.refresh_token}
    if token.scope is not None:
        form["scope"] = token.scope
    return form


def _error_code(content: bytes) -> str | None:
    try:
        data = _decode(content)
    except errors.ResponseDecodeError:
        return None
    if isinstance(data, dict):
        code = data.get("error")
        if isinstance(code, str):
            return code
    return None


def _parse_token_response(
    status: int, content: bytes, old: OAuthToken, now: float
) -> OAuthToken:
    """Turn a token endpoint reply into the new token, or raise."""
    if 400 <= status < 600:
        code = _error_code(content)
        if status in (400, 401) and code == "invalid_grant":
            raise errors.InvalidGrantError(
                status_code=status, error_code=code
            ) from None
        raise errors.TokenRefreshError(status_code=status, error_code=code) from None
    if status != 200:
        raise errors.TokenRefreshError(status_code=status) from None
    try:
        data = _decode(content)
        if not isinstance(data, dict):
            raise TypeError
        token_type = data.get("token_type")
        if not isinstance(token_type, str) or token_type.lower() != "bearer":
            raise TypeError
        expires_in = data.get("expires_in", 0)
        if (
            isinstance(expires_in, bool)
            or not isinstance(expires_in, int)
            or expires_in < 0
        ):
            raise TypeError
        # Absent fields keep the old value; a present null is not absent.
        fields = {"refresh_token": old.refresh_token, "scope": old.scope, **data}
        return OAuthToken(
            access_token=data["access_token"],
            refresh_token=fields["refresh_token"],
            expires_at=float(now) + expires_in if "expires_in" in data else None,
            scope=fields["scope"],
        )
    except (errors.ResponseDecodeError, KeyError, ValueError, TypeError, OverflowError):
        raise errors.TokenRefreshError(
            "Toshl OAuth token response was unusable.", status_code=200
        ) from None


class _Grant:
    """The token a request is sent with, and the version it came from."""

    __slots__ = ("access_token", "version")

    def __init__(self, access_token: str, version: int) -> None:
        self.access_token = access_token
        self.version = version


class _OAuthState:
    """Current token, its version and the permanent invalid-grant flag."""

    def __init__(self, credentials: OAuthCredentials) -> None:
        self.token = credentials.token
        self.version = 0
        self.skew = float(credentials.refresh_skew)
        self.client_id = credentials.client_id
        self.client_secret = credentials.client_secret
        self.callback = credentials.on_token_update
        self.dead: tuple[int | None, str | None] | None = None

    @property
    def can_refresh(self) -> bool:
        return self.token.refresh_token is not None and self.client_id is not None

    def due(self, now: float) -> bool:
        """True when the token is capable of refresh and inside the skew."""
        expires_at = self.token.expires_at
        return (
            self.can_refresh
            and expires_at is not None
            and now >= expires_at - self.skew
        )

    def adopt(self, token: OAuthToken) -> None:
        self.token = token
        self.version += 1

    def invalid_grant(self) -> errors.InvalidGrantError:
        status, code = self.dead or (None, None)
        return errors.InvalidGrantError(status_code=status, error_code=code)

    def grant(self) -> _Grant:
        return _Grant(self.token.access_token, self.version)

    def enter_refresh(self, wanted: bool, now: float) -> bool:
        """Whether a new request refreshes first; raises once the grant is dead."""
        entered = wanted and self.due(now)
        if entered and self.dead is not None:
            raise self.invalid_grant() from None
        return entered

    def refresh_after_401(self, used: _Grant) -> bool:
        """Whether a 401 for ``used`` needs a refresh of its own."""
        if self.version != used.version:
            return False
        if self.dead is not None:
            raise self.invalid_grant() from None
        return True

    def refresh_request(self) -> tuple[dict[str, str], str, str]:
        """Token form, client id and secret of the refresh to send."""
        assert self.client_id is not None and self.client_secret is not None
        return _token_form(self.token), self.client_id, self.client_secret

    def finish_refresh(self, status: int, content: bytes, now: float) -> OAuthToken:
        """Adopt the token of a reply to ``refresh_request``, or raise."""
        try:
            new = _parse_token_response(status, content, self.token, now)
        except errors.InvalidGrantError as error:
            self.dead = (error.status_code, error.error_code)
            raise
        self.adopt(new)
        return new


_SYNC_CALLBACK = (
    "ToshlClient needs a synchronous on_token_update; "
    "use AsyncToshlClient for an async callback."
)


def _is_async_callable(callback: object) -> bool:
    """A coroutine function, or an object whose ``__call__`` is one."""
    return inspect.iscoroutinefunction(callback) or (
        callable(callback) and inspect.iscoroutinefunction(type(callback).__call__)
    )


class _OAuthSession:
    """One refresh in flight per client; other threads wait and reuse it.

    ``post`` sends the token request (one POST, never retried) and returns the
    status and body; it raises the transport errors itself.
    """

    def __init__(
        self,
        credentials: OAuthCredentials,
        clock: Callable[[], float],
        post: Callable[[dict[str, str], str, str], tuple[int, bytes]],
    ) -> None:
        if _is_async_callable(credentials.on_token_update):
            raise TypeError(_SYNC_CALLBACK)
        self._state = _OAuthState(credentials)
        self._clock = clock
        self._post = post
        # Re-entrant, so a callback that uses the client does not deadlock.
        self._lock = threading.RLock()

    @property
    def can_refresh(self) -> bool:
        return self._state.can_refresh

    def authorize(self, refresh_first: bool) -> tuple[_Grant, bool]:
        """Token for a new request; refreshes first when due.

        Returns the grant and whether the refresh path was entered. Waits while
        another thread refreshes, so it never sends a stale token.
        """
        with self._lock:
            state = self._state
            entered = state.enter_refresh(refresh_first, self._clock())
            if entered:
                self._refresh()
            return state.grant(), entered

    def reauthorize(self, used: _Grant) -> _Grant:
        """Token for the replay after a 401 sent with ``used``."""
        with self._lock:
            state = self._state
            if state.refresh_after_401(used):
                self._refresh()
            return state.grant()

    def _refresh(self) -> None:
        state = self._state
        status, content = self._post(*state.refresh_request())
        new = state.finish_refresh(status, content, float(self._clock()))
        if state.callback is not None:
            result: object = state.callback(new)
            if inspect.isawaitable(result):
                # Never awaited: close it so it does not warn, then fail loudly
                # instead of silently dropping the refreshed token.
                close = getattr(result, "close", None)
                if callable(close):
                    close()
                raise TypeError(_SYNC_CALLBACK) from None


class _AsyncOAuthSession:
    """The ``_OAuthSession`` twin for tasks: one refresh in flight per client.

    Guarded by an event-loop lock. ``post`` is a coroutine function with the
    contract of ``_OAuthSession``'s. An awaitable callback result is awaited
    before the refresh ends, so waiting tasks continue only afterwards.
    """

    def __init__(
        self,
        credentials: OAuthCredentials,
        clock: Callable[[], float],
        post: Callable[[dict[str, str], str, str], Awaitable[tuple[int, bytes]]],
    ) -> None:
        self._state = _OAuthState(credentials)
        self._clock = clock
        self._post = post
        self._lock = asyncio.Lock()

    @property
    def can_refresh(self) -> bool:
        return self._state.can_refresh

    async def authorize(self, refresh_first: bool) -> tuple[_Grant, bool]:
        """Token for a new request; refreshes first when due."""
        async with self._lock:
            state = self._state
            entered = state.enter_refresh(refresh_first, self._clock())
            if entered:
                await self._refresh()
            return state.grant(), entered

    async def reauthorize(self, used: _Grant) -> _Grant:
        """Token for the replay after a 401 sent with ``used``."""
        async with self._lock:
            state = self._state
            if state.refresh_after_401(used):
                await self._refresh()
            return state.grant()

    async def _refresh(self) -> None:
        state = self._state
        status, content = await self._post(*state.refresh_request())
        new = state.finish_refresh(status, content, float(self._clock()))
        if state.callback is not None:
            result = state.callback(new)
            if inspect.isawaitable(result):
                await result
