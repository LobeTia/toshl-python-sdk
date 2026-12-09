"""Issue #10: OAuth bearer tokens and refresh.

Synthetic data only: a recording mock transport that routes API and token
endpoint requests separately, an injected clock and retry policy, and no
network, sleeps or wall clock. Thread tests synchronize with barriers and
events; their timeouts only stop a broken implementation from hanging.

New SDK names are looked up at run time, so the file collects against an SDK
without them. Shared transport and write rules are covered by M1a, #2 and #8;
here they appear only where OAuth changes them.
"""

import base64
import dataclasses
import inspect
import json
import logging
import threading
from datetime import date
from decimal import Decimal
from urllib.parse import parse_qs

import httpx
import pytest

import toshl_sdk as sdk
from toshl_sdk import errors

from _support import (
    assert_not_chained,
    assert_quiet,
    assert_unchained,
    no_sleep,
    reply,
    shape,
    texts,
)

ACCESS = "synthetic-access-old-10a7"
ACCESS2 = "synthetic-access-new-10b8"
REFRESH = "synthetic-refresh-old-10c9"
REFRESH2 = "synthetic-refresh-new-10d1"
CLIENT_ID = "synthetic-client-id-10e2"
CLIENT_SECRET = "synthetic-client-secret-10f3"
PERSONAL = "synthetic-personal-token-10g4"
MARKER = "synthetic-body-marker-10h5"
BEARER = "Bearer " + ACCESS
BEARER2 = "Bearer " + ACCESS2
CLIENT_BASIC = (
    "Basic " + base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
)
PERSONAL_BASIC = "Basic " + base64.b64encode((PERSONAL + ":").encode()).decode()
ACCEPT = "application/vnd.toshl+json; version=1, application/json"
TOKEN_URL = "https://toshl.com/oauth2/token"
DEFAULT_TIMEOUT = {"connect": 5, "pool": 5, "read": 30, "write": 30}
NOW = 1_700_000_000.0
EXPIRED = NOW - 1
PROFILE = b'{"id":"person-1"}'
UNAUTHORIZED = reply(b'{"id":"error.unauthorized","description":"x"}', 401)
MISSING = object()
KW = inspect.Parameter.KEYWORD_ONLY
EMPTY = inspect.Parameter.empty
HANG_GUARD = 10


class Wire(httpx.MockTransport):
    """Routes api.toshl.com and the token endpoint to separate scripts.

    A script is a list of steps answered in order, or a callable taking the
    request and returning a step. A step is ``(status, content, headers)``, an
    httpx exception class (raised with the request), or another
    BaseException class (raised bare).
    """

    def __init__(self, api=(), token=()):
        self.scripts = {"api": api, "token": token}
        self.requests = {"api": [], "token": []}
        self.raised = []
        self.lock = threading.Lock()
        super().__init__(self.handle)

    @property
    def api(self):
        return self.requests["api"]

    @property
    def token(self):
        return self.requests["token"]

    def handle(self, request):
        request.read()
        url = request.url
        if url.host == "api.toshl.com":
            kind = "api"
        elif url.host == "toshl.com" and url.path == "/oauth2/token":
            kind = "token"
        else:
            raise AssertionError("request to an unexpected URL")
        script = self.scripts[kind]
        with self.lock:
            self.requests[kind].append(request)
            count = len(self.requests[kind])
        if callable(script):
            step = script(request)
        else:
            assert count <= len(script), f"unexpected {kind} request"
            step = script[count - 1]
        if isinstance(step, type):
            if issubclass(step, httpx.HTTPError):
                exc = step(MARKER, request=request)
                self.raised.append(exc)
                raise exc
            raise step()
        status, content, headers = step
        return httpx.Response(status, content=content, headers=headers)


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def grant(**fields):
    """A token endpoint 200 reply; MISSING drops a field."""
    body = {
        "access_token": ACCESS2,
        "token_type": "bearer",
        "expires_in": 3600,
        "refresh_token": REFRESH2,
    }
    body.update(fields)
    body = {key: value for key, value in body.items() if value is not MISSING}
    return reply(json.dumps(body))


def oauth_error(code, status=400):
    return reply(json.dumps({"error": code, "error_description": MARKER}), status)


def token_of(access=ACCESS, refresh=REFRESH, expires_at=None, scope=None):
    return sdk.OAuthToken(
        access_token=access, refresh_token=refresh, expires_at=expires_at, scope=scope
    )


def credentials(token=None, *, callback=None, skew=None, client=True):
    extra = {} if skew is None else {"refresh_skew": skew}
    return sdk.OAuthCredentials(
        token=token_of() if token is None else token,
        client_id=CLIENT_ID if client else None,
        client_secret=CLIENT_SECRET if client else None,
        on_token_update=callback,
        **extra,
    )


def make(
    wire,
    token=None,
    *,
    callback=None,
    skew=None,
    client=True,
    clock=None,
    sleeps=None,
    http_client=None,
):
    policy = sdk.RetryPolicy(
        max_retries=2,
        sleep=no_sleep if sleeps is None else sleeps.append,
        clock=Clock() if clock is None else clock,
        jitter=lambda: 0.5,
    )
    transport = {"transport": wire} if http_client is None else {}
    return sdk.ToshlClient(
        oauth=credentials(token, callback=callback, skew=skew, client=client),
        http_client=http_client,
        retry=policy,
        **transport,
    )


def form(request):
    parsed = parse_qs(
        request.content.decode("ascii"), keep_blank_values=True, strict_parsing=True
    )
    assert all(len(values) == 1 for values in parsed.values())
    return {key: values[0] for key, values in parsed.items()}


def assert_token_request(request, refresh=REFRESH, scope=None):
    assert request.method == "POST"
    assert str(request.url) == TOKEN_URL
    media = request.headers["content-type"].split(";")[0].strip().lower()
    assert media == "application/x-www-form-urlencoded"
    assert request.headers["authorization"] == CLIENT_BASIC
    expected = {"grant_type": "refresh_token", "refresh_token": refresh}
    if scope is not None:
        expected["scope"] = scope
    assert form(request) == expected
    assert request.extensions["timeout"] == DEFAULT_TIMEOUT
    rendered = repr(list(request.headers.items())) + request.content.decode()
    assert ACCESS not in rendered and ACCESS2 not in rendered


def assert_api_request(request, authorization, method="GET", path="/me"):
    assert request.method == method
    assert str(request.url) == "https://api.toshl.com" + path
    assert request.headers["authorization"] == authorization
    assert request.headers["accept"] == ACCEPT
    assert request.extensions["timeout"] == DEFAULT_TIMEOUT
    rendered = repr(list(request.headers.items())) + request.content.decode()
    assert CLIENT_SECRET not in rendered and REFRESH not in rendered


def entry_create():
    return sdk.EntryCreate(
        amount=Decimal("-1.50"),
        currency="EUR",
        date=date(2026, 1, 2),
        account="acc-1",
        category="cat-1",
    )


CREATED = reply(b"", 201, [("Location", "/entries/e-1")])


def run_threads(count, function):
    """Run ``function`` in ``count`` threads; return each result or exception."""
    results = [None] * count

    def target(index):
        try:
            results[index] = function()
        except BaseException as exc:  # noqa: BLE001 - recorded for assertions
            results[index] = exc

    threads = [threading.Thread(target=target, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(HANG_GUARD)
        assert not thread.is_alive(), "thread did not finish"
    return results


# Public API and selection


def test_new_names_are_exported():
    assert {"OAuthToken", "OAuthCredentials"} <= set(sdk.__all__)
    assert issubclass(errors.TokenRefreshError, errors.ToshlError)
    assert not issubclass(errors.TokenRefreshError, errors.HTTPError)
    assert issubclass(errors.InvalidGrantError, errors.TokenRefreshError)


def test_signatures():
    assert shape(sdk.OAuthToken) == {
        "access_token": (KW, EMPTY),
        "refresh_token": (KW, None),
        "expires_at": (KW, None),
        "scope": (KW, None),
    }
    assert shape(sdk.OAuthCredentials) == {
        "token": (KW, EMPTY),
        "client_id": (KW, None),
        "client_secret": (KW, None),
        "on_token_update": (KW, None),
        "refresh_skew": (KW, 60.0),
    }
    client = shape(sdk.ToshlClient)
    assert client["token"] == (KW, None)
    assert client["oauth"] == (KW, None)


def test_models_are_frozen_with_field_equality():
    token = token_of(expires_at=NOW, scope="entries:rw")
    assert token == token_of(expires_at=NOW, scope="entries:rw")
    assert token != token_of(expires_at=NOW, scope="entries:r")
    assert (token.access_token, token.refresh_token) == (ACCESS, REFRESH)
    assert (token.expires_at, token.scope) == (NOW, "entries:rw")
    creds = credentials(token, skew=0)
    assert (creds.token, creds.client_id, creds.client_secret) == (
        token,
        CLIENT_ID,
        CLIENT_SECRET,
    )
    assert creds.refresh_skew == 0
    for value, name in [(token, "access_token"), (creds, "token")]:
        with pytest.raises(AttributeError):
            setattr(value, name, None)
    assert dataclasses.is_dataclass(token) and dataclasses.is_dataclass(creds)


@pytest.mark.parametrize(
    "changes,error",
    [
        ({"access_token": MISSING}, TypeError),
        ({"access_token": None}, TypeError),
        ({"access_token": 5}, TypeError),
        ({"access_token": ""}, ValueError),
        ({"access_token": "  "}, ValueError),
        ({"refresh_token": ""}, ValueError),
        ({"refresh_token": 5}, TypeError),
        ({"expires_at": True}, TypeError),
        ({"expires_at": "1"}, TypeError),
        ({"expires_at": float("nan")}, ValueError),
        ({"expires_at": float("inf")}, ValueError),
        ({"scope": 5}, TypeError),
        ({"scope": ""}, ValueError),
    ],
)
def test_token_validation(changes, error):
    kwargs = {"access_token": ACCESS, "refresh_token": REFRESH}
    kwargs.update(changes)
    kwargs = {key: value for key, value in kwargs.items() if value is not MISSING}
    with pytest.raises(error):
        sdk.OAuthToken(**kwargs)


def test_token_accepts_minimal_and_integer_expiry():
    assert sdk.OAuthToken(access_token=ACCESS).refresh_token is None
    assert sdk.OAuthToken(access_token=ACCESS, expires_at=1).expires_at == 1
    with pytest.raises(TypeError):
        sdk.OAuthToken(ACCESS)


@pytest.mark.parametrize(
    "changes,error",
    [
        ({"token": MISSING}, TypeError),
        ({"token": ACCESS}, TypeError),
        ({"client_secret": None}, ValueError),
        ({"client_id": None}, ValueError),
        ({"client_id": ""}, ValueError),
        ({"client_secret": 5}, TypeError),
        ({"on_token_update": "callback"}, TypeError),
        ({"refresh_skew": -1}, ValueError),
        ({"refresh_skew": float("nan")}, ValueError),
        ({"refresh_skew": True}, TypeError),
        ({"refresh_skew": "60"}, TypeError),
    ],
)
def test_credentials_validation(changes, error):
    kwargs = {
        "token": token_of(),
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
    }
    kwargs.update(changes)
    kwargs = {key: value for key, value in kwargs.items() if value is not MISSING}
    with pytest.raises(error):
        sdk.OAuthCredentials(**kwargs)


@pytest.mark.parametrize(
    "build,error",
    [
        (lambda wire: sdk.ToshlClient(transport=wire), TypeError),
        (
            lambda wire: sdk.ToshlClient(token=None, oauth=None, transport=wire),
            TypeError,
        ),
        (
            lambda wire: sdk.ToshlClient(
                token=PERSONAL, oauth=credentials(), transport=wire
            ),
            ValueError,
        ),
        (lambda wire: sdk.ToshlClient(oauth=token_of(), transport=wire), TypeError),
        (lambda wire: sdk.ToshlClient(oauth=ACCESS, transport=wire), TypeError),
    ],
    ids=["neither", "both-none", "both", "token-object", "string"],
)
def test_client_requires_exactly_one_credential(build, error):
    wire = Wire()
    with pytest.raises(error):
        build(wire)
    assert wire.api == [] and wire.token == []


def test_personal_token_is_unchanged_and_never_refreshes():
    wire = Wire(api=[reply(PROFILE), UNAUTHORIZED])
    policy = sdk.RetryPolicy(max_retries=2, sleep=no_sleep, clock=Clock())
    with sdk.ToshlClient(token=PERSONAL, oauth=None, transport=wire, retry=policy) as c:
        assert c.me.get().id == "person-1"
        with pytest.raises(errors.AuthenticationError):
            c.me.get()
    assert [r.headers["authorization"] for r in wire.api] == [PERSONAL_BASIC] * 2
    assert wire.token == []


# Requests


@pytest.mark.parametrize("injected", [False, True])
@pytest.mark.parametrize("expires_at", [None, NOW + 61])
def test_bearer_request_contract(injected, expires_at):
    wire = Wire(api=[reply(PROFILE)] * 2)
    supplied = (
        httpx.Client(
            transport=wire, auth=("wrong", "auth"), base_url="https://x.invalid"
        )
        if injected
        else None
    )
    with make(wire, token_of(expires_at=expires_at), http_client=supplied) as client:
        client.me.get()
        client.me.get()
    for request in wire.api:
        assert_api_request(request, BEARER)
    assert wire.token == []
    if supplied is not None:
        assert not supplied.is_closed
        supplied.close()


def test_closed_client_sends_nothing_and_does_not_refresh():
    wire = Wire()
    client = make(wire, token_of(expires_at=EXPIRED))
    client.close()
    with pytest.raises(RuntimeError):
        client.me.get()
    assert wire.api == [] and wire.token == []


# Proactive refresh


@pytest.mark.parametrize(
    "offset,skew,refreshes",
    [
        (60, None, True),
        (61, None, False),
        (-1, None, True),
        (0, 0, True),
        (1, 0, False),
        (3600, 3600, True),
        (3601, 3600, False),
    ],
)
def test_proactive_refresh_honours_the_skew(offset, skew, refreshes):
    wire = Wire(api=[reply(PROFILE)], token=[grant()])
    updates = []
    token = token_of(expires_at=NOW + offset)
    with make(wire, token, skew=skew, callback=updates.append) as client:
        client.me.get()
    assert len(wire.token) == (1 if refreshes else 0)
    assert_api_request(wire.api[0], BEARER2 if refreshes else BEARER)
    assert len(updates) == (1 if refreshes else 0)


@pytest.mark.parametrize("scope", [None, "entries:rw user:r"])
def test_token_request_contract(scope):
    wire = Wire(api=[reply(PROFILE)], token=[grant()])
    with make(wire, token_of(expires_at=EXPIRED, scope=scope)) as client:
        client.me.get()
    assert len(wire.token) == 1
    assert_token_request(wire.token[0], scope=scope)


@pytest.mark.parametrize(
    "start_scope,response,expected",
    [
        (None, grant(), (ACCESS2, REFRESH2, NOW + 3600)),
        (None, grant(refresh_token=MISSING), (ACCESS2, REFRESH, NOW + 3600)),
        (
            "entries:rw",
            grant(scope="entries:r"),
            (ACCESS2, REFRESH2, NOW + 3600, "entries:r"),
        ),
        ("entries:rw", grant(), (ACCESS2, REFRESH2, NOW + 3600, "entries:rw")),
        (None, grant(expires_in=MISSING), (ACCESS2, REFRESH2, None)),
        (
            None,
            grant(token_type="Bearer", expires_in=0),
            (ACCESS2, REFRESH2, NOW),
        ),
    ],
    ids=["rotated", "not-rotated", "new-scope", "kept-scope", "no-expiry", "case"],
)
def test_refreshed_token_is_handed_to_the_callback(start_scope, response, expected):
    wire = Wire(api=[reply(PROFILE)], token=[response])
    updates = []
    token = token_of(expires_at=EXPIRED, scope=start_scope)
    with make(wire, token, callback=updates.append) as client:
        client.me.get()
    assert updates == [token_of(*expected)]
    assert_api_request(wire.api[0], BEARER2)


@pytest.mark.parametrize("rotated", [True, False])
def test_next_refresh_uses_the_current_refresh_token(rotated):
    second = grant(access_token=ACCESS + "-3", refresh_token=MISSING)
    first = grant() if rotated else grant(refresh_token=MISSING)
    wire = Wire(api=[reply(PROFILE)] * 3, token=[first, second])
    clock = Clock()
    with make(wire, token_of(expires_at=EXPIRED), clock=clock) as client:
        client.me.get()
        clock.now = NOW + 3600 - 61
        client.me.get()
        assert len(wire.token) == 1
        clock.now = NOW + 3600 - 60
        client.me.get()
    assert len(wire.token) == 2
    assert_token_request(wire.token[1], refresh=REFRESH2 if rotated else REFRESH)
    assert wire.api[2].headers["authorization"] == "Bearer " + ACCESS + "-3"


@pytest.mark.parametrize(
    "refresh,client",
    [
        (None, True),
        (REFRESH, False),
    ],
    ids=["no-refresh-token", "no-client-credentials"],
)
def test_without_refresh_capability_the_token_is_sent_as_is(refresh, client):
    token = token_of(refresh=refresh, expires_at=EXPIRED)
    wire = Wire(api=[reply(PROFILE), UNAUTHORIZED])
    with make(wire, token, client=client) as c:
        c.me.get()
        with pytest.raises(errors.AuthenticationError):
            c.me.get()
    assert [r.headers["authorization"] for r in wire.api] == [BEARER] * 2
    assert wire.token == []


# Reactive refresh


def test_401_refreshes_once_and_replays():
    wire = Wire(api=[UNAUTHORIZED, reply(PROFILE)], token=[grant()])
    with make(wire) as client:
        assert client.me.get().id == "person-1"
    assert_api_request(wire.api[0], BEARER)
    assert_api_request(wire.api[1], BEARER2)
    assert len(wire.token) == 1
    assert_token_request(wire.token[0])


def test_second_401_raises_without_another_refresh():
    wire = Wire(api=[UNAUTHORIZED, UNAUTHORIZED], token=[grant()])
    with make(wire) as client:
        with pytest.raises(errors.AuthenticationError) as caught:
            client.me.get()
    assert caught.value.status_code == 401
    assert len(wire.api) == 2 and len(wire.token) == 1


def test_401_after_a_proactive_refresh_raises():
    wire = Wire(api=[UNAUTHORIZED], token=[grant()])
    with make(wire, token_of(expires_at=EXPIRED)) as client:
        with pytest.raises(errors.AuthenticationError):
            client.me.get()
    assert len(wire.api) == 1 and len(wire.token) == 1


@pytest.mark.parametrize(
    "step,error",
    [
        (reply(b"{}", 401, [("X-Toshl-OTP", "required")]), errors.AuthenticationError),
        (reply(b"{}", 403), errors.PermissionDeniedError),
    ],
    ids=["otp-challenge", "forbidden"],
)
def test_otp_challenge_and_403_never_refresh(step, error):
    wire = Wire(api=[step])
    with make(wire) as client:
        with pytest.raises(error):
            client.me.get()
    assert len(wire.api) == 1 and wire.token == []


def test_read_retries_and_refresh_combine_in_one_request():
    sleeps = []
    wire = Wire(
        api=[reply(b"{}", 503, [("Retry-After", "0")]), UNAUTHORIZED, reply(PROFILE)],
        token=[grant()],
    )
    with make(wire, sleeps=sleeps) as client:
        assert client.me.get().id == "person-1"
    assert sleeps == [0]
    assert [r.headers["authorization"] for r in wire.api] == [BEARER, BEARER, BEARER2]
    assert len(wire.token) == 1


# Writes


def test_write_401_is_replayed_once_after_refresh():
    wire = Wire(api=[UNAUTHORIZED, CREATED], token=[grant()])
    with make(wire) as client:
        assert client.entries.create(entry_create()).id == "e-1"
    assert_api_request(wire.api[0], BEARER, "POST", "/entries")
    assert_api_request(wire.api[1], BEARER2, "POST", "/entries")
    assert wire.api[0].content == wire.api[1].content != b""
    assert len(wire.token) == 1


@pytest.mark.parametrize(
    "step,error",
    [
        (httpx.ReadTimeout, errors.WriteOutcomeUnknown),
        (httpx.RemoteProtocolError, errors.WriteOutcomeUnknown),
        (reply(b"{}", 500), errors.ServerError),
        (reply(b"{}", 503, [("Retry-After", "0")]), errors.ServerError),
    ],
    ids=["read-timeout", "protocol", "500", "503"],
)
def test_ambiguous_write_outcomes_never_refresh_or_replay(step, error):
    wire = Wire(api=[step])
    with make(wire) as client:
        with pytest.raises(error):
            client.entries.create(entry_create())
    assert len(wire.api) == 1 and wire.token == []


@pytest.mark.parametrize(
    "step,error",
    [
        (UNAUTHORIZED, errors.AuthenticationError),
        (httpx.ReadTimeout, errors.WriteOutcomeUnknown),
        (reply(b"{}", 500), errors.ServerError),
    ],
    ids=["401", "read-timeout", "500"],
)
def test_replayed_write_is_never_replayed_again(step, error):
    wire = Wire(api=[UNAUTHORIZED, step], token=[grant()])
    with make(wire) as client:
        with pytest.raises(error):
            client.entries.create(entry_create())
    assert len(wire.api) == 2 and len(wire.token) == 1


def test_expired_token_is_refreshed_before_a_write():
    wire = Wire(api=[CREATED], token=[grant()])
    with make(wire, token_of(expires_at=EXPIRED)) as client:
        client.entries.create(entry_create())
    assert len(wire.token) == 1
    assert len(wire.api) == 1
    assert_api_request(wire.api[0], BEARER2, "POST", "/entries")


# Refresh failure


@pytest.mark.parametrize(
    "step,error,status,code",
    [
        (oauth_error("invalid_grant"), "InvalidGrantError", 400, "invalid_grant"),
        (
            oauth_error("invalid_grant", 401),
            "InvalidGrantError",
            401,
            "invalid_grant",
        ),
        (
            oauth_error("invalid_client"),
            "TokenRefreshError",
            400,
            "invalid_client",
        ),
        (
            oauth_error("invalid_client", 401),
            "TokenRefreshError",
            401,
            "invalid_client",
        ),
        (oauth_error("invalid_scope"), "TokenRefreshError", 400, "invalid_scope"),
        (reply(b"not json", 400), "TokenRefreshError", 400, None),
        (reply(b'{"error": 5}', 400), "TokenRefreshError", 400, None),
        (
            reply(b"{}", 500, [("Retry-After", "0")]),
            "TokenRefreshError",
            500,
            None,
        ),
        (
            reply(b"{}", 429, [("Retry-After", "0")]),
            "TokenRefreshError",
            429,
            None,
        ),
        (
            reply(b"", 302, [("Location", TOKEN_URL + "?again")]),
            "TokenRefreshError",
            302,
            None,
        ),
    ],
)
def test_token_endpoint_errors(step, error, status, code):
    error = getattr(errors, error) if isinstance(error, str) else error
    wire = Wire(token=[step])
    updates = []
    with make(wire, token_of(expires_at=EXPIRED), callback=updates.append) as client:
        with pytest.raises(error) as caught:
            client.me.get()
    exc = caught.value
    assert (exc.status_code, exc.error_code, exc.transport_error) == (
        status,
        code,
        None,
    )
    if error is errors.TokenRefreshError:
        assert not isinstance(exc, errors.InvalidGrantError)
    assert_unchained(exc)
    assert len(wire.token) == 1 and wire.api == [] and updates == []


@pytest.mark.parametrize(
    "step",
    [
        reply(b"not json"),
        reply(b"[]"),
        grant(access_token=MISSING),
        grant(access_token=""),
        grant(access_token="  "),
        grant(access_token=7),
        grant(token_type=MISSING),
        grant(token_type="mac"),
        grant(expires_in=-1),
        grant(expires_in="3600"),
        grant(expires_in=True),
        grant(expires_in=1.5),
        grant(refresh_token=""),
        grant(refresh_token=5),
        grant(scope=""),
    ],
)
def test_unusable_token_response(step):
    wire = Wire(token=[step])
    updates = []
    with make(wire, token_of(expires_at=EXPIRED), callback=updates.append) as client:
        with pytest.raises(errors.TokenRefreshError) as caught:
            client.me.get()
    exc = caught.value
    assert not isinstance(exc, errors.InvalidGrantError)
    assert (exc.status_code, exc.error_code, exc.transport_error) == (200, None, None)
    assert wire.api == [] and updates == []


def test_token_response_must_be_200():
    status, content, headers = grant()
    wire = Wire(token=[(201, content, headers)])
    with make(wire, token_of(expires_at=EXPIRED)) as client:
        with pytest.raises(errors.TokenRefreshError) as caught:
            client.me.get()
    assert caught.value.status_code == 201
    assert wire.api == []


@pytest.mark.parametrize(
    "failure,error",
    [
        (httpx.ConnectError, errors.ConnectionError),
        (httpx.ConnectTimeout, errors.TimeoutError),
        (httpx.PoolTimeout, errors.TimeoutError),
        (httpx.ReadTimeout, "TokenRefreshError"),
        (httpx.WriteError, "TokenRefreshError"),
        (httpx.RemoteProtocolError, "TokenRefreshError"),
    ],
)
def test_token_transport_failures(failure, error):
    error = getattr(errors, error) if isinstance(error, str) else error
    wire = Wire(token=[failure])
    with make(wire, token_of(expires_at=EXPIRED)) as client:
        with pytest.raises(error) as caught:
            client.me.get()
    exc = caught.value
    assert exc.transport_error is wire.raised[0]
    if error is errors.TokenRefreshError:
        assert (exc.status_code, exc.error_code) == (None, None)
        assert_unchained(exc)
    else:
        assert_not_chained(exc)
    assert len(wire.token) == 1 and wire.api == []


def test_failed_refresh_keeps_the_old_token():
    wire = Wire(api=[reply(PROFILE)], token=[reply(b"{}", 500), grant()])
    updates = []
    with make(wire, token_of(expires_at=EXPIRED), callback=updates.append) as client:
        with pytest.raises(errors.TokenRefreshError):
            client.me.get()
        assert updates == []
        client.me.get()
    assert_token_request(wire.token[1], refresh=REFRESH)
    assert_api_request(wire.api[0], BEARER2)
    assert len(updates) == 1


@pytest.mark.parametrize("proactive", [False, True])
def test_invalid_grant_stops_refreshing(proactive):
    expires_at = EXPIRED if proactive else None
    wire = Wire(api=[UNAUTHORIZED] * 2, token=[oauth_error("invalid_grant")])
    with make(wire, token_of(expires_at=expires_at)) as client:
        for _ in range(2):
            with pytest.raises(errors.InvalidGrantError):
                client.me.get()
    assert len(wire.token) == 1
    assert len(wire.api) == (0 if proactive else 2)


# Callback


@pytest.mark.parametrize("proactive", [True, False])
def test_callback_runs_once_after_adoption_and_before_the_request(proactive):
    seen = []
    api = [reply(PROFILE)] if proactive else [UNAUTHORIZED, reply(PROFILE)]
    wire = Wire(api=api, token=[grant()])

    def callback(token):
        seen.append((token.access_token, len(wire.api)))

    token = token_of(expires_at=EXPIRED if proactive else None)
    with make(wire, token, callback=callback) as client:
        client.me.get()
    assert seen == [(ACCESS2, 0 if proactive else 1)]
    assert len(wire.api) == len(api)
    assert wire.api[-1].headers["authorization"] == BEARER2


class CallbackFailure(Exception):
    pass


@pytest.mark.parametrize("proactive", [True, False])
def test_callback_failure_propagates_and_the_new_token_is_kept(
    proactive, caplog, capsys, recwarn
):
    caplog.set_level(logging.DEBUG)
    failure = CallbackFailure(MARKER)
    calls = []

    def callback(token):
        calls.append(token)
        raise failure

    api = [reply(PROFILE)] if proactive else [UNAUTHORIZED, reply(PROFILE)]
    wire = Wire(api=api, token=[grant()])
    token = token_of(expires_at=EXPIRED if proactive else None)
    with make(wire, token, callback=callback) as client:
        with pytest.raises(CallbackFailure) as caught:
            client.me.get()
        assert caught.value is failure
        assert len(wire.api) == (0 if proactive else 1)
        client.me.get()
    assert len(calls) == 1 and len(wire.token) == 1
    assert wire.api[-1].headers["authorization"] == BEARER2
    assert_quiet(caplog, capsys, recwarn)


# Concurrency and cancellation


def test_concurrent_401s_share_one_refresh():
    barrier = threading.Barrier(3, timeout=HANG_GUARD)

    def api(request):
        if request.headers["authorization"] == BEARER:
            barrier.wait()
            return UNAUTHORIZED
        return reply(PROFILE)

    wire = Wire(api=api, token=[grant()])
    updates = []
    with make(wire, callback=updates.append) as client:
        results = run_threads(3, client.me.get)
    assert [getattr(result, "id", result) for result in results] == ["person-1"] * 3
    assert len(wire.token) == 1
    auths = sorted(r.headers["authorization"] for r in wire.api)
    assert auths == sorted([BEARER] * 3 + [BEARER2] * 3)
    assert len(updates) == 1


def test_concurrent_invalid_grant_is_shared():
    barrier = threading.Barrier(3, timeout=HANG_GUARD)

    def api(request):
        barrier.wait()
        return UNAUTHORIZED

    wire = Wire(api=api, token=[oauth_error("invalid_grant")])
    with make(wire) as client:
        results = run_threads(3, client.me.get)
    assert all(isinstance(result, errors.InvalidGrantError) for result in results)
    assert len(wire.token) == 1 and len(wire.api) == 3


def test_interrupted_refresh_releases_the_lock_and_keeps_the_token():
    wire = Wire(api=[reply(PROFILE)], token=[KeyboardInterrupt, grant()])
    updates = []
    with make(wire, token_of(expires_at=EXPIRED), callback=updates.append) as client:
        with pytest.raises(KeyboardInterrupt):
            client.me.get()
        assert wire.api == [] and updates == []
        results = run_threads(1, client.me.get)
    assert getattr(results[0], "id", results[0]) == "person-1"
    assert_token_request(wire.token[1], refresh=REFRESH)
    assert_api_request(wire.api[0], BEARER2)
    assert len(updates) == 1


# Privacy


SECRETS = [
    ACCESS,
    ACCESS2,
    REFRESH,
    REFRESH2,
    CLIENT_SECRET,
    CLIENT_BASIC.removeprefix("Basic "),
    MARKER,
]


def assert_private(*values):
    rendered = texts(*values)
    for secret in SECRETS:
        assert secret not in rendered


def test_secrets_never_rendered_and_quiet(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    echo = json.dumps(
        {"error": "invalid_grant", "error_description": REFRESH + MARKER}
    ).encode()
    leaky = grant(token_type="mac", scope=MARKER)
    secret_body = (ACCESS + REFRESH + CLIENT_SECRET + MARKER).encode()
    updates = []
    token = token_of(expires_at=NOW + 3600, scope="entries:rw")
    creds = credentials(token, callback=updates.append)
    assert_private(token, creds)
    raised = []
    for api, steps in [
        ([UNAUTHORIZED, reply(secret_body, 401)], [grant()]),
        ([UNAUTHORIZED], [reply(secret_body, 500)]),
        ([UNAUTHORIZED], [reply(echo, 400)]),
        ([UNAUTHORIZED], [leaky]),
        ([UNAUTHORIZED], [httpx.ReadTimeout]),
    ]:
        wire = Wire(api=api, token=steps)
        with make(wire, token, callback=updates.append) as client:
            with pytest.raises(errors.ToshlError) as caught:
                client.me.get()
            assert_private(client)
        raised.append(caught.value)
    assert [type(exc) for exc in raised] == [
        errors.AuthenticationError,
        errors.TokenRefreshError,
        errors.InvalidGrantError,
        errors.TokenRefreshError,
        errors.TokenRefreshError,
    ]
    for exc in raised[1:]:
        assert_unchained(exc)
    assert_private(*raised, *updates)
    assert updates == [token_of(ACCESS2, REFRESH2, NOW + 3600, "entries:rw")]
    assert_quiet(caplog, capsys, recwarn)
