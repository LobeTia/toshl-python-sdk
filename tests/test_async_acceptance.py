"""Issue #9: asynchronous client with synchronous behavior parity.

Synthetic data only. Every async case runs on anyio's pytest plugin with the
asyncio backend, against ``httpx.MockTransport`` with async handlers, an
injected ``RetryPolicy.async_sleep`` and an injected clock: no sockets, real
sleeps or wall clock. Gated handlers synchronize with ``asyncio.Event``; the
``HANG_GUARD`` timeout only stops a broken implementation from hanging.

Shared grids are not re-run (AGENTS.md "Test budget and depth"). Most cases
are differential: the same call runs on ``ToshlClient`` and
``AsyncToshlClient`` against the same script, and the results, errors, sleeps
and wire requests must be equal. One representative per shared behavior is
then tested in depth for what only async has: laziness, cancellation, task
concurrency and the lifecycle.

New SDK names are looked up at run time, so the file collects against an SDK
without them.
"""

import asyncio
import base64
import dataclasses
import inspect
import json
import logging
import socket
import time
from datetime import date
from decimal import Decimal

import httpx
import pytest
import pytest_socket

import toshl_sdk as sdk
from toshl_sdk import errors

from _support import assert_not_chained, assert_quiet, no_sleep, reply, shape, texts

# Loaded explicitly: validate.sh disables plugin autoloading.
pytest_plugins = ("anyio",)

TOKEN = "synthetic-async-token-9a1b"
MARKER = "synthetic-async-marker-9c2d"
BASIC = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ACCESS = "synthetic-async-access-old-9e3f"
ACCESS2 = "synthetic-async-access-new-9g4h"
REFRESH = "synthetic-async-refresh-9i5j"
CLIENT_ID = "synthetic-async-client-9k6l"
CLIENT_SECRET = "synthetic-async-secret-9m7n"
TOKEN_URL = "https://toshl.com/oauth2/token"
NOW = 1_700_000_000.0
D1, D2 = date(2026, 1, 1), date(2026, 1, 31)
HANG_GUARD = 10
RESOURCES = {
    "me",
    "accounts",
    "categories",
    "tags",
    "entries",
    "budgets",
    "budget_history",
    "currencies",
    "summary",
}
ITERATING = {"iter_pages", "iter_all", "sync"}

PROFILE = b'{"id":"person-1","email":"x@example.invalid"}'
OBJECTS = {
    "accounts": b'{"id":"a-1","name":"Wallet","modified":"m-a","type":"depository",'
    b'"currency":{"code":"EUR","rate":1.10},"balance":10.10}',
    "categories": b'{"id":"c-1","name":"Food","type":"expense","modified":"m-c"}',
    "tags": b'{"id":"t-1","name":"Lunch","type":"expense","category":"c-1",'
    b'"modified":"m-t"}',
    "entries": b'{"id":"e-1","amount":-12.30,"currency":{"code":"EUR"},'
    b'"date":"2026-01-02","account":"a-1","category":"c-1","tags":["t-1"],'
    b'"modified":"m-e"}',
    "budgets": b'{"id":"b-1","name":"Month","type":"regular","limit":100.00,'
    b'"currency":{"code":"EUR"},"modified":"m-b"}',
}
LIST_HEADERS = [
    ("Toshl-Modified", "cp-1"),
    ("X-RateLimit-Limit", "100"),
    ("X-RateLimit-Remaining", "99"),
]
ERROR_BODY = json.dumps(
    {
        "id": "error.object.not_found",
        "description": "Missing",
        "fields": [{"field": "id", "error": "x"}],
    }
).encode()


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def _loop_sockets_only(anyio_backend):
    """Keep network sockets blocked but let asyncio create its self-pipe.

    validate.sh runs pytest-socket with --disable-socket, which also blocks
    the AF_UNIX socketpair every asyncio event loop needs. Re-disable with
    Unix sockets allowed for these tests only; network sockets stay blocked.
    """
    saved = (socket.socket, socket.getaddrinfo, socket.gethostbyname)
    pytest_socket.enable_socket()
    pytest_socket.disable_socket(allow_unix_socket=True)
    yield
    socket.socket, socket.getaddrinfo, socket.gethostbyname = saved


@pytest.fixture(autouse=True)
def _no_blocking_sleep(monkeypatch):
    def blocked(_):
        pytest.fail("time.sleep called")

    monkeypatch.setattr(time, "sleep", blocked)


def Async():
    return getattr(sdk, "AsyncToshlClient")


async def guard(awaitable):
    return await asyncio.wait_for(awaitable, HANG_GUARD)


async def reached(event, task):
    """Wait until ``event`` is set; fail fast if ``task`` finishes first."""
    waiter = asyncio.ensure_future(event.wait())
    done, _ = await asyncio.wait(
        {waiter, task}, timeout=HANG_GUARD, return_when=asyncio.FIRST_COMPLETED
    )
    if waiter not in done:
        waiter.cancel()
        if task in done:
            await task
        pytest.fail("event never reached")


async def spin(times=20):
    for _ in range(times):
        await asyncio.sleep(0)


class Sleeps:
    """Records retry delays for both clients; neither ever really sleeps."""

    def __init__(self):
        self.sync = []
        self.async_ = []

    def sleep(self, delay):
        self.sync.append(delay)

    async def async_sleep(self, delay):
        self.async_.append(delay)


def policy(sleeps=None, **kwargs):
    sleeps = sleeps or Sleeps()
    kwargs.setdefault("sleep", sleeps.sleep)
    kwargs.setdefault("async_sleep", sleeps.async_sleep)
    return sdk.RetryPolicy(clock=lambda: NOW, jitter=lambda: 0.5, **kwargs)


async def fail_async_sleep(_):
    pytest.fail("unexpected async sleep")


class AsyncStream(httpx.AsyncByteStream):
    """Async response body that records whether the client closed it."""

    def __init__(self, content):
        self.content = content
        self.closed = False

    async def __aiter__(self):
        yield self.content

    async def aclose(self):
        self.closed = True


class Server(httpx.MockTransport):
    """One script answered through a sync or an async handler.

    A script is a list of steps answered in order or a callable taking the
    request and returning a step. A step is ``(status, content, headers)``,
    an ``httpx.Response``, an httpx exception class (raised with the
    request), or, for the async handler only, a coroutine function awaited
    with the request and returning a step.
    """

    def __init__(self, script, mode="async"):
        self.script = script
        self.requests = []
        self.closed = 0
        super().__init__(self.handle if mode == "sync" else self.handle_async)

    def step(self, request):
        self.requests.append(request)
        if callable(self.script):
            return self.script(request)
        assert len(self.requests) <= len(self.script), "unexpected request"
        return self.script[len(self.requests) - 1]

    def finish(self, request, step):
        if isinstance(step, type) and issubclass(step, httpx.HTTPError):
            raise step(MARKER, request=request)
        if isinstance(step, httpx.Response):
            return step
        status, content, headers = step
        return httpx.Response(status, content=content, headers=headers)

    def handle(self, request):
        request.read()
        return self.finish(request, self.step(request))

    async def handle_async(self, request):
        await request.aread()
        step = self.step(request)
        if inspect.iscoroutinefunction(step):
            step = await step(request)
        return self.finish(request, step)

    def close(self):
        self.closed += 1

    async def aclose(self):
        self.closed += 1

    @property
    def api(self):
        return [r for r in self.requests if r.url.host == "api.toshl.com"]

    @property
    def token(self):
        return [r for r in self.requests if str(r.url) == TOKEN_URL]


def wire(request):
    return (
        request.method,
        str(request.url),
        request.headers.get("authorization"),
        request.headers.get("accept"),
        request.headers.get("content-type"),
        request.content,
        request.extensions.get("timeout"),
    )


def route(request):
    """A tiny synthetic Toshl API: every resource answers its happy path."""
    parts = request.url.path.strip("/").split("/")
    if parts == ["me"]:
        return reply(PROFILE)
    if parts == ["me", "summary"]:
        return reply(b'{"from":"2026-01-01","to":"2026-01-31","balance":1.50}')
    if parts == ["currencies"]:
        return reply(b'{"EUR":{"name":"Euro","precision":2}}')
    if parts[-1:] == ["history"]:
        return reply(b'[{"budget_id":"b-1","amount":5.25}]', headers=LIST_HEADERS)
    body = OBJECTS[parts[0]]
    if request.method == "GET":
        if len(parts) == 1:
            return reply(b"[" + body + b"]", headers=LIST_HEADERS)
        return reply(body)
    if request.method == "POST":
        return reply(b"", 201, [("Location", f"/{parts[0]}/new-1")])
    if request.method == "PUT":
        return reply(body)
    return reply(b"", 204)


def read_models():
    with sdk.ToshlClient(token=TOKEN, transport=Server(route, "sync")) as client:
        return {
            "accounts": client.accounts.get("a-1"),
            "categories": client.categories.get("c-1"),
            "tags": client.tags.get("t-1"),
            "entries": client.entries.get("e-1"),
            "budgets": client.budgets.get("b-1"),
        }


def _simple(resource, ident, create, update, delete_kwargs, extra=None):
    extra = extra or {}
    ops = {
        "get": lambda c, m: getattr(c, resource).get(ident),
        "list": lambda c, m: getattr(c, resource).list(per_page=10, **extra),
        "list_page": lambda c, m: getattr(c, resource).list_page(**extra),
        "iter_pages": lambda c, m: getattr(c, resource).iter_pages(**extra),
        "iter_all": lambda c, m: getattr(c, resource).iter_all(**extra),
        "sync": lambda c, m: getattr(c, resource).sync(**extra),
        "create": lambda c, m: getattr(c, resource).create(create()),
        "update": lambda c, m: update(c, m),
        "delete": lambda c, m: getattr(c, resource).delete(ident, **delete_kwargs),
    }
    return {f"{resource}.{name}": op for name, op in ops.items()}


DATES = {"from_date": D1, "to_date": D2}
CONFIRM = {"confirm_linked_effects": True}
OPS = {
    "me.get": lambda c, m: c.me.get(),
    **_simple(
        "accounts",
        "a-1",
        lambda: sdk.AccountCreate(name="Wallet", currency="EUR"),
        lambda c, m: c.accounts.update(
            sdk.AccountUpdate.from_account(m["accounts"], name="Purse")
        ),
        CONFIRM,
    ),
    **_simple(
        "categories",
        "c-1",
        lambda: sdk.CategoryCreate(name="Food", type="expense"),
        lambda c, m: c.categories.update(
            sdk.CategoryUpdate.from_category(m["categories"], name="Meals")
        ),
        CONFIRM,
    ),
    **_simple(
        "tags",
        "t-1",
        lambda: sdk.TagCreate(name="Lunch", type="expense"),
        lambda c, m: c.tags.update(sdk.TagUpdate.from_tag(m["tags"], category=None)),
        CONFIRM,
    ),
    **_simple(
        "entries",
        "e-1",
        lambda: sdk.EntryCreate(
            amount=Decimal("-12.30"),
            currency="EUR",
            date=date(2026, 1, 2),
            account="a-1",
            category="c-1",
        ),
        lambda c, m: c.entries.update(
            sdk.EntryUpdate.from_entry(m["entries"], desc="note")
        ),
        {},
        DATES,
    ),
    **_simple(
        "budgets",
        "b-1",
        lambda: sdk.BudgetCreate(
            name="Month", type="regular", limit=Decimal("100.00"), currency="EUR"
        ),
        lambda c, m: c.budgets.update(
            sdk.BudgetUpdate.from_budget(m["budgets"], limit=Decimal("90")),
            scope="all",
        ),
        CONFIRM,
        DATES,
    ),
    "budget_history.list": lambda c, m: c.budget_history.list("b-1", to_date=D2),
    "budget_history.list_page": lambda c, m: c.budget_history.list_page(
        "b-1", from_date=D1, to_date=D2
    ),
    "budget_history.iter_pages": lambda c, m: c.budget_history.iter_pages(
        "b-1", to_date=D2
    ),
    "budget_history.iter_all": lambda c, m: c.budget_history.iter_all(
        "b-1", to_date=D2
    ),
    "currencies.list": lambda c, m: c.currencies.list(types="fiat"),
    "summary.get": lambda c, m: c.summary.get(from_date=D1, to_date=D2),
}


def settle_sync(result):
    if hasattr(result, "__next__"):
        items = list(result)
        if hasattr(result, "checkpoint"):
            return items, result.checkpoint
        return items
    return result


async def settle_async(result):
    if hasattr(result, "__anext__"):
        items = [item async for item in result]
        if hasattr(result, "checkpoint"):
            return items, result.checkpoint
        return items
    assert inspect.isawaitable(result), "expected a coroutine or async iterator"
    return await result


def outcome_view(outcome):
    """A comparable rendering of a returned value or a raised SDK error."""
    if not isinstance(outcome, BaseException):
        return ("value", outcome)
    names = (
        "status_code",
        "error_id",
        "description",
        "fields",
        "retry_after",
        "method",
        "entry_id",
        "resource_id",
        "reason",
        "error_code",
    )
    transport_error = getattr(outcome, "transport_error", None)
    return (
        type(outcome),
        str(outcome),
        {name: getattr(outcome, name) for name in names if hasattr(outcome, name)},
        type(transport_error),
    )


def run_sync(script, op, retry, **client_kwargs):
    server = Server(script, "sync")
    with sdk.ToshlClient(transport=server, retry=retry, **client_kwargs) as client:
        try:
            outcome = settle_sync(op(client))
        except errors.ToshlError as exc:
            outcome = exc
        return outcome, client.rate_limit, server


async def run_async(script, op, retry, **client_kwargs):
    server = Server(script)
    async with Async()(transport=server, retry=retry, **client_kwargs) as client:
        try:
            outcome = await settle_async(op(client))
        except errors.ToshlError as exc:
            outcome = exc
        return outcome, client.rate_limit, server


async def assert_parity(script, op, **client_kwargs):
    """Same call on both clients: same outcome, rate limit, sleeps and wire."""
    client_kwargs.setdefault("token", TOKEN)
    sleeps = Sleeps()
    retry = policy(sleeps)
    expected, expected_rate, sync_server = run_sync(script, op, retry, **client_kwargs)
    sync_sleeps = list(sleeps.sync)
    actual, actual_rate, async_server = await run_async(
        script, op, retry, **client_kwargs
    )
    assert outcome_view(actual) == outcome_view(expected)
    assert actual_rate == expected_rate
    assert sleeps.async_ == sync_sleeps
    assert sleeps.sync == sync_sleeps, "the async client called the blocking sleep"
    assert [wire(r) for r in async_server.requests] == [
        wire(r) for r in sync_server.requests
    ]
    if isinstance(actual, BaseException):
        assert_not_chained(actual)
    return actual, async_server


def public_methods(obj):
    return {
        name: getattr(obj, name)
        for name in dir(type(obj))
        if not name.startswith("_") and callable(getattr(obj, name))
    }


# --- Public API parity ------------------------------------------------------


async def test_async_client_mirrors_every_public_sync_method():
    assert {"AsyncToshlClient", "AsyncSyncRun"} <= set(sdk.__all__)
    sync_client = sdk.ToshlClient(token=TOKEN, transport=Server(route, "sync"))
    server = Server(route)
    client = Async()(token=TOKEN, transport=server)
    resources = {
        name: value
        for name, value in vars(sync_client).items()
        if not name.startswith("_")
    }
    assert set(resources) == RESOURCES
    for name, sync_resource in resources.items():
        resource = getattr(client, name)
        sync_methods = public_methods(sync_resource)
        assert set(public_methods(resource)) == set(sync_methods), name
        for method_name, sync_method in sync_methods.items():
            method = getattr(resource, method_name)
            assert shape(method) == shape(sync_method), (name, method_name)
            assert inspect.iscoroutinefunction(method) is (
                method_name not in ITERATING
            ), (name, method_name)
    assert shape(Async().__init__) == shape(sdk.ToshlClient.__init__)
    for name in ("aclose", "__aenter__", "__aexit__"):
        assert inspect.iscoroutinefunction(getattr(Async(), name)), name
    assert isinstance(inspect.getattr_static(Async(), "rate_limit"), property)
    run_type = sdk.AsyncSyncRun
    assert inspect.iscoroutinefunction(run_type.aclose)
    assert isinstance(inspect.getattr_static(run_type, "checkpoint"), property)
    fields = {field.name: field for field in dataclasses.fields(sdk.RetryPolicy)}
    assert fields["async_sleep"].kw_only
    await client.aclose()
    sync_client.close()
    assert server.requests == []


@pytest.mark.parametrize("name", sorted(OPS))
async def test_every_async_method_matches_sync(name):
    models = read_models()
    actual, _ = await assert_parity(route, lambda client: OPS[name](client, models))
    assert not isinstance(actual, BaseException)


async def test_iterators_and_runs_are_async_iterators():
    server = Server(route)
    async with Async()(token=TOKEN, transport=server) as client:
        pages = client.tags.iter_pages()
        items = client.entries.iter_all(**DATES)
        run = client.categories.sync()
        for value in (pages, items, run):
            assert not inspect.isawaitable(value)
            assert value.__aiter__() is value
        assert isinstance(run, sdk.AsyncSyncRun)
        assert server.requests == []
        page = await pages.__anext__()
        assert isinstance(page, sdk.Page)
        assert isinstance(await items.__anext__(), sdk.Entry)
        assert isinstance(await run.__anext__(), sdk.Category)
        for value in (pages, items, run):
            await value.aclose()


# --- Construction and lifecycle ---------------------------------------------


class SyncOnlyTransport(httpx.BaseTransport):
    def handle_request(self, request):
        raise AssertionError("request sent")


@pytest.mark.parametrize(
    "case",
    ["sync-http-client", "sync-transport", "both", "blank", "neither", "token+oauth"],
)
async def test_construction_is_validated_before_any_request(case):
    server = Server(route)
    oauth = sdk.OAuthCredentials(token=sdk.OAuthToken(access_token=ACCESS))
    sync_http = httpx.Client(transport=SyncOnlyTransport())
    kwargs, exception = {
        "sync-http-client": ({"token": TOKEN, "http_client": sync_http}, TypeError),
        "sync-transport": (
            {"token": TOKEN, "transport": SyncOnlyTransport()},
            TypeError,
        ),
        "both": (
            {
                "token": TOKEN,
                "http_client": httpx.AsyncClient(transport=server),
                "transport": server,
            },
            ValueError,
        ),
        "blank": ({"token": "  ", "transport": server}, ValueError),
        "neither": ({"transport": server}, TypeError),
        "token+oauth": (
            {"token": TOKEN, "oauth": oauth, "transport": server},
            ValueError,
        ),
    }[case]
    with pytest.raises(exception):
        Async()(**kwargs)
    sync_http.close()
    assert server.requests == []


async def test_owned_client_lifecycle():
    server = Server(route)
    client = Async()(token=TOKEN, transport=server)
    async with client as entered:
        assert entered is client
        await client.me.get()
    assert server.closed == 1
    await client.aclose()
    assert server.closed == 1
    with pytest.raises(RuntimeError):
        await client.me.get()
    with pytest.raises(RuntimeError):
        await client.entries.create(OPS_CREATE())
    with pytest.raises(RuntimeError):
        [item async for item in client.tags.iter_all()]
    with pytest.raises(RuntimeError):
        async with client:
            pass
    assert len(server.requests) == 1


async def test_injected_client_stays_open_and_cannot_override_the_contract():
    server = Server([reply(b"", 302, [("Location", "https://evil.example/me")])])
    http = httpx.AsyncClient(
        transport=server,
        follow_redirects=True,
        base_url="https://evil.example",
        auth=("caller", "secret"),
    )
    async with Async()(
        token=TOKEN, http_client=http, timeout=7, retry=policy(max_retries=0)
    ) as client:
        with pytest.raises(errors.HTTPError) as caught:
            await client.me.get()
    assert caught.value.status_code == 302
    assert [wire(r) for r in server.requests] == [
        (
            "GET",
            "https://api.toshl.com/me",
            BASIC,
            "application/vnd.toshl+json; version=1, application/json",
            None,
            b"",
            {"connect": 7, "read": 7, "write": 7, "pool": 7},
        )
    ]
    assert not http.is_closed
    assert server.closed == 0
    await http.aclose()


# --- Transport errors, retries and HTTP errors ------------------------------


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.PoolTimeout,
        httpx.ReadTimeout,
        httpx.RemoteProtocolError,
    ],
)
async def test_read_transport_failures_match_sync(failure):
    actual, server = await assert_parity(
        [failure, failure, failure], lambda client: client.me.get()
    )
    assert isinstance(actual, (errors.ConnectionError, errors.TimeoutError))
    assert isinstance(actual.transport_error, failure)
    assert len(server.requests) == 3


RETRY_SCRIPTS = {
    "retry-after-then-ok": [
        reply(b"", 503, [("Retry-After", "2")]),
        reply(b"", 429),
        reply(PROFILE, headers=[("X-RateLimit-Remaining", "7")]),
    ],
    "http-date": [
        reply(b"", 503, [("Retry-After", "Tue, 14 Nov 2023 22:13:40 GMT")]),
        reply(PROFILE),
    ],
    "exhausted": [reply(b"", 500), reply(b"", 502), reply(ERROR_BODY, 504)],
    "over-budget": [reply(b"", 503, [("Retry-After", "31")])],
    "not-retried": [reply(ERROR_BODY, 404, [("Retry-After", "1")])],
    "decode-not-retried": [reply(b"not json")],
    "non-200-success": [reply(PROFILE, 203)],
}


@pytest.mark.parametrize("name", sorted(RETRY_SCRIPTS))
async def test_retries_and_errors_match_sync(name):
    actual, _ = await assert_parity(RETRY_SCRIPTS[name], lambda c: c.me.get())
    if name == "retry-after-then-ok":
        assert actual == sdk.Profile(id="person-1", email="x@example.invalid")
    if name == "not-retried":
        assert isinstance(actual, errors.NotFoundError)
        assert actual.fields == [{"field": "id", "error": "x"}]


async def test_retry_delays_use_only_the_async_sleep():
    sleeps = Sleeps()
    server = Server(RETRY_SCRIPTS["retry-after-then-ok"])
    async with Async()(
        token=TOKEN, transport=server, retry=policy(sleeps, sleep=no_sleep)
    ) as client:
        await client.me.get()
    assert sleeps.async_ == [2, 0.5]
    assert client.rate_limit == sdk.RateLimit(limit=None, remaining=7)


async def test_cancelling_a_retry_sleep_propagates_and_sends_nothing_more():
    entered, never = asyncio.Event(), asyncio.Event()
    delays = []
    stream = AsyncStream(b"")

    async def blocking_sleep(delay):
        delays.append(delay)
        entered.set()
        await never.wait()

    server = Server(
        [
            httpx.Response(503, headers=[("Retry-After", "1")], stream=stream),
            reply(PROFILE),
        ]
    )
    client = Async()(
        token=TOKEN, transport=server, retry=policy(async_sleep=blocking_sleep)
    )
    task = asyncio.create_task(client.me.get())
    await reached(entered, task)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await spin()
    assert len(server.requests) == 1
    assert delays == [1]
    assert stream.closed
    assert await client.me.get() == sdk.Profile(
        id="person-1", email="x@example.invalid"
    )
    assert len(server.requests) == 2
    await client.aclose()
    assert server.closed == 1


async def test_cancellation_leaving_async_with_closes_the_owned_client():
    entered, never = asyncio.Event(), asyncio.Event()

    async def blocking_sleep(_):
        entered.set()
        await never.wait()

    server = Server([reply(b"", 503), reply(PROFILE)])

    async def work():
        async with Async()(
            token=TOKEN, transport=server, retry=policy(async_sleep=blocking_sleep)
        ) as client:
            await client.me.get()

    task = asyncio.create_task(work())
    await reached(entered, task)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert server.closed == 1
    assert len(server.requests) == 1


async def test_cancelling_an_in_flight_read_sends_nothing_more():
    arrived, never = asyncio.Event(), asyncio.Event()

    async def hang(_request):
        arrived.set()
        await never.wait()

    server = Server([hang, reply(PROFILE)])
    client = Async()(
        token=TOKEN, transport=server, retry=policy(async_sleep=fail_async_sleep)
    )
    task = asyncio.create_task(client.accounts.get("a-1"))
    await reached(arrived, task)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await spin()
    assert len(server.requests) == 1
    assert (await client.me.get()).id == "person-1"
    await client.aclose()


async def test_concurrent_calls_on_one_client_run_concurrently():
    arrived = []
    release = asyncio.Event()

    async def gated(request):
        arrived.append(request)
        if len(arrived) == 3:
            release.set()
        await release.wait()
        ident = request.url.path.rsplit("/", 1)[1]
        return reply(
            json.dumps({"id": ident}), headers=[("X-RateLimit-Remaining", ident[-1])]
        )

    server = Server(lambda request: gated)
    async with Async()(token=TOKEN, transport=server) as client:
        tags = await guard(
            asyncio.gather(*(client.tags.get(f"t-{n}") for n in (1, 2, 3)))
        )
        assert [tag.id for tag in tags] == ["t-1", "t-2", "t-3"]
        assert client.rate_limit.remaining in {1, 2, 3}


# --- Pagination -------------------------------------------------------------


def tag_page(*idents, link=None, modified=None, status=200):
    headers = [("Link", f'<{link}>; rel="next"')] if link else []
    if modified is not None:
        headers.append(("Toshl-Modified", modified))
    content = json.dumps([{"id": ident} for ident in idents]).encode()
    return reply(content, status, headers)


THREE_PAGES = [
    tag_page("t-1", "t-2", link="/tags?page=1&per_page=10&ids=x"),
    reply(b"", 503, [("Retry-After", "1")]),
    tag_page("t-3", link="https://api.toshl.com/tags?page=2&extra=1"),
    tag_page(),
]


@pytest.mark.parametrize("method", ["iter_pages", "iter_all"])
async def test_multi_page_iteration_matches_sync(method):
    def op(client):
        return getattr(client.tags, method)(per_page=10, ids=["t-1", "t-3"], since="s")

    actual, server = await assert_parity(THREE_PAGES, op)
    flat = actual if method == "iter_all" else [i for p in actual for i in p.items]
    assert [tag.id for tag in flat] == ["t-1", "t-2", "t-3"]
    assert [r.url.params["page"] for r in server.requests] == ["0", "1", "1", "2"]


async def test_iteration_is_lazy_and_validated_at_call_time():
    server = Server(THREE_PAGES)
    async with Async()(token=TOKEN, transport=server, retry=policy()) as client:
        with pytest.raises(ValueError):
            client.tags.iter_all(per_page=5)
        with pytest.raises(ValueError):
            client.tags.iter_pages(max_pages=0)
        with pytest.raises(TypeError):
            client.entries.iter_all(from_date="2026-01-01", to_date=D2)
        items = client.tags.iter_all(per_page=10)
        await spin()
        assert server.requests == []
        assert (await items.__anext__()).id == "t-1"
        assert len(server.requests) == 1
        assert (await items.__anext__()).id == "t-2"
        assert len(server.requests) == 1
        assert (await items.__anext__()).id == "t-3"
        assert len(server.requests) == 3
        await items.aclose()
        with pytest.raises(StopAsyncIteration):
            await items.__anext__()
        await spin()
        assert len(server.requests) == 3


async def test_breaking_out_and_closing_the_client_stop_iteration():
    server = Server(THREE_PAGES)
    async with Async()(token=TOKEN, transport=server, retry=policy()) as client:
        async for page in client.tags.iter_pages(per_page=10):
            assert [tag.id for tag in page.items] == ["t-1", "t-2"]
            break
        await spin()
        assert len(server.requests) == 1
    server = Server(THREE_PAGES)
    client = Async()(token=TOKEN, transport=server, retry=policy())
    items = client.tags.iter_all(per_page=10)
    assert (await items.__anext__()).id == "t-1"
    await client.aclose()
    assert (await items.__anext__()).id == "t-2"
    with pytest.raises(RuntimeError):
        await items.__anext__()
    assert len(server.requests) == 1


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/tags?page=1",
        "http://api.toshl.com/tags?page=1",
        "https://api.toshl.com:8443/tags?page=1",
        "https://user@api.toshl.com/tags?page=1",
        "//evil.example/tags?page=1",
        "/entries?page=1",
    ],
)
async def test_unsafe_next_links_are_never_followed(target):
    server = Server([tag_page("t-1", link=target), tag_page("t-2")])
    async with Async()(token=TOKEN, transport=server) as client:
        with pytest.raises(errors.PaginationError) as caught:
            async for _ in client.tags.iter_pages():
                pass
    assert caught.value.reason == "unsafe"
    assert [r.url.host for r in server.requests] == ["api.toshl.com"]


@pytest.mark.parametrize("reason", ["repeated", "limit"])
async def test_repeated_pages_and_the_page_limit(reason):
    link = "/tags?page=0" if reason == "repeated" else "/tags?page=1"
    max_pages = 10 if reason == "repeated" else 1
    server = Server([tag_page("t-1", link=link), tag_page("t-2")])
    async with Async()(token=TOKEN, transport=server) as client:
        with pytest.raises(errors.PaginationError) as caught:
            async for _ in client.tags.iter_pages(max_pages=max_pages):
                pass
    assert caught.value.reason == reason
    assert len(server.requests) == 1


# --- Sync runs and checkpoints ----------------------------------------------


def entry_page(*idents, link=None, modified=None):
    headers = [("Link", f'<{link}>; rel="next"')] if link else []
    if modified is not None:
        headers.append(("Toshl-Modified", modified))
    body = [{"id": ident, "deleted": ident.endswith("x")} for ident in idents]
    return reply(json.dumps(body), headers=headers)


SYNC_PAGES = [
    entry_page("e-1", "e-2x", link="/entries?page=1", modified="cp-0"),
    entry_page("e-3", modified="cp-other"),
]


@pytest.mark.parametrize("with_checkpoint", [False, True])
async def test_sync_run_matches_sync(with_checkpoint):
    checkpoint = sdk.SyncCheckpoint(
        resource="entries",
        scope=(("from", "2026-01-01"), ("to", "2026-01-31")),
        value=" since value ",
    )

    def op(client):
        return client.entries.sync(
            **DATES, checkpoint=checkpoint if with_checkpoint else None, per_page=10
        )

    (items, next_checkpoint), server = await assert_parity(SYNC_PAGES, op)
    assert [(e.id, e.deleted) for e in items] == [
        ("e-1", False),
        ("e-2x", True),
        ("e-3", False),
    ]
    assert next_checkpoint == dataclasses.replace(checkpoint, value="cp-0")
    expected_since = " since value " if with_checkpoint else None
    assert [r.url.params.get("since") for r in server.requests] == [expected_since] * 2


async def test_sync_run_lifecycle():
    server = Server([SYNC_PAGES[0], *SYNC_PAGES, entry_page("e-1")])
    async with Async()(token=TOKEN, transport=server, retry=policy()) as client:
        with pytest.raises(ValueError):
            client.entries.sync(
                **DATES,
                checkpoint=sdk.SyncCheckpoint(resource="tags", scope=(), value="v"),
            )
        with pytest.raises(TypeError):
            client.tags.sync(checkpoint="v")
        assert server.requests == []

        run = client.entries.sync(**DATES)
        assert (await run.__anext__()).id == "e-1"
        with pytest.raises(RuntimeError):
            run.checkpoint
        await run.aclose()
        with pytest.raises(StopAsyncIteration):
            await run.__anext__()
        with pytest.raises(RuntimeError):
            run.checkpoint
        assert len(server.requests) == 1

        run = client.entries.sync(**DATES)
        assert [e.id async for e in run] == ["e-1", "e-2x", "e-3"]
        assert run.checkpoint.value == "cp-0"
        await run.aclose()
        assert run.checkpoint.value == "cp-0"

        run = client.entries.sync(**DATES)
        with pytest.raises(errors.CheckpointError):
            await run.__anext__()
        with pytest.raises(RuntimeError):
            run.checkpoint
        with pytest.raises(StopAsyncIteration):
            await run.__anext__()
    assert len(server.requests) == 4


async def test_failed_sync_run_has_no_checkpoint():
    server = Server(
        [
            entry_page("e-1", link="/entries?page=1", modified="cp-0"),
            reply(ERROR_BODY, 404),
        ]
    )
    async with Async()(token=TOKEN, transport=server) as client:
        run = client.entries.sync(**DATES)
        yielded = []
        with pytest.raises(errors.NotFoundError):
            async for entry in run:
                yielded.append(entry.id)
        assert yielded == ["e-1"]
        with pytest.raises(RuntimeError):
            run.checkpoint


# --- Writes -----------------------------------------------------------------


def create_entry(client):
    return client.entries.create(OPS_CREATE())


def OPS_CREATE():
    return sdk.EntryCreate(
        amount=Decimal("-12.30"),
        currency="EUR",
        date=date(2026, 1, 2),
        account="a-1",
        category="c-1",
    )


WRITE_FAILURES = {
    "ConnectError": httpx.ConnectError,
    "ConnectTimeout": httpx.ConnectTimeout,
    "PoolTimeout": httpx.PoolTimeout,
    "ReadTimeout": httpx.ReadTimeout,
    "WriteTimeout": httpx.WriteTimeout,
    "RemoteProtocolError": httpx.RemoteProtocolError,
    "ReadError": httpx.ReadError,
    "503": reply(ERROR_BODY, 503, [("Retry-After", "1")]),
    "429": reply(b"", 429, [("Retry-After", "1")]),
}


@pytest.mark.parametrize("name", list(WRITE_FAILURES))
async def test_write_failures_match_sync_with_one_request_and_no_sleep(name):
    actual, server = await assert_parity([WRITE_FAILURES[name]], create_entry)
    assert len(server.requests) == 1
    if name in ("ReadTimeout", "WriteTimeout", "RemoteProtocolError", "ReadError"):
        assert isinstance(actual, errors.WriteOutcomeUnknown)
        assert actual.method == "POST"
        assert isinstance(actual.transport_error, WRITE_FAILURES[name])
        assert actual.__cause__ is None and actual.__suppress_context__


@pytest.mark.parametrize("method", ["create", "update"])
async def test_cancelled_write_propagates_and_is_never_replayed(method):
    arrived, never = asyncio.Event(), asyncio.Event()

    async def hang(_request):
        arrived.set()
        await never.wait()

    models = read_models()
    server = Server([hang, reply(OBJECTS["entries"])])
    client = Async()(
        token=TOKEN, transport=server, retry=policy(async_sleep=fail_async_sleep)
    )
    if method == "create":
        call = client.entries.create(OPS_CREATE())
    else:
        call = client.entries.update(
            sdk.EntryUpdate.from_entry(models["entries"], desc="note")
        )
    task = asyncio.create_task(call)
    await reached(arrived, task)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await spin()
    assert [r.method for r in server.requests] == [
        "POST" if method == "create" else "PUT"
    ]
    entry = await client.entries.update(
        sdk.EntryUpdate.from_entry(models["entries"], desc="again")
    )
    assert entry.id == "e-1"
    assert len(server.requests) == 2
    await client.aclose()


# --- OAuth ------------------------------------------------------------------


def grant():
    return reply(
        json.dumps(
            {"access_token": ACCESS2, "token_type": "bearer", "expires_in": 3600}
        )
    )


def oauth(callback=None, expires_at=NOW - 1):
    return sdk.OAuthCredentials(
        token=sdk.OAuthToken(
            access_token=ACCESS, refresh_token=REFRESH, expires_at=expires_at
        ),
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        on_token_update=callback,
    )


class OAuthServer(Server):
    """API requests answer ``api``; token requests run ``token_step``."""

    def __init__(self, token_steps, api=None, events=None):
        self.token_steps = list(token_steps)
        self.api_steps = api
        self.events = events if events is not None else []
        super().__init__(self.dispatch)

    def dispatch(self, request):
        if str(request.url) == TOKEN_URL:
            self.events.append("token")
            return self.token_steps.pop(0)
        self.events.append(("api", request.headers["authorization"]))
        if self.api_steps:
            return self.api_steps.pop(0)
        return reply(PROFILE)


@pytest.mark.parametrize("kind", ["async-callback", "sync-callback"])
async def test_concurrent_tasks_share_one_refresh(kind):
    events = []
    entered, release = asyncio.Event(), asyncio.Event()

    async def gated_grant(_request):
        entered.set()
        await release.wait()
        return grant()

    async def async_callback(token):
        events.append("callback-start")
        await spin(5)
        events.append(("callback", token.access_token))

    def sync_callback(token):
        events.append(("callback", token.access_token))

    callback = async_callback if kind == "async-callback" else sync_callback
    server = OAuthServer([gated_grant], events=events)
    async with Async()(
        oauth=oauth(callback), transport=server, retry=policy()
    ) as client:
        tasks = [asyncio.create_task(client.me.get()) for _ in range(5)]
        await reached(entered, tasks[0])
        await spin()
        release.set()
        profiles = await guard(asyncio.gather(*tasks))
    assert [p.id for p in profiles] == ["person-1"] * 5
    assert len(server.token) == 1
    tail = [("api", "Bearer " + ACCESS2)] * 5
    head = ["token", ("callback", ACCESS2)]
    if kind == "async-callback":
        head = ["token", "callback-start", ("callback", ACCESS2)]
    assert events == head + tail


async def test_reactive_refresh_and_token_request_match_sync():
    unauthorized = reply(b'{"id":"error.unauthorized"}', 401)
    updates = []

    def script():
        return OAuthServer([grant()], api=[unauthorized, reply(PROFILE)])

    sync_server = script()
    sync_client = sdk.ToshlClient(
        oauth=oauth(updates.append, expires_at=None),
        transport=httpx.MockTransport(sync_server.handle),
        retry=policy(),
    )
    expected = sync_client.me.get()
    sync_client.close()

    async_updates = []

    async def callback(token):
        async_updates.append(token)

    server = script()
    async with Async()(
        oauth=oauth(callback, expires_at=None), transport=server, retry=policy()
    ) as client:
        assert await client.me.get() == expected
    assert [wire(r) for r in server.requests] == [wire(r) for r in sync_server.requests]
    assert [r.headers["authorization"] for r in server.api] == [
        "Bearer " + ACCESS,
        "Bearer " + ACCESS2,
    ]
    assert async_updates == updates and len(updates) == 1


async def test_cancelled_refresh_keeps_the_token_and_releases_the_lock():
    entered, never = asyncio.Event(), asyncio.Event()
    updates = []

    async def hanging_grant(_request):
        entered.set()
        await never.wait()

    server = OAuthServer([hanging_grant, grant()])
    async with Async()(
        oauth=oauth(updates.append), transport=server, retry=policy()
    ) as client:
        task = asyncio.create_task(client.me.get())
        await reached(entered, task)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await spin()
        assert server.api == [] and updates == []
        assert (await guard(client.me.get())).id == "person-1"
    assert len(server.token) == 2
    assert [r.headers["authorization"] for r in server.api] == ["Bearer " + ACCESS2]
    assert [t.access_token for t in updates] == [ACCESS2]


async def test_failing_async_callback_propagates_and_keeps_the_new_token():
    class Boom(Exception):
        pass

    calls = []

    async def callback(token):
        calls.append(token)
        raise Boom

    server = OAuthServer([grant()])
    async with Async()(oauth=oauth(callback), transport=server, retry=policy()) as c:
        with pytest.raises(Boom):
            await c.me.get()
        assert server.api == []
        await c.me.get()
    assert len(calls) == 1 and len(server.token) == 1
    assert [r.headers["authorization"] for r in server.api] == ["Bearer " + ACCESS2]


UNAUTHORIZED = b'{"id":"error.unauthorized"}'
OAUTH_CASES = {
    "otp-challenge": (
        [reply(UNAUTHORIZED, 401, [("X-Toshl-OTP", "required")])],
        [],
        None,
        "read",
    ),
    "forbidden": ([reply(UNAUTHORIZED, 403)], [], None, "read"),
    "second-401": ([reply(UNAUTHORIZED, 401)] * 2, [grant()], None, "read"),
    "invalid-grant": (
        [reply(UNAUTHORIZED, 401)],
        [reply(b'{"error":"invalid_grant"}', 400)],
        None,
        "read",
    ),
    "token-500": ([reply(UNAUTHORIZED, 401)], [reply(b"", 500)], None, "read"),
    "token-read-timeout": ([], [httpx.ReadTimeout], NOW - 1, "read"),
    "token-connect-error": ([], [httpx.ConnectError], NOW - 1, "read"),
    "write-401-replayed": (
        [reply(UNAUTHORIZED, 401), reply(b"", 201, [("Location", "/entries/n-1")])],
        [grant()],
        None,
        "write",
    ),
    "write-unknown-not-refreshed": ([httpx.ReadTimeout], [grant()], None, "write"),
    "no-refresh-capability": ([reply(PROFILE)], [], NOW - 1, "plain"),
}


@pytest.mark.parametrize("name", sorted(OAUTH_CASES))
async def test_oauth_outcomes_match_sync(name):
    api, token, expires_at, kind = OAUTH_CASES[name]
    results = []
    for mode in ("sync", "async"):
        updates = []
        server = OAuthServer(list(token), api=list(api))
        if kind == "plain":
            credentials = sdk.OAuthCredentials(
                token=sdk.OAuthToken(access_token=ACCESS, expires_at=expires_at)
            )
        else:
            credentials = oauth(updates.append, expires_at=expires_at)
        op = create_entry if kind == "write" else (lambda c: c.me.get())
        try:
            if mode == "sync":
                transport = httpx.MockTransport(server.handle)
                with sdk.ToshlClient(
                    oauth=credentials, transport=transport, retry=policy()
                ) as client:
                    outcome = op(client)
            else:
                async with Async()(
                    oauth=credentials, transport=server, retry=policy()
                ) as client:
                    outcome = await op(client)
        except errors.ToshlError as exc:
            outcome = exc
        results.append(
            (outcome_view(outcome), [wire(r) for r in server.requests], updates)
        )
    assert results[1] == results[0]


# --- Privacy and quiet --------------------------------------------------------


async def test_async_objects_are_private_and_quiet(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    secret = (TOKEN + MARKER).encode()
    server = Server(
        [
            tag_page(MARKER, link=f"/tags?page=1&q={MARKER}", modified=MARKER),
            reply(secret, 404),
            tag_page(MARKER, modified=MARKER),
            httpx.ReadTimeout,
            httpx.ConnectError,
        ]
    )
    raised = []
    async with Async()(
        token=TOKEN, transport=server, retry=policy(max_retries=0)
    ) as client:
        pages = client.tags.iter_pages(search=MARKER)
        page = await pages.__anext__()
        try:
            await pages.__anext__()
        except errors.NotFoundError as exc:
            raised.append(exc)
        run = client.tags.sync()
        items = [tag async for tag in run]
        for call in (create_entry, lambda c: c.me.get()):
            try:
                await call(client)
            except errors.ToshlError as exc:
                raised.append(exc)
        rendered = texts(
            client, client.tags, client.entries, pages, page, run, *items, *raised
        )
    assert [type(e) for e in raised] == [
        errors.NotFoundError,
        errors.WriteOutcomeUnknown,
        errors.ConnectionError,
    ]
    for leak in (TOKEN, MARKER, BASIC):
        assert leak not in rendered
    assert_quiet(caplog, capsys, recwarn)
