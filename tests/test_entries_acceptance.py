"""Issue #5: typed entry reads and date filters; synthetic data, no network or sleeps."""

import base64
import collections.abc
import dataclasses
import datetime
import inspect
import json
import logging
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
    drain,
    flat,
    ids,
    in_depth,
    no_sleep,
    one_per_key,
    query,
    rel,
    sdk_logs,
    shape,
    texts,
)

LISTS = ["list", "list_page", "iter_pages", "iter_all"]
ITERATORS = ["iter_pages", "iter_all"]
READS = ["get", *LISTS]
TOKEN = "synthetic-private-token-issue5"
SECRET = "synthetic-private-marker-issue5"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ACCEPT = "application/vnd.toshl+json; version=1, application/json"
DEFAULT_TIMEOUT = {"connect": 5, "pool": 5, "read": 30, "write": 30}
FROM = datetime.date(2026, 1, 1)
TO = datetime.date(2026, 1, 31)
DATES = {"from_date": FROM, "to_date": TO}
DEFAULT_QUERY = {
    "page": "0",
    "per_page": "200",
    "from": "2026-01-01",
    "to": "2026-01-31",
}
OPTIONAL = {
    "since": None,
    "include_deleted": None,
    "type": None,
    "accounts": None,
    "categories": None,
    "tags": None,
    "locations": None,
    "exclude_categories": None,
    "exclude_tags": None,
    "exclude_locations": None,
    "repeat": None,
    "parent": None,
    "search": None,
    "expand": None,
}
SEQUENCES = {
    "accounts": "accounts",
    "categories": "categories",
    "tags": "tags",
    "locations": "locations",
    "exclude_categories": "!categories",
    "exclude_tags": "!tags",
    "exclude_locations": "!locations",
}
ENTRY_FIELDS = {
    "id",
    "amount",
    "currency",
    "date",
    "desc",
    "account",
    "category",
    "created",
    "modified",
    "tags",
    "repeat",
    "transaction",
    "split",
    "import_",
    "completed",
    "deleted",
    "extra",
}
NESTED_FIELDS = {
    "EntryTransaction": {"id", "account", "amount", "currency", "extra"},
    "EntryRepeat": {
        "id",
        "frequency",
        "type",
        "status",
        "start",
        "end",
        "interval",
        "count",
        "iteration",
        "template",
        "extra",
    },
    "EntrySplit": {"parent", "children", "extra"},
    "EntryImport": {"id", "connection", "memo", "payee", "pending", "extra"},
}
# Contract: these documented fields stay in extra with their raw values.
EXTRA_ONLY = {"location", "images", "reminders", "review", "settle", "name"}
REPEAT_EXTRA_ONLY = {
    "byday",
    "bymonthday",
    "bysetpos",
    "entries",
    "template_start",
    "template_end",
}


class Wire(httpx.MockTransport):
    """Answers scripted steps in order and records every request it receives."""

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
        status, content, headers = step
        stream = Stream(content)
        self.streams.append(stream)
        return httpx.Response(status, stream=stream, headers=headers)

    def close(self):
        self.closed = True
        super().close()


def reply(content=b"[]", status=200, headers=()):
    return status, content, list(headers)


def body(method, *objects):
    """JSON body for a read: an object for get, an array for list methods."""
    objects = objects or ({"id": "x"},)
    return json.dumps(objects[0] if method == "get" else list(objects)).encode()


def raw(method, *texts):
    """Body built from raw JSON object texts, to keep exact number spellings."""
    if method == "get":
        return texts[0].encode()
    return ("[" + ",".join(texts) + "]").encode()


NO_SLEEP = sdk.RetryPolicy(sleep=no_sleep)


def make(wire, **kwargs):
    kwargs.setdefault("retry", NO_SLEEP)
    return sdk.ToshlClient(token=TOKEN, transport=wire, **kwargs)


def call(client, method, **kwargs):
    """Call an entries method; list methods get both date bounds by default."""
    api = client.entries
    if method == "get":
        return api.get(kwargs.pop("id", "x"), **kwargs)
    return getattr(api, method)(**{**DATES, **kwargs})


def read(client, method, **kwargs):
    """Entries returned by a read, checking the container type per method."""
    result = call(client, method, **kwargs)
    if method == "get":
        assert type(result) is sdk.Entry
        return [result]
    if method == "list":
        assert type(result) is list
        return result
    if method == "list_page":
        assert type(result) is sdk.Page
        assert type(result.items) is list
        return result.items
    assert isinstance(result, collections.abc.Iterator)
    if method == "iter_pages":
        pages = list(result)
        assert all(type(page) is sdk.Page for page in pages)
        return [item for page in pages for item in page.items]
    return list(result)


def one(client, method, **kwargs):
    entries = read(client, method, **kwargs)
    assert len(entries) == 1
    assert type(entries[0]) is sdk.Entry
    return entries[0]


def assert_on_origin(wire, path="/entries", timeout=None):
    for request in wire.requests:
        assert request.method == "GET"
        assert request.url.scheme == "https"
        assert request.url.host == "api.toshl.com"
        assert request.url.port is None
        assert request.url.raw_path.split(b"?")[0] == path.encode()
        assert request.headers["authorization"] == AUTH
        assert request.headers["accept"] == ACCEPT
        assert request.extensions["timeout"] == (timeout or DEFAULT_TIMEOUT)


def rejects(client, method, exception=errors.ResponseDecodeError, **kwargs):
    """Assert a read raises; iterators must yield nothing before raising."""
    if method in ITERATORS:
        yielded, exc = drain(call(client, method, **kwargs))
        assert yielded == []
        assert type(exc) is exception
        return exc
    with pytest.raises(exception) as caught:
        call(client, method, **kwargs)
    assert type(caught.value) is exception
    return caught.value


# Public API shape


@pytest.mark.parametrize("name", ["Entry", *NESTED_FIELDS])
def test_model_exports_are_keyword_dataclasses(name):
    model = getattr(sdk, name)
    assert isinstance(model, type)
    assert dataclasses.is_dataclass(model)
    names = {field.name for field in dataclasses.fields(model)}
    if name == "Entry":
        assert ENTRY_FIELDS <= names
        assert not names & (EXTRA_ONLY | {"import", "type", "ids"})
        instance = model(id="x")
        assert not hasattr(instance, "name")
    else:
        assert NESTED_FIELDS[name] <= names
        instance = model()
        if name == "EntryRepeat":
            assert not names & REPEAT_EXTRA_ONLY
    for field in dataclasses.fields(model):
        if field.name not in ("id", "extra") or (
            field.name == "id" and name != "Entry"
        ):
            assert getattr(instance, field.name) is None, field.name
    other = model(id="y") if name == "Entry" else model()
    assert type(instance.extra) is dict and instance.extra == {}
    assert instance.extra is not other.extra
    instance.extra["k"] = 1
    assert other.extra == {}
    assert (model(id="z") if name == "Entry" else model()).extra == {}


def test_entry_requires_id():
    with pytest.raises(TypeError):
        sdk.Entry()
    with pytest.raises(TypeError):
        sdk.Entry(desc="x")


def test_models_construct_by_keyword_and_reuse_currency():
    currency = sdk.Currency(code="EUR")
    transaction = sdk.EntryTransaction(
        id="t", account="a", amount=Decimal("1.5"), currency=currency, extra={}
    )
    repeat = sdk.EntryRepeat(
        id="r",
        frequency="monthly",
        type="automatic",
        status="active",
        start=datetime.date(2026, 1, 1),
        end=datetime.date(2026, 2, 1),
        interval=1,
        count=2,
        iteration=0,
        template=True,
        extra={},
    )
    split = sdk.EntrySplit(parent="p", children=["c"], extra={})
    imported = sdk.EntryImport(
        id="i", connection="c", memo="m", payee="p", pending=False, extra={}
    )
    entry = sdk.Entry(
        id="e",
        amount=Decimal("-1"),
        currency=currency,
        date=datetime.date(2026, 1, 2),
        desc="d",
        account="a",
        category="c",
        created="c",
        modified="m",
        tags=["t"],
        repeat=repeat,
        transaction=transaction,
        split=split,
        import_=imported,
        completed=True,
        deleted=False,
        extra={"k": 1},
    )
    assert entry.import_ is imported and entry.transaction is transaction
    assert entry.repeat is repeat and entry.split is split
    assert entry.currency is currency and entry.extra == {"k": 1}


def test_signatures_and_defaults():
    keyword = inspect.Parameter.KEYWORD_ONLY
    required = inspect.Parameter.empty
    expected = {
        "page": (keyword, 0),
        "per_page": (keyword, 200),
        "from_date": (keyword, required),
        "to_date": (keyword, required),
        **{name: (keyword, None) for name in OPTIONAL},
    }
    with make(Wire([])) as client:
        api = client.entries
        for method in ("list", "list_page"):
            assert shape(getattr(api, method)) == expected
        for method in ITERATORS:
            assert shape(getattr(api, method)) == dict(
                expected, max_pages=(keyword, 10_000)
            )
            parameter = inspect.signature(getattr(api, method)).parameters
            assert type(parameter["max_pages"].default) is int
        get = list(inspect.signature(api.get).parameters.values())
        assert [p.name for p in get] == ["id"]
        assert get[0].kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
        assert type(shape(api.list)["page"][1]) is int
        assert type(shape(api.list)["per_page"][1]) is int


@pytest.mark.parametrize("method", LISTS)
@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"from_date": FROM},
        {"to_date": TO},
        {**DATES, "ids": ["a"]},
        {**DATES, "from": "2026-01-01"},
        {**DATES, "to": "2026-01-31"},
        {**DATES, "bogus": 1},
        {**DATES, "exclude_accounts": ["a"]},
    ],
    ids=lambda kwargs: ",".join(kwargs) or "none",
)
def test_missing_dates_and_unknown_keywords_rejected(method, kwargs):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            getattr(client.entries, method)(**kwargs)
        with pytest.raises(TypeError):
            getattr(client.entries, method)(FROM, TO)
        if method == "list_page":
            with pytest.raises(TypeError):
                client.entries.list_page(**DATES, max_pages=1)
    assert wire.requests == []


# Wire query


@pytest.mark.parametrize("method", LISTS)
def test_defaults_wire_and_types(method):
    wire = Wire([reply(ids("a"), headers=[rel("/entries?page=1")])])
    with make(wire) as client:
        result = call(client, method)
        if method == "list":
            assert type(result) is list
            items = result
        elif method == "list_page":
            assert type(result) is sdk.Page
            assert result.page == 0 and result.next_page == 1
            items = result.items
        else:
            assert isinstance(result, collections.abc.Iterator)
            assert wire.requests == []
            first = next(result)
            items = first.items if method == "iter_pages" else [first]
            result.close()
        assert [type(item) for item in items] == [sdk.Entry]
        assert items[0].id == "a"
    assert len(wire.requests) == 1
    assert query(wire.requests[0]) == DEFAULT_QUERY
    assert_on_origin(wire)
    assert wire.closed


FULL = {
    "page": 3,
    "per_page": 500,
    "since": " opaque 2026-01-01T00:00:00Z +&?雪 ",
    "include_deleted": False,
    "type": "transaction",
    "accounts": (" a2 ", "a1", "a1"),
    "categories": ["c2", "c1", "c2"],
    "tags": ["t&1", "t=2", "雪"],
    "locations": ["l1"],
    "exclude_categories": ["xc1", "xc1"],
    "exclude_tags": ("xt2", " xt1"),
    "exclude_locations": ["xl1", "xl!2"],
    "repeat": " r1 ",
    "parent": "p/1?#",
    "search": " +&?雪 ",
    "expand": True,
}
FULL_QUERY = {
    "page": "3",
    "per_page": "500",
    "from": "2026-01-01",
    "to": "2026-01-31",
    "since": FULL["since"],
    "include_deleted": "false",
    "type": "transaction",
    "accounts": " a2 ,a1,a1",
    "categories": "c2,c1,c2",
    "tags": "t&1,t=2,雪",
    "locations": "l1",
    "!categories": "xc1,xc1",
    "!tags": "xt2, xt1",
    "!locations": "xl1,xl!2",
    "repeat": " r1 ",
    "parent": "p/1?#",
    "search": " +&?雪 ",
    "expand": "true",
}


@pytest.mark.parametrize("method", LISTS)
def test_full_query_encoding(method):
    wire = Wire([reply()])
    with make(wire) as client:
        assert read(client, method, **FULL) == []
    assert len(wire.requests) == 1
    assert query(wire.requests[0]) == FULL_QUERY
    assert_on_origin(wire)


@pytest.mark.parametrize("method", LISTS)
@pytest.mark.parametrize(
    "kwargs,expected",
    [
        ({"include_deleted": True}, {"include_deleted": "true"}),
        ({"expand": False}, {"expand": "false"}),
        ({"search": ""}, {"search": ""}),
        ({"type": "expense"}, {"type": "expense"}),
        ({"type": "income"}, {"type": "income"}),
        ({"type": "transaction"}, {"type": "transaction"}),
        ({"per_page": 10, "page": 0}, {"per_page": "10"}),
        ({"since": "1"}, {"since": "1"}),
        ({"repeat": "r", "parent": "p"}, {"repeat": "r", "parent": "p"}),
    ]
    + [({key: ["v"]}, {wire: "v"}) for key, wire in SEQUENCES.items()],
    ids=lambda value: ",".join(f"{k}={v!r}" for k, v in value.items()),
)
def test_single_filters(method, kwargs, expected):
    wire = Wire([reply()])
    with make(wire) as client:
        read(client, method, **kwargs)
    assert query(wire.requests[0]) == {**DEFAULT_QUERY, **expected}


@pytest.mark.parametrize("method", LISTS)
def test_none_values_are_omitted(method):
    wire = Wire([reply()])
    with make(wire) as client:
        read(client, method, **OPTIONAL)
    assert query(wire.requests[0]) == DEFAULT_QUERY


@pytest.mark.parametrize("method", LISTS)
@pytest.mark.parametrize(
    "start,end,wire_from,wire_to",
    [
        (FROM, FROM, "2026-01-01", "2026-01-01"),
        (
            datetime.date(1, 1, 1),
            datetime.date(9999, 12, 31),
            "0001-01-01",
            "9999-12-31",
        ),
        (
            datetime.date(2024, 2, 29),
            datetime.date(2024, 3, 1),
            "2024-02-29",
            "2024-03-01",
        ),
        (LocalDate(2026, 1, 2), LocalDate(2026, 1, 3), "2026-01-02", "2026-01-03"),
        (LocalDate(2026, 1, 2), datetime.date(2026, 1, 2), "2026-01-02", "2026-01-02"),
    ],
)
def test_date_bounds_wire(method, start, end, wire_from, wire_to):
    wire = Wire([reply()])
    with make(wire) as client:
        read(client, method, from_date=start, to_date=end)
    params = query(wire.requests[0])
    assert params["from"] == wire_from
    assert params["to"] == wire_to


# Validation at call time


WHEN = datetime.datetime(2026, 1, 1)
WHEN_UTC = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
BAD_DATES = [
    (key, value, TypeError)
    for key in ("from_date", "to_date")
    for value in (
        WHEN if key == "from_date" else datetime.datetime(2026, 1, 31),
        WHEN_UTC if key == "from_date" else datetime.datetime(2026, 1, 31, 23),
        "2026-01-01",
        b"2026-01-01",
        20260101,
        None,
        True,
        datetime.time(0, 0),
        (2026, 1, 1),
        LocalDateTime(2026, 1, 1),
    )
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
        ((value for value in ["a"]), TypeError),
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


BAD_ARGS = list(BAD_DATES)
BAD_ARGS += [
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
]
BAD_ARGS += [("per_page", 9, ValueError), ("per_page", 501, ValueError)]
BAD_ARGS += [
    ("since", value, exc)
    for value, exc in [
        (1, TypeError),
        (False, TypeError),
        (FROM, TypeError),
        ("", ValueError),
        (" \t\n", ValueError),
    ]
]
BAD_ARGS += [("include_deleted", v, TypeError) for v in (0, 1, "true", [], {})]
BAD_ARGS += [("expand", v, TypeError) for v in (0, 1, "true", "false", [], {})]
BAD_ARGS += [
    ("type", value, exc)
    for value, exc in [
        (1, TypeError),
        (True, TypeError),
        ("Expense", ValueError),
        ("EXPENSE", ValueError),
        (" expense", ValueError),
        ("transfer", ValueError),
        ("", ValueError),
        ("future", ValueError),
    ]
]
BAD_ARGS += [
    (key, value, exc)
    for key in ("repeat", "parent")
    for value, exc in [
        (1, TypeError),
        (True, TypeError),
        (["r"], TypeError),
        ("", ValueError),
        (" \t", ValueError),
    ]
]
BAD_ARGS += [("search", v, TypeError) for v in (1, False, [], b"x")]
# One sequence validator serves all seven keys: every case on accounts, a
# smoke set on the other six.
SEQUENCE_SMOKE = [("x", TypeError), ([1], TypeError), (["a,b"], ValueError)]
BAD_ARGS += [
    (key, v, e)
    for key in SEQUENCES
    for v, e in (sequence_bad() if key == "accounts" else SEQUENCE_SMOKE)
]


# Validation is shared by the list methods: every case on list, one per key on
# the others (eager validation in the iterators stays checked for every key).
BAD_ARG_ROWS = in_depth(LISTS, BAD_ARGS, {"list"}, one_per_key(BAD_ARGS))


@pytest.mark.parametrize(
    "method,key,value,exc",
    BAD_ARG_ROWS,
    ids=[safe_id(f"{m}-{k}-{v!r}") for m, k, v, _ in BAD_ARG_ROWS],
)
def test_invalid_arguments_rejected_at_call_time(method, key, value, exc):
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        call(client, method, **{key: value})
    assert wire.requests == []


@pytest.mark.parametrize("method", ITERATORS)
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
def test_max_pages_validated_at_call_time(method, value, exc):
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        call(client, method, max_pages=value)
    assert wire.requests == []


NUMBERS = ("31415926", "27182818")
FIXED_MESSAGE_CASES = {
    "order": (
        {"from_date": datetime.date(1987, 6, 5), "to_date": datetime.date(1987, 6, 4)},
        {"from_date": datetime.date(1999, 9, 8), "to_date": datetime.date(1999, 9, 7)},
        ("1987", "1999"),
    ),
    "datetime": (
        {"from_date": datetime.datetime(1987, 6, 5, 4, 3)},
        {"from_date": datetime.datetime(1999, 9, 8, 7, 6)},
        ("1987", "1999"),
    ),
    "string-date": (
        {"to_date": SECRET + "a"},
        {"to_date": SECRET + "b"},
        (SECRET,),
    ),
    "sequence-comma": (
        {"exclude_tags": [SECRET + ",a"]},
        {"exclude_tags": [SECRET + ",b"]},
        (SECRET,),
    ),
    "sequence-type": (
        {"accounts": SECRET + "a"},
        {"accounts": SECRET + "b"},
        (SECRET,),
    ),
    "enum": ({"type": SECRET + "a"}, {"type": SECRET + "b"}, (SECRET,)),
    "since-type": ({"since": 31415926}, {"since": 27182818}, ("31415926", "27182818")),
    "since-blank": ({"since": " "}, {"since": "\t\n"}, ()),
    "repeat-type": ({"repeat": 31415926}, {"repeat": 27182818}, NUMBERS),
    "repeat-blank": ({"repeat": " "}, {"repeat": "\t\t"}, ()),
    "parent-type": ({"parent": 31415926}, {"parent": 27182818}, NUMBERS),
    "parent-blank": ({"parent": " "}, {"parent": "\t\t"}, ()),
    "page-range": ({"page": -31415926}, {"page": -27182818}, NUMBERS),
    "page-type": ({"page": 31415926.5}, {"page": 27182818.5}, NUMBERS),
    "per-page-range": ({"per_page": 31415926}, {"per_page": 27182818}, NUMBERS),
    "per-page-type": ({"per_page": "31415926"}, {"per_page": "27182818"}, NUMBERS),
    "expand-type": ({"expand": 31415926}, {"expand": 27182818}, NUMBERS),
    "include-deleted-type": (
        {"include_deleted": 31415926},
        {"include_deleted": 27182818},
        NUMBERS,
    ),
    "sequence-blank": (
        {"locations": [SECRET + "a", " "]},
        {"locations": [SECRET + "b", "\t"]},
        (SECRET,),
    ),
}


# Messages come from the shared validator: every case on list, two elsewhere.
@pytest.mark.parametrize(
    "method,case",
    in_depth(LISTS, sorted(FIXED_MESSAGE_CASES), {"list"}, ["order", "sequence-comma"]),
)
def test_validation_messages_are_fixed_text(case, method, caplog):
    caplog.set_level(logging.DEBUG)
    first, second, leaks = FIXED_MESSAGE_CASES[case]
    rendered = []
    for kwargs in (first, second):
        wire = Wire([])
        with make(wire) as client, pytest.raises((TypeError, ValueError)) as caught:
            call(client, method, **kwargs)
        assert wire.requests == []
        text = str(caught.value) + repr(caught.value)
        for leak in leaks:
            assert leak not in text
        rendered.append((type(caught.value), str(caught.value)))
    assert rendered[0] == rendered[1]
    assert sdk_logs(caplog) == []


# Single page and pagination


@pytest.mark.parametrize("method", ["list", "list_page"])
def test_single_page_reads_never_follow_links(method):
    headers = [
        rel("/entries?page=1"),
        rel("/entries?page=9", "last"),
        ("X-RateLimit-Limit", "100"),
        ("X-RateLimit-Remaining", "99"),
        ("Toshl-Modified", "2026-01-01 00:00:00.000"),
    ]
    wire = Wire([reply(ids("b", "a", "b"), headers=headers)])
    with make(wire) as client:
        result = call(client, method)
        items = result if method == "list" else result.items
        assert [item.id for item in items] == ["b", "a", "b"]
        if method == "list_page":
            assert (result.page, result.next_page, result.last_page) == (0, 1, 9)
            assert result.rate_limit == sdk.RateLimit(limit=100, remaining=99)
            assert result.toshl_modified == "2026-01-01 00:00:00.000"
        assert client.rate_limit == sdk.RateLimit(limit=100, remaining=99)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("method", ITERATORS)
def test_every_followed_page_keeps_the_full_query(method):
    reference = Wire([reply()])
    with make(reference) as client:
        client.entries.list(**DATES, **FULL)
    effective = reference.requests[0].url.params.multi_items()
    keys = [key for key, _ in effective]
    assert {"from", "to", "!categories", "!tags", "!locations"} <= set(keys)
    overrides = "&".join(f"{key}=1999-01-01" for key in keys if key != "page")
    wire = Wire(
        [
            reply(ids("a", "b"), headers=[rel(f"/entries?{overrides}&page=4&c=1")]),
            reply(ids(), headers=[rel("?page=5")]),
            reply(ids("c"), headers=[rel("https://api.toshl.com/entries?page=6")]),
            reply(ids("c", "d"), headers=[rel("entries?page=7&z=2", "first")]),
        ]
    )
    with make(wire) as client:
        yielded = list(call(client, method, **FULL))
    assert flat(method, yielded) == ["a", "b", "c", "c", "d"]
    if method == "iter_pages":
        assert [page.page for page in yielded] == [3, 4, 5, 6]

    def replaced(page):
        return [(k, str(page) if k == "page" else v) for k, v in effective]

    queries = [request.url.params.multi_items() for request in wire.requests]
    assert queries == [
        effective,
        replaced(4) + [("c", "1")],
        replaced(5),
        replaced(6),
    ]
    for request in wire.requests:
        params = query(request)
        assert {k: v for k, v in params.items() if k not in ("page", "c")} == {
            k: v for k, v in FULL_QUERY.items() if k != "page"
        }
    assert_on_origin(wire)


@pytest.mark.parametrize("method", ITERATORS)
def test_default_query_survives_pagination(method):
    wire = Wire([reply(ids("a"), headers=[rel("?page=1")]), reply(ids("b"))])
    with make(wire) as client:
        assert flat(method, list(call(client, method))) == ["a", "b"]
    assert [query(r) for r in wire.requests] == [
        DEFAULT_QUERY,
        dict(DEFAULT_QUERY, page="1"),
    ]


def test_iter_all_is_lazy_and_stops_early():
    wire = Wire([reply(ids("a", "b"), headers=[rel("?page=1")]), reply(ids("c"))])
    with make(wire) as client:
        iterator = client.entries.iter_all(**DATES)
        assert wire.requests == []
        assert next(iterator).id == "a"
        assert next(iterator).id == "b"
        assert len(wire.requests) == 1
        assert next(iterator).id == "c"
        assert len(wire.requests) == 2
        with pytest.raises(StopIteration):
            next(iterator)
        again = client.entries.iter_pages(**DATES)
        assert len(wire.requests) == 2
        again.close()
    assert len(wire.requests) == 2


@pytest.mark.parametrize("method", ITERATORS)
@pytest.mark.parametrize("stop", ["break", "close"])
def test_early_termination_sends_nothing_more(method, stop):
    wire = Wire([reply(ids("a", "b"), headers=[rel("?page=1")])])
    with make(wire) as client:
        iterator = call(client, method)
        if stop == "break":
            for _ in iterator:
                break
        else:
            next(iterator)
            iterator.close()
    assert len(wire.requests) == 1


@pytest.mark.parametrize("method", ITERATORS)
def test_each_page_retries_independently_with_same_query(method):
    sleeps = []
    policy = sdk.RetryPolicy(
        max_retries=1,
        wait_budget=1,
        sleep=sleeps.append,
        clock=lambda: 0.0,
        jitter=lambda: 0.0,
    )
    wire = Wire(
        [
            reply(b"{}", 503, [("Retry-After", "1")]),
            reply(ids("a"), headers=[rel("?page=1"), ("X-RateLimit-Remaining", "9")]),
            reply(b"{}", 429, [("Retry-After", "1")]),
            reply(ids("b"), headers=[("X-RateLimit-Remaining", "7")]),
        ]
    )
    with make(wire, retry=policy) as client:
        yielded = list(call(client, method, **FULL))
        assert client.rate_limit == sdk.RateLimit(limit=None, remaining=7)
    assert flat(method, yielded) == ["a", "b"]
    assert sleeps == [1, 1]
    first, retried, second, second_retried = (
        r.url.params.multi_items() for r in wire.requests
    )
    assert first == retried and second == second_retried
    assert dict(second) == dict(FULL_QUERY, page="1")


@pytest.mark.parametrize("method", ITERATORS)
def test_mid_iteration_failures_propagate_without_decode_retry(method):
    bad = json.dumps([{"id": "ok"}, {"id": "bad", "date": "20260101"}]).encode()
    wire = Wire([reply(ids("a"), headers=[rel("?page=1")]), reply(bad)])
    with make(wire) as client:
        yielded, exc = drain(call(client, method))
    assert type(exc) is errors.ResponseDecodeError
    assert flat(method, yielded) == ["a"]
    assert len(wire.requests) == 2


@pytest.mark.parametrize("method", ITERATORS)
def test_mid_iteration_http_error_propagates(method):
    wire = Wire([reply(ids("a"), headers=[rel("?page=1")]), reply(b"{}", 404)])
    with make(wire) as client:
        yielded, exc = drain(call(client, method))
    assert type(exc) is errors.NotFoundError
    assert flat(method, yielded) == ["a"]
    assert len(wire.requests) == 2


@pytest.mark.parametrize("method", ITERATORS)
@pytest.mark.parametrize(
    "keys",
    [
        ("%21tags",),
        ("%21categories", "%21locations"),
        ("%66rom", "%74o"),
        ("%21tags", "%21categories", "%21locations", "from", "to"),
    ],
)
def test_percent_encoded_link_keys_are_effective_keys(method, keys):
    link_query = "&".join(f"{key}=evil" for key in keys)
    wire = Wire(
        [
            reply(ids("a"), headers=[rel(f"/entries?page=1&{link_query}&new=1")]),
            reply(ids("b")),
        ]
    )
    with make(wire) as client:
        yielded = list(call(client, method, **FULL))
    assert flat(method, yielded) == ["a", "b"]
    first, second = (r.url.params.multi_items() for r in wire.requests)
    assert second == [(k, "1" if k == "page" else v) for k, v in first] + [("new", "1")]
    assert "evil" not in str(wire.requests[1].url)


@pytest.mark.parametrize("method", ITERATORS)
def test_repeat_detection_uses_every_requested_page(method):
    wire = Wire(
        [
            reply(ids("p0"), headers=[rel("?page=1")]),
            reply(ids("p1"), headers=[rel("?page=2")]),
            reply(ids("p2"), headers=[rel("?page=1")]),
        ]
    )
    with make(wire) as client:
        yielded, exc = drain(call(client, method))
    assert type(exc) is errors.PaginationError
    assert exc.reason == "repeated"
    assert flat(method, yielded) in (["p0", "p1"], ["p0", "p1", "p2"])
    assert [r.url.params["page"] for r in wire.requests] == ["0", "1", "2"]


# The full issue #4 hostile target set, applied to /entries.
UNSAFE = {
    "foreign-host": "https://evil.invalid/entries?page=1",
    "host-suffix": "https://api.toshl.com.evil.invalid/entries?page=1",
    "host-trailing-dot": "https://api.toshl.com./entries?page=1",
    "subdomain": "https://x.api.toshl.com/entries?page=1",
    "ip-host": "https://127.0.0.1/entries?page=1",
    "http": "http://api.toshl.com/entries?page=1",
    "other-scheme": "ftp://api.toshl.com/entries?page=1",
    "port": "https://api.toshl.com:8443/entries?page=1",
    "port-80": "https://api.toshl.com:80/entries?page=1",
    "userinfo": "https://user:pass@api.toshl.com/entries?page=1",
    "user-only": "https://user@api.toshl.com/entries?page=1",
    "userinfo-foreign": "https://api.toshl.com@evil.invalid/entries?page=1",
    "protocol-relative": "//evil.invalid/entries?page=1",
    "other-resource": "/tags?page=1",
    "sibling-relative": "tags?page=1",
    "sub-path": "/entries/x?page=1",
    "trailing-slash": "/entries/?page=1",
    "percent-encoded-path": "/%65ntries?page=1",
    "encoded-slash": "/entries%2F?page=1",
    "path-case": "/ENTRIES?page=1",
    "fragment": "/entries?page=1#frag",
}
SUSPICIOUS = {
    "space": "/entries?page=1&q=a b",
    "leading-space": " /entries?page=1",
    "tab": "/entries?page=1&q=\t",
    "control": "/entries?page=1&q=\x01",
    "backslash-path": "/entries\\?page=1",
    "backslash-host": "https:\\\\evil.invalid\\entries?page=1",
    "backslash-userinfo": "https://evil.invalid\\@api.toshl.com/entries?page=1",
}
BAD_PAGE = {
    "missing": "/entries?per_page=10",
    "no-query": "/entries",
    "empty": "/entries?page=",
    "letters": "/entries?page=one",
    "negative": "/entries?page=-1",
    "plus": "/entries?page=+1",
    "decimal": "/entries?page=1.0",
    "hex": "/entries?page=0x1",
    "non-ascii-digit": "/entries?page=%D9%A1",
    "two-equal": "/entries?page=1&page=1",
    "two-different": "/entries?page=1&page=2",
}
# Issue #4 maps these to no single reason; a stateful reason would be wrong.
LINK_DEFECT = {"malformed", "unsafe"}
INVALID_NEXT = (
    [(name, [rel(target)], {"unsafe"}) for name, target in UNSAFE.items()]
    + [(name, [rel(target)], LINK_DEFECT) for name, target in SUSPICIOUS.items()]
    + [(name, [rel(target)], LINK_DEFECT) for name, target in BAD_PAGE.items()]
    + [
        ("dup-key", [rel("/entries?page=1&cursor=a&cursor=b")], {"malformed"}),
        ("dup-effective-key", [rel("/entries?page=1&to=a&to=b")], {"malformed"}),
        (
            "distinct-next-pages",
            [rel("/entries?page=1"), rel("/entries?page=2")],
            LINK_DEFECT,
        ),
        (
            "distinct-next-query",
            [rel("/entries?page=1"), rel("/entries?page=1&cursor=x")],
            LINK_DEFECT,
        ),
        (
            "distinct-next-one-field",
            [("Link", '</entries?page=1>; rel="next", </entries?page=2>; rel=next')],
            LINK_DEFECT,
        ),
    ]
)


# The full set runs in issue #4 (tags) and test_properties.py. Here: one target
# per defect group plus every /entries path and query-key case.
ENTRY_NEXT_KEPT = {
    "foreign-host",
    "protocol-relative",
    "userinfo-foreign",
    "other-resource",
    "sibling-relative",
    "sub-path",
    "trailing-slash",
    "percent-encoded-path",
    "encoded-slash",
    "path-case",
    "backslash-userinfo",
    "letters",
    "two-different",
    "dup-key",
    "dup-effective-key",
    "distinct-next-pages",
}
INVALID_NEXT = [case for case in INVALID_NEXT if case[0] in ENTRY_NEXT_KEPT]


@pytest.mark.parametrize(
    "name,links,reasons", INVALID_NEXT, ids=[n for n, _, _ in INVALID_NEXT]
)
@pytest.mark.parametrize("method", ITERATORS)
@pytest.mark.parametrize("depth", [0, 1])
def test_hostile_next_is_never_requested(name, links, reasons, method, depth):
    # The first page links to page 5, so pages 1 and 2 stay unvisited.
    steps = [reply(ids("a"), headers=[rel("/entries?page=5")])] if depth else []
    steps.append(reply(ids("b"), headers=links))
    wire = Wire(steps)
    with make(wire) as client:
        yielded, exc = drain(call(client, method))
    assert type(exc) is errors.PaginationError
    assert exc.reason in reasons
    before = ["a"] if depth else []
    assert flat(method, yielded) in (before, before + ["b"])
    assert len(wire.requests) == depth + 1
    assert_on_origin(wire)


SINGLE_NEXT_INVALID = [
    (name, links) for name, links, _ in INVALID_NEXT if not name.startswith("dist")
]
SINGLE_NEXT_INVALID = [
    item for item in SINGLE_NEXT_INVALID if not item[0].startswith("dup")
]


@pytest.mark.parametrize(
    "name,links", SINGLE_NEXT_INVALID, ids=[n for n, _ in SINGLE_NEXT_INVALID]
)
def test_hostile_next_is_none_in_list_page(name, links):
    wire = Wire([reply(ids("a"), headers=links)])
    with make(wire) as client:
        page = client.entries.list_page(**DATES)
    assert page.next_page is None
    assert [item.id for item in page.items] == ["a"]
    assert_on_origin(wire)


@pytest.mark.parametrize("method", ITERATORS)
def test_max_pages_equal_to_page_count_succeeds(method):
    wire = Wire(
        [
            reply(ids("a"), headers=[rel("?page=1")]),
            reply(ids("b"), headers=[rel("?page=2")]),
            reply(ids("c"), headers=[rel("?page=0", "first")]),
        ]
    )
    with make(wire) as client:
        yielded = list(call(client, method, max_pages=3))
    assert flat(method, yielded) == ["a", "b", "c"]
    assert len(wire.requests) == 3


@pytest.mark.parametrize("method", ITERATORS)
def test_max_pages_below_page_count_raises_limit(method):
    wire = Wire(
        [
            reply(ids("a"), headers=[rel("?page=1")]),
            reply(ids("b"), headers=[rel("?page=2")]),
            reply(ids("c")),
        ]
    )
    with make(wire) as client:
        yielded, exc = drain(call(client, method, max_pages=2))
    assert type(exc) is errors.PaginationError
    assert exc.reason == "limit"
    assert flat(method, yielded) in (["a"], ["a", "b"])
    assert len(wire.requests) == 2


def test_iter_pages_metadata_is_per_page():
    wire = Wire(
        [
            reply(
                ids("a"),
                headers=[
                    rel("?page=1"),
                    rel("?page=9", "last"),
                    ("X-RateLimit-Limit", "100"),
                    ("X-RateLimit-Remaining", "9"),
                    ("Toshl-Modified", "one"),
                ],
            ),
            reply(
                ids("b"),
                headers=[
                    rel("?page=2"),
                    rel("?page=0", "prev"),
                    rel("?page=0", "first"),
                    ("X-RateLimit-Remaining", "8"),
                ],
            ),
            reply(
                ids("c"),
                headers=[
                    rel("?page=1", "previous"),
                    rel("?page=3", "last"),
                    ("Toshl-Modified", "three"),
                ],
            ),
        ]
    )
    with make(wire) as client:
        iterator = client.entries.iter_pages(**DATES)
        first = next(iterator)
        assert client.rate_limit == sdk.RateLimit(limit=100, remaining=9)
        second = next(iterator)
        assert client.rate_limit == sdk.RateLimit(limit=None, remaining=8)
        third = next(iterator)
        assert client.rate_limit is None
        with pytest.raises(StopIteration):
            next(iterator)
    pages = [first, second, third]
    assert [page.page for page in pages] == [0, 1, 2]
    assert [
        (p.next_page, p.previous_page, p.first_page, p.last_page) for p in pages
    ] == [(1, None, None, 9), (2, 0, 0, None), (None, 1, None, 3)]
    assert [page.rate_limit for page in pages] == [
        sdk.RateLimit(limit=100, remaining=9),
        sdk.RateLimit(limit=None, remaining=8),
        None,
    ]
    assert [page.toshl_modified for page in pages] == ["one", None, "three"]
    assert [[item.id for item in page.items] for page in pages] == [["a"], ["b"], ["c"]]


@pytest.mark.parametrize("method", ["list", "list_page"])
@pytest.mark.parametrize(
    "link",
    [
        '</entries?page=1>; rel="next',
        '</entries?page=1; rel="next"',
        '</entries?page=1> rel="next"',
        '</entries?page=1>; rel="next" </entries?page=9>; rel="last"',
    ],
)
def test_malformed_link_header_does_not_raise_in_single_page_reads(method, link):
    wire = Wire([reply(ids("a"), headers=[("Link", link)])])
    with make(wire) as client:
        result = call(client, method)
    items = result if method == "list" else result.items
    assert [item.id for item in items] == ["a"]
    if method == "list_page":
        assert (
            result.next_page,
            result.previous_page,
            result.first_page,
            result.last_page,
        ) == (None, None, None, None)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("injected", [False, True])
def test_close_mid_iter_pages_blocks_next_fetch(injected):
    wire = Wire([reply(ids("a", "b"), headers=[rel("?page=1")])])
    outer = httpx.Client(transport=wire) if injected else None
    client = (
        sdk.ToshlClient(token=TOKEN, http_client=outer, retry=NO_SLEEP)
        if injected
        else make(wire)
    )
    iterator = client.entries.iter_pages(**DATES)
    assert [item.id for item in next(iterator).items] == ["a", "b"]
    client.close()
    with pytest.raises(RuntimeError):
        next(iterator)
    assert len(wire.requests) == 1
    if injected:
        assert not outer.is_closed
        outer.close()
    else:
        assert wire.closed


# get and ID path safety


def test_get_wire():
    wire = Wire([reply(b'{"id":"e1"}', headers=[rel("/entries?page=1")])])
    with make(wire) as client:
        entry = client.entries.get("e1")
    assert type(entry) is sdk.Entry and entry.id == "e1"
    assert len(wire.requests) == 1
    assert wire.requests[0].url.query == b""
    assert_on_origin(wire, "/entries/e1")


@pytest.mark.parametrize(
    "identifier,exc",
    [
        (None, TypeError),
        (1, TypeError),
        (True, TypeError),
        (b"x", TypeError),
        (FROM, TypeError),
        ("", ValueError),
        (" \t", ValueError),
        (".", ValueError),
        ("..", ValueError),
    ],
)
def test_invalid_id(identifier, exc):
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        client.entries.get(identifier)
    assert wire.requests == []


@pytest.mark.parametrize(
    "identifier",
    [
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
    ],
)
def test_id_is_one_literal_path_segment(identifier):
    wire = Wire([reply(b'{"id":"x"}')])
    with make(wire) as client:
        client.entries.get(identifier)
    url = wire.requests[0].url
    assert url.host == "api.toshl.com"
    assert url.query == b""
    assert url.fragment == ""
    prefix = b"/entries/"
    assert url.raw_path.startswith(prefix)
    segment = url.raw_path[len(prefix) :].decode("ascii")
    for delimiter in "/?#\\":
        assert delimiter not in segment
    assert segment not in ("", ".", "..")
    assert unquote(segment, errors="strict") == identifier


# Models


FULL_ENTRY = (
    '{"id":"e1","amount":-12345678901234567890.123456789012345678901,'
    '"currency":{"code":"EUR","rate":1,"main_rate":0.123456789012345678901,'
    '"fixed":false,"future":{"n":0.5}},'
    '"date":"2024-02-29","desc":" lunch ","account":"a1","category":"c1",'
    '"tags":["t2","t1","t2"],"created":"2026-01-15 12:00:00",'
    '"modified":"2026-01-15 12:00:01.123",'
    '"repeat":{"id":"r1","frequency":"monthly","interval":2,"count":0,'
    '"start":"2026-01-01","end":"2026-12-31","iteration":3,"type":"automatic",'
    '"status":"active","template":true,"byday":"MO,TU","bymonthday":"1,15",'
    '"bysetpos":"-1","entries":["e0","e1"],"template_start":"2026-01-01",'
    '"template_end":"2026-01-02","future":1.25},'
    '"transaction":{"id":"e2","account":"a2","amount":98765.4321,'
    '"currency":{"code":"USD","rate":1.08,"main_rate":2,"fixed":true},'
    '"future":7},'
    '"split":{"parent":"p1","children":["e3","e4","e3"],"future":[0.1]},'
    '"import":{"id":"i1","connection":"c1","memo":"m","payee":"p",'
    '"pending":true,"future":null},'
    '"completed":true,"deleted":false,'
    '"location":{"id":"l1","latitude":46.0569,"longitude":14.5058},'
    '"images":[{"id":"img","status":"uploaded"}],'
    '"reminders":[{"period":"day","number":1,"at":"09:00"}],'
    '"review":{"id":"rv","completed":false},"settle":{"id":"s"},'
    '"extra":{"custom":{"deep":-0.000000000000000000001},"n":3},'
    '"unknown":[1,0.12345678901234567890123456789]}'
)


@pytest.mark.parametrize("method", READS)
def test_full_entry_fields(method):
    wire = Wire([reply(raw(method, FULL_ENTRY))])
    with make(wire) as client:
        entry = one(client, method)
    assert entry.id == "e1"
    assert type(entry.amount) is Decimal
    assert entry.amount == Decimal("-12345678901234567890.123456789012345678901")
    assert type(entry.currency) is sdk.Currency
    assert entry.currency.code == "EUR"
    assert type(entry.currency.rate) is Decimal and entry.currency.rate == 1
    assert entry.currency.main_rate == Decimal("0.123456789012345678901")
    assert entry.currency.fixed is False
    assert entry.currency.extra == {"future": {"n": Decimal("0.5")}}
    assert type(entry.date) is datetime.date
    assert entry.date == datetime.date(2024, 2, 29)
    assert entry.desc == " lunch "
    assert (entry.account, entry.category) == ("a1", "c1")
    assert entry.tags == ["t2", "t1", "t2"] and type(entry.tags) is list
    assert entry.created == "2026-01-15 12:00:00"
    assert entry.modified == "2026-01-15 12:00:01.123"
    assert entry.completed is True and entry.deleted is False

    repeat = entry.repeat
    assert type(repeat) is sdk.EntryRepeat
    assert (repeat.id, repeat.frequency, repeat.type, repeat.status) == (
        "r1",
        "monthly",
        "automatic",
        "active",
    )
    assert type(repeat.start) is datetime.date and type(repeat.end) is datetime.date
    assert (repeat.start, repeat.end) == (
        datetime.date(2026, 1, 1),
        datetime.date(2026, 12, 31),
    )
    assert (repeat.interval, repeat.count, repeat.iteration) == (2, 0, 3)
    assert all(type(v) is int for v in (repeat.interval, repeat.count))
    assert repeat.template is True
    assert repeat.extra == {
        "byday": "MO,TU",
        "bymonthday": "1,15",
        "bysetpos": "-1",
        "entries": ["e0", "e1"],
        "template_start": "2026-01-01",
        "template_end": "2026-01-02",
        "future": Decimal("1.25"),
    }

    transaction = entry.transaction
    assert type(transaction) is sdk.EntryTransaction
    assert (transaction.id, transaction.account) == ("e2", "a2")
    assert type(transaction.amount) is Decimal
    assert transaction.amount == Decimal("98765.4321")
    assert type(transaction.currency) is sdk.Currency
    assert transaction.currency.code == "USD"
    assert transaction.currency.rate == Decimal("1.08")
    assert transaction.currency.main_rate == 2
    assert transaction.currency.fixed is True
    assert transaction.extra == {"future": 7}

    split = entry.split
    assert type(split) is sdk.EntrySplit
    assert split.parent == "p1" and split.children == ["e3", "e4", "e3"]
    assert split.extra == {"future": [Decimal("0.1")]}

    imported = entry.import_
    assert type(imported) is sdk.EntryImport
    assert (imported.id, imported.connection, imported.memo, imported.payee) == (
        "i1",
        "c1",
        "m",
        "p",
    )
    assert imported.pending is True
    assert imported.extra == {"future": None}

    assert entry.extra == {
        "location": {
            "id": "l1",
            "latitude": Decimal("46.0569"),
            "longitude": Decimal("14.5058"),
        },
        "images": [{"id": "img", "status": "uploaded"}],
        "reminders": [{"period": "day", "number": 1, "at": "09:00"}],
        "review": {"id": "rv", "completed": False},
        "settle": {"id": "s"},
        "extra": {"custom": {"deep": Decimal("-0.000000000000000000001")}, "n": 3},
        "unknown": [1, Decimal("0.12345678901234567890123456789")],
    }
    assert type(entry.extra["unknown"][0]) is int
    assert type(entry.extra["extra"]["n"]) is int
    assert type(entry.extra["reminders"][0]["number"]) is int


ENTRY_NULLABLE = [
    "amount",
    "currency",
    "date",
    "desc",
    "account",
    "category",
    "created",
    "modified",
    "tags",
    "repeat",
    "transaction",
    "split",
    "import",
    "completed",
    "deleted",
]


def attribute(key):
    return "import_" if key == "import" else key


@pytest.mark.parametrize("method", READS)
@pytest.mark.parametrize("style", ["missing", "null"])
def test_entry_nulls_and_missing_keys(method, style):
    obj = {"id": "x"}
    if style == "null":
        obj.update(dict.fromkeys(ENTRY_NULLABLE))
    wire = Wire([reply(body(method, obj))])
    with make(wire) as client:
        entry = one(client, method)
    assert entry.id == "x"
    for key in ENTRY_NULLABLE:
        assert getattr(entry, attribute(key)) is None, key
    assert entry.extra == {}


NESTED_NULLABLE = {
    "transaction": ("EntryTransaction", ["id", "account", "amount", "currency"]),
    "repeat": (
        "EntryRepeat",
        [
            "id",
            "frequency",
            "type",
            "status",
            "start",
            "end",
            "interval",
            "count",
            "iteration",
            "template",
        ],
    ),
    "split": ("EntrySplit", ["parent", "children"]),
    "import": ("EntryImport", ["id", "connection", "memo", "payee", "pending"]),
}


@pytest.mark.parametrize(
    "method,key,style",
    in_depth(
        READS,
        [
            (key, style)
            for key in sorted(NESTED_NULLABLE)
            for style in ["empty", "null"]
        ],
        {"get"},
        [("repeat", "null")],
    ),
)
def test_nested_partial_objects_parse(method, key, style):
    model, fields = NESTED_NULLABLE[key]
    nested = dict.fromkeys(fields) if style == "null" else {}
    wire = Wire([reply(body(method, {"id": "x", key: nested}))])
    with make(wire) as client:
        entry = one(client, method)
    value = getattr(entry, attribute(key))
    assert type(value) is getattr(sdk, model)
    for field in fields:
        assert getattr(value, field) is None, field
    assert value.extra == {}


FLAG_CASES = [(d, c) for d in (True, False, 0, 1) for c in (None, True, False, 0, 1)]


@pytest.mark.parametrize(
    "method,deleted,completed",
    in_depth(READS, FLAG_CASES, {"get"}, [(True, None), (1, 0)]),
)
def test_tombstones_and_legacy_integer_flags(method, deleted, completed):
    obj = {"id": "x", "deleted": deleted}
    if completed is not None:
        obj["completed"] = completed
    wire = Wire([reply(body(method, obj))])
    with make(wire) as client:
        entry = one(client, method)
    assert entry.deleted is bool(deleted)
    assert entry.completed is (None if completed is None else bool(completed))
    assert entry.amount is None and entry.date is None and entry.extra == {}


@pytest.mark.parametrize("method", READS)
def test_minimal_tombstone_and_empty_id(method):
    wire = Wire([reply(body(method, {"id": "", "deleted": True}))])
    with make(wire) as client:
        entry = one(client, method)
    assert entry.id == "" and entry.deleted is True


@pytest.mark.parametrize("method", READS)
def test_unknown_enum_strings_are_kept(method):
    obj = {
        "id": "x",
        "repeat": {
            "frequency": "fortnightly-future",
            "type": "future-type",
            "status": "future-status",
        },
    }
    wire = Wire([reply(body(method, obj))])
    with make(wire) as client:
        repeat = one(client, method).repeat
    assert repeat.frequency == "fortnightly-future"
    assert repeat.type == "future-type"
    assert repeat.status == "future-status"


@pytest.mark.parametrize("method", READS)
def test_name_and_type_keys_go_to_extra(method):
    obj = {"id": "x", "name": "n", "type": "expense", "ids": ["a"]}
    wire = Wire([reply(body(method, obj))])
    with make(wire) as client:
        entry = one(client, method)
    assert entry.extra == {"name": "n", "type": "expense", "ids": ["a"]}
    assert not hasattr(entry, "name")


INTEGER_TOKENS_BAD = ["1.0", "1e2", "1E2", "1E+2", "-0.0", "0.5", "true", '"1"']


INTEGER_TOKEN_CASES = [
    (key, token)
    for key in ["interval", "count", "iteration"]
    for token in INTEGER_TOKENS_BAD
]


@pytest.mark.parametrize(
    "method,key,token",
    in_depth(
        READS, INTEGER_TOKEN_CASES, {"get"}, [("interval", "1.0"), ("count", "true")]
    ),
)
def test_integer_fields_accept_only_integer_tokens(method, key, token):
    obj = '{"id":"x","repeat":{"%s":%s}}' % (key, token)
    texts_ = (obj,) if method == "get" else ('{"id":"ok"}', obj)
    wire = Wire([reply(raw(method, *texts_))])
    with make(wire) as client:
        rejects(client, method)
    assert len(wire.requests) == 1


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


# Every token on list_page (all five sites); entries.get amount and rate are the
# test_properties.py decode property, the rest get a smoke pair.
@pytest.mark.parametrize(
    "method,text", in_depth(READS, AMOUNTS, {"list_page"}, ["1.10", "-0.0"])
)
def test_exact_signed_amounts_and_rates(method, text):
    obj = (
        '{"id":"x","amount":%s,"currency":{"code":"EUR","rate":%s,"main_rate":%s},'
        '"transaction":{"amount":%s,"currency":{"code":"USD","rate":%s}}}'
    ) % ((text,) * 5)
    wire = Wire([reply(raw(method, obj))])
    with make(wire) as client:
        entry = one(client, method)
    values = [
        entry.amount,
        entry.currency.rate,
        entry.currency.main_rate,
        entry.transaction.amount,
        entry.transaction.currency.rate,
    ]
    expected = Decimal(text)
    for value in values:
        assert type(value) is Decimal
        assert value.as_tuple() == expected.as_tuple()
        assert str(value) == str(expected)


@pytest.mark.parametrize("method", READS)
def test_transfer_shape(method):
    obj = {
        "id": "out",
        "amount": -100,
        "currency": {"code": "EUR", "rate": 1},
        "date": "2026-01-10",
        "account": "checking",
        "category": "transfer-cat",
        "transaction": {
            "id": "in",
            "account": "savings",
            "amount": 108,
            "currency": {"code": "USD", "rate": 1.08},
        },
    }
    wire = Wire([reply(body(method, obj))])
    with make(wire) as client:
        entry = one(client, method)
    assert entry.amount == -100 and entry.account == "checking"
    transfer = entry.transaction
    assert (transfer.id, transfer.account) == ("in", "savings")
    assert transfer.amount == 108 and transfer.currency.code == "USD"
    assert transfer.currency.rate == Decimal("1.08")
    assert entry.extra == {}


@pytest.mark.parametrize("method", READS)
def test_pending_import_and_split_shapes(method):
    obj = {
        "id": "x",
        "amount": 25,
        "import": {"id": "imp", "connection": "conn", "pending": True},
        "split": {"parent": "p", "children": []},
    }
    wire = Wire([reply(body(method, obj))])
    with make(wire) as client:
        entry = one(client, method)
    assert entry.import_.pending is True and entry.import_.memo is None
    assert entry.split.parent == "p" and entry.split.children == []
    assert type(entry.split.children) is list


@pytest.mark.parametrize("method", READS)
@pytest.mark.parametrize("key", ["tags", "children"])
def test_id_lists_keep_order_duplicates_and_empty(method, key):
    for values in ([], ["b", "a", "b", ""], [" x "]):
        obj = {"id": "x", "tags": values}
        if key == "children":
            obj = {"id": "x", "split": {"children": values}}
        wire = Wire([reply(body(method, obj))])
        with make(wire) as client:
            entry = one(client, method)
        got = entry.tags if key == "tags" else entry.split.children
        assert got == values and type(got) is list


VALID_DATES = [
    ("2024-02-29", datetime.date(2024, 2, 29)),
    ("0001-01-01", datetime.date(1, 1, 1)),
    ("9999-12-31", datetime.date(9999, 12, 31)),
]
INVALID_DATES = [
    "2023-02-29",
    "2026-02-30",
    "2026-13-01",
    "2026-00-10",
    "2026-01-00",
    "2026-01-32",
    "0000-01-01",
    "20260101",
    "2026-1-01",
    "2026-01-1",
    "26-01-01",
    "+2026-01-01",
    "12026-01-01",
    "2026/01/01",
    "2026-01-01T00:00:00",
    "2026-01-01 00:00:00",
    "2026-01-01Z",
    " 2026-01-01",
    "2026-01-01 ",
    "2026-01-01\n",
    "2026-W01-1",
    "2026-001",
    "２０２６-01-01",
    "٢٠٢٦-01-01",
    "",
    20260101,
    True,
    [],
    {},
]
DATE_SITES = ["date", "repeat.start", "repeat.end"]


def place(site, value):
    if site == "date":
        return {"id": "x", "date": value}
    return {"id": "x", "repeat": {site.split(".")[1]: value}}


def pick(entry, site):
    if site == "date":
        return entry.date
    return getattr(entry.repeat, site.split(".")[1])


VALID_DATE_CASES = [(site, *case) for site in DATE_SITES for case in VALID_DATES]


@pytest.mark.parametrize(
    "method,site,text,expected",
    in_depth(READS, VALID_DATE_CASES, {"get"}, VALID_DATE_CASES[:3]),
)
def test_strict_dates_valid(method, site, text, expected):
    wire = Wire([reply(body(method, place(site, text)))])
    with make(wire) as client:
        value = pick(one(client, method), site)
    assert type(value) is datetime.date and value == expected


INVALID_DATE_CASES = [(site, value) for site in DATE_SITES for value in INVALID_DATES]
INVALID_DATE_SMOKE = [("date", "2026-02-30"), ("repeat.end", ""), ("date", 20260101)]
INVALID_DATE_ROWS = in_depth(READS, INVALID_DATE_CASES, {"get"}, INVALID_DATE_SMOKE)


@pytest.mark.parametrize(
    "method,site,value",
    INVALID_DATE_ROWS,
    ids=[safe_id(f"{m}-{s}-{v!r}") for m, s, v in INVALID_DATE_ROWS],
)
def test_strict_dates_invalid(method, site, value):
    obj = place(site, value)
    objects = (obj,) if method == "get" else ({"id": "ok"}, obj)
    wire = Wire([reply(body(method, *objects))])
    with make(wire) as client:
        rejects(client, method)
    assert len(wire.requests) == 1


INTEGER_SITES = ["interval", "count", "iteration"]


@pytest.mark.parametrize(
    "method,key,text",
    in_depth(
        READS,
        [(k, t) for k in INTEGER_SITES for t in ["0", "-1", "100000000000000000000"]],
        {"get"},
        [("count", "-1")],
    ),
)
def test_integers_without_range_checks(method, key, text):
    obj = '{"id":"x","repeat":{"%s":%s}}' % (key, text)
    wire = Wire([reply(raw(method, obj))])
    with make(wire) as client:
        value = getattr(one(client, method).repeat, key)
    assert type(value) is int and value == int(text)


def bad(field, value):
    """Entry object with one malformed field; dotted names are nested."""
    if "." not in field:
        return {"id": "x", field: value}
    outer, inner = field.split(".", 1)
    if outer == "currency":
        return {"id": "x", "currency": {"code": "EUR", inner: value}}
    if "." in inner:
        middle, leaf = inner.split(".")
        return {"id": "x", outer: {middle: {"code": "EUR", leaf: value}}}
    return {"id": "x", outer: {inner: value}}


STRINGS_BAD = [0, 0.0, 1, 1.5, True, False, [], {}]
OBJECTS_BAD = ["x", "", 0, 0.0, 1, 1.5, True, False, [], [{}]]
MONEY_BAD = [True, False, "1.23", "", [], {}]
ID_LIST_BAD = ["t1", "", 1, True, {}, {"a": "b"}, [1], [None], [True], [["a"]], [{}]]
MALFORMED = [("id", v) for v in (None, 1, True, [], {})]
MALFORMED += [
    (key, value)
    for key in ("desc", "account", "category", "created", "modified")
    for value in STRINGS_BAD
]
MALFORMED += [("amount", v) for v in MONEY_BAD]
MALFORMED += [
    (key, value)
    for key in ("currency", "transaction", "repeat", "split", "import")
    for value in OBJECTS_BAD
]
MALFORMED += [("currency", v) for v in ({}, {"code": None}, {"code": 1}, {"rate": 1})]
MALFORMED += [
    (f"{prefix}currency.{key}", value)
    for prefix in ("", "transaction.")
    for key in ("rate", "main_rate")
    for value in MONEY_BAD
]
MALFORMED += [("currency.fixed", v) for v in (0, 1, "true", [])]
MALFORMED += [("tags", v) for v in ID_LIST_BAD]
MALFORMED += [
    (key, value)
    for key in ("deleted", "completed")
    for value in (2, -1, 0.0, 1.0, "true", "1", [], {})
]
MALFORMED += [
    ("transaction." + key, value) for key in ("id", "account") for value in STRINGS_BAD
]
MALFORMED += [("transaction.amount", v) for v in MONEY_BAD]
MALFORMED += [("transaction.currency", v) for v in OBJECTS_BAD + [{}, {"code": 2}]]
MALFORMED += [
    ("repeat." + key, value)
    for key in ("id", "frequency", "type", "status")
    for value in STRINGS_BAD
]
MALFORMED += [
    ("repeat." + key, value)
    for key in INTEGER_SITES
    for value in (True, False, 1.0, 1.5, "1", [], {})
]
MALFORMED += [("repeat.template", v) for v in (0, 1, "true", [], {})]
MALFORMED += [("split.parent", v) for v in STRINGS_BAD]
MALFORMED += [("split.children", v) for v in ID_LIST_BAD]
MALFORMED += [
    ("import." + key, value)
    for key in ("id", "connection", "memo", "payee")
    for value in STRINGS_BAD
]
MALFORMED += [("import.pending", v) for v in (0, 1, "true", [], {})]


# The parser is shared by every read: all cases on list_page (a malformed
# element between valid ones), a smoke set on the other methods.
MALFORMED_SMOKE = [
    ("id", None),
    ("amount", "1.23"),
    ("currency", "x"),
    ("tags", [1]),
    ("repeat.interval", 1.5),
    ("import.pending", 0),
]
assert all(case in MALFORMED for case in MALFORMED_SMOKE)
MALFORMED_ROWS = in_depth(READS, MALFORMED, {"list_page"}, MALFORMED_SMOKE)


@pytest.mark.parametrize(
    "method,field,value",
    MALFORMED_ROWS,
    ids=[f"{m}-{f}={v!r}" for m, f, v in MALFORMED_ROWS],
)
def test_malformed_fields_reject_whole_response_without_retry(method, field, value):
    obj = bad(field, value)
    if method == "get":
        content = json.dumps(obj).encode()
    else:
        content = json.dumps([{"id": "valid"}, obj, {"id": "after"}]).encode()
    wire = Wire([reply(content, headers=[rel("?page=1")])])
    with make(wire) as client:
        rejects(client, method)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("method", READS)
@pytest.mark.parametrize(
    "text",
    [
        '{"id":"x","amount":NaN}',
        '{"id":"x","amount":Infinity}',
        '{"id":"x","amount":-Infinity}',
        '{"id":"x","currency":{"code":"EUR","rate":NaN}}',
        '{"id":"x","transaction":{"amount":Infinity}}',
    ],
)
def test_non_finite_numbers_rejected(method, text):
    content = text.encode() if method == "get" else raw(method, '{"id":"ok"}', text)
    wire = Wire([reply(content)])
    with make(wire) as client:
        rejects(client, method)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("method", READS)
@pytest.mark.parametrize(
    "content",
    [
        b"null",
        b"42",
        b'"secret"',
        b"truncated{",
        b"",
        b'{"amount":1}',
        b"[{},null]",
        b"[1]",
        b'[{"id":"x"},null]',
        b'[{"id":"ok"},{"amount":1}]',
        b'[{"id":"ok"},{"id":null}]',
        b'[{"id":"ok"},{"id":"x","date":"2026-02-30"}]',
    ],
)
def test_invalid_response_shapes(method, content):
    wire = Wire([reply(content, headers=[rel("?page=1")])])
    with make(wire) as client:
        rejects(client, method)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("method", READS)
def test_wrong_container(method):
    content = b'[{"id":"x"}]' if method == "get" else b'{"id":"x"}'
    wire = Wire([reply(content)])
    with make(wire) as client:
        rejects(client, method)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("method", LISTS)
def test_empty_list_and_order(method):
    for content, expected in ((b"[]", []), (ids("b", "a", "b"), ["b", "a", "b"])):
        wire = Wire([reply(content)])
        with make(wire) as client:
            assert [entry.id for entry in read(client, method)] == expected


# Errors, retries, rate limits


STATUS_CASES = [
    (201, errors.ResponseDecodeError),
    (204, errors.ResponseDecodeError),
    (302, errors.HTTPError),
    (304, errors.HTTPError),
    (400, errors.ValidationError),
    (401, errors.AuthenticationError),
    (403, errors.PermissionDeniedError),
    (404, errors.NotFoundError),
    (409, errors.ConflictError),
    (418, errors.HTTPError),
    (501, errors.ServerError),
]


# Status mapping is issue #2's grid: in full on get, a smoke pair elsewhere.
@pytest.mark.parametrize(
    "method,status,exception",
    in_depth(READS, STATUS_CASES, {"get"}, [STATUS_CASES[0], STATUS_CASES[7]]),
)
def test_status_errors_without_retry(method, status, exception):
    content = json.dumps(
        {"id": SECRET, "description": SECRET, "fields": [{"field": SECRET}]}
    ).encode()
    if status in (201, 204):
        content = body(method)
    headers = [
        ("X-RateLimit-Limit", "99"),
        ("X-RateLimit-Remaining", "8"),
        ("Location", "https://evil.invalid/"),
    ]
    wire = Wire([reply(content, status, headers)])
    with make(wire) as client:
        with pytest.raises(exception) as caught:
            read(client, method)
        assert type(caught.value) is exception
        assert client.rate_limit == sdk.RateLimit(limit=99, remaining=8)
    if isinstance(caught.value, errors.HTTPError):
        assert caught.value.status_code == status
        assert caught.value.error_id == SECRET
        assert caught.value.description == SECRET
        assert caught.value.fields == [{"field": SECRET}]
    assert SECRET not in str(caught.value) + repr(caught.value)
    assert len(wire.requests) == 1


RETRY_FAILURES = [429, 500, 502, 503, 504, httpx.ConnectError, httpx.ReadTimeout]


@pytest.mark.parametrize(
    "method,failure",
    in_depth(READS, RETRY_FAILURES, {"list_page"}, [503, httpx.ConnectError]),
)
def test_retries_resend_the_same_request(method, failure):
    first = (
        reply(b"{}", failure, [("Retry-After", "2"), ("X-RateLimit-Remaining", "0")])
        if isinstance(failure, int)
        else failure
    )
    wire = Wire([first, reply(body(method), headers=[("X-RateLimit-Remaining", "5")])])
    delays = []
    policy = sdk.RetryPolicy(
        max_retries=1, initial_backoff=4, jitter=lambda: 0.5, sleep=delays.append
    )
    with make(wire, retry=policy) as client:
        kwargs = {} if method == "get" else FULL
        assert [entry.id for entry in read(client, method, **kwargs)] == ["x"]
        assert client.rate_limit == sdk.RateLimit(limit=None, remaining=5)
    assert delays == [2]
    assert len(wire.requests) == 2
    assert wire.requests[0].url == wire.requests[1].url
    assert len(wire.streams) == (2 if isinstance(failure, int) else 1)
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("method", READS)
@pytest.mark.parametrize(
    "failure,exception",
    [
        (httpx.ConnectError, errors.ConnectionError),
        (httpx.ReadTimeout, errors.TimeoutError),
    ],
)
def test_retry_exhaustion_raises_last_error(method, failure, exception):
    wire = Wire([failure, failure, failure])
    delays = []
    with make(wire, retry=sdk.RetryPolicy(sleep=delays.append, jitter=lambda: 0)) as c:
        with pytest.raises(exception) as caught:
            read(c, method)
    assert len(wire.requests) == 3 and delays == [0, 0]
    assert isinstance(caught.value.transport_error, failure)
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("method", READS)
def test_wait_budget_stops_retry(method):
    wire = Wire([reply(b"{}", 429, [("Retry-After", "5")])])
    delays = []
    policy = sdk.RetryPolicy(max_retries=3, wait_budget=4, sleep=delays.append)
    with make(wire, retry=policy) as client, pytest.raises(errors.RateLimitError):
        read(client, method)
    assert delays == [] and len(wire.requests) == 1


# Privacy


PRIVATE_ENTRY = {
    "id": SECRET + "-id",
    "amount": 31415.9265,
    "currency": {"code": SECRET + "-cur", "rate": 2.7182818},
    "date": "1987-06-05",
    "desc": SECRET + "-desc",
    "account": SECRET + "-account",
    "category": SECRET + "-category",
    "created": SECRET + "-created",
    "modified": SECRET + "-modified",
    "tags": [SECRET + "-tag"],
    "repeat": {
        "id": SECRET + "-repeat",
        "frequency": SECRET,
        "start": "1987-06-05",
        "end": "1987-06-06",
        "byday": SECRET,
    },
    "transaction": {
        "id": SECRET + "-transfer",
        "account": SECRET,
        "amount": 31415.9265,
        "currency": {"code": SECRET},
        "x": SECRET,
    },
    "split": {"parent": SECRET + "-parent", "children": [SECRET + "-child"]},
    "import": {
        "id": SECRET,
        "connection": SECRET,
        "memo": SECRET + "-memo",
        "payee": SECRET + "-payee",
        "pending": True,
    },
    "location": {"id": SECRET, "latitude": 46.0569},
    "extra": {"custom": SECRET},
}
PRIVATE_QUERY = {
    "from_date": datetime.date(1987, 6, 5),
    "to_date": datetime.date(1987, 6, 6),
    "since": SECRET,
    "search": SECRET,
    "exclude_tags": [SECRET],
    "parent": SECRET,
}
LEAKS = (SECRET, TOKEN, "31415", "9265", "2.7182818", "1987", "46.0569")


@pytest.mark.parametrize("method", READS)
def test_models_resources_and_pages_are_private(method, caplog):
    caplog.set_level(logging.DEBUG)
    headers = [rel(f"/entries?page=1&q={SECRET}"), ("Toshl-Modified", SECRET)]
    wire = Wire([reply(body(method, PRIVATE_ENTRY), headers=headers)])
    with make(wire) as client:
        result = call(client, method, **({} if method == "get" else PRIVATE_QUERY))
        shown = [client.entries, client]
        if method == "get":
            entry = result
        elif method == "list":
            entry = result[0]
        elif method == "list_page":
            entry = result.items[0]
            shown.append(result)
        else:
            shown.append(result)
            first = next(result)
            entry = first.items[0] if method == "iter_pages" else first
            shown.append(first)
        assert entry.desc == SECRET + "-desc"
        assert entry.import_.memo == SECRET + "-memo"
        shown += [
            entry,
            entry.currency,
            entry.repeat,
            entry.transaction,
            entry.transaction.currency,
            entry.split,
            entry.import_,
        ]
        rendered = texts(*shown)
        if method in ITERATORS:
            result.close()
    for leak in LEAKS:
        assert leak not in rendered
    assert sdk_logs(caplog) == []


def test_constructed_models_are_private():
    values = [
        sdk.Entry(
            id=SECRET,
            amount=Decimal("31415.9265"),
            date=datetime.date(1987, 6, 5),
            desc=SECRET,
            tags=[SECRET],
            extra={"x": SECRET},
        ),
        sdk.EntryTransaction(id=SECRET, account=SECRET, amount=Decimal("31415.9265")),
        sdk.EntryRepeat(id=SECRET, start=datetime.date(1987, 6, 5), extra={SECRET: 1}),
        sdk.EntrySplit(parent=SECRET, children=[SECRET]),
        sdk.EntryImport(id=SECRET, memo=SECRET, payee=SECRET),
    ]
    rendered = texts(*values)
    for leak in (SECRET, "31415", "1987"):
        assert leak not in rendered


@pytest.mark.parametrize("method", READS)
def test_errors_do_not_disclose_query_or_payload(method, caplog):
    caplog.set_level(logging.DEBUG)
    kwargs = (
        {"id": SECRET}
        if method == "get"
        else {
            "from_date": datetime.date(1987, 6, 5),
            "to_date": datetime.date(1987, 6, 6),
            "since": SECRET,
            "search": SECRET,
            "tags": [SECRET],
            "exclude_tags": [SECRET],
            "repeat": SECRET,
            "parent": SECRET,
        }
    )
    for step, exception in (
        (reply(SECRET.encode(), 400), errors.ValidationError),
        (
            reply(json.dumps({"id": SECRET, "date": SECRET}).encode()),
            errors.ResponseDecodeError,
        ),
        (
            reply(json.dumps([{"id": SECRET, "amount": SECRET}]).encode()),
            errors.ResponseDecodeError,
        ),
        (httpx.ConnectError, errors.ConnectionError),
    ):
        wire = Wire([step])
        with make(wire, retry=sdk.RetryPolicy(max_retries=0)) as client:
            with pytest.raises(exception) as caught:
                read(client, method, **kwargs)
        text = str(caught.value) + repr(caught.value)
        for leak in (SECRET, TOKEN, "1987"):
            assert leak not in text
    assert sdk_logs(caplog) == []


@pytest.mark.parametrize("method", ITERATORS)
def test_pagination_errors_do_not_disclose_dates(method):
    wire = Wire(
        [
            reply(
                ids(SECRET),
                headers=[rel(f"https://evil.invalid/entries?page=1&q={SECRET}")],
            )
        ]
    )
    with make(wire) as client:
        iterator = call(
            client,
            method,
            from_date=datetime.date(1987, 6, 5),
            to_date=datetime.date(1987, 6, 6),
        )
        assert "1987" not in texts(iterator)
        _, exc = drain(iterator)
    assert type(exc) is errors.PaginationError
    for leak in (SECRET, "1987", "evil"):
        assert leak not in str(exc) + repr(exc)


# Lifecycle


@pytest.mark.parametrize("method", READS)
def test_closed_client_sends_nothing(method):
    wire = Wire([])
    client = make(wire)
    client.close()
    with pytest.raises(RuntimeError):
        result = call(client, method)
        if method in ITERATORS:
            next(result)
    assert wire.requests == []
    assert wire.closed


@pytest.mark.parametrize("method", READS)
def test_owned_context_closes_after_error(method):
    wire = Wire([reply(b"bad-json")])
    with pytest.raises(errors.ResponseDecodeError), make(wire) as client:
        read(client, method)
    assert wire.closed
    with pytest.raises(RuntimeError):
        read(client, method)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("method", READS)
@pytest.mark.parametrize("timeout", [None, 9.0])
def test_injected_client_cannot_change_origin_auth_or_redirects(method, timeout):
    wire = Wire(
        [
            reply(body(method)),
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
            token=TOKEN,
            http_client=outer,
            timeout=timeout,
            retry=sdk.RetryPolicy(max_retries=0),
        )
        read(client, method)
        with pytest.raises(errors.HTTPError) as caught:
            read(client, method)
        assert caught.value.status_code == 302
        client.close()
        client.close()
        assert not outer.is_closed
        with pytest.raises(RuntimeError):
            read(client, method)
    assert len(wire.requests) == 2
    expected = None if timeout is None else dict.fromkeys(DEFAULT_TIMEOUT, 9.0)
    path = "/entries/x" if method == "get" else "/entries"
    assert_on_origin(wire, path, timeout=expected)
    assert all("leak" not in request.url.params for request in wire.requests)


@pytest.mark.parametrize("injected", [False, True])
def test_close_mid_iteration_yields_received_items_only(injected):
    wire = Wire([reply(ids("a", "b"), headers=[rel("?page=1")])])
    outer = httpx.Client(transport=wire) if injected else None
    client = (
        sdk.ToshlClient(token=TOKEN, http_client=outer, retry=NO_SLEEP)
        if injected
        else make(wire)
    )
    iterator = client.entries.iter_all(**DATES)
    assert next(iterator).id == "a"
    client.close()
    assert next(iterator).id == "b"
    with pytest.raises(RuntimeError):
        next(iterator)
    assert len(wire.requests) == 1
    if injected:
        assert not outer.is_closed
        outer.close()
    else:
        assert wire.closed
