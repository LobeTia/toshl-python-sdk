"""Issue #10 amendment (2026-12-09): ToshlClient needs a synchronous callback.

A coroutine function passed as ``on_token_update`` to ``ToshlClient`` raises
TypeError at construction, before any request. A callback that returns an
awaitable at run time has it closed unawaited and raises TypeError; like any
callback failure, the request is not sent and the client keeps the new token.

Synthetic data only: a mock transport, an injected clock, no network or sleeps.
"""

import functools
import inspect
import json
import logging

import httpx
import pytest

import toshl_sdk as sdk

from _support import assert_quiet, no_sleep, reply

ACCESS = "synthetic-access-old-b1a7"
ACCESS2 = "synthetic-access-new-b1b8"
REFRESH = "synthetic-refresh-old-b1c9"
REFRESH2 = "synthetic-refresh-new-b1d0"
NOW = 1_700_000_000.0
PROFILE = b'{"id":"person-1"}'
GRANT = json.dumps(
    {
        "access_token": ACCESS2,
        "token_type": "bearer",
        "expires_in": 3600,
        "refresh_token": REFRESH2,
    }
)
NEW_TOKEN = sdk.OAuthToken(
    access_token=ACCESS2, refresh_token=REFRESH2, expires_at=NOW + 3600
)


class Wire(httpx.MockTransport):
    """Answers the token endpoint with one grant and the API with a profile.

    With ``unauthorized_first`` the first API request gets a 401, which
    triggers the reactive refresh.
    """

    def __init__(self, unauthorized_first=False):
        self.api = []
        self.token = []
        self.unauthorized_first = unauthorized_first
        super().__init__(self.handle)

    def handle(self, request):
        request.read()
        if request.url.host == "toshl.com":
            self.token.append(request)
            assert len(self.token) == 1, "unexpected second refresh"
            status, content, headers = reply(GRANT)
        else:
            self.api.append(request)
            if self.unauthorized_first and len(self.api) == 1:
                status, content, headers = reply(b'{"id":"error.unauthorized"}', 401)
            else:
                status, content, headers = reply(PROFILE)
        return httpx.Response(status, content=content, headers=headers)


def credentials(callback, expires_at=NOW - 1):
    return sdk.OAuthCredentials(
        token=sdk.OAuthToken(
            access_token=ACCESS, refresh_token=REFRESH, expires_at=expires_at
        ),
        client_id="synthetic-client-id-b1e1",
        client_secret="synthetic-client-secret-b1f2",
        on_token_update=callback,
    )


def make(wire, callback):
    policy = sdk.RetryPolicy(max_retries=0, sleep=no_sleep, clock=lambda: NOW)
    return sdk.ToshlClient(oauth=credentials(callback), transport=wire, retry=policy)


async def async_callback(token):
    raise AssertionError("never awaited")


class AsyncCallable:
    async def __call__(self, token):
        raise AssertionError("never awaited")


@pytest.mark.parametrize(
    "callback",
    [
        pytest.param(async_callback, id="coroutine-function"),
        pytest.param(functools.partial(async_callback), id="partial"),
        pytest.param(AsyncCallable(), id="async-call-method"),
    ],
)
def test_async_callback_is_rejected_at_construction(callback, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    wire = Wire()
    with pytest.raises(TypeError) as caught:
        make(wire, callback)
    message = str(caught.value)
    assert "on_token_update" in message and "AsyncToshlClient" in message
    for secret in (ACCESS, REFRESH, "synthetic-client-secret-b1f2"):
        assert secret not in message
    assert caught.value.__cause__ is None
    assert (wire.api, wire.token) == ([], [])
    assert_quiet(caplog, capsys, recwarn)


def test_async_callback_is_still_accepted_by_the_async_client():
    client = sdk.AsyncToshlClient(oauth=credentials(async_callback), transport=Wire())
    closing = client.aclose()  # a mock transport closes without suspending
    with pytest.raises(StopIteration):
        closing.send(None)


class ClosableAwaitable:
    """An awaitable that is not a coroutine but can be closed."""

    def __init__(self):
        self.closed = False

    def __await__(self):
        yield None

    def close(self):
        self.closed = True


class BareAwaitable:
    def __await__(self):
        yield None


def coroutine_result(token):
    return async_callback(token)


@pytest.mark.parametrize("proactive", [True, False])
@pytest.mark.parametrize("kind", ["coroutine", "closable", "bare"])
def test_awaitable_result_is_closed_and_raises(kind, proactive, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    results = []

    def callback(token):
        results.append(token)
        made = {
            "coroutine": coroutine_result,
            "closable": lambda _: ClosableAwaitable(),
            "bare": lambda _: BareAwaitable(),
        }[kind](token)
        results.append(made)
        return made

    wire = Wire(unauthorized_first=not proactive)
    policy = sdk.RetryPolicy(max_retries=0, sleep=no_sleep, clock=lambda: NOW)
    oauth = credentials(callback, expires_at=NOW - 1 if proactive else None)
    with sdk.ToshlClient(oauth=oauth, transport=wire, retry=policy) as client:
        with pytest.raises(TypeError) as caught:
            client.me.get()
        message = str(caught.value)
        assert "on_token_update" in message
        assert ACCESS2 not in message and REFRESH2 not in message
        assert caught.value.__cause__ is None
        assert caught.value.__suppress_context__ is True
        # The request is not sent (proactive) or not replayed (reactive).
        assert len(wire.api) == (0 if proactive else 1)
        # The client kept the new token: the next call uses it, no new refresh.
        assert client.me.get().id == "person-1"
    assert len(wire.token) == 1
    assert wire.api[-1].headers["authorization"] == "Bearer " + ACCESS2
    token, made = results
    assert token == NEW_TOKEN
    if kind == "coroutine":
        assert inspect.getcoroutinestate(made) == inspect.CORO_CLOSED
    elif kind == "closable":
        assert made.closed
    # No "coroutine was never awaited" RuntimeWarning, no logs or output.
    assert_quiet(caplog, capsys, recwarn)


def test_sync_callback_returning_a_value_is_unchanged():
    wire = Wire()
    updates = []

    def callback(token):
        updates.append(token)
        return "ignored"

    with make(wire, callback) as client:
        assert client.me.get().id == "person-1"
    assert updates == [NEW_TOKEN]
    assert wire.api[0].headers["authorization"] == "Bearer " + ACCESS2
