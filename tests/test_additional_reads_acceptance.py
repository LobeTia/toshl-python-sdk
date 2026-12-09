"""Issue #7: budgets, budget history, currencies and the user summary.

Synthetic data only: recorded mock transports, injected retry policies, no
network, sleeps or wall clock.
"""

import base64
import collections.abc
import dataclasses
import datetime
import inspect
import json
import logging
import re
from decimal import Decimal
from urllib.parse import unquote

import httpx
import pytest

import toshl_sdk as sdk
from toshl_sdk import errors

from _support import (
    safe_id,
    LocalDate,
    LocalDateTime,
    Stream,
    assert_quiet,
    drain,
    ids,
    in_depth,
    no_sleep,
    one_per_key,
    query,
    rel,
    shape,
    texts,
)

TOKEN = "synthetic-private-token-issue7"
SECRET = "synthetic-private-marker-issue7"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ACCEPT = "application/vnd.toshl+json; version=1, application/json"
DEFAULT_TIMEOUT = {"connect": 5, "pool": 5, "read": 30, "write": 30}
CONDITIONAL = ("if-none-match", "if-modified-since", "if-match", "if-range")
FROM = datetime.date(2026, 1, 1)
TO = datetime.date(2026, 1, 31)
DATES = {"from_date": FROM, "to_date": TO}
BUDGET_SCOPE = (("from", "2026-01-01"), ("to", "2026-01-31"))
OMIT = object()

LISTS = ["list", "list_page", "iter_pages", "iter_all"]
BUDGET_LISTS = [f"budgets.{method}" for method in LISTS]
HISTORY = [f"history.{method}" for method in LISTS]
PAGED = BUDGET_LISTS + HISTORY
PAGED_ITERATORS = [e for e in PAGED if e.split(".")[1].startswith("iter")]
SINGLE_PAGE = [e for e in PAGED if e.split(".")[1] in ("list", "list_page")]
BUDGET_READS = ["budgets.get", *BUDGET_LISTS]
READS = [*BUDGET_READS, *HISTORY, "currencies.list", "summary.get"]
CALLS = [*READS, "budgets.sync"]
STREAMING = {"iter_pages", "iter_all", "sync"}
MODELS = {
    "budgets": "Budget",
    "history": "BudgetHistory",
    "currencies": "SupportedCurrency",
    "summary": "Summary",
}
MOD = [("Toshl-Modified", "m0")]

BUDGET_QUERY = {
    "page": "0",
    "per_page": "200",
    "from": "2026-01-01",
    "to": "2026-01-31",
}
HISTORY_QUERY = {"page": "0", "per_page": "200", "to": "2026-01-31"}
SUMMARY_QUERY = {"from": "2026-01-01", "to": "2026-01-31"}
SYNC_QUERY = BUDGET_QUERY | {"include_deleted": "true"}


class Wire(httpx.MockTransport):
    """Answers scripted steps in order and records every request it receives.

    A step is ``(status, content, headers)``, an HTTPX exception class to
    raise, or a callable taking the request and returning such a tuple.
    """

    def __init__(self, steps):
        self.steps = list(steps)
        self.requests = []
        self.streams = []
        self.closed = False
        super().__init__(self.handle)

    def handle(self, request):
        self.requests.append(request)
        assert len(self.requests) <= len(self.steps), "unexpected request"
        step = self.steps[len(self.requests) - 1]
        if isinstance(step, type) and issubclass(step, Exception):
            raise step(SECRET, request=request)
        if callable(step):
            step = step(request)
        status, content, headers = step
        stream = Stream(content)
        self.streams.append(stream)
        return httpx.Response(status, stream=stream, headers=headers)

    def close(self):
        self.closed = True
        super().close()


def reply(content=b"[]", status=200, headers=None):
    """A response step; 200 replies carry a Toshl-Modified header by default."""
    if headers is None:
        headers = MOD if status == 200 else []
    return status, content, list(headers)


def histories(*values):
    return json.dumps([{"budget_id": value} for value in values]).encode()


NO_SLEEP = sdk.RetryPolicy(sleep=no_sleep)
NO_RETRY = sdk.RetryPolicy(max_retries=0, sleep=no_sleep)


def make(wire, **kwargs):
    kwargs.setdefault("retry", NO_SLEEP)
    return sdk.ToshlClient(token=TOKEN, transport=wire, **kwargs)


def clean(kwargs):
    return {key: value for key, value in kwargs.items() if value is not OMIT}


def split(endpoint):
    return endpoint.split(".")


def call(client, endpoint, **kwargs):
    """Call one endpoint with its required arguments unless overridden or OMIT."""
    resource, method = split(endpoint)
    if endpoint == "budgets.get":
        return client.budgets.get(kwargs.pop("id", "b1"), **kwargs)
    if resource == "budgets":
        return getattr(client.budgets, method)(**clean({**DATES, **kwargs}))
    if resource == "history":
        budget_id = kwargs.pop("budget_id", "b1")
        api = getattr(client.budget_history, method)
        return api(budget_id, **clean({"to_date": TO, **kwargs}))
    if resource == "currencies":
        return client.currencies.list(**clean(kwargs))
    return client.summary.get(**clean({**DATES, **kwargs}))


def model_of(endpoint):
    return getattr(sdk, MODELS[split(endpoint)[0]])


def read(client, endpoint, **kwargs):
    """Items returned by a read, checking the container type per method."""
    method = split(endpoint)[1]
    model = model_of(endpoint)
    result = call(client, endpoint, **kwargs)
    if method == "get":
        assert type(result) is model
        return [result]
    if method == "list":
        assert type(result) is list
        items = result
    elif method == "list_page":
        assert type(result) is sdk.Page
        assert type(result.items) is list
        items = result.items
    else:
        assert isinstance(result, collections.abc.Iterator)
        if method == "iter_pages":
            pages = list(result)
            assert all(type(page) is sdk.Page for page in pages)
            items = [item for page in pages for item in page.items]
        else:
            items = list(result)
    assert all(type(item) is model for item in items)
    return items


def one(client, endpoint, **kwargs):
    items = read(client, endpoint, **kwargs)
    assert len(items) == 1
    return items[0]


def ident(item):
    """The marker each sample carries: id, budget_id, code or from_."""
    if type(item) is sdk.BudgetHistory:
        return item.budget_id
    if type(item) is sdk.SupportedCurrency:
        return item.code
    if type(item) is sdk.Summary:
        return item.from_
    return item.id


def sample(endpoint, key="x"):
    """A valid 200 body for an endpoint holding one item marked ``key``."""
    resource, method = split(endpoint)
    if resource == "currencies":
        return json.dumps({key: {}}).encode()
    if resource == "summary":
        return json.dumps({"from": key}).encode()
    obj = {"budget_id": key} if resource == "history" else {"id": key}
    return json.dumps(obj if method == "get" else [obj]).encode()


def path_of(endpoint, budget_id="b1"):
    resource, method = split(endpoint)
    if resource == "budgets":
        return f"/budgets/{budget_id}" if method == "get" else "/budgets"
    if resource == "history":
        return f"/budgets/{budget_id}/history"
    return "/currencies" if resource == "currencies" else "/me/summary"


def default_query(endpoint):
    resource, method = split(endpoint)
    if method == "sync":
        return SYNC_QUERY
    if resource == "budgets":
        return {} if method == "get" else BUDGET_QUERY
    if resource == "history":
        return HISTORY_QUERY
    return {} if resource == "currencies" else SUMMARY_QUERY


def flat(endpoint, yielded):
    if split(endpoint)[1] == "iter_pages":
        return [ident(item) for page in yielded for item in page.items]
    return [ident(item) for item in yielded]


def assert_on_origin(wire, path, timeout=None):
    for request in wire.requests:
        assert request.method == "GET"
        assert request.url.scheme == "https"
        assert request.url.host == "api.toshl.com"
        assert request.url.port is None
        assert request.url.raw_path.split(b"?")[0] == path.encode()
        assert request.headers["authorization"] == AUTH
        assert request.headers["accept"] == ACCEPT
        assert request.extensions["timeout"] == (timeout or DEFAULT_TIMEOUT)
        for name in CONDITIONAL:
            assert name not in request.headers


def rejects(client, endpoint, exception=errors.ResponseDecodeError, **kwargs):
    """Assert a read raises; streaming reads must yield nothing before raising."""
    if split(endpoint)[1] in STREAMING:
        yielded, exc = drain(call_any(client, endpoint, **kwargs))
        assert yielded == []
        assert type(exc) is exception
        return exc
    with pytest.raises(exception) as caught:
        call(client, endpoint, **kwargs)
    assert type(caught.value) is exception
    return caught.value


def call_any(client, endpoint, **kwargs):
    if endpoint == "budgets.sync":
        return client.budgets.sync(**clean({**DATES, **kwargs}))
    return call(client, endpoint, **kwargs)


def read_any(client, endpoint, **kwargs):
    """``read`` that also covers ``budgets.sync`` (an iterator of Budget)."""
    if endpoint != "budgets.sync":
        return read(client, endpoint, **kwargs)
    run = call_any(client, endpoint, **kwargs)
    assert isinstance(run, sdk.SyncRun)
    items = list(run)
    assert all(type(item) is sdk.Budget for item in items)
    return items


def sample_any(endpoint, key="x"):
    return ids(key) if endpoint == "budgets.sync" else sample(endpoint, key)


# Models: exports and construction


MODEL_FIELDS = {
    "Budget": {
        "id",
        "parent",
        "name",
        "modified",
        "type",
        "status",
        "from_",
        "to",
        "limit",
        "limit_planned",
        "amount",
        "planned",
        "history_amount_median",
        "rollover_amount",
        "rollover_amount_planned",
        "percent",
        "delta",
        "currency",
        "rollover",
        "rollover_override",
        "recalculated",
        "deleted",
        "order",
        "recurrence",
        "tags",
        "categories",
        "accounts",
        "exclude_tags",
        "exclude_categories",
        "exclude_accounts",
        "extra",
    },
    "BudgetRecurrence": {"frequency", "start", "end", "interval", "iteration", "extra"},
    "BudgetHistory": {
        "budget_id",
        "from_",
        "to",
        "limit",
        "limit_planned",
        "amount",
        "planned",
        "rollover_amount",
        "rollover_amount_planned",
        "currency",
        "extra",
    },
    "SupportedCurrency": {
        "code",
        "name",
        "symbol",
        "modified",
        "type",
        "precision",
        "extra",
    },
    "Summary": {
        "from_",
        "to",
        "expenses",
        "incomes",
        "budget",
        "left",
        "left_planned",
        "balance",
        "extra",
    },
    "SummaryTotals": {
        "sum",
        "sum_planned",
        "daily_median",
        "all_time_avg",
        "count",
        "extra",
    },
}
REQUIRED = {"Budget": "id", "SupportedCurrency": "code"}
# Contract: these stay in extra, so they are never dataclass fields.
EXTRA_ONLY = {
    "Budget": {"problem", "median", "from", "!tags", "!categories", "!accounts"},
    "BudgetRecurrence": {"byday", "bymonthday", "bysetpos"},
    "SupportedCurrency": set(),
    "BudgetHistory": {"from"},
    "Summary": {"from"},
    "SummaryTotals": set(),
}


def build(name, **kwargs):
    required = REQUIRED.get(name)
    if required:
        kwargs.setdefault(required, "x")
    return getattr(sdk, name)(**kwargs)


@pytest.mark.parametrize("name", sorted(MODEL_FIELDS))
def test_model_exports_are_keyword_dataclasses(name):
    model = getattr(sdk, name)
    assert isinstance(model, type)
    assert dataclasses.is_dataclass(model)
    names = {field.name for field in dataclasses.fields(model)}
    assert MODEL_FIELDS[name] <= names
    assert not names & EXTRA_ONLY[name]
    instance = build(name)
    required = REQUIRED.get(name)
    for field in MODEL_FIELDS[name] - {"extra", required}:
        assert getattr(instance, field) is None, field
    if required:
        assert getattr(instance, required) == "x"
    other = build(name)
    assert type(instance.extra) is dict and instance.extra == {}
    assert instance.extra is not other.extra
    instance.extra["k"] = 1
    assert other.extra == {}
    assert build(name).extra == {}


@pytest.mark.parametrize("name", sorted(REQUIRED))
def test_required_model_keys(name):
    model = getattr(sdk, name)
    with pytest.raises(TypeError):
        model()
    with pytest.raises(TypeError):
        model(name="x")


def test_models_construct_by_keyword():
    currency = sdk.Currency(code="EUR")
    recurrence = sdk.BudgetRecurrence(
        frequency="monthly",
        start="2013-02-01",
        end="2013-02-30",
        interval=1,
        iteration=2,
        extra={"byday": "MO"},
    )
    budget = sdk.Budget(
        id="b",
        parent="p",
        name="n",
        modified="m",
        type="regular",
        status="active",
        from_="2013-02-01",
        to="2013-02-30",
        limit=Decimal("100"),
        limit_planned=Decimal("1"),
        amount=Decimal("-2.5"),
        planned=Decimal("3"),
        history_amount_median=Decimal("4"),
        rollover_amount=Decimal("5"),
        rollover_amount_planned=Decimal("6"),
        percent=Decimal("7"),
        delta=Decimal("8"),
        currency=currency,
        rollover=True,
        rollover_override=False,
        recalculated=True,
        deleted=False,
        order=3,
        recurrence=recurrence,
        tags=["t"],
        categories=["c"],
        accounts=["a"],
        exclude_tags=["xt"],
        exclude_categories=["xc"],
        exclude_accounts=["xa"],
        extra={"problem": 1},
    )
    assert budget.recurrence is recurrence and budget.currency is currency
    assert (budget.from_, budget.to, budget.order) == ("2013-02-01", "2013-02-30", 3)
    history = sdk.BudgetHistory(
        budget_id="b", from_="f", to="t", limit=Decimal("1"), currency=currency
    )
    assert history.from_ == "f" and history.currency is currency
    supported = sdk.SupportedCurrency(
        code="XAU", name="n", symbol="s", modified="m", type="commodity", precision=4
    )
    assert supported.precision == 4
    totals = sdk.SummaryTotals(
        sum=Decimal("1"),
        sum_planned=Decimal("2"),
        daily_median=Decimal("3"),
        all_time_avg=Decimal("4"),
        count=5,
    )
    summary = sdk.Summary(
        from_="f",
        to="t",
        expenses=totals,
        incomes=totals,
        budget=budget,
        left=Decimal("1"),
        left_planned=Decimal("2"),
        balance=Decimal("3"),
        extra={"k": 1},
    )
    assert summary.budget is budget and summary.expenses is totals
    assert summary.extra == {"k": 1}


# Resources and signatures


BUDGET_OPTIONAL = [
    "since",
    "include_deleted",
    "tags",
    "categories",
    "accounts",
    "search",
    "parent",
    "expand",
    "has_problem",
    "one_iteration_only",
]
SUMMARY_OPTIONAL = [
    "currency",
    "accounts",
    "categories",
    "tags",
    "locations",
    "exclude_categories",
    "exclude_tags",
    "exclude_locations",
    "search",
]


def test_signatures_and_defaults():
    keyword = inspect.Parameter.KEYWORD_ONLY
    required = inspect.Parameter.empty
    positional = (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    )
    budgets = {
        "from_date": (keyword, required),
        "to_date": (keyword, required),
        "page": (keyword, 0),
        "per_page": (keyword, 200),
        **{name: (keyword, None) for name in BUDGET_OPTIONAL},
    }
    history = {
        "to_date": (keyword, required),
        "from_date": (keyword, None),
        "page": (keyword, 0),
        "per_page": (keyword, 200),
    }
    bound = {"max_pages": (keyword, 10_000)}
    with make(Wire([])) as client:
        for method in LISTS:
            extra = bound if method.startswith("iter") else {}
            assert shape(getattr(client.budgets, method)) == budgets | extra
            function = getattr(client.budget_history, method)
            parameters = list(inspect.signature(function).parameters.values())
            assert parameters[0].name == "budget_id"
            # Decided: positional or keyword.
            assert parameters[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
            assert parameters[0].default is required
            rest = {p.name: (p.kind, p.default) for p in parameters[1:]}
            assert rest == history | extra
            for name in ("page", "per_page", *extra):
                parameter = inspect.signature(function).parameters[name]
                assert type(parameter.default) is int
        get = list(inspect.signature(client.budgets.get).parameters.values())
        assert [p.name for p in get] == ["id"]
        assert get[0].kind in positional
        assert shape(client.currencies.list) == {
            name: (keyword, None) for name in ("currencies", "since", "types")
        }
        assert shape(client.summary.get) == {
            "from_date": (keyword, required),
            "to_date": (keyword, required),
            **{name: (keyword, None) for name in SUMMARY_OPTIONAL},
        }
        assert shape(client.budgets.sync) == {
            "from_date": (keyword, required),
            "to_date": (keyword, required),
            "checkpoint": (keyword, None),
            "per_page": (keyword, 200),
            "max_pages": (keyword, 10_000),
        }
        for name in ("per_page", "max_pages"):
            parameter = inspect.signature(client.budgets.sync).parameters[name]
            assert type(parameter.default) is int


def test_resources_offer_only_the_contract_methods():
    with make(Wire([])) as client:
        for name in ("list_page", "iter_pages", "iter_all", "sync"):
            assert not hasattr(client.currencies, name), name
        assert not hasattr(client.budget_history, "sync")
        assert not hasattr(client.summary, "sync")
        for name in ("get", "list", "list_page", "iter_pages", "iter_all", "sync"):
            assert callable(getattr(client.budgets, name))
        for name in LISTS:
            assert callable(getattr(client.budget_history, name))
        assert callable(client.currencies.list)
        assert callable(client.summary.get)


FORBIDDEN = {
    "budgets": [
        ("ids", ["a"]),
        ("exclude_tags", ["a"]),
        ("exclude_categories", ["a"]),
        ("exclude_accounts", ["a"]),
        ("locations", ["a"]),
        ("type", "expense"),
        ("from", "2026-01-01"),
        ("to", "2026-01-31"),
        ("checkpoint", None),
        ("bogus", 1),
    ],
    "history": [
        ("since", "x"),
        ("include_deleted", True),
        ("tags", ["a"]),
        ("search", "x"),
        ("ids", ["a"]),
        ("from", "2026-01-01"),
        ("to", "2026-01-31"),
        ("bogus", 1),
    ],
    "currencies": [
        ("page", 0),
        ("per_page", 200),
        ("max_pages", 1),
        ("type", "fiat"),
        ("ids", ["a"]),
        ("include_deleted", True),
        ("bogus", 1),
    ],
    "summary": [
        ("page", 0),
        ("per_page", 200),
        ("since", "x"),
        ("include_deleted", True),
        ("exclude_accounts", ["a"]),
        ("ids", ["a"]),
        ("type", "expense"),
        ("from", "2026-01-01"),
        ("to", "2026-01-31"),
        ("bogus", 1),
    ],
}
FORBIDDEN_CASES = [
    (endpoint, key, value)
    for endpoint in [e for e in READS if e != "budgets.get"]
    for key, value in FORBIDDEN[split(endpoint)[0]]
]
FORBIDDEN_CASES += [
    ("budgets.list", "max_pages", 1),
    ("budgets.list_page", "max_pages", 1),
]
FORBIDDEN_CASES += [
    ("history.list", "max_pages", 1),
    ("history.list_page", "max_pages", 1),
]


@pytest.mark.parametrize(
    "endpoint,key,value",
    FORBIDDEN_CASES,
    ids=[f"{e}-{k}" for e, k, _ in FORBIDDEN_CASES],
)
def test_unknown_keywords_rejected(endpoint, key, value):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            call(client, endpoint, **{key: value})
    assert wire.requests == []


MISSING_REQUIRED = [
    (endpoint, omitted)
    for endpoint in [*BUDGET_LISTS, "summary.get"]
    for omitted in (("from_date",), ("to_date",), ("from_date", "to_date"))
]
MISSING_REQUIRED += [(endpoint, ("to_date",)) for endpoint in HISTORY]
MISSING_REQUIRED += [(endpoint, ("to_date", "from_date")) for endpoint in HISTORY]


@pytest.mark.parametrize("endpoint,omitted", MISSING_REQUIRED)
def test_required_dates_have_no_default(endpoint, omitted):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            call(client, endpoint, **dict.fromkeys(omitted, OMIT))
    assert wire.requests == []


def test_arguments_are_keyword_only():
    wire = Wire([])
    with make(wire) as client:
        for method in LISTS:
            with pytest.raises(TypeError):
                getattr(client.budgets, method)(FROM, TO)
            with pytest.raises(TypeError):
                getattr(client.budget_history, method)("b1", TO)
            with pytest.raises(TypeError):
                getattr(client.budget_history, method)("b1", TO, FROM)
        with pytest.raises(TypeError):
            client.currencies.list(["EUR"])
        with pytest.raises(TypeError):
            client.summary.get(FROM, TO)
        with pytest.raises(TypeError):
            client.budgets.sync(FROM, TO)
        with pytest.raises(TypeError):
            client.budgets.get()
    assert wire.requests == []


# Wire paths and queries


@pytest.mark.parametrize("endpoint", CALLS)
def test_defaults_wire(endpoint):
    wire = Wire([reply(sample_any(endpoint, "k"))])
    with make(wire) as client:
        items = read_any(client, endpoint)
        assert [ident(item) for item in items] == ["k"]
    assert len(wire.requests) == 1
    assert query(wire.requests[0]) == default_query(endpoint)
    assert_on_origin(wire, path_of(endpoint))
    assert all(stream.closed for stream in wire.streams)
    assert wire.closed


def test_get_paths_send_no_query():
    wire = Wire(
        [
            reply(b'{"id":"b7"}', headers=[rel("/budgets?page=1")]),
            reply(b"{}", headers=[rel("/me/summary?page=1")]),
        ]
    )
    with make(wire) as client:
        assert client.budgets.get("b7").id == "b7"
        assert type(client.summary.get(**DATES)) is sdk.Summary
    assert wire.requests[0].url.query == b""
    assert wire.requests[0].url.raw_path == b"/budgets/b7"
    assert wire.requests[1].url.raw_path.split(b"?")[0] == b"/me/summary"
    assert len(wire.requests) == 2


BUDGET_FULL = {
    "page": 3,
    "per_page": 500,
    "since": " opaque 2026-01-01T00:00:00Z +&?雪 ",
    "include_deleted": False,
    "tags": (" t2 ", "t1", "t1"),
    "categories": ["c&1", "c=2"],
    "accounts": ["雪"],
    "search": " +&?雪 ",
    "parent": "p/1?#",
    "expand": True,
    "has_problem": False,
    "one_iteration_only": True,
}
BUDGET_FULL_QUERY = {
    "page": "3",
    "per_page": "500",
    "from": "2026-01-01",
    "to": "2026-01-31",
    "since": BUDGET_FULL["since"],
    "include_deleted": "false",
    "tags": " t2 ,t1,t1",
    "categories": "c&1,c=2",
    "accounts": "雪",
    "search": " +&?雪 ",
    "parent": "p/1?#",
    "expand": "true",
    "has_problem": "false",
    "one_iteration_only": "true",
}


@pytest.mark.parametrize("endpoint", BUDGET_LISTS)
def test_budget_full_query(endpoint):
    wire = Wire([reply()])
    with make(wire) as client:
        assert read(client, endpoint, **BUDGET_FULL) == []
    assert len(wire.requests) == 1
    assert query(wire.requests[0]) == BUDGET_FULL_QUERY
    assert_on_origin(wire, "/budgets")


BUDGET_SINGLE = [
    ({"include_deleted": True}, {"include_deleted": "true"}),
    ({"expand": False}, {"expand": "false"}),
    ({"has_problem": True}, {"has_problem": "true"}),
    ({"one_iteration_only": False}, {"one_iteration_only": "false"}),
    ({"search": ""}, {"search": ""}),
    ({"since": "1"}, {"since": "1"}),
    ({"parent": " p "}, {"parent": " p "}),
    ({"per_page": 10, "page": 0}, {"per_page": "10"}),
    ({"tags": ["t"]}, {"tags": "t"}),
    ({"categories": ["c", "d"]}, {"categories": "c,d"}),
    ({"accounts": ("a",)}, {"accounts": "a"}),
]


@pytest.mark.parametrize("endpoint", BUDGET_LISTS)
@pytest.mark.parametrize(
    "kwargs,expected",
    BUDGET_SINGLE,
    ids=[",".join(f"{k}={v!r}" for k, v in kw.items()) for kw, _ in BUDGET_SINGLE],
)
def test_budget_single_filters(endpoint, kwargs, expected):
    wire = Wire([reply()])
    with make(wire) as client:
        read(client, endpoint, **kwargs)
    assert query(wire.requests[0]) == {**BUDGET_QUERY, **expected}


@pytest.mark.parametrize("endpoint", HISTORY)
@pytest.mark.parametrize(
    "kwargs,expected",
    [
        ({}, HISTORY_QUERY),
        ({"from_date": None}, HISTORY_QUERY),
        ({"from_date": FROM}, HISTORY_QUERY | {"from": "2026-01-01"}),
        (
            {"from_date": TO, "page": 2, "per_page": 10},
            {"page": "2", "per_page": "10", "from": "2026-01-31", "to": "2026-01-31"},
        ),
        (
            {"to_date": datetime.date(9999, 12, 31), "per_page": 500},
            {"page": "0", "per_page": "500", "to": "9999-12-31"},
        ),
    ],
    ids=["default", "from-none", "from", "equal-bounds", "far-to"],
)
def test_history_query(endpoint, kwargs, expected):
    wire = Wire([reply(histories("h"))])
    with make(wire) as client:
        assert [ident(item) for item in read(client, endpoint, **kwargs)] == ["h"]
    assert query(wire.requests[0]) == expected
    assert_on_origin(wire, "/budgets/b1/history")


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        ({}, {}),
        ({"currencies": None, "since": None, "types": None}, {}),
        (
            {
                "currencies": ["XAU", "eur", "EUR", "XAU"],
                "since": " 2012-09-04T13:55:15Z +&?雪 ",
                "types": "crypto",
            },
            {
                "currencies": "XAU,eur,EUR,XAU",
                "since": " 2012-09-04T13:55:15Z +&?雪 ",
                "types": "crypto",
            },
        ),
        ({"types": "fiat"}, {"types": "fiat"}),
        ({"types": "commodity"}, {"types": "commodity"}),
        ({"types": "crypto"}, {"types": "crypto"}),
        ({"types": "deprecated"}, {"types": "deprecated"}),
        ({"currencies": ("BTC",)}, {"currencies": "BTC"}),
        ({"since": "0"}, {"since": "0"}),
    ],
    ids=[
        "default",
        "none",
        "full",
        "fiat",
        "commodity",
        "crypto",
        "deprecated",
        "one",
        "since",
    ],
)
def test_currencies_query(kwargs, expected):
    wire = Wire([reply(b"{}")])
    with make(wire) as client:
        assert read(client, "currencies.list", **kwargs) == []
    assert query(wire.requests[0]) == expected
    assert_on_origin(wire, "/currencies")


SUMMARY_FULL = {
    "currency": " eur-x 雪 ",
    "accounts": ["a1", "a1"],
    "categories": ["c1"],
    "tags": ["t&1", "t=2"],
    "locations": ["l1"],
    "exclude_categories": ["xc"],
    "exclude_tags": ["xt1", " xt2"],
    "exclude_locations": ["xl!1"],
    "search": "",
}
SUMMARY_FULL_QUERY = {
    "from": "2026-01-01",
    "to": "2026-01-31",
    "currency": " eur-x 雪 ",
    "accounts": "a1,a1",
    "categories": "c1",
    "tags": "t&1,t=2",
    "locations": "l1",
    "!categories": "xc",
    "!tags": "xt1, xt2",
    "!locations": "xl!1",
    "search": "",
}
SUMMARY_SEQUENCES = {
    "accounts": "accounts",
    "categories": "categories",
    "tags": "tags",
    "locations": "locations",
    "exclude_categories": "!categories",
    "exclude_tags": "!tags",
    "exclude_locations": "!locations",
}


def test_summary_full_query():
    wire = Wire([reply(b"{}")])
    with make(wire) as client:
        assert type(client.summary.get(**DATES, **SUMMARY_FULL)) is sdk.Summary
    assert query(wire.requests[0]) == SUMMARY_FULL_QUERY
    assert_on_origin(wire, "/me/summary")


@pytest.mark.parametrize(
    "kwargs,expected",
    [({"currency": value}, {"currency": value}) for value in ("EUR", "eur", "x", "1")]
    + [({"search": " q "}, {"search": " q "})]
    + [({key: ["v"]}, {wire: "v"}) for key, wire in SUMMARY_SEQUENCES.items()],
    ids=lambda value: ",".join(f"{k}={v!r}" for k, v in value.items()),
)
def test_summary_single_filters(kwargs, expected):
    wire = Wire([reply(b"{}")])
    with make(wire) as client:
        client.summary.get(**DATES, **kwargs)
    assert query(wire.requests[0]) == SUMMARY_QUERY | expected


@pytest.mark.parametrize("endpoint", [*BUDGET_LISTS, "currencies.list", "summary.get"])
def test_none_values_are_omitted(endpoint):
    resource = split(endpoint)[0]
    optional = {
        "budgets": BUDGET_OPTIONAL,
        "currencies": ["currencies", "since", "types"],
        "summary": SUMMARY_OPTIONAL,
    }[resource]
    wire = Wire([reply(sample(endpoint))])
    with make(wire) as client:
        read(client, endpoint, **dict.fromkeys(optional))
    assert query(wire.requests[0]) == default_query(endpoint)


DATE_BOUNDS = [
    (FROM, FROM, "2026-01-01", "2026-01-01"),
    (datetime.date(1, 1, 1), datetime.date(9999, 12, 31), "0001-01-01", "9999-12-31"),
    (datetime.date(2024, 2, 29), datetime.date(2024, 3, 1), "2024-02-29", "2024-03-01"),
    (LocalDate(2026, 1, 2), LocalDate(2026, 1, 3), "2026-01-02", "2026-01-03"),
    (LocalDate(2026, 1, 2), datetime.date(2026, 1, 2), "2026-01-02", "2026-01-02"),
]


@pytest.mark.parametrize(
    "endpoint,start,end,wire_from,wire_to",
    in_depth(
        [*PAGED, "summary.get", "budgets.sync"],
        DATE_BOUNDS,
        {"budgets.list", "history.list", "summary.get", "budgets.sync"},
        DATE_BOUNDS[:1],
    ),
)
def test_date_bounds_wire(endpoint, start, end, wire_from, wire_to):
    wire = Wire([reply(sample_any(endpoint))])
    with make(wire) as client:
        read_any(client, endpoint, from_date=start, to_date=end)
    params = query(wire.requests[0])
    assert params["from"] == wire_from
    assert params["to"] == wire_to


# Validation at call time


WHEN = datetime.datetime(2026, 1, 1)
WHEN_UTC = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
BAD_DATE_TYPES = [
    WHEN,
    WHEN_UTC,
    LocalDateTime(2026, 1, 1),
    "2026-01-01",
    b"2026-01-01",
    20260101,
    True,
    datetime.time(0, 0),
    (2026, 1, 1),
]
BAD_DATES = [
    (key, value, TypeError)
    for key in ("from_date", "to_date")
    for value in [*BAD_DATE_TYPES, None]
]
BAD_DATES += [
    ("from_date", datetime.date(2026, 2, 1), ValueError),
    ("to_date", datetime.date(2025, 12, 31), ValueError),
]


def sequence_bad():
    """Bad sequence arguments; a fresh list, so each row gets its own iterator."""
    return [
        ("x", TypeError),
        (b"x", TypeError),
        (42, TypeError),
        ({"a"}, TypeError),
        (frozenset({"a"}), TypeError),
        ({"a": 1}, TypeError),
        ({"a": 1}.keys(), TypeError),
        (iter(["a"]), TypeError),
        ([1], TypeError),
        ([True], TypeError),
        ([None], TypeError),
        ([b"x"], TypeError),
        ([], ValueError),
        ((), ValueError),
        ([""], ValueError),
        ([" \t"], ValueError),
        (["a,b"], ValueError),
        (["a", ","], ValueError),
    ]


PAGE_BAD = [
    (key, value, exc)
    for key in ("page", "per_page")
    for value, exc in [
        (True, TypeError),
        (False, TypeError),
        (1.0, TypeError),
        ("10", TypeError),
        (None, TypeError),
        (-1, ValueError),
    ]
] + [("per_page", 9, ValueError), ("per_page", 501, ValueError)]
SINCE_BAD = [
    ("since", value, exc)
    for value, exc in [
        (1, TypeError),
        (False, TypeError),
        (FROM, TypeError),
        ("", ValueError),
        (" \t\n", ValueError),
    ]
]
SEARCH_BAD = [("search", v, TypeError) for v in (1, False, [], b"x")]
FLAG_BAD = [0, 1, "true", "false", [], {}]

BUDGET_BAD = BAD_DATES + PAGE_BAD + SINCE_BAD + SEARCH_BAD
BUDGET_BAD += [
    (key, value, TypeError)
    for key in ("include_deleted", "expand", "has_problem", "one_iteration_only")
    for value in FLAG_BAD
]
BUDGET_BAD += [
    ("parent", value, exc)
    for value, exc in [
        (1, TypeError),
        (True, TypeError),
        (["p"], TypeError),
        ("", ValueError),
        (" \t", ValueError),
    ]
]
# The sequence validator is issue #5's (all seven entry keys in depth there).
# Here every case runs on the first sequence key, a smoke set on the others.
SEQUENCE_SMOKE = [("x", TypeError), ([1], TypeError), (["a,b"], ValueError)]
BUDGET_BAD += [
    (key, value, exc)
    for key in ("tags", "categories", "accounts")
    for value, exc in (sequence_bad() if key == "tags" else SEQUENCE_SMOKE)
]

HISTORY_BAD = [("to_date", v, TypeError) for v in [*BAD_DATE_TYPES, None]]
HISTORY_BAD += [("from_date", v, TypeError) for v in BAD_DATE_TYPES]
HISTORY_BAD += [("from_date", datetime.date(2026, 2, 1), ValueError)]
HISTORY_BAD += PAGE_BAD

CURRENCY_BAD = list(SINCE_BAD)
CURRENCY_BAD += [("currencies", value, exc) for value, exc in sequence_bad()]
CURRENCY_BAD += [
    ("types", value, exc)
    for value, exc in [
        (1, TypeError),
        (True, TypeError),
        (["fiat"], TypeError),
        (("fiat",), TypeError),
        (b"fiat", TypeError),
        ("Fiat", ValueError),
        ("FIAT", ValueError),
        (" fiat", ValueError),
        ("fiat ", ValueError),
        ("fiat,crypto", ValueError),
        ("", ValueError),
        ("all", ValueError),
        ("expense", ValueError),
    ]
]

SUMMARY_BAD = BAD_DATES + SEARCH_BAD
SUMMARY_BAD += [
    ("currency", value, exc)
    for value, exc in [
        (1, TypeError),
        (True, TypeError),
        (b"EUR", TypeError),
        (["EUR"], TypeError),
        ("", ValueError),
        (" ", ValueError),
        ("\t\n", ValueError),
    ]
]
SUMMARY_BAD += [
    (key, value, exc)
    for key in SUMMARY_SEQUENCES
    for value, exc in (
        sequence_bad() if key == next(iter(SUMMARY_SEQUENCES)) else SEQUENCE_SMOKE
    )
]

# Each resource's list methods share one validator: every case on its list
# method, one per key on the other three (iterators validate eagerly).
BAD_CASES = [
    (endpoint, key, value, exc)
    for endpoint, table in (
        *((e, BUDGET_BAD) for e in BUDGET_LISTS),
        *((e, HISTORY_BAD) for e in HISTORY),
        ("currencies.list", CURRENCY_BAD),
        ("summary.get", SUMMARY_BAD),
    )
    for key, value, exc in (
        table if split(endpoint)[1] in ("list", "get") else one_per_key(table)
    )
]


@pytest.mark.parametrize(
    "endpoint,key,value,exc",
    BAD_CASES,
    ids=[safe_id(f"{e}-{k}-{v!r}") for e, k, v, _ in BAD_CASES],
)
def test_invalid_arguments_rejected_at_call_time(endpoint, key, value, exc):
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        call(client, endpoint, **{key: value})
    assert wire.requests == []


@pytest.mark.parametrize("endpoint", PAGED_ITERATORS)
@pytest.mark.parametrize(
    "value,exc",
    [
        (True, TypeError),
        (1.0, TypeError),
        ("2", TypeError),
        (None, TypeError),
        (0, ValueError),
        (-1, ValueError),
    ],
)
def test_max_pages_validated_at_call_time(endpoint, value, exc):
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        call(client, endpoint, max_pages=value)
    assert wire.requests == []


INVALID_IDS = [
    (None, TypeError),
    (1, TypeError),
    (True, TypeError),
    (b"x", TypeError),
    (["x"], TypeError),
    (FROM, TypeError),
    ("", ValueError),
    (" \t", ValueError),
    (".", ValueError),
    ("..", ValueError),
]
# Every id on budgets.get and history.list; the other history methods share
# the path builder and run a smoke set (also for ODD_IDS below).
ID_DEPTH = {"budgets.get", "history.list"}


@pytest.mark.parametrize(
    "endpoint,identifier,exc",
    in_depth(
        ["budgets.get", *HISTORY],
        INVALID_IDS,
        ID_DEPTH,
        [INVALID_IDS[0], INVALID_IDS[9]],
    ),
)
def test_invalid_ids(endpoint, identifier, exc):
    key = "id" if endpoint == "budgets.get" else "budget_id"
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        call(client, endpoint, **{key: identifier})
    assert wire.requests == []


ODD_IDS = [
    "a/b",
    "%2F",
    "a?from=2026-01-01",
    "a#fragment",
    "雪",
    " x ",
    "//evil.invalid/x",
    "../x",
    "a\\b",
    "!x",
    "...",
    "history",
]


@pytest.mark.parametrize(
    "endpoint,identifier",
    in_depth(["budgets.get", *HISTORY], ODD_IDS, ID_DEPTH, ["a/b", "%2F"]),
)
def test_id_is_one_literal_path_segment(endpoint, identifier):
    key = "id" if endpoint == "budgets.get" else "budget_id"
    wire = Wire([reply(sample(endpoint))])
    with make(wire) as client:
        read(client, endpoint, **{key: identifier})
    url = wire.requests[0].url
    assert url.host == "api.toshl.com"
    assert url.fragment == ""
    if endpoint == "budgets.get":
        assert url.query == b""
    else:
        assert query(wire.requests[0]) == HISTORY_QUERY
    prefix = b"/budgets/"
    suffix = b"" if endpoint == "budgets.get" else b"/history"
    raw_path = url.raw_path.split(b"?")[0]
    assert raw_path.startswith(prefix) and raw_path.endswith(suffix)
    segment = raw_path[len(prefix) : len(raw_path) - len(suffix)].decode("ascii")
    for delimiter in "/?#\\":
        assert delimiter not in segment
    assert segment not in ("", ".", "..")
    assert unquote(segment, errors="strict") == identifier


NUMBERS = ("31415926", "27182818")
FIXED_MESSAGE_CASES = {
    "budget-order": (
        "budgets.list",
        {"from_date": datetime.date(1987, 6, 5), "to_date": datetime.date(1987, 6, 4)},
        {"from_date": datetime.date(1999, 9, 8), "to_date": datetime.date(1999, 9, 7)},
        ("1987", "1999"),
    ),
    "budget-datetime": (
        "budgets.iter_all",
        {"to_date": datetime.datetime(1987, 6, 5, 4, 3)},
        {"to_date": datetime.datetime(1999, 9, 8, 7, 6)},
        ("1987", "1999"),
    ),
    "budget-parent": (
        "budgets.list_page",
        {"parent": 31415926},
        {"parent": 27182818},
        NUMBERS,
    ),
    "budget-flag": (
        "budgets.iter_pages",
        {"one_iteration_only": 31415926},
        {"one_iteration_only": 27182818},
        NUMBERS,
    ),
    "budget-sequence": (
        "budgets.list",
        {"tags": [SECRET + ",a"]},
        {"tags": [SECRET + ",b"]},
        (SECRET,),
    ),
    "history-order": (
        "history.list",
        {"from_date": datetime.date(1987, 6, 5), "to_date": datetime.date(1987, 6, 4)},
        {"from_date": datetime.date(1999, 9, 8), "to_date": datetime.date(1999, 9, 7)},
        ("1987", "1999"),
    ),
    "history-id-type": (
        "history.iter_all",
        {"budget_id": 31415926},
        {"budget_id": 27182818},
        NUMBERS,
    ),
    "history-id-value": (
        "history.list_page",
        {"budget_id": "\t\t"},
        {"budget_id": "   "},
        (),
    ),
    "budget-id-type": (
        "budgets.get",
        {"id": 31415926},
        {"id": 27182818},
        NUMBERS,
    ),
    "currency-types": (
        "currencies.list",
        {"types": SECRET + "a"},
        {"types": SECRET + "b"},
        (SECRET,),
    ),
    "currency-sequence": (
        "currencies.list",
        {"currencies": [SECRET + "a", " "]},
        {"currencies": [SECRET + "b", "\t"]},
        (SECRET,),
    ),
    "currency-since": (
        "currencies.list",
        {"since": 31415926},
        {"since": 27182818},
        NUMBERS,
    ),
    "summary-currency": (
        "summary.get",
        {"currency": 31415926},
        {"currency": 27182818},
        NUMBERS,
    ),
    "summary-order": (
        "summary.get",
        {"from_date": datetime.date(1987, 6, 5), "to_date": datetime.date(1987, 6, 4)},
        {"from_date": datetime.date(1999, 9, 8), "to_date": datetime.date(1999, 9, 7)},
        ("1987", "1999"),
    ),
    "summary-exclusion": (
        "summary.get",
        {"exclude_locations": SECRET + "a"},
        {"exclude_locations": SECRET + "b"},
        (SECRET,),
    ),
}


@pytest.mark.parametrize("case", sorted(FIXED_MESSAGE_CASES))
def test_validation_messages_are_fixed_text(case, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    endpoint, first, second, leaks = FIXED_MESSAGE_CASES[case]
    rendered = []
    for kwargs in (first, second):
        wire = Wire([])
        with make(wire) as client, pytest.raises((TypeError, ValueError)) as caught:
            call(client, endpoint, **kwargs)
        assert wire.requests == []
        text = texts(caught.value)
        for leak in leaks:
            assert leak not in text
        rendered.append((type(caught.value), str(caught.value)))
    assert rendered[0] == rendered[1]
    assert_quiet(caplog, capsys, recwarn)


# Pagination: budgets and budget history


def items_body(endpoint, *keys):
    return histories(*keys) if split(endpoint)[0] == "history" else ids(*keys)


@pytest.mark.parametrize("endpoint", SINGLE_PAGE)
def test_single_page_reads_never_follow_links(endpoint):
    path = path_of(endpoint)
    headers = [
        rel(f"{path}?page=1"),
        rel(f"{path}?page=9", "last"),
        rel(f"{path}?page=0", "first"),
        ("X-RateLimit-Limit", "100"),
        ("X-RateLimit-Remaining", "99"),
        ("Toshl-Modified", "2026-01-01 00:00:00.000"),
    ]
    wire = Wire([reply(items_body(endpoint, "b", "a", "b"), headers=headers)])
    with make(wire) as client:
        result = call(client, endpoint)
        items = result if split(endpoint)[1] == "list" else result.items
        assert [ident(item) for item in items] == ["b", "a", "b"]
        if split(endpoint)[1] == "list_page":
            assert (result.page, result.next_page, result.previous_page) == (0, 1, None)
            assert (result.first_page, result.last_page) == (0, 9)
            assert result.rate_limit == sdk.RateLimit(limit=100, remaining=99)
            assert result.toshl_modified == "2026-01-01 00:00:00.000"
        assert client.rate_limit == sdk.RateLimit(limit=100, remaining=99)
    assert len(wire.requests) == 1


PAGED_FULL = {
    "budgets": BUDGET_FULL,
    "history": {"from_date": FROM, "page": 2, "per_page": 37},
}


@pytest.mark.parametrize("endpoint", PAGED_ITERATORS)
def test_every_followed_page_keeps_the_full_query(endpoint):
    resource = split(endpoint)[0]
    path = path_of(endpoint)
    kwargs = PAGED_FULL[resource]
    reference = Wire([reply()])
    with make(reference) as client:
        call(client, f"{resource}.list", **kwargs)
    effective = reference.requests[0].url.params.multi_items()
    keys = [key for key, _ in effective]
    assert {"from", "to", "page", "per_page"} <= set(keys)
    first = int(dict(effective)["page"])
    overrides = "&".join(f"{key}=1999-01-01" for key in keys if key != "page")
    wire = Wire(
        [
            reply(
                items_body(endpoint, "a", "b"),
                headers=[rel(f"{path}?{overrides}&page={first + 1}&c=1")],
            ),
            reply(items_body(endpoint), headers=[rel(f"?page={first + 2}")]),
            reply(
                items_body(endpoint, "c"),
                headers=[rel(f"https://api.toshl.com{path}?page={first + 3}")],
            ),
            reply(
                items_body(endpoint, "c", "d"),
                headers=[rel(f"?page={first + 9}&z=2", "first")],
            ),
        ]
    )
    with make(wire) as client:
        yielded = list(call(client, endpoint, **kwargs))
    assert flat(endpoint, yielded) == ["a", "b", "c", "c", "d"]
    if split(endpoint)[1] == "iter_pages":
        assert [page.page for page in yielded] == [first + n for n in range(4)]

    def replaced(number):
        return [(k, str(number) if k == "page" else v) for k, v in effective]

    assert [r.url.params.multi_items() for r in wire.requests] == [
        effective,
        replaced(first + 1) + [("c", "1")],
        replaced(first + 2),
        replaced(first + 3),
    ]
    assert "1999" not in "".join(str(r.url) for r in wire.requests)
    assert_on_origin(wire, path)


SAFE_FORMS = {
    "budgets": [
        "?page=1",
        "budgets?page=1",
        "/budgets?page=1",
        "https://api.toshl.com/budgets?page=1",
        "https://API.Toshl.COM/budgets?page=1",
        "https://api.toshl.com:443/budgets?page=1",
    ],
    "history": [
        "?page=1",
        "history?page=1",
        "../b1/history?page=1",
        "/budgets/b1/history?page=1",
        "https://api.toshl.com/budgets/b1/history?page=1",
        "https://API.Toshl.COM/budgets/b1/history?page=1",
        "https://api.toshl.com:443/budgets/b1/history?page=1",
    ],
}
SAFE_CASES = [
    (endpoint, target)
    for endpoint in PAGED_ITERATORS
    for target in SAFE_FORMS[split(endpoint)[0]]
]


@pytest.mark.parametrize("endpoint,target", SAFE_CASES)
def test_safe_link_forms_are_followed(endpoint, target):
    wire = Wire(
        [
            reply(items_body(endpoint, "a"), headers=[rel(target)]),
            reply(items_body(endpoint, "b")),
        ]
    )
    with make(wire) as client:
        assert flat(endpoint, list(call(client, endpoint))) == ["a", "b"]
    assert [query(r)["page"] for r in wire.requests] == ["0", "1"]
    assert_on_origin(wire, path_of(endpoint))


def hostile_targets(path):
    """The full #4 hostile set for one resource path, plus path-specific ones."""
    unsafe = {
        "foreign-host": f"https://evil.invalid{path}?page=1",
        "host-suffix": f"https://api.toshl.com.evil.invalid{path}?page=1",
        "host-trailing-dot": f"https://api.toshl.com.{path}?page=1",
        "subdomain": f"https://x.api.toshl.com{path}?page=1",
        "ip-host": f"https://127.0.0.1{path}?page=1",
        "http": f"http://api.toshl.com{path}?page=1",
        "other-scheme": f"ftp://api.toshl.com{path}?page=1",
        "port": f"https://api.toshl.com:8443{path}?page=1",
        "port-80": f"https://api.toshl.com:80{path}?page=1",
        "userinfo": f"https://user:pass@api.toshl.com{path}?page=1",
        "user-only": f"https://user@api.toshl.com{path}?page=1",
        "userinfo-foreign": f"https://api.toshl.com@evil.invalid{path}?page=1",
        "protocol-relative": f"//evil.invalid{path}?page=1",
        "other-resource": "/tags?page=1",
        "me-summary": "/me/summary?page=1",
        "sub-path": f"{path}/x?page=1",
        "trailing-slash": f"{path}/?page=1",
        "percent-encoded-path": "/%62udgets" + path[len("/budgets") :] + "?page=1",
        "encoded-slash": f"{path}%2F?page=1",
        "path-case": path.upper() + "?page=1",
        "fragment": f"{path}?page=1#frag",
    }
    if path == "/budgets":
        unsafe |= {
            "history-path": "/budgets/b1/history?page=1",
            "budget-path": "/budgets/b1?page=1",
            "sibling-relative": "tags?page=1",
        }
    else:
        unsafe |= {
            "other-budget": "/budgets/b2/history?page=1",
            "dot-other-budget": "../b2/history?page=1",
            "budget-path": "/budgets/b1?page=1",
            "budgets-root": "/budgets?page=1",
            "encoded-id": "/budgets/%62%31/history?page=1",
            "id-case": "/budgets/B1/history?page=1",
            "double-slash": "/budgets//b1/history?page=1",
            "sibling-relative": "other?page=1",
        }
    suspicious = {
        "space": f"{path}?page=1&q=a b",
        "leading-space": f" {path}?page=1",
        "tab": f"{path}?page=1&q=\t",
        "control": f"{path}?page=1&q=\x01",
        "backslash-path": f"{path}\\?page=1",
        "backslash-host": "https:\\\\evil.invalid\\budgets?page=1",
        "backslash-userinfo": f"https://evil.invalid\\@api.toshl.com{path}?page=1",
    }
    bad_page = {
        "missing": f"{path}?per_page=10",
        "no-query": path,
        "empty": f"{path}?page=",
        "letters": f"{path}?page=one",
        "negative": f"{path}?page=-1",
        "plus": f"{path}?page=+1",
        "decimal": f"{path}?page=1.0",
        "hex": f"{path}?page=0x1",
        "non-ascii-digit": f"{path}?page=%D9%A1",
        "two-equal": f"{path}?page=1&page=1",
        "two-different": f"{path}?page=1&page=2",
    }
    defect = {"malformed", "unsafe"}
    cases = [(name, [rel(t)], {"unsafe"}) for name, t in unsafe.items()]
    cases += [(name, [rel(t)], defect) for name, t in suspicious.items()]
    cases += [(name, [rel(t)], defect) for name, t in bad_page.items()]
    cases += [
        ("dup-key", [rel(f"{path}?page=1&cursor=a&cursor=b")], {"malformed"}),
        ("dup-effective-key", [rel(f"{path}?page=1&to=a&to=b")], {"malformed"}),
        ("distinct-next-pages", [rel(f"{path}?page=1"), rel(f"{path}?page=2")], defect),
        (
            "distinct-next-query",
            [rel(f"{path}?page=1"), rel(f"{path}?page=1&cursor=x")],
            defect,
        ),
    ]
    return [case for case in cases if case[0] not in GENERIC_TARGETS]


# Path-independent targets: in depth in issue #4 (tags) and test_properties.py.
# One per defect group stays above (foreign-host, protocol-relative,
# userinfo-foreign, backslash-userinfo, letters, two-different).
GENERIC_TARGETS = {
    "host-suffix",
    "host-trailing-dot",
    "subdomain",
    "ip-host",
    "http",
    "other-scheme",
    "port",
    "port-80",
    "userinfo",
    "user-only",
    "fragment",
    "space",
    "leading-space",
    "tab",
    "control",
    "backslash-path",
    "backslash-host",
    "missing",
    "no-query",
    "empty",
    "negative",
    "plus",
    "decimal",
    "hex",
    "non-ascii-digit",
    "two-equal",
}


HOSTILE_CASES = [
    (endpoint, name, links, reasons)
    for endpoint in PAGED_ITERATORS
    for name, links, reasons in hostile_targets(path_of(endpoint))
]


# Every target through iter_all per resource; iter_pages shares the iterator
# and runs a smoke set.
HOSTILE_CASES = [
    case
    for case in HOSTILE_CASES
    if case[0].endswith("iter_all")
    or case[1] in {"foreign-host", "path-case", "dup-effective-key"}
]


@pytest.mark.parametrize(
    "endpoint,name,links,reasons",
    HOSTILE_CASES,
    ids=[f"{e}-{n}" for e, n, _, _ in HOSTILE_CASES],
)
@pytest.mark.parametrize("depth", [0, 1])
def test_hostile_next_is_never_requested(endpoint, name, links, reasons, depth):
    # The first page links to page 5, so pages 1 and 2 stay unvisited.
    steps = (
        [reply(items_body(endpoint, "a"), headers=[rel("?page=5")])] if depth else []
    )
    steps.append(reply(items_body(endpoint, "b"), headers=links))
    wire = Wire(steps)
    with make(wire) as client:
        yielded, exc = drain(call(client, endpoint))
    assert type(exc) is errors.PaginationError
    assert exc.reason in reasons
    before = ["a"] if depth else []
    assert flat(endpoint, yielded) in (before, before + ["b"])
    assert len(wire.requests) == depth + 1
    assert_on_origin(wire, path_of(endpoint))


LIST_PAGE_HOSTILE = [
    (endpoint, name, links)
    for endpoint in ("budgets.list_page", "history.list_page")
    for name, links, _ in hostile_targets(path_of(endpoint))
    if not name.startswith(("dup", "distinct"))
]


@pytest.mark.parametrize(
    "endpoint,name,links",
    LIST_PAGE_HOSTILE,
    ids=[f"{e}-{n}" for e, n, _ in LIST_PAGE_HOSTILE],
)
def test_hostile_next_is_none_in_list_page(endpoint, name, links):
    wire = Wire([reply(items_body(endpoint, "a"), headers=links)])
    with make(wire) as client:
        page = call(client, endpoint)
    assert page.next_page is None
    assert [ident(item) for item in page.items] == ["a"]
    assert len(wire.requests) == 1


def encoded_path(request):
    return request.url.raw_path.split(b"?")[0].decode("ascii")


@pytest.mark.parametrize("method", ["iter_pages", "iter_all"])
@pytest.mark.parametrize("identifier", ["b1", "a/b", "雪 x", "%2F", "a?b#c", "!x"])
@pytest.mark.parametrize("form", ["absolute", "rooted", "query-only"])
def test_history_links_match_the_encoded_path(method, identifier, form):
    def first(request):
        raw = encoded_path(request)
        target = {
            "absolute": f"https://api.toshl.com{raw}?page=1",
            "rooted": f"{raw}?page=1",
            "query-only": "?page=1",
        }[form]
        return reply(histories("a"), headers=[rel(target)])

    wire = Wire([first, reply(histories("b"))])
    endpoint = f"history.{method}"
    with make(wire) as client:
        yielded = list(call(client, endpoint, budget_id=identifier))
    assert flat(endpoint, yielded) == ["a", "b"]
    paths = [encoded_path(r) for r in wire.requests]
    assert paths[0] == paths[1]
    assert unquote(paths[0][len("/budgets/") : -len("/history")]) == identifier
    assert [query(r) for r in wire.requests] == [
        HISTORY_QUERY,
        HISTORY_QUERY | {"page": "1"},
    ]


def swap_escapes(raw):
    return re.sub(r"%[0-9A-Fa-f]{2}", lambda m: m.group().swapcase(), raw)


@pytest.mark.parametrize("method", ["iter_pages", "iter_all"])
@pytest.mark.parametrize(
    "identifier,variant",
    [
        ("a/b", lambda raw: unquote(raw)),
        ("雪", swap_escapes),
        ("a b", lambda raw: raw.replace("%20", "+")),
        ("ab", lambda raw: raw.replace("/ab/", "/%61b/")),
        ("ab", lambda raw: raw.replace("/ab/", "/ab%2F/")),
    ],
    ids=["decoded-slash", "escape-case", "plus-space", "encoded-letter", "suffix"],
)
def test_history_links_to_another_encoding_are_unsafe(method, identifier, variant):
    def first(request):
        raw = encoded_path(request)
        target = variant(raw)
        assert target != raw
        return reply(histories("a"), headers=[rel(f"{target}?page=1")])

    wire = Wire([first])
    endpoint = f"history.{method}"
    with make(wire) as client:
        yielded, exc = drain(call(client, endpoint, budget_id=identifier))
    assert type(exc) is errors.PaginationError
    # Decided: exact raw path equality, so another encoding is unsafe.
    assert exc.reason == "unsafe"
    assert flat(endpoint, yielded) in ([], ["a"])
    assert len(wire.requests) == 1


@pytest.mark.parametrize("endpoint", PAGED_ITERATORS)
def test_repeat_detection_uses_every_requested_page(endpoint):
    wire = Wire(
        [
            reply(items_body(endpoint, "p0"), headers=[rel("?page=1")]),
            reply(items_body(endpoint, "p1"), headers=[rel("?page=2")]),
            reply(items_body(endpoint, "p2"), headers=[rel("?page=1")]),
        ]
    )
    with make(wire) as client:
        yielded, exc = drain(call(client, endpoint))
    assert type(exc) is errors.PaginationError
    assert exc.reason == "repeated"
    assert flat(endpoint, yielded) in (["p0", "p1"], ["p0", "p1", "p2"])
    assert [query(r)["page"] for r in wire.requests] == ["0", "1", "2"]


@pytest.mark.parametrize("endpoint", PAGED_ITERATORS)
def test_link_back_to_start_page_is_repeated(endpoint):
    wire = Wire([reply(items_body(endpoint, "a"), headers=[rel("?page=4")])])
    with make(wire) as client:
        yielded, exc = drain(call(client, endpoint, page=4))
    assert type(exc) is errors.PaginationError
    assert exc.reason == "repeated"
    assert len(wire.requests) == 1


@pytest.mark.parametrize("endpoint", PAGED_ITERATORS)
def test_max_pages_bound(endpoint):
    steps = [
        reply(items_body(endpoint, "a"), headers=[rel("?page=1")]),
        reply(items_body(endpoint, "b"), headers=[rel("?page=2")]),
        reply(items_body(endpoint, "c")),
    ]
    wire = Wire(steps)
    with make(wire) as client:
        assert flat(endpoint, list(call(client, endpoint, max_pages=3))) == [
            "a",
            "b",
            "c",
        ]
    assert len(wire.requests) == 3
    wire = Wire(steps)
    with make(wire) as client:
        yielded, exc = drain(call(client, endpoint, max_pages=2))
    assert type(exc) is errors.PaginationError
    assert exc.reason == "limit"
    assert flat(endpoint, yielded) in (["a"], ["a", "b"])
    assert len(wire.requests) == 2


@pytest.mark.parametrize("resource", ["budgets", "history"])
def test_iter_all_is_lazy_and_stops_early(resource):
    endpoint = f"{resource}.iter_all"
    wire = Wire(
        [
            reply(items_body(endpoint, "a", "b"), headers=[rel("?page=1")]),
            reply(items_body(endpoint), headers=[rel("?page=2")]),
            reply(items_body(endpoint, "c")),
        ]
    )
    with make(wire) as client:
        iterator = call(client, endpoint)
        assert wire.requests == []
        assert ident(next(iterator)) == "a"
        assert ident(next(iterator)) == "b"
        assert len(wire.requests) == 1
        assert ident(next(iterator)) == "c"
        assert len(wire.requests) == 3
        with pytest.raises(StopIteration):
            next(iterator)
        again = call(client, f"{resource}.iter_pages")
        assert len(wire.requests) == 3
        again.close()
    assert len(wire.requests) == 3


@pytest.mark.parametrize("endpoint", PAGED_ITERATORS)
@pytest.mark.parametrize("stop", ["break", "close"])
def test_early_termination_sends_nothing_more(endpoint, stop):
    wire = Wire([reply(items_body(endpoint, "a", "b"), headers=[rel("?page=1")])])
    with make(wire) as client:
        iterator = call(client, endpoint)
        if stop == "break":
            for _ in iterator:
                break
        else:
            next(iterator)
            iterator.close()
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("endpoint", PAGED_ITERATORS)
def test_each_page_retries_independently_with_same_query(endpoint):
    sleeps = []
    policy = sdk.RetryPolicy(
        max_retries=1,
        wait_budget=1,
        sleep=sleeps.append,
        clock=lambda: 0.0,
        jitter=lambda: 0.0,
    )
    kwargs = PAGED_FULL[split(endpoint)[0]]
    following = kwargs["page"] + 1 if "page" in kwargs else 1
    wire = Wire(
        [
            reply(b"{}", 503, [("Retry-After", "1")]),
            reply(
                items_body(endpoint, "a"),
                headers=[rel(f"?page={following}"), ("X-RateLimit-Remaining", "9")],
            ),
            reply(b"{}", 429, [("Retry-After", "1")]),
            reply(items_body(endpoint, "b"), headers=[("X-RateLimit-Remaining", "7")]),
        ]
    )
    with make(wire, retry=policy) as client:
        yielded = list(call(client, endpoint, **kwargs))
        assert client.rate_limit == sdk.RateLimit(limit=None, remaining=7)
    assert flat(endpoint, yielded) == ["a", "b"]
    assert sleeps == [1, 1]
    first, retried, second, second_retried = (
        r.url.params.multi_items() for r in wire.requests
    )
    assert first == retried and second == second_retried
    start = int(dict(first)["page"])
    assert dict(second) == dict(first) | {"page": str(start + 1)}
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("endpoint", PAGED_ITERATORS)
def test_mid_iteration_failures_propagate_without_decode_retry(endpoint):
    bad = b'[{"id":1,"budget_id":1}]'
    for step, error in (
        (reply(bad), errors.ResponseDecodeError),
        (reply(b"{}", 404), errors.NotFoundError),
    ):
        wire = Wire([reply(items_body(endpoint, "a"), headers=[rel("?page=1")]), step])
        with make(wire) as client:
            yielded, exc = drain(call(client, endpoint))
        assert type(exc) is error
        assert flat(endpoint, yielded) == ["a"]
        assert len(wire.requests) == 2


@pytest.mark.parametrize("endpoint", SINGLE_PAGE)
@pytest.mark.parametrize(
    "link",
    [
        '</budgets?page=1>; rel="next',
        '</budgets?page=1; rel="next"',
        '</budgets?page=1> rel="next"',
    ],
)
def test_malformed_link_header_does_not_raise_in_single_page_reads(endpoint, link):
    wire = Wire([reply(items_body(endpoint, "a"), headers=[("Link", link)])])
    with make(wire) as client:
        result = call(client, endpoint)
    items = result if split(endpoint)[1] == "list" else result.items
    assert [ident(item) for item in items] == ["a"]
    if split(endpoint)[1] == "list_page":
        assert (
            result.next_page,
            result.previous_page,
            result.first_page,
            result.last_page,
        ) == (None, None, None, None)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("endpoint", ["currencies.list", "summary.get"])
@pytest.mark.parametrize(
    "links",
    [
        [rel("/currencies?page=1"), rel("/me/summary?page=1")],
        [rel("https://evil.invalid/currencies?page=1")],
        [rel("/currencies?page=0")],
        [("Link", '</currencies?page=1; rel="next"')],
        [rel("/currencies?page=1"), rel("/currencies?page=2")],
    ],
    ids=["next", "hostile", "repeated", "malformed", "several"],
)
def test_unpaginated_reads_ignore_links(endpoint, links):
    wire = Wire([reply(sample(endpoint, "k"), headers=links)])
    with make(wire) as client:
        assert [ident(item) for item in read(client, endpoint)] == ["k"]
    assert len(wire.requests) == 1
    assert "page" not in query(wire.requests[0])
    assert "per_page" not in query(wire.requests[0])


# Budget sync (#6 rules on GET /budgets)


ODD_VALUE = " 2012-09-04 13:55:27.123 +&=?#%/雪 "


def spage(*values, modified="m0", link=None, headers=(), content=None):
    """A 200 budgets page; ``modified=None`` omits the Toshl-Modified header."""
    extra = []
    if modified is not None:
        extra.append(("Toshl-Modified", modified))
    if link is not None:
        extra.append(rel(link))
    body = ids(*values) if content is None else content
    return 200, body, extra + list(headers)


def sync(client, **kwargs):
    return client.budgets.sync(**clean({**DATES, **kwargs}))


def budget_checkpoint(value="c0", scope=BUDGET_SCOPE):
    return sdk.SyncCheckpoint(resource="budgets", scope=scope, value=value)


def sync_query(page_number=0, per_page=200, **extra):
    return SYNC_QUERY | {"page": str(page_number), "per_page": str(per_page)} | extra


def no_checkpoint(run):
    with pytest.raises(RuntimeError):
        run.checkpoint


def finished(run, wire):
    """A finished run: next() stops without a request and checkpoint keeps raising."""
    sent = len(wire.requests)
    for _ in range(2):
        with pytest.raises(StopIteration):
            next(run)
        no_checkpoint(run)
    assert len(wire.requests) == sent


@pytest.mark.parametrize("value", ["v", "0", ODD_VALUE, "\tx\n"])
def test_checkpoint_accepts_budgets(value):
    made = budget_checkpoint(value)
    assert (made.resource, made.scope, made.value) == ("budgets", BUDGET_SCOPE, value)
    text = made.to_json()
    assert json.loads(text) == {
        "version": 1,
        "resource": "budgets",
        "scope": [["from", "2026-01-01"], ["to", "2026-01-31"]],
        "value": value,
    }
    back = sdk.SyncCheckpoint.from_json(text)
    assert back == made and type(back.scope) is tuple
    assert sdk.SyncCheckpoint(resource="budgets", scope=(), value="v").scope == ()
    for resource in ("accounts", "categories", "tags", "entries"):
        assert sdk.SyncCheckpoint(resource=resource, scope=(), value="v")


@pytest.mark.parametrize("resource", ["budget", "Budgets", " budgets", "history"])
def test_checkpoint_rejects_lookalike_resources(resource):
    with pytest.raises(ValueError):
        sdk.SyncCheckpoint(resource=resource, scope=BUDGET_SCOPE, value="v")
    text = json.dumps({"version": 1, "resource": resource, "scope": [], "value": "v"})
    with pytest.raises(ValueError):
        sdk.SyncCheckpoint.from_json(text)


def test_budget_checkpoint_repr_shows_only_resource():
    made = budget_checkpoint(
        SECRET + "-value", (("from", SECRET + "-from"), ("to", "1987-06-05"))
    )
    for rendered in (repr(made), str(made)):
        assert "budgets" in rendered
        assert SECRET not in rendered and "1987" not in rendered


@pytest.mark.parametrize("key", BUDGET_OPTIONAL + ["page", "from", "to", "ids"])
def test_sync_offers_no_other_filters(key):
    values = {
        "since": "x",
        "include_deleted": True,
        "tags": ["a"],
        "categories": ["a"],
        "accounts": ["a"],
        "search": "x",
        "parent": "p",
        "expand": True,
        "has_problem": True,
        "one_iteration_only": True,
        "page": 0,
        "from": "2026-01-01",
        "to": "2026-01-31",
        "ids": ["a"],
    }
    wire = Wire([])
    with make(wire) as client, pytest.raises(TypeError):
        sync(client, **{key: values[key]})
    assert wire.requests == []


SYNC_BAD = BAD_DATES + [
    (key, value, exc) for key, value, exc in PAGE_BAD if key == "per_page"
]
SYNC_BAD += [
    ("max_pages", value, exc)
    for value, exc in [
        (True, TypeError),
        (1.0, TypeError),
        (None, TypeError),
        (0, ValueError),
    ]
]
SYNC_BAD += [
    ("checkpoint", value, TypeError)
    for value in (
        "c0",
        '{"version": 1}',
        {"resource": "budgets"},
        ("budgets", BUDGET_SCOPE, "v"),
        False,
        0,
        sdk.SyncCheckpoint,
    )
]


@pytest.mark.parametrize(
    "key,value,exc", SYNC_BAD, ids=[f"{k}-{v!r}" for k, v, _ in SYNC_BAD]
)
def test_sync_arguments_validated_at_call_time(key, value, exc):
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        sync(client, **{key: value})
    assert wire.requests == []


def test_sync_missing_dates():
    wire = Wire([])
    with make(wire) as client:
        for omitted in (("from_date",), ("to_date",), ("from_date", "to_date")):
            with pytest.raises(TypeError):
                sync(client, **dict.fromkeys(omitted, OMIT))
    assert wire.requests == []


def test_sync_full_read():
    wire = Wire([spage("a", "b", modified="2012-09-04 13:55:27.123")])
    with make(wire) as client:
        run = sync(client)
        assert isinstance(run, sdk.SyncRun)
        assert iter(run) is run
        assert wire.requests == []
        items = list(run)
        assert [type(item) for item in items] == [sdk.Budget] * 2
        assert [item.id for item in items] == ["a", "b"]
        made = run.checkpoint
    assert made == budget_checkpoint("2012-09-04 13:55:27.123")
    assert type(made) is sdk.SyncCheckpoint
    assert [query(r) for r in wire.requests] == [sync_query()]
    assert_on_origin(wire, "/budgets")
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize(
    "start,end,scope",
    [
        (FROM, FROM, (("from", "2026-01-01"), ("to", "2026-01-01"))),
        (
            LocalDate(1, 1, 1),
            datetime.date(9999, 12, 31),
            (("from", "0001-01-01"), ("to", "9999-12-31")),
        ),
    ],
)
def test_sync_scope_follows_date_bounds(start, end, scope):
    wire = Wire([spage("a", modified="v")])
    with make(wire) as client:
        run = sync(client, from_date=start, to_date=end, per_page=10)
        assert [item.id for item in run] == ["a"]
        assert run.checkpoint == budget_checkpoint("v", scope)
    assert query(wire.requests[0]) == {
        "page": "0",
        "per_page": "10",
        "include_deleted": "true",
        "from": scope[0][1],
        "to": scope[1][1],
    }


@pytest.mark.parametrize("value", ["c0", "0", ODD_VALUE, "a;b, c=d"])
def test_sync_sends_since_verbatim(value):
    wire = Wire([spage("a", modified="next")])
    with make(wire) as client:
        run = sync(client, checkpoint=budget_checkpoint(value))
        assert [item.id for item in run] == ["a"]
        assert run.checkpoint == budget_checkpoint("next")
    assert [query(r) for r in wire.requests] == [sync_query(since=value)]


@pytest.mark.parametrize("with_checkpoint", [False, True])
def test_sync_every_page_keeps_the_full_query(with_checkpoint):
    links = [
        "/budgets?page=1&since=link&include_deleted=false&per_page=10",
        "https://api.toshl.com/budgets?page=2&from=1999-01-01&to=1999-12-31",
        "?page=3&cursor=x&since=late&include_deleted=false&from=a&to=b",
    ]
    wire = Wire(
        [
            spage("a", modified="first", link=links[0]),
            spage(modified="second", link=links[1]),
            spage("b", modified=None, link=links[2]),
            spage("c", modified="fourth"),
        ]
    )
    kwargs = {"per_page": 37}
    if with_checkpoint:
        kwargs["checkpoint"] = budget_checkpoint(ODD_VALUE)
    with make(wire) as client:
        run = sync(client, **kwargs)
        assert [item.id for item in run] == ["a", "b", "c"]
        assert run.checkpoint == budget_checkpoint("first")
    since = {"since": ODD_VALUE} if with_checkpoint else {}
    expected = [sync_query(n, 37, **since) for n in range(4)]
    expected[3]["cursor"] = "x"
    assert [query(r) for r in wire.requests] == expected
    assert_on_origin(wire, "/budgets")


PAGE_ZERO_DEFECTS = {
    "absent": [],
    "empty": [("Toshl-Modified", "")],
    "space": [("Toshl-Modified", " ")],
    "tab": [("Toshl-Modified", "\t")],
    "repeated-equal": [("Toshl-Modified", "a"), ("Toshl-Modified", "a")],
    "repeated-different": [("Toshl-Modified", "a"), ("Toshl-Modified", "b")],
}


@pytest.mark.parametrize(
    "headers", PAGE_ZERO_DEFECTS.values(), ids=list(PAGE_ZERO_DEFECTS)
)
@pytest.mark.parametrize("has_next", [False, True])
def test_sync_page_zero_header_defect(headers, has_next):
    link = "/budgets?page=1" if has_next else None
    defect = spage(
        "a",
        "b",
        modified=None,
        link=link,
        headers=headers + [("Date", "Wed, 01 Jan 2099 00:00:00 GMT")],
        content=json.dumps([{"id": "a", "modified": "2099"}, {"id": "b"}]).encode(),
    )
    wire = Wire([defect, spage("c", modified="later")])
    with make(wire) as client:
        run = sync(client, checkpoint=budget_checkpoint("old"))
        yielded, exc = drain(run)
        assert yielded == []
        assert type(exc) is errors.CheckpointError
        no_checkpoint(run)
        finished(run, wire)
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


def test_sync_checkpoint_is_page_zero_header():
    wire = Wire(
        [
            spage("a", modified="2026-01-02", link="/budgets?page=1"),
            spage("b", modified="2026-01-09", link="/budgets?page=2"),
            spage("c", modified=None),
        ]
    )
    with make(wire) as client:
        run = sync(client)
        no_checkpoint(run)
        assert next(run).id == "a"
        no_checkpoint(run)
        assert [item.id for item in run] == ["b", "c"]
        assert run.checkpoint == budget_checkpoint("2026-01-02")
        assert run.checkpoint == budget_checkpoint("2026-01-02")
    assert len(wire.requests) == 3


def test_sync_page_zero_retry_uses_the_successful_attempt():
    policy = sdk.RetryPolicy(
        max_retries=1, sleep=lambda _: None, clock=lambda: 0.0, jitter=lambda: 0.0
    )
    wire = Wire(
        [
            reply(b"{}", 503, [("Toshl-Modified", "failed"), ("Retry-After", "0")]),
            spage("a", modified="good"),
        ]
    )
    with make(wire, retry=policy) as client:
        run = sync(client)
        assert [item.id for item in run] == ["a"]
        assert run.checkpoint == budget_checkpoint("good")
    assert [query(r) for r in wire.requests] == [sync_query(), sync_query()]


@pytest.mark.parametrize("stop", ["break", "close", "error"])
def test_sync_interruption_then_replay(stop):
    steps = [spage("a", modified="zero", link="/budgets?page=1")]
    steps.append(reply(b"{}", 500) if stop == "error" else spage("b", modified="one"))
    wire = Wire(steps)
    old = budget_checkpoint("old")
    with make(wire, retry=NO_RETRY) as client:
        run = sync(client, checkpoint=old)
        if stop == "break":
            for _ in run:
                break
        elif stop == "close":
            next(run)
            run.close()
        else:
            _, exc = drain(run)
            assert type(exc) is errors.ServerError
        no_checkpoint(run)
        # Per #6, break only pauses a run: no checkpoint, but not finished.
        if stop != "break":
            finished(run, wire)
    sent = list(wire.requests)
    replay = Wire([spage("a", modified="new", link="/budgets?page=1"), spage("a")])
    with make(replay) as client:
        again = sync(client, checkpoint=old)
        assert [item.id for item in again] == ["a", "a"]
        assert again.checkpoint == budget_checkpoint("new")
    assert replay.requests[0].url == sent[0].url
    assert query(replay.requests[1]) == sync_query(1, since="old")


SCOPE_MISMATCHES = {
    "other-from": ("budgets", (("from", "2025-12-31"), ("to", "2026-01-31"))),
    "other-to": ("budgets", (("from", "2026-01-01"), ("to", "2026-02-01"))),
    "empty-scope": ("budgets", ()),
    "partial": ("budgets", (("from", "2026-01-01"),)),
    "extra-pair": (
        "budgets",
        (("from", "2026-01-01"), ("tags", "a"), ("to", "2026-01-31")),
    ),
    "entries-same-scope": ("entries", BUDGET_SCOPE),
    "tags": ("tags", ()),
    "accounts": ("accounts", ()),
    "categories": ("categories", ()),
}


@pytest.mark.parametrize(
    "resource,scope", SCOPE_MISMATCHES.values(), ids=list(SCOPE_MISMATCHES)
)
def test_sync_scope_mismatch_raises_before_any_request(
    resource, scope, caplog, capsys, recwarn
):
    caplog.set_level(logging.DEBUG)
    made = sdk.SyncCheckpoint(resource=resource, scope=scope, value="v")
    wire = Wire([])
    with make(wire) as client, pytest.raises(ValueError):
        sync(client, checkpoint=made)
    assert wire.requests == []
    assert_quiet(caplog, capsys, recwarn)


@pytest.mark.parametrize("resource", ["accounts", "categories", "tags", "entries"])
def test_budget_checkpoint_is_rejected_by_other_resources(resource):
    made = budget_checkpoint("v", BUDGET_SCOPE if resource == "entries" else ())
    wire = Wire([])
    with make(wire) as client, pytest.raises(ValueError):
        api = getattr(client, resource)
        if resource == "entries":
            api.sync(**DATES, checkpoint=made)
        else:
            api.sync(checkpoint=made)
    assert wire.requests == []


def test_sync_yields_tombstones_and_duplicates_unchanged():
    content = json.dumps(
        [
            {"id": "b", "deleted": True},
            {"id": "a", "deleted": 1, "name": "n"},
            {"id": "b", "deleted": 0, "from": "2013-02-30"},
        ]
    ).encode()
    wire = Wire([spage(content=content)])
    with make(wire) as client:
        run = sync(client)
        items = list(run)
    assert [(item.id, item.deleted) for item in items] == [
        ("b", True),
        ("a", True),
        ("b", False),
    ]
    assert items[0].name is None and items[0].extra == {}
    assert items[2].from_ == "2013-02-30"


def test_sync_lifecycle_after_client_close():
    wire = Wire([spage("a", "b", modified="zero", link="/budgets?page=1")])
    client = make(wire)
    run = sync(client)
    assert next(run).id == "a"
    client.close()
    assert next(run).id == "b"
    with pytest.raises(RuntimeError):
        next(run)
    no_checkpoint(run)
    assert len(wire.requests) == 1


def test_sync_is_private(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    wire = Wire(
        [
            spage(
                content=json.dumps([{"id": SECRET, "name": SECRET}]).encode(),
                modified=SECRET + "-next",
            )
        ]
    )
    with make(wire) as client:
        run = client.budgets.sync(
            from_date=datetime.date(1987, 6, 5),
            to_date=datetime.date(1987, 6, 6),
            checkpoint=budget_checkpoint(
                SECRET, (("from", "1987-06-05"), ("to", "1987-06-06"))
            ),
        )
        before = texts(run, client.budgets)
        items = list(run)
        rendered = before + texts(run, run.checkpoint, items[0], client.budgets)
    for leak in (SECRET, "1987", TOKEN):
        assert leak not in rendered
    assert_quiet(caplog, capsys, recwarn)


# Models: budgets (also inside the summary and from sync)


BUDGET_SITES = [*BUDGET_READS, "budgets.sync", "summary.get"]
# Fewer sites for the large malformed matrix; the lists share one parser path.
BUDGET_CHECK_SITES = [
    "budgets.get",
    "budgets.list",
    "budgets.iter_all",
    "budgets.sync",
    "summary.get",
]


def budget_body(site, *texts_):
    """Raw budget object texts placed where ``site`` expects them."""
    if site == "summary.get":
        return ('{"budget":' + texts_[0] + "}").encode()
    if site == "budgets.get":
        return texts_[0].encode()
    return ("[" + ",".join(texts_) + "]").encode()


def the_budget(client, site):
    items = read_any(client, site)
    assert len(items) == 1
    if site == "summary.get":
        assert type(items[0].budget) is sdk.Budget
        return items[0].budget
    return items[0]


def budget_from(site, text):
    wire = Wire([reply(budget_body(site, text))])
    with make(wire) as client:
        budget = the_budget(client, site)
    assert len(wire.requests) == 1
    return budget


FULL_BUDGET = (
    '{"id":"b1","parent":"b0","name":" Food ","modified":"2026-01-15 12:00:01.123",'
    '"type":"regular","status":"active","from":"2013-02-01","to":"2013-02-30",'
    '"limit":100,"limit_planned":-0.0,"amount":78.40,"planned":1E+2,'
    '"history_amount_median":12345678901234567890.123456789012345678901,'
    '"rollover_amount":-2.5e-3,"rollover_amount_planned":0,"percent":78.4,'
    '"delta":-21.60,'
    '"currency":{"code":"EUR","rate":1,"main_rate":0.123456789012345678901,'
    '"fixed":false,"future":{"n":0.5}},'
    '"rollover":true,"rollover_override":false,"recalculated":true,'
    '"deleted":false,"order":3,'
    '"recurrence":{"frequency":"monthly","interval":1,"start":"2013-02-01",'
    '"end":"2013-02-30","iteration":4,"byday":"MO,TU","bymonthday":"1,15",'
    '"bysetpos":"-1","future":0.5},'
    '"tags":["t2","t1","t2"],"categories":[],"accounts":["a1"],'
    '"!tags":["xt"],"!categories":["xc1","xc2"],"!accounts":[""],'
    '"problem":{"code":"no_entries","n":1.5},"median":42.50,'
    '"extra":{"k":1},"unknown":[1,0.12345678901234567890123456789]}'
)


def exact(value, text):
    expected = Decimal(text)
    assert type(value) is Decimal
    assert value.as_tuple() == expected.as_tuple()
    assert str(value) == str(expected)


@pytest.mark.parametrize("site", BUDGET_SITES)
def test_full_budget_fields(site):
    budget = budget_from(site, FULL_BUDGET)
    assert budget.id == "b1"
    assert (budget.parent, budget.name, budget.modified) == (
        "b0",
        " Food ",
        "2026-01-15 12:00:01.123",
    )
    assert (budget.type, budget.status) == ("regular", "active")
    assert (budget.from_, budget.to) == ("2013-02-01", "2013-02-30")
    assert type(budget.from_) is str and type(budget.to) is str
    for name, text in [
        ("limit", "100"),
        ("limit_planned", "-0.0"),
        ("amount", "78.40"),
        ("planned", "1E+2"),
        ("history_amount_median", "12345678901234567890.123456789012345678901"),
        ("rollover_amount", "-2.5e-3"),
        ("rollover_amount_planned", "0"),
        ("percent", "78.4"),
        ("delta", "-21.60"),
    ]:
        exact(getattr(budget, name), text)
    assert type(budget.currency) is sdk.Currency
    assert budget.currency.code == "EUR"
    exact(budget.currency.rate, "1")
    exact(budget.currency.main_rate, "0.123456789012345678901")
    assert budget.currency.fixed is False
    assert budget.currency.extra == {"future": {"n": Decimal("0.5")}}
    assert (budget.rollover, budget.rollover_override, budget.recalculated) == (
        True,
        False,
        True,
    )
    assert budget.deleted is False
    assert budget.order == 3 and type(budget.order) is int
    recurrence = budget.recurrence
    assert type(recurrence) is sdk.BudgetRecurrence
    assert (recurrence.frequency, recurrence.start, recurrence.end) == (
        "monthly",
        "2013-02-01",
        "2013-02-30",
    )
    assert (recurrence.interval, recurrence.iteration) == (1, 4)
    assert type(recurrence.interval) is int and type(recurrence.iteration) is int
    assert recurrence.extra == {
        "byday": "MO,TU",
        "bymonthday": "1,15",
        "bysetpos": "-1",
        "future": Decimal("0.5"),
    }
    assert budget.tags == ["t2", "t1", "t2"] and type(budget.tags) is list
    assert budget.categories == [] and type(budget.categories) is list
    assert budget.accounts == ["a1"]
    assert budget.exclude_tags == ["xt"]
    assert budget.exclude_categories == ["xc1", "xc2"]
    assert budget.exclude_accounts == [""]
    assert budget.extra == {
        "problem": {"code": "no_entries", "n": Decimal("1.5")},
        "median": Decimal("42.50"),
        "extra": {"k": 1},
        "unknown": [1, Decimal("0.12345678901234567890123456789")],
    }
    exact(budget.extra["median"], "42.50")
    assert type(budget.extra["unknown"][0]) is int
    assert type(budget.extra["extra"]["k"]) is int


BUDGET_NULLABLE = [
    "parent",
    "name",
    "modified",
    "type",
    "status",
    "from",
    "to",
    "limit",
    "limit_planned",
    "amount",
    "planned",
    "history_amount_median",
    "rollover_amount",
    "rollover_amount_planned",
    "percent",
    "delta",
    "currency",
    "rollover",
    "rollover_override",
    "recalculated",
    "deleted",
    "order",
    "recurrence",
    "tags",
    "categories",
    "accounts",
    "!tags",
    "!categories",
    "!accounts",
]


def attribute(key):
    if key == "from":
        return "from_"
    if key.startswith("!"):
        return "exclude_" + key[1:]
    return key


@pytest.mark.parametrize("site", BUDGET_SITES)
@pytest.mark.parametrize("style", ["missing", "null"])
def test_budget_nulls_and_missing_keys(site, style):
    obj = {"id": "x"}
    if style == "null":
        obj.update(dict.fromkeys(BUDGET_NULLABLE))
    budget = budget_from(site, json.dumps(obj))
    assert budget.id == "x"
    for key in BUDGET_NULLABLE:
        assert getattr(budget, attribute(key)) is None, key
    assert budget.extra == {}


@pytest.mark.parametrize("site", BUDGET_SITES)
@pytest.mark.parametrize("style", ["empty", "null"])
def test_partial_recurrence_parses(site, style):
    fields = ["frequency", "start", "end", "interval", "iteration"]
    nested = dict.fromkeys(fields) if style == "null" else {}
    budget = budget_from(site, json.dumps({"id": "x", "recurrence": nested}))
    assert type(budget.recurrence) is sdk.BudgetRecurrence
    for field in fields:
        assert getattr(budget.recurrence, field) is None
    assert budget.recurrence.extra == {}


@pytest.mark.parametrize("site", BUDGET_SITES)
@pytest.mark.parametrize("deleted", [True, False, 0, 1])
def test_budget_tombstones_and_legacy_deleted(site, deleted):
    budget = budget_from(site, json.dumps({"id": "x", "deleted": deleted}))
    assert budget.deleted is bool(deleted)
    assert budget.amount is None and budget.currency is None
    assert budget.extra == {}


@pytest.mark.parametrize("site", BUDGET_SITES)
def test_budget_empty_id_and_unknown_enums(site):
    obj = {
        "id": "",
        "type": "future-type",
        "status": "future-status",
        "recurrence": {"frequency": "fortnightly-future"},
        "currency": {"code": "NOT-A-CODE"},
    }
    budget = budget_from(site, json.dumps(obj))
    assert budget.id == ""
    assert (budget.type, budget.status) == ("future-type", "future-status")
    assert budget.recurrence.frequency == "fortnightly-future"
    assert budget.currency.code == "NOT-A-CODE"


OPAQUE_DATES = [
    "2013-02-30",
    "2026-13-45",
    "20260101",
    "",
    " 2026-01-01 ",
    "not a date",
    "2026-01-01T00:00:00Z",
    "２０２６-01-01",
]


@pytest.mark.parametrize(
    "site,text",
    in_depth(BUDGET_CHECK_SITES, OPAQUE_DATES, {"budgets.get"}, ["", "2013-02-30"]),
)
def test_budget_dates_are_opaque_strings(site, text):
    obj = {
        "id": "x",
        "from": text,
        "to": text,
        "recurrence": {"start": text, "end": text},
    }
    budget = budget_from(site, json.dumps(obj))
    for value in (
        budget.from_,
        budget.to,
        budget.recurrence.start,
        budget.recurrence.end,
    ):
        assert type(value) is str and value == text


AMOUNTS = [
    "0",
    "-42",
    "42",
    "-0.01",
    "1.10",
    "0.00",
    "-0.0",
    "100000000000000000000000000000",
    "-0.123456789012345678901234567890",
    "1E+2",
    "1e2",
    "-2.5e-3",
    "12345678901234567890.1234567890123456789",
]
BUDGET_MONEY = [
    "limit",
    "limit_planned",
    "amount",
    "planned",
    "history_amount_median",
    "rollover_amount",
    "rollover_amount_planned",
    "percent",
    "delta",
]


@pytest.mark.parametrize(
    "site,text",
    in_depth(BUDGET_CHECK_SITES, AMOUNTS, {"budgets.list"}, ["1.10", "-0.0"]),
)
def test_exact_budget_amounts(site, text):
    fields = ",".join(f'"{key}":{text}' for key in BUDGET_MONEY)
    obj = '{"id":"x",%s,"currency":{"code":"EUR","rate":%s,"main_rate":%s}}' % (
        fields,
        text,
        text,
    )
    budget = budget_from(site, obj)
    for key in BUDGET_MONEY:
        exact(getattr(budget, key), text)
    exact(budget.currency.rate, text)
    exact(budget.currency.main_rate, text)


INTEGER_TOKENS_BAD = ["1.0", "1e2", "1E2", "1E+2", "-0.0", "0.5", "true", '"1"']
INTEGER_TOKENS_GOOD = ["0", "-1", "100000000000000000000"]


@pytest.mark.parametrize("site", BUDGET_CHECK_SITES)
@pytest.mark.parametrize("text", INTEGER_TOKENS_GOOD)
def test_budget_integers_without_range_checks(site, text):
    obj = '{"id":"x","order":%s,"recurrence":{"interval":%s,"iteration":%s}}' % (
        (text,) * 3
    )
    budget = budget_from(site, obj)
    for value in (
        budget.order,
        budget.recurrence.interval,
        budget.recurrence.iteration,
    ):
        assert type(value) is int and value == int(text)


def nest(base, field, value):
    """Copy ``base`` with one dotted field set; nested currencies get a code."""
    obj = dict(base)
    if "." not in field:
        obj[field] = value
        return obj
    outer, inner = field.split(".", 1)
    child = {"code": "EUR"} if outer == "currency" else {}
    if outer == "budget":
        child = {"id": "b"}
    obj[outer] = nest(child, inner, value)
    return obj


STRINGS_BAD = [0, 0.0, 1, 1.5, True, False, [], {}]
OBJECTS_BAD = ["x", "", 0, 0.0, 1, 1.5, True, False, [], [{}]]
MONEY_BAD = [True, False, "1.23", "", [], {}]
INT_BAD = [True, False, 1.0, 1.5, "1", [], {}]
STRICT_BOOL_BAD = [0, 1, 0.0, "true", "1", [], {}]
ID_LIST_BAD = ["t1", "", 1, True, {}, {"a": "b"}, [1], [None], [True], [["a"]], [{}]]
CURRENCY_OBJECT_BAD = OBJECTS_BAD + [{}, {"code": None}, {"code": 1}, {"rate": 1}]

BUDGET_MALFORMED = [("id", v) for v in (None, 1, True, [], {})]
BUDGET_MALFORMED += [
    (key, value)
    for key in ("parent", "name", "modified", "type", "status", "from", "to")
    for value in STRINGS_BAD
]
BUDGET_MALFORMED += [(key, v) for key in BUDGET_MONEY for v in MONEY_BAD]
BUDGET_MALFORMED += [("currency", v) for v in CURRENCY_OBJECT_BAD]
BUDGET_MALFORMED += [
    ("currency." + key, v) for key in ("rate", "main_rate") for v in MONEY_BAD
]
BUDGET_MALFORMED += [("currency.fixed", v) for v in (0, 1, "true", [])]
BUDGET_MALFORMED += [
    (key, v)
    for key in ("rollover", "rollover_override", "recalculated")
    for v in STRICT_BOOL_BAD
]
BUDGET_MALFORMED += [("deleted", v) for v in (2, -1, 0.0, 1.0, "true", "1", [], {})]
BUDGET_MALFORMED += [("order", v) for v in INT_BAD]
BUDGET_MALFORMED += [("recurrence", v) for v in OBJECTS_BAD]
BUDGET_MALFORMED += [
    ("recurrence." + key, v)
    for key in ("frequency", "start", "end")
    for v in STRINGS_BAD
]
BUDGET_MALFORMED += [
    ("recurrence." + key, v) for key in ("interval", "iteration") for v in INT_BAD
]
BUDGET_MALFORMED += [
    (key, v)
    for key in ("tags", "categories", "accounts", "!tags", "!categories", "!accounts")
    for v in ID_LIST_BAD
]


def budget_malformed_body(site, obj):
    if site == "summary.get":
        return json.dumps({"from": "f", "budget": obj}).encode()
    if site == "budgets.get":
        return json.dumps(obj).encode()
    return json.dumps([{"id": "valid"}, obj, {"id": "after"}]).encode()


# One budget parser: every case on budgets.list, a smoke set on the other sites.
BUDGET_MALFORMED_SMOKE = [
    ("id", None),
    ("limit", "1.23"),
    ("currency", "x"),
    ("rollover", 0),
    ("recurrence.interval", 1.5),
    ("!tags", [1]),
]
assert all(case in BUDGET_MALFORMED for case in BUDGET_MALFORMED_SMOKE)
BUDGET_MALFORMED_ROWS = in_depth(
    BUDGET_CHECK_SITES, BUDGET_MALFORMED, {"budgets.list"}, BUDGET_MALFORMED_SMOKE
)


@pytest.mark.parametrize(
    "site,field,value",
    BUDGET_MALFORMED_ROWS,
    ids=[f"{s}-{f}={v!r}" for s, f, v in BUDGET_MALFORMED_ROWS],
)
def test_malformed_budget_rejects_whole_response_without_retry(site, field, value):
    obj = nest({"id": "x"}, field, value)
    wire = Wire(
        [reply(budget_malformed_body(site, obj), headers=MOD + [rel("?page=1")])]
    )
    with make(wire) as client:
        rejects(client, site)
    assert len(wire.requests) == 1


BUDGET_INTEGER_CASES = [
    (key, token)
    for key in ["order", "recurrence.interval", "recurrence.iteration"]
    for token in INTEGER_TOKENS_BAD
]


@pytest.mark.parametrize(
    "site,key,token",
    in_depth(
        BUDGET_CHECK_SITES,
        BUDGET_INTEGER_CASES,
        {"budgets.get"},
        [("order", "1.0"), ("recurrence.interval", "true")],
    ),
)
def test_budget_integers_accept_only_integer_tokens(site, token, key):
    if key == "order":
        text = '{"id":"x","order":%s}' % token
    else:
        text = '{"id":"x","recurrence":{"%s":%s}}' % (key.split(".")[1], token)
    if site in ("budgets.list", "budgets.iter_all", "budgets.sync"):
        content = budget_body(site, '{"id":"ok"}', text)
    else:
        content = budget_body(site, text)
    wire = Wire([reply(content)])
    with make(wire) as client:
        rejects(client, site)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("site", BUDGET_CHECK_SITES)
@pytest.mark.parametrize(
    "text",
    [
        '{"id":"x","amount":NaN}',
        '{"id":"x","limit":Infinity}',
        '{"id":"x","delta":-Infinity}',
        '{"id":"x","currency":{"code":"EUR","rate":NaN}}',
    ],
)
def test_budget_non_finite_numbers_rejected(site, text):
    wire = Wire([reply(budget_body(site, text))])
    with make(wire) as client:
        rejects(client, site)
    assert len(wire.requests) == 1


# Models: budget history


FULL_HISTORY = (
    '{"budget_id":"42","from":"2013-02-01","to":"2013-02-30","limit":100,'
    '"limit_planned":1.10,"amount":78.4,"planned":0,"rollover_amount":-12.50,'
    '"rollover_amount_planned":1e2,'
    '"currency":{"code":"USD","rate":1.08,"main_rate":2,"fixed":true},'
    '"future":{"n":0.5},"extra":3}'
)
HISTORY_MONEY = [
    "limit",
    "limit_planned",
    "amount",
    "planned",
    "rollover_amount",
    "rollover_amount_planned",
]


def history_items(endpoint, *texts_):
    wire = Wire([reply(("[" + ",".join(texts_) + "]").encode())])
    with make(wire) as client:
        items = read(client, endpoint)
    assert len(wire.requests) == 1
    return items


@pytest.mark.parametrize("endpoint", HISTORY)
def test_full_history_fields(endpoint):
    (history,) = history_items(endpoint, FULL_HISTORY)
    assert type(history) is sdk.BudgetHistory
    assert (history.budget_id, history.from_, history.to) == (
        "42",
        "2013-02-01",
        "2013-02-30",
    )
    for name, text in zip(HISTORY_MONEY, ["100", "1.10", "78.4", "0", "-12.50", "1e2"]):
        exact(getattr(history, name), text)
    assert type(history.currency) is sdk.Currency
    assert history.currency.code == "USD"
    exact(history.currency.rate, "1.08")
    assert history.currency.fixed is True
    assert history.extra == {"future": {"n": Decimal("0.5")}, "extra": 3}


@pytest.mark.parametrize("endpoint", HISTORY)
def test_history_has_no_required_key_and_keeps_order(endpoint):
    nulls = json.dumps(
        dict.fromkeys(["budget_id", "from", "to", "currency", *HISTORY_MONEY])
    )
    items = history_items(
        endpoint, "{}", nulls, '{"budget_id":"b"}', '{"budget_id":"a"}', "{}"
    )
    assert [item.budget_id for item in items] == [None, None, "b", "a", None]
    for item in items[:2]:
        assert (item.from_, item.to, item.currency) == (None, None, None)
        for name in HISTORY_MONEY:
            assert getattr(item, name) is None
        assert item.extra == {}


@pytest.mark.parametrize("endpoint", ["history.list", "history.iter_pages"])
@pytest.mark.parametrize("text", OPAQUE_DATES)
def test_history_dates_are_opaque_strings(endpoint, text):
    (item,) = history_items(endpoint, json.dumps({"from": text, "to": text}))
    assert type(item.from_) is str and item.from_ == text
    assert type(item.to) is str and item.to == text


@pytest.mark.parametrize("endpoint", ["history.list", "history.iter_all"])
@pytest.mark.parametrize("text", AMOUNTS)
def test_exact_history_amounts(endpoint, text):
    fields = ",".join(f'"{key}":{text}' for key in HISTORY_MONEY)
    obj = '{%s,"currency":{"code":"EUR","rate":%s,"main_rate":%s}}' % (
        fields,
        text,
        text,
    )
    (item,) = history_items(endpoint, obj)
    for key in HISTORY_MONEY:
        exact(getattr(item, key), text)
    exact(item.currency.rate, text)
    exact(item.currency.main_rate, text)


HISTORY_MALFORMED = [
    (key, v) for key in ("budget_id", "from", "to") for v in STRINGS_BAD
]
HISTORY_MALFORMED += [(key, v) for key in HISTORY_MONEY for v in MONEY_BAD]
HISTORY_MALFORMED += [("currency", v) for v in CURRENCY_OBJECT_BAD]
HISTORY_MALFORMED += [("currency.rate", v) for v in MONEY_BAD]


HISTORY_MALFORMED_SMOKE = [("budget_id", 0), ("currency", "x"), ("currency.rate", "")]
assert all(case in HISTORY_MALFORMED for case in HISTORY_MALFORMED_SMOKE)
HISTORY_MALFORMED_ROWS = in_depth(
    ["history.list", "history.list_page", "history.iter_all"],
    HISTORY_MALFORMED,
    {"history.list"},
    HISTORY_MALFORMED_SMOKE,
)


@pytest.mark.parametrize(
    "endpoint,field,value",
    HISTORY_MALFORMED_ROWS,
    ids=[f"{e}-{f}={v!r}" for e, f, v in HISTORY_MALFORMED_ROWS],
)
def test_malformed_history_rejects_whole_response(endpoint, field, value):
    obj = nest({}, field, value)
    content = json.dumps([{"budget_id": "ok"}, obj, {}]).encode()
    wire = Wire([reply(content, headers=MOD + [rel("?page=1")])])
    with make(wire) as client:
        rejects(client, endpoint)
    assert len(wire.requests) == 1


# Models: supported currencies


FULL_CURRENCIES = (
    '{"XAU":{"name":"Gold","symbol":"oz","precision":4,'
    '"modified":"2012-09-04T13:55:15Z","type":"commodity","code":"FAKE",'
    '"rate":1.50},'
    '"btc":{"type":"crypto","precision":8},'
    '"AFN":{},'
    '" x ":{"name":null,"symbol":null,"precision":null,"modified":null,"type":null},'
    '"EUR":{"type":"future-type","precision":-1}}'
)


def test_full_currency_fields_in_key_order():
    wire = Wire([reply(FULL_CURRENCIES.encode())])
    with make(wire) as client:
        items = read(client, "currencies.list")
    assert [item.code for item in items] == ["XAU", "btc", "AFN", " x ", "EUR"]
    gold = items[0]
    assert (gold.name, gold.symbol, gold.modified, gold.type) == (
        "Gold",
        "oz",
        "2012-09-04T13:55:15Z",
        "commodity",
    )
    assert gold.precision == 4 and type(gold.precision) is int
    assert gold.extra == {"code": "FAKE", "rate": Decimal("1.50")}
    exact(gold.extra["rate"], "1.50")
    assert (items[1].type, items[1].precision, items[1].extra) == ("crypto", 8, {})
    for item in items[2:4]:
        assert (item.name, item.symbol, item.precision) == (None, None, None)
        assert (item.modified, item.type, item.extra) == (None, None, {})
    assert (items[4].type, items[4].precision) == ("future-type", -1)


def test_empty_currencies_object_is_empty_list():
    wire = Wire([reply(b"{}")])
    with make(wire) as client:
        result = client.currencies.list()
    assert result == [] and type(result) is list


def test_currency_key_order_is_response_order():
    codes = ["ZWL", "AAA", "mmm", "BBB", "0"]
    content = ("{" + ",".join(f'"{c}":{{}}' for c in codes) + "}").encode()
    wire = Wire([reply(content)])
    with make(wire) as client:
        assert [item.code for item in client.currencies.list()] == codes


CURRENCY_MALFORMED = [
    (key, v) for key in ("name", "symbol", "modified", "type") for v in STRINGS_BAD
]
CURRENCY_MALFORMED += [("precision", v) for v in INT_BAD]


@pytest.mark.parametrize(
    "field,value",
    CURRENCY_MALFORMED,
    ids=[f"{f}={v!r}" for f, v in CURRENCY_MALFORMED],
)
def test_malformed_currency_rejects_whole_response(field, value):
    content = json.dumps({"AAA": {}, "BBB": {field: value}, "CCC": {}}).encode()
    wire = Wire([reply(content)])
    with make(wire) as client:
        rejects(client, "currencies.list")
    assert len(wire.requests) == 1


@pytest.mark.parametrize("token", INTEGER_TOKENS_BAD)
def test_currency_precision_accepts_only_integer_tokens(token):
    wire = Wire([reply(('{"AAA":{},"BBB":{"precision":%s}}' % token).encode())])
    with make(wire) as client:
        rejects(client, "currencies.list")
    assert len(wire.requests) == 1


@pytest.mark.parametrize("text", INTEGER_TOKENS_GOOD)
def test_currency_precision_without_range_checks(text):
    wire = Wire([reply(('{"AAA":{"precision":%s}}' % text).encode())])
    with make(wire) as client:
        (item,) = client.currencies.list()
    assert type(item.precision) is int and item.precision == int(text)


# Models: summary


FULL_SUMMARY = (
    '{"from":"2013-02-01","to":"2013-02-30",'
    '"expenses":{"sum":-1234.50,"sum_planned":0.10,"daily_median":1E+2,'
    '"all_time_avg":-0.001,"count":12,"future":1.5},'
    '"incomes":{"sum":99,"count":0},'
    '"budget":{"id":"b1","amount":78.4,"limit":100,"median":1},'
    '"left":21.60,"left_planned":-0.0,"balance":1e-2,'
    '"unknown":{"x":0.5}}'
)
SUMMARY_MONEY = ["left", "left_planned", "balance"]
TOTALS_MONEY = ["sum", "sum_planned", "daily_median", "all_time_avg"]


def summary_from(text):
    wire = Wire([reply(text.encode())])
    with make(wire) as client:
        summary = client.summary.get(**DATES)
    assert type(summary) is sdk.Summary
    assert len(wire.requests) == 1
    return summary


def test_full_summary_fields():
    summary = summary_from(FULL_SUMMARY)
    assert (summary.from_, summary.to) == ("2013-02-01", "2013-02-30")
    expenses, incomes = summary.expenses, summary.incomes
    assert type(expenses) is sdk.SummaryTotals and type(incomes) is sdk.SummaryTotals
    for name, text in zip(TOTALS_MONEY, ["-1234.50", "0.10", "1E+2", "-0.001"]):
        exact(getattr(expenses, name), text)
    assert expenses.count == 12 and type(expenses.count) is int
    assert expenses.extra == {"future": Decimal("1.5")}
    exact(incomes.sum, "99")
    assert incomes.count == 0 and type(incomes.count) is int
    assert (incomes.sum_planned, incomes.daily_median, incomes.all_time_avg) == (
        None,
        None,
        None,
    )
    assert incomes.extra == {}
    budget = summary.budget
    assert type(budget) is sdk.Budget
    assert budget.id == "b1"
    exact(budget.amount, "78.4")
    exact(budget.limit, "100")
    assert budget.extra == {"median": 1}
    for name, text in zip(SUMMARY_MONEY, ["21.60", "-0.0", "1e-2"]):
        exact(getattr(summary, name), text)
    assert summary.extra == {"unknown": {"x": Decimal("0.5")}}


@pytest.mark.parametrize("style", ["empty", "null"])
def test_summary_nulls_and_missing_keys(style):
    keys = ["from", "to", "expenses", "incomes", "budget", *SUMMARY_MONEY]
    summary = summary_from(
        "{}" if style == "empty" else json.dumps(dict.fromkeys(keys))
    )
    for key in keys:
        assert getattr(summary, attribute(key)) is None, key
    assert summary.extra == {}


@pytest.mark.parametrize("style", ["empty", "null"])
def test_partial_summary_totals_parse(style):
    keys = [*TOTALS_MONEY, "count"]
    totals = {} if style == "empty" else dict.fromkeys(keys)
    summary = summary_from(json.dumps({"expenses": totals, "incomes": totals}))
    for value in (summary.expenses, summary.incomes):
        assert type(value) is sdk.SummaryTotals
        for key in keys:
            assert getattr(value, key) is None
        assert value.extra == {}


@pytest.mark.parametrize("text", OPAQUE_DATES)
def test_summary_dates_are_opaque_strings(text):
    summary = summary_from(json.dumps({"from": text, "to": text}))
    assert type(summary.from_) is str and summary.from_ == text
    assert type(summary.to) is str and summary.to == text


@pytest.mark.parametrize("text", AMOUNTS)
def test_exact_summary_amounts(text):
    totals = "{" + ",".join(f'"{key}":{text}' for key in TOTALS_MONEY) + "}"
    top = ",".join(f'"{key}":{text}' for key in SUMMARY_MONEY)
    summary = summary_from('{%s,"expenses":%s,"incomes":%s}' % (top, totals, totals))
    for key in SUMMARY_MONEY:
        exact(getattr(summary, key), text)
    for totals_model in (summary.expenses, summary.incomes):
        for key in TOTALS_MONEY:
            exact(getattr(totals_model, key), text)


@pytest.mark.parametrize("text", INTEGER_TOKENS_GOOD)
def test_summary_counts_without_range_checks(text):
    summary = summary_from(
        '{"expenses":{"count":%s},"incomes":{"count":%s}}' % (text, text)
    )
    for value in (summary.expenses.count, summary.incomes.count):
        assert type(value) is int and value == int(text)


@pytest.mark.parametrize("token", INTEGER_TOKENS_BAD)
@pytest.mark.parametrize("key", ["expenses", "incomes"])
def test_summary_counts_accept_only_integer_tokens(token, key):
    wire = Wire([reply(('{"%s":{"count":%s}}' % (key, token)).encode())])
    with make(wire) as client:
        rejects(client, "summary.get")
    assert len(wire.requests) == 1


SUMMARY_MALFORMED = [(key, v) for key in ("from", "to") for v in STRINGS_BAD]
SUMMARY_MALFORMED += [(key, v) for key in SUMMARY_MONEY for v in MONEY_BAD]
SUMMARY_MALFORMED += [(key, v) for key in ("expenses", "incomes") for v in OBJECTS_BAD]
SUMMARY_MALFORMED += [
    (f"{outer}.{key}", v)
    for outer in ("expenses", "incomes")
    for key in TOTALS_MONEY
    for v in MONEY_BAD
]
SUMMARY_MALFORMED += [
    (f"{outer}.count", v) for outer in ("expenses", "incomes") for v in INT_BAD
]
SUMMARY_MALFORMED += [
    ("budget", v) for v in OBJECTS_BAD + [{}, {"id": None}, {"id": 1}, {"name": "x"}]
]
SUMMARY_MALFORMED += [("budget.amount", v) for v in MONEY_BAD]
SUMMARY_MALFORMED += [("budget.deleted", v) for v in (2, "true")]
SUMMARY_MALFORMED += [("budget.recurrence", "x"), ("budget.!tags", "x")]


@pytest.mark.parametrize(
    "field,value",
    SUMMARY_MALFORMED,
    ids=[f"{f}={v!r}" for f, v in SUMMARY_MALFORMED],
)
def test_malformed_summary_rejected_without_retry(field, value):
    wire = Wire([reply(json.dumps(nest({}, field, value)).encode())])
    with make(wire) as client:
        rejects(client, "summary.get")
    assert len(wire.requests) == 1


@pytest.mark.parametrize(
    "text",
    ['{"left":NaN}', '{"balance":Infinity}', '{"expenses":{"sum":-Infinity}}'],
)
def test_summary_non_finite_numbers_rejected(text):
    wire = Wire([reply(text.encode())])
    with make(wire) as client:
        rejects(client, "summary.get")
    assert len(wire.requests) == 1


# Response shapes


COMMON_BAD = [b"null", b"42", b'"secret"', b"truncated{", b"", b"true"]
SHAPES_BAD = {
    "budgets.get": COMMON_BAD + [b"[]", b'[{"id":"x"}]', b"{}", b'{"name":"x"}'],
    "summary.get": COMMON_BAD + [b"[]", b"[{}]"],
    "currencies.list": COMMON_BAD
    + [
        b"[]",
        b"[{}]",
        b'{"EUR":null}',
        b'{"EUR":1}',
        b'{"EUR":"x"}',
        b'{"EUR":[]}',
        b'{"EUR":true}',
        b'{"EUR":{},"USD":null}',
    ],
    "list": COMMON_BAD
    + [b"{}", b'{"id":"x"}', b"[null]", b"[1]", b"[[]]", b'["x"]', b"[{},null]"],
}
# The list shape check is shared: every case on budgets.list, history.list and
# budgets.sync, two on the other list methods.
SHAPE_FULL = {"budgets.get", "summary.get", "currencies.list"}
SHAPE_FULL |= {"budgets.list", "history.list", "budgets.sync"}
SHAPE_CASES = [
    (endpoint, content)
    for endpoint in [*READS, "budgets.sync"]
    for content in (
        SHAPES_BAD.get(endpoint, SHAPES_BAD["list"])
        if endpoint in SHAPE_FULL
        else [b"{}", b"[null]"]
    )
]
SHAPE_CASES += [
    (endpoint, b'[{"id":"ok"},{"name":"x"}]')
    for endpoint in [*BUDGET_LISTS, "budgets.sync"]
]


@pytest.mark.parametrize(
    "endpoint,content",
    SHAPE_CASES,
    ids=[f"{e}-{c!r}" for e, c in SHAPE_CASES],
)
def test_invalid_response_shapes(endpoint, content):
    wire = Wire([reply(content, headers=MOD + [rel("?page=1")])])
    with make(wire) as client:
        rejects(client, endpoint)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("endpoint", [*BUDGET_LISTS, *HISTORY, "budgets.sync"])
def test_empty_list_order_and_duplicates(endpoint):
    for keys in ((), ("b", "a", "b")):
        content = (
            items_body(endpoint, *keys) if endpoint != "budgets.sync" else ids(*keys)
        )
        wire = Wire([reply(content)])
        with make(wire) as client:
            assert [ident(item) for item in read_any(client, endpoint)] == list(keys)


# Errors, retries, rate limits


@pytest.mark.parametrize("endpoint", CALLS)
def test_403_raises_permission_denied_without_retry(endpoint):
    content = json.dumps(
        {
            "id": SECRET,
            "description": SECRET + "-description",
            "fields": [{"field": SECRET, "error": "e"}],
        }
    ).encode()
    headers = [("X-RateLimit-Limit", "99"), ("X-RateLimit-Remaining", "0")]
    wire = Wire([reply(content, 403, headers), reply(sample_any(endpoint))])
    with make(wire) as client:
        with pytest.raises(errors.PermissionDeniedError) as caught:
            read_any(client, endpoint)
        assert client.rate_limit == sdk.RateLimit(limit=99, remaining=0)
    error = caught.value
    assert type(error) is errors.PermissionDeniedError
    assert isinstance(error, errors.HTTPError)
    assert error.status_code == 403
    assert error.error_id == SECRET
    assert error.description == SECRET + "-description"
    assert error.fields == [{"field": SECRET, "error": "e"}]
    assert error.retry_after is None
    assert SECRET not in texts(error)
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


STATUS_CASES = [
    (201, errors.ResponseDecodeError),
    (204, errors.ResponseDecodeError),
    (302, errors.HTTPError),
    (304, errors.HTTPError),
    (400, errors.ValidationError),
    (401, errors.AuthenticationError),
    (404, errors.NotFoundError),
    (409, errors.ConflictError),
    (418, errors.HTTPError),
    (501, errors.ServerError),
]


# Issue #2's status grid: in full on budgets.list, a smoke pair elsewhere.
@pytest.mark.parametrize(
    "endpoint,status,exception",
    in_depth(CALLS, STATUS_CASES, {"budgets.list"}, [STATUS_CASES[0], STATUS_CASES[6]]),
)
def test_status_errors_without_retry(endpoint, status, exception):
    content = json.dumps({"id": SECRET, "description": SECRET}).encode()
    if status in (201, 204):
        content = sample_any(endpoint)
    headers = [
        ("X-RateLimit-Limit", "99"),
        ("X-RateLimit-Remaining", "8"),
        ("Location", "https://evil.invalid/"),
        ("ETag", '"abc"'),
    ] + MOD
    wire = Wire([reply(content, status, headers), reply(sample_any(endpoint))])
    with make(wire) as client:
        with pytest.raises(exception) as caught:
            read_any(client, endpoint)
        assert type(caught.value) is exception
        assert client.rate_limit == sdk.RateLimit(limit=99, remaining=8)
    if isinstance(caught.value, errors.HTTPError):
        assert caught.value.status_code == status
        assert caught.value.error_id == SECRET
        assert caught.value.description == SECRET
    assert SECRET not in texts(caught.value)
    assert len(wire.requests) == 1


RETRY_FAILURES = [429, 500, 502, 503, 504, httpx.ConnectError, httpx.ReadTimeout]


@pytest.mark.parametrize(
    "endpoint,failure",
    in_depth(CALLS, RETRY_FAILURES, {"budgets.list"}, [503, httpx.ConnectError]),
)
def test_retries_resend_the_same_request(endpoint, failure):
    first = (
        reply(b"{}", failure, [("Retry-After", "2"), ("X-RateLimit-Remaining", "0")])
        if isinstance(failure, int)
        else failure
    )
    headers = MOD + [("X-RateLimit-Remaining", "5")]
    wire = Wire([first, reply(sample_any(endpoint, "k"), headers=headers)])
    delays = []
    policy = sdk.RetryPolicy(
        max_retries=1,
        initial_backoff=4,
        jitter=lambda: 0.5,
        sleep=delays.append,
        clock=lambda: 0.0,
    )
    with make(wire, retry=policy) as client:
        assert [ident(item) for item in read_any(client, endpoint)] == ["k"]
        assert client.rate_limit == sdk.RateLimit(limit=None, remaining=5)
    # Retry-After 2 for responses; jitter 0.5 * initial_backoff 4 for transport.
    assert delays == [2]
    assert len(wire.requests) == 2
    assert wire.requests[0].url == wire.requests[1].url
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("endpoint", CALLS)
def test_retry_exhaustion_and_wait_budget(endpoint):
    wire = Wire([httpx.ConnectError] * 3)
    delays = []
    policy = sdk.RetryPolicy(sleep=delays.append, jitter=lambda: 0, clock=lambda: 0.0)
    with make(wire, retry=policy) as client:
        with pytest.raises(errors.ConnectionError) as caught:
            read_any(client, endpoint)
    assert len(wire.requests) == 3 and delays == [0, 0]
    assert isinstance(caught.value.transport_error, httpx.ConnectError)
    assert caught.value.__cause__ is None
    wire = Wire([reply(b"{}", 429, [("Retry-After", "5")])])
    delays = []
    policy = sdk.RetryPolicy(max_retries=3, wait_budget=4, sleep=delays.append)
    with make(wire, retry=policy) as client, pytest.raises(errors.RateLimitError):
        read_any(client, endpoint)
    assert delays == [] and len(wire.requests) == 1


# Privacy and logs


PRIVATE_BUDGET = {
    "id": SECRET + "-id",
    "parent": SECRET + "-parent",
    "name": SECRET + "-name",
    "modified": SECRET,
    "type": SECRET,
    "status": SECRET,
    "from": "1987-06-05",
    "to": "1987-06-06",
    "limit": 31415.9265,
    "amount": 31415.9265,
    "percent": 2.7182818,
    "delta": 46.0569,
    "currency": {"code": SECRET + "-cur", "rate": 2.7182818},
    "order": 31415,
    "recurrence": {"frequency": SECRET, "start": "1987-06-05", "byday": SECRET},
    "tags": [SECRET],
    "!accounts": [SECRET],
    "problem": {"x": SECRET},
    "median": 46.0569,
}
PRIVATE_HISTORY = {
    "budget_id": SECRET + "-budget",
    "from": "1987-06-05",
    "to": "1987-06-06",
    "limit": 31415.9265,
    "amount": 2.7182818,
    "currency": {"code": SECRET},
    "x": SECRET,
}
PRIVATE_SUMMARY = {
    "from": "1987-06-05",
    "to": "1987-06-06",
    "expenses": {"sum": 31415.9265, "count": 31415, "x": SECRET},
    "incomes": {"sum": 2.7182818, "all_time_avg": 46.0569},
    "budget": PRIVATE_BUDGET,
    "left": 46.0569,
    "balance": 31415.9265,
    "x": SECRET,
}
PRIVATE_CURRENCY = {
    "name": SECRET,
    "symbol": SECRET,
    "precision": 31415,
    "modified": "1987-06-05",
    "type": SECRET,
    "rate": 46.0569,
}
OLD_DATES = {
    "from_date": datetime.date(1987, 6, 5),
    "to_date": datetime.date(1987, 6, 6),
}
PRIVATE_KWARGS = {
    "budgets.get": {"id": SECRET + "-path"},
    "budgets": OLD_DATES
    | {"since": SECRET, "search": SECRET, "tags": [SECRET], "parent": SECRET},
    "history": OLD_DATES | {"budget_id": SECRET + "-path"},
    "currencies": {"currencies": [SECRET], "since": SECRET},
    "summary": OLD_DATES
    | {
        "currency": SECRET,
        "search": SECRET,
        "exclude_tags": [SECRET],
        "accounts": [SECRET],
    },
    "sync": OLD_DATES,
}
LEAKS = (SECRET, TOKEN, "31415", "9265", "2.7182818", "1987", "46.0569")


def private_kwargs(endpoint):
    resource, method = split(endpoint)
    return dict(
        PRIVATE_KWARGS.get(endpoint)
        or PRIVATE_KWARGS["sync" if method == "sync" else resource]
    )


def private_body(endpoint):
    resource, method = split(endpoint)
    if resource == "currencies":
        return json.dumps({SECRET + "-code": PRIVATE_CURRENCY}).encode()
    if resource == "summary":
        return json.dumps(PRIVATE_SUMMARY).encode()
    obj = PRIVATE_HISTORY if resource == "history" else PRIVATE_BUDGET
    return json.dumps(obj if method == "get" else [obj]).encode()


def nested_models(item):
    shown = [item]
    for name in ("currency", "recurrence", "expenses", "incomes", "budget"):
        value = getattr(item, name, None)
        if value is not None:
            shown += nested_models(value)
    return shown


@pytest.mark.parametrize("endpoint", CALLS)
def test_models_resources_and_pages_are_private(endpoint, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    method = split(endpoint)[1]
    headers = [("Toshl-Modified", SECRET + "-modified")]
    if split(endpoint)[0] == "budgets" and method != "sync":
        headers.append(rel(f"/budgets?page=1&q={SECRET}"))
    wire = Wire([reply(private_body(endpoint), headers=headers)])
    with make(wire) as client:
        resources = [
            client,
            client.budgets,
            client.budget_history,
            client.currencies,
            client.summary,
        ]
        result = call_any(client, endpoint, **private_kwargs(endpoint))
        shown = list(resources)
        if method in ("get", "list"):
            items = [result] if method == "get" else result
        elif method == "list_page":
            shown.append(result)
            items = result.items
        elif method == "sync":
            shown.append(result)
            items = list(result)
            shown.append(result.checkpoint)
            assert result.checkpoint.value == SECRET + "-modified"
        else:
            shown.append(result)
            first = next(result)
            items = first.items if method == "iter_pages" else [first]
            shown.append(first)
            result.close()
        assert len(items) == 1
        for item in items:
            shown += nested_models(item)
        rendered = texts(*shown)
    for leak in LEAKS:
        assert leak not in rendered
    assert_quiet(caplog, capsys, recwarn)


def test_constructed_models_are_private():
    money = Decimal("31415.9265")
    values = [
        sdk.Budget(
            id=SECRET,
            name=SECRET,
            from_="1987-06-05",
            limit=money,
            order=31415,
            tags=[SECRET],
            exclude_accounts=[SECRET],
            extra={"x": SECRET},
        ),
        sdk.BudgetRecurrence(frequency=SECRET, start="1987-06-05", extra={SECRET: 1}),
        sdk.BudgetHistory(budget_id=SECRET, to="1987-06-05", amount=money),
        sdk.SupportedCurrency(code=SECRET, name=SECRET, precision=31415),
        sdk.SummaryTotals(sum=money, count=31415, extra={"x": SECRET}),
        sdk.Summary(
            from_="1987-06-05",
            left=money,
            budget=sdk.Budget(id=SECRET),
            expenses=sdk.SummaryTotals(sum=money),
        ),
    ]
    rendered = texts(*values)
    for leak in (SECRET, "31415", "1987"):
        assert leak not in rendered


@pytest.mark.parametrize("endpoint", CALLS)
def test_errors_do_not_disclose_query_ids_or_payload(endpoint, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    resource = split(endpoint)[0]
    bad = {
        "budgets": [{"id": SECRET, "amount": SECRET}],
        "history": [{"budget_id": SECRET, "amount": SECRET}],
        "currencies": {SECRET: {"precision": SECRET}},
        "summary": {"from": SECRET, "left": SECRET},
    }[resource]
    if endpoint == "budgets.get":
        bad = bad[0]
    for step, exception in (
        (reply(SECRET.encode(), 400), errors.ValidationError),
        (reply(json.dumps(bad).encode()), errors.ResponseDecodeError),
        (reply(b"[" + SECRET.encode()), errors.ResponseDecodeError),
        (httpx.ConnectError, errors.ConnectionError),
        (httpx.ReadTimeout, errors.TimeoutError),
    ):
        wire = Wire([step])
        with make(wire, retry=NO_RETRY) as client:
            with pytest.raises(exception) as caught:
                read_any(client, endpoint, **private_kwargs(endpoint))
        text = texts(caught.value)
        for leak in (SECRET, TOKEN, "1987"):
            assert leak not in text
    assert_quiet(caplog, capsys, recwarn)


@pytest.mark.parametrize("endpoint", PAGED_ITERATORS)
def test_pagination_errors_do_not_disclose_ids_or_dates(endpoint):
    wire = Wire(
        [
            reply(
                items_body(endpoint, SECRET),
                headers=[rel(f"https://evil.invalid/budgets?page=1&q={SECRET}")],
            )
        ]
    )
    with make(wire) as client:
        kwargs = private_kwargs(endpoint)
        iterator = call(client, endpoint, **kwargs)
        assert "1987" not in texts(iterator) and SECRET not in texts(iterator)
        _, exc = drain(iterator)
    assert type(exc) is errors.PaginationError
    for leak in (SECRET, "1987", "evil"):
        assert leak not in texts(exc)


# Lifecycle


@pytest.mark.parametrize("endpoint", CALLS)
def test_closed_client_sends_nothing(endpoint):
    wire = Wire([])
    client = make(wire)
    client.close()
    with pytest.raises(RuntimeError):
        result = call_any(client, endpoint)
        if split(endpoint)[1] in STREAMING:
            next(result)
    assert wire.requests == []
    assert wire.closed


@pytest.mark.parametrize("endpoint", CALLS)
def test_owned_context_closes_after_error(endpoint):
    wire = Wire([reply(b"bad-json")])
    with pytest.raises(errors.ResponseDecodeError), make(wire) as client:
        read_any(client, endpoint)
    assert wire.closed
    with pytest.raises(RuntimeError):
        read_any(client, endpoint)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("endpoint", CALLS)
@pytest.mark.parametrize("timeout", [None, 9.0])
def test_injected_client_cannot_change_origin_auth_or_redirects(endpoint, timeout):
    wire = Wire(
        [
            reply(sample_any(endpoint)),
            reply(b"{}", 302, [("Location", "https://evil.invalid/")]),
        ]
    )
    with httpx.Client(
        transport=wire,
        base_url="https://evil.invalid/",
        auth=("wrong", "wrong"),
        follow_redirects=True,
        timeout=77,
        params={"leak": "1"},
    ) as outer:
        client = sdk.ToshlClient(
            token=TOKEN, http_client=outer, timeout=timeout, retry=NO_RETRY
        )
        read_any(client, endpoint)
        with pytest.raises(errors.HTTPError) as caught:
            read_any(client, endpoint)
        assert caught.value.status_code == 302
        client.close()
        assert not outer.is_closed
        with pytest.raises(RuntimeError):
            read_any(client, endpoint)
    assert len(wire.requests) == 2
    expected = None if timeout is None else dict.fromkeys(DEFAULT_TIMEOUT, 9.0)
    for request in wire.requests:
        assert request.url.host == "api.toshl.com"
        assert request.url.raw_path.split(b"?")[0] == path_of(endpoint).encode()
        assert request.headers["authorization"] == AUTH
        assert request.headers["accept"] == ACCEPT
        assert request.extensions["timeout"] == (expected or DEFAULT_TIMEOUT)
        assert "leak" not in request.url.params
        assert query(request) == default_query(endpoint)


@pytest.mark.parametrize("resource", ["budgets", "history"])
@pytest.mark.parametrize("injected", [False, True])
def test_close_mid_iteration_yields_received_items_only(resource, injected):
    endpoint = f"{resource}.iter_all"
    wire = Wire([reply(items_body(endpoint, "a", "b"), headers=[rel("?page=1")])])
    outer = httpx.Client(transport=wire) if injected else None
    client = (
        sdk.ToshlClient(token=TOKEN, http_client=outer, retry=NO_SLEEP)
        if injected
        else make(wire)
    )
    iterator = call(client, endpoint)
    assert ident(next(iterator)) == "a"
    client.close()
    assert ident(next(iterator)) == "b"
    with pytest.raises(RuntimeError):
        next(iterator)
    assert len(wire.requests) == 1
    if injected:
        assert not outer.is_closed
        outer.close()
    else:
        assert wire.closed


# Decided gaps (QA/PM rulings after the test review)


def consume(result):
    """Run a read to completion and return its items."""
    if type(result) is sdk.Page:
        return result.items
    if isinstance(result, list):
        return result
    items = list(result)
    if items and type(items[0]) is sdk.Page:
        return [item for page in items for item in page.items]
    return items


@pytest.mark.parametrize("method", LISTS)
@pytest.mark.parametrize("identifier", ["b1", "a/b 雪", "%2F"])
def test_history_budget_id_by_keyword(method, identifier):
    wire = Wire([reply(histories("h")), reply(histories("h"))])
    with make(wire) as client:
        api = getattr(client.budget_history, method)
        by_keyword = consume(api(budget_id=identifier, to_date=TO))
        by_position = consume(api(identifier, to_date=TO))
    assert [item.budget_id for item in by_keyword + by_position] == ["h", "h"]
    first, second = wire.requests
    assert first.url.raw_path == second.url.raw_path
    assert query(first) == HISTORY_QUERY
    segment = encoded_path(first)[len("/budgets/") : -len("/history")]
    assert unquote(segment) == identifier


@pytest.mark.parametrize("method", LISTS)
@pytest.mark.parametrize(
    "value,exc", [(None, TypeError), (1, TypeError), ("..", ValueError)]
)
def test_history_budget_id_keyword_is_validated(method, value, exc):
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        getattr(client.budget_history, method)(budget_id=value, to_date=TO)
    assert wire.requests == []


@pytest.mark.parametrize("endpoint", HISTORY)
def test_history_wire_names_are_from_and_to(endpoint):
    wire = Wire([reply(histories("h"))])
    with make(wire) as client:
        read(
            client,
            endpoint,
            from_date=datetime.date(2025, 3, 4),
            to_date=datetime.date(2025, 5, 6),
        )
    assert query(wire.requests[0]) == {
        "page": "0",
        "per_page": "200",
        "from": "2025-03-04",
        "to": "2025-05-06",
    }


ID_LIST_VALUES = [[], ["b", "a", "b", ""], [" x ", "\t", ""]]
ID_LIST_KEYS = ["tags", "categories", "accounts", "!tags", "!categories", "!accounts"]


@pytest.mark.parametrize(
    "site,key", in_depth(BUDGET_SITES, ID_LIST_KEYS, {"budgets.get"}, ["!tags"])
)
def test_budget_id_lists_keep_empty_strings_order_and_duplicates(site, key):
    for values in ID_LIST_VALUES:
        budget = budget_from(site, json.dumps({"id": "x", key: values}))
        got = getattr(budget, attribute(key))
        assert got == values and type(got) is list


REPRESENTATIVE_BAD = {
    "budgets": [
        {"id": 1},
        {"name": "missing-id"},
        {"id": "x", "amount": "1"},
        {"id": "x", "order": 1.0},
        {"id": "x", "rollover": 1},
        {"id": "x", "deleted": 2},
        {"id": "x", "from": 1},
        {"id": "x", "tags": [1]},
        {"id": "x", "recurrence": {"interval": True}},
        {"id": "x", "currency": {"rate": 1}},
    ],
    "history": [
        {"budget_id": 1},
        {"amount": "1"},
        {"to": 0},
        {"currency": {"rate": 1}},
        {"limit": True},
    ],
}
ELEMENT_CASES = [
    (endpoint, index)
    for endpoint in [*PAGED, "budgets.sync"]
    for index in range(len(REPRESENTATIVE_BAD[split(endpoint)[0]]))
]


@pytest.mark.parametrize("endpoint,index", ELEMENT_CASES)
def test_one_malformed_element_rejects_the_page(endpoint, index):
    resource = split(endpoint)[0]
    valid = {"budget_id": "ok"} if resource == "history" else {"id": "ok"}
    obj = REPRESENTATIVE_BAD[resource][index]
    content = json.dumps([valid, obj, valid]).encode()
    wire = Wire([reply(content, headers=MOD + [rel("?page=1")])])
    with make(wire) as client:
        rejects(client, endpoint)
    assert len(wire.requests) == 1


LATER_CASES = [
    (endpoint, index)
    for endpoint, index in ELEMENT_CASES
    if split(endpoint)[1] in STREAMING
]


@pytest.mark.parametrize("endpoint,index", LATER_CASES)
def test_malformed_later_page_yields_only_earlier_pages(endpoint, index):
    resource = split(endpoint)[0]
    obj = REPRESENTATIVE_BAD[resource][index]
    wire = Wire(
        [
            reply(items_body(endpoint, "a"), headers=MOD + [rel("?page=1")]),
            reply(json.dumps([obj]).encode()),
        ]
    )
    with make(wire) as client:
        yielded, exc = drain(call_any(client, endpoint))
    assert type(exc) is errors.ResponseDecodeError
    assert flat(endpoint, yielded) == ["a"]
    assert len(wire.requests) == 2


@pytest.mark.parametrize(
    "content",
    [
        b'{"":{}}',
        b'{"":{"name":"x"}}',
        b'{"EUR":{},"":{}}',
        b'{"":{},"USD":{}}',
    ],
)
def test_empty_currency_key_is_rejected(content):
    wire = Wire([reply(content)])
    with make(wire) as client:
        rejects(client, "currencies.list")
    assert len(wire.requests) == 1


@pytest.mark.parametrize("endpoint", [*PAGED_ITERATORS, "budgets.sync"])
def test_403_on_a_later_page_is_not_retried(endpoint):
    content = json.dumps({"id": SECRET, "description": "d"}).encode()
    wire = Wire(
        [
            reply(items_body(endpoint, "a"), headers=MOD + [rel("?page=1")]),
            reply(content, 403, [("Retry-After", "0")]),
            reply(items_body(endpoint, "b")),
        ]
    )
    with make(wire) as client:
        yielded, exc = drain(call_any(client, endpoint))
    assert type(exc) is errors.PermissionDeniedError
    assert exc.status_code == 403 and exc.error_id == SECRET
    assert flat(endpoint, yielded) == ["a"]
    assert len(wire.requests) == 2
    assert query(wire.requests[1])["page"] == "1"
    assert all(stream.closed for stream in wire.streams)


DATE_HEADER = "Wed, 21 Oct 2026 07:28:00 GMT"
DATE_EPOCH = datetime.datetime(2026, 10, 21, 7, 28, tzinfo=datetime.timezone.utc)


# The header forms are test_properties.py's Retry-After properties; the 403
# rule runs every form on budgets.get and one per endpoint elsewhere.
@pytest.mark.parametrize(
    "endpoint,header,expected",
    in_depth(
        CALLS,
        [("7", 7.0), ("0", 0.0), (DATE_HEADER, 10.0), ("soon", None)],
        {"budgets.get"},
        [("7", 7.0)],
    ),
)
def test_403_retry_after_is_parsed_without_retry(endpoint, header, expected):
    policy = sdk.RetryPolicy(
        max_retries=3, sleep=no_sleep, clock=lambda: DATE_EPOCH.timestamp() - 10
    )
    wire = Wire(
        [reply(b"{}", 403, [("Retry-After", header)]), reply(sample_any(endpoint))]
    )
    with make(wire, retry=policy) as client:
        with pytest.raises(errors.PermissionDeniedError) as caught:
            read_any(client, endpoint)
    assert caught.value.retry_after == expected
    assert len(wire.requests) == 1


SUMMARY_AMOUNTS = (
    '{"expenses":{"sum":-1234.50,"sum_planned":0.10,"daily_median":1E+2,'
    '"all_time_avg":-0.001},"incomes":{"sum":99},'
    '"budget":{"id":"b","limit":100,"amount":78.40,'
    '"currency":{"code":"EUR","rate":0.5,"main_rate":3}},'
    '"left":21.60,"left_planned":-0.0,"balance":1e-2}'
)


def summary_values(summary):
    return [
        summary.expenses.sum,
        summary.expenses.sum_planned,
        summary.expenses.daily_median,
        summary.expenses.all_time_avg,
        summary.incomes.sum,
        summary.budget.limit,
        summary.budget.amount,
        summary.left,
        summary.left_planned,
        summary.balance,
    ]


SUMMARY_TEXTS = ["-1234.50", "0.10", "1E+2", "-0.001", "99", "100", "78.40"]
SUMMARY_TEXTS += ["21.60", "-0.0", "1e-2"]


@pytest.mark.parametrize("currency", ["USD", "JPY", "xau"])
def test_summary_currency_argument_leaves_amounts_as_sent(currency):
    wire = Wire([reply(SUMMARY_AMOUNTS.encode()), reply(SUMMARY_AMOUNTS.encode())])
    with make(wire) as client:
        converted = client.summary.get(**DATES, currency=currency)
        plain = client.summary.get(**DATES)
    for value, text in zip(summary_values(converted), SUMMARY_TEXTS):
        exact(value, text)
    assert [v.as_tuple() for v in summary_values(converted)] == [
        v.as_tuple() for v in summary_values(plain)
    ]
    assert converted.budget.currency.code == "EUR"
    exact(converted.budget.currency.rate, "0.5")
    assert query(wire.requests[0]) == SUMMARY_QUERY | {"currency": currency}
    assert query(wire.requests[1]) == SUMMARY_QUERY


RATED_BUDGET = (
    '{"id":"x","limit":100,"limit_planned":50.5,"amount":78.40,"planned":-3,'
    '"history_amount_median":12.5,"rollover_amount":1.10,'
    '"rollover_amount_planned":-0.0,"percent":78.4,"delta":21.6,'
    '"currency":{"code":"USD","rate":%s,"main_rate":%s,"fixed":true}}'
)
RATED_TEXTS = ["100", "50.5", "78.40", "-3", "12.5", "1.10", "-0.0", "78.4", "21.6"]


@pytest.mark.parametrize("site", BUDGET_SITES)
@pytest.mark.parametrize(
    "rate,main_rate", [("0.5", "3"), ("1.08", "0.0001"), ("2", "1")]
)
def test_budget_rates_never_convert_amounts(site, rate, main_rate):
    budget = budget_from(site, RATED_BUDGET % (rate, main_rate))
    for name, text in zip(BUDGET_MONEY, RATED_TEXTS):
        exact(getattr(budget, name), text)
    exact(budget.currency.rate, rate)
    exact(budget.currency.main_rate, main_rate)
    assert budget.currency.code == "USD"


@pytest.mark.parametrize("endpoint", HISTORY)
def test_history_rates_never_convert_amounts(endpoint):
    text = (
        '{"limit":100,"amount":78.40,"planned":-3,"limit_planned":1.10,'
        '"rollover_amount":-0.0,"rollover_amount_planned":2,'
        '"currency":{"code":"GBP","rate":0.85,"main_rate":4}}'
    )
    (item,) = history_items(endpoint, text)
    for name, expected in zip(
        HISTORY_MONEY, ["100", "1.10", "78.40", "-3", "-0.0", "2"]
    ):
        exact(getattr(item, name), expected)
    exact(item.currency.rate, "0.85")


def test_swapped_budget_scope_is_a_mismatch():
    swapped = (("to", "2026-01-31"), ("from", "2026-01-01"))
    wire = Wire([])
    with make(wire) as client, pytest.raises(ValueError):
        made = sdk.SyncCheckpoint(resource="budgets", scope=swapped, value="v")
        client.budgets.sync(**DATES, checkpoint=made)
    text = json.dumps(
        {
            "version": 1,
            "resource": "budgets",
            "scope": [list(pair) for pair in swapped],
            "value": "v",
        }
    )
    with make(wire) as client, pytest.raises(ValueError):
        client.budgets.sync(**DATES, checkpoint=sdk.SyncCheckpoint.from_json(text))
    assert wire.requests == []
    # The sorted form of the same pairs is accepted, proving the order matters.
    ok = Wire([spage("a", modified="v2")])
    with make(ok) as client:
        run = client.budgets.sync(**DATES, checkpoint=budget_checkpoint("v"))
        assert [item.id for item in run] == ["a"]
    assert query(ok.requests[0])["since"] == "v"


@pytest.mark.parametrize("endpoint", CALLS)
def test_calls_are_quiet(endpoint, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    for step in (
        reply(sample_any(endpoint)),
        reply(b"{}", 403),
        reply(b"not json"),
        httpx.ConnectError,
    ):
        wire = Wire([step])
        with make(wire, retry=NO_RETRY) as client:
            try:
                read_any(client, endpoint)
            except errors.ToshlError:
                pass
    invalid = {
        "budgets.get": {"id": ""},
        "history": {"budget_id": ""},
        "currencies": {"types": "x"},
        "summary": {"currency": ""},
    }
    resource = split(endpoint)[0]
    kwargs = invalid.get(endpoint) or invalid.get(resource) or {"from_date": WHEN}
    wire = Wire([])
    with make(wire) as client, pytest.raises((TypeError, ValueError)):
        consume(call_any(client, endpoint, **kwargs))
    assert wire.requests == []
    assert_quiet(caplog, capsys, recwarn)
