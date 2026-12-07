"""Issue #6: incremental reads and checkpoints; synthetic data, no network or sleeps."""

import base64
import collections.abc
import dataclasses
import datetime
import inspect
import json
import logging

import httpx
import pytest

import toshl_sdk as sdk
from toshl_sdk import errors

TOKEN = "synthetic-private-token-issue6"
SECRET = "synthetic-private-marker-issue6"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ACCEPT = "application/vnd.toshl+json; version=1, application/json"
DEFAULT_TIMEOUT = {"connect": 5, "pool": 5, "read": 30, "write": 30}
FROM = datetime.date(2026, 1, 1)
TO = datetime.date(2026, 1, 31)
DATES = {"from_date": FROM, "to_date": TO}
# resource -> (model name, default per_page)
RESOURCES = {
    "accounts": ("Account", 200),
    "categories": ("Category", 200),
    "tags": ("Tag", 50),
    "entries": ("Entry", 200),
}
NAMES = list(RESOURCES)
PLAIN = ["accounts", "categories", "tags"]
ENTRY_SCOPE = (("from", "2026-01-01"), ("to", "2026-01-31"))
SCOPES = {name: () for name in PLAIN} | {"entries": ENTRY_SCOPE}
# A verbatim since value: spaces, reserved URL characters and non-ASCII.
ODD_VALUE = " 2012-09-04 13:55:27.123 +&=?#%/雪 "
CONDITIONAL = ("if-none-match", "if-modified-since", "if-match", "if-range")


class Stream(httpx.SyncByteStream):
    """Response body that records whether the client closed it."""

    def __init__(self, content):
        self.content = content
        self.closed = False

    def __iter__(self):
        yield self.content

    def close(self):
        self.closed = True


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


def ids(*values):
    return json.dumps([{"id": value} for value in values]).encode()


def page(*values, modified="m0", link=None, headers=(), content=None):
    """A 200 list page; ``modified=None`` omits the Toshl-Modified header."""
    extra = []
    if modified is not None:
        extra.append(("Toshl-Modified", modified))
    if link is not None:
        extra.append(("Link", f'<{link}>; rel="next"'))
    body = ids(*values) if content is None else content
    return 200, body, extra + list(headers)


def fail(status, headers=(), content=b"{}"):
    return status, content, list(headers)


def no_sleep(_):
    pytest.fail("unexpected sleep")


NO_SLEEP = sdk.RetryPolicy(sleep=no_sleep)
NO_RETRY = sdk.RetryPolicy(max_retries=0, sleep=no_sleep)


def make(wire, **kwargs):
    kwargs.setdefault("retry", NO_SLEEP)
    return sdk.ToshlClient(token=TOKEN, transport=wire, **kwargs)


def start(client, resource, **kwargs):
    """Call ``sync``; entries get both date bounds unless the test overrides them."""
    if resource == "entries":
        kwargs = {**DATES, **kwargs}
    return getattr(client, resource).sync(**kwargs)


def checkpoint(resource, value="c0", scope=None):
    return sdk.SyncCheckpoint(
        resource=resource,
        scope=SCOPES[resource] if scope is None else scope,
        value=value,
    )


def base_query(resource, page_number=0, per_page=None):
    query = {
        "page": str(page_number),
        "per_page": str(per_page or RESOURCES[resource][1]),
        "include_deleted": "true",
    }
    if resource == "entries":
        query |= {"from": "2026-01-01", "to": "2026-01-31"}
    return query


def query(request):
    """Decoded query of a request, checking that no key is repeated."""
    items = request.url.params.multi_items()
    assert len({key for key, _ in items}) == len(items)
    return dict(items)


def queries(wire):
    return [query(request) for request in wire.requests]


def assert_on_origin(wire, resource):
    for request in wire.requests:
        assert request.method == "GET"
        assert request.url.scheme == "https"
        assert request.url.host == "api.toshl.com"
        assert request.url.port is None
        assert request.url.raw_path.split(b"?")[0] == f"/{resource}".encode()
        assert request.headers["authorization"] == AUTH
        assert request.headers["accept"] == ACCEPT
        assert request.extensions["timeout"] == DEFAULT_TIMEOUT
        for name in CONDITIONAL:
            assert name not in request.headers


def drain(iterator):
    yielded = []
    try:
        for value in iterator:
            yielded.append(value)
    except AssertionError:
        raise
    except Exception as exc:
        return yielded, exc
    return yielded, None


def no_checkpoint(run):
    with pytest.raises(RuntimeError) as caught:
        run.checkpoint
    return caught.value


def finished(run, wire):
    """A finished run: next() stops without a request and checkpoint keeps raising."""
    sent = len(wire.requests)
    for _ in range(2):
        with pytest.raises(StopIteration):
            next(run)
        no_checkpoint(run)
    assert list(run) == []
    assert len(wire.requests) == sent


def all_closed(wire):
    assert wire.streams, "no response was received"
    assert all(stream.closed for stream in wire.streams)


def model(resource):
    return getattr(sdk, RESOURCES[resource][0])


def texts(*values):
    return "".join(repr(value) + str(value) for value in values)


def sdk_logs(caplog):
    """Records on any logger other than httpx and httpcore; must be none."""
    return [
        record
        for record in caplog.records
        if record.name.split(".")[0] not in ("httpx", "httpcore")
    ]


class LocalDate(datetime.date):
    """A date subclass that is not a datetime: accepted as a bound."""


# Public API shape


def test_exports():
    assert isinstance(sdk.SyncCheckpoint, type)
    assert isinstance(sdk.SyncRun, type)
    assert isinstance(errors.CheckpointError, type)
    assert issubclass(errors.CheckpointError, errors.ResponseDecodeError)
    assert issubclass(errors.CheckpointError, errors.ToshlError)
    assert sdk.SyncRun[sdk.Tag] is not None
    assert issubclass(sdk.SyncRun, collections.abc.Iterator)


def shape(function):
    return {
        name: (parameter.kind, parameter.default)
        for name, parameter in inspect.signature(function).parameters.items()
    }


@pytest.mark.parametrize("resource", NAMES)
def test_sync_signature(resource):
    keyword = inspect.Parameter.KEYWORD_ONLY
    expected = {
        "checkpoint": (keyword, None),
        "per_page": (keyword, RESOURCES[resource][1]),
        "max_pages": (keyword, 10_000),
    }
    if resource == "entries":
        required = inspect.Parameter.empty
        expected |= {"from_date": (keyword, required), "to_date": (keyword, required)}
    with make(Wire([])) as client:
        function = getattr(client, resource).sync
        assert shape(function) == expected
        parameters = inspect.signature(function).parameters
        assert type(parameters["per_page"].default) is int
        assert type(parameters["max_pages"].default) is int


FORBIDDEN = {
    "accounts": ["page", "since", "include_deleted", "ids", "status", "from_date"],
    "categories": ["page", "since", "include_deleted", "ids", "type", "search"],
    "tags": [
        "page",
        "since",
        "include_deleted",
        "ids",
        "type",
        "search",
        "categories",
        "used_with_tags",
    ],
    "entries": [
        "page",
        "since",
        "include_deleted",
        "type",
        "accounts",
        "categories",
        "tags",
        "locations",
        "exclude_tags",
        "repeat",
        "parent",
        "search",
        "expand",
        "from",
        "to",
    ],
}
FORBIDDEN_CASES = [(r, k) for r, keys in FORBIDDEN.items() for k in keys]
FORBIDDEN_VALUES = {
    "page": 0,
    "since": "x",
    "include_deleted": True,
    "ids": ["a"],
    "status": "active",
    "type": "expense",
    "search": "x",
    "categories": ["a"],
    "used_with_tags": ["a"],
    "accounts": ["a"],
    "tags": ["a"],
    "locations": ["a"],
    "exclude_tags": ["a"],
    "repeat": "r",
    "parent": "p",
    "expand": True,
    "from_date": FROM,
    "from": "2026-01-01",
    "to": "2026-01-31",
}


@pytest.mark.parametrize("resource,key", FORBIDDEN_CASES)
def test_no_other_filters(resource, key):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            start(client, resource, **{key: FORBIDDEN_VALUES[key]})
    assert wire.requests == []


@pytest.mark.parametrize("resource", NAMES)
def test_sync_is_keyword_only(resource):
    wire = Wire([])
    with make(wire) as client:
        api = getattr(client, resource)
        with pytest.raises(TypeError):
            if resource == "entries":
                api.sync(FROM, TO)
            else:
                api.sync(None)
    assert wire.requests == []


# SyncCheckpoint


def test_checkpoint_is_frozen_keyword_dataclass():
    cls = sdk.SyncCheckpoint
    assert dataclasses.is_dataclass(cls)
    assert {field.name for field in dataclasses.fields(cls)} == {
        "resource",
        "scope",
        "value",
    }
    made = cls(resource="entries", scope=ENTRY_SCOPE, value="v")
    assert made.resource == "entries"
    assert made.scope == ENTRY_SCOPE
    assert made.value == "v"
    assert made == cls(resource="entries", scope=ENTRY_SCOPE, value="v")
    assert made != cls(resource="entries", scope=ENTRY_SCOPE, value="w")
    with pytest.raises(dataclasses.FrozenInstanceError):
        made.value = "w"
    with pytest.raises(TypeError):
        cls("entries", ENTRY_SCOPE, "v")
    with pytest.raises(TypeError):
        cls(resource="tags", scope=())


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("value", ["v", "0", ODD_VALUE, "  x", "\tx\n"])
def test_checkpoint_accepts_known_resources(resource, value):
    made = sdk.SyncCheckpoint(resource=resource, scope=SCOPES[resource], value=value)
    assert made.value == value
    assert made.resource == resource
    other = sdk.SyncCheckpoint(resource=resource, scope=(("k", "v"),), value=value)
    assert other.scope == (("k", "v"),)


BAD_CONSTRUCTION = [
    ("resource-none", {"resource": None}, TypeError),
    ("resource-int", {"resource": 1}, TypeError),
    ("resource-bool", {"resource": True}, TypeError),
    ("resource-bytes", {"resource": b"tags"}, TypeError),
    ("resource-unknown", {"resource": "entry"}, ValueError),
    ("resource-case", {"resource": "Tags"}, ValueError),
    ("resource-empty", {"resource": ""}, ValueError),
    ("resource-padded", {"resource": " tags"}, ValueError),
    ("resource-me", {"resource": "me"}, ValueError),
    ("value-none", {"value": None}, TypeError),
    ("value-int", {"value": 1}, TypeError),
    ("value-bytes", {"value": b"v"}, TypeError),
    ("value-empty", {"value": ""}, ValueError),
    ("value-space", {"value": " "}, ValueError),
    ("value-blank", {"value": " \t\n"}, ValueError),
    ("scope-none", {"scope": None}, TypeError),
    ("scope-str", {"scope": "from"}, TypeError),
    ("scope-int", {"scope": 1}, TypeError),
    ("scope-key-int", {"scope": ((1, "a"),)}, TypeError),
    ("scope-value-int", {"scope": (("from", 1),)}, TypeError),
    ("scope-value-none", {"scope": (("from", None),)}, TypeError),
    ("scope-value-date", {"scope": (("from", FROM),)}, TypeError),
    ("scope-value-bytes", {"scope": (("from", b"x"),)}, TypeError),
]


@pytest.mark.parametrize(
    "name,change,exc", BAD_CONSTRUCTION, ids=[n for n, _, _ in BAD_CONSTRUCTION]
)
def test_checkpoint_construction_validates(name, change, exc):
    arguments = {"resource": "tags", "scope": (), "value": "v"} | change
    with pytest.raises(exc):
        sdk.SyncCheckpoint(**arguments)


NON_TUPLE_SCOPES = {
    "one": (("from",),),
    "three": (("from", "a", "b"),),
    "str-pair": ("ab",),
    "empty-list": [],
    "list-of-tuples": [("from", "a")],
    "list-of-lists": [["from", "a"], ["to", "b"]],
    "list-pair": (["from", "a"],),
    "list-pair-second": (("from", "a"), ["to", "b"]),
    "dict": {"from": "a"},
    "generator": (pair for pair in ENTRY_SCOPE),
}


@pytest.mark.parametrize("scope", NON_TUPLE_SCOPES.values(), ids=list(NON_TUPLE_SCOPES))
def test_checkpoint_scope_must_be_tuple_of_string_pairs(scope):
    with pytest.raises(TypeError):
        sdk.SyncCheckpoint(resource="entries", scope=scope, value="v")


UNORDERED_SCOPES = {
    "swapped": (("to", "2026-01-31"), ("from", "2026-01-01")),
    "duplicate-key": (("from", "a"), ("from", "b")),
    "duplicate-pair": (("from", "a"), ("from", "a")),
    "three-unsorted": (("a", "1"), ("c", "3"), ("b", "2")),
    "case-order": (("b", "1"), ("A", "2")),
}


@pytest.mark.parametrize("scope", UNORDERED_SCOPES.values(), ids=list(UNORDERED_SCOPES))
@pytest.mark.parametrize("resource", NAMES)
def test_checkpoint_scope_must_be_sorted_and_unique(resource, scope):
    with pytest.raises(ValueError):
        sdk.SyncCheckpoint(resource=resource, scope=scope, value="v")


@pytest.mark.parametrize(
    "scope",
    [(), (("a", "1"),), (("A", "2"), ("b", "1")), (("a", ""), ("b", " "))],
    ids=["empty", "one", "codepoint-order", "empty-values"],
)
@pytest.mark.parametrize("resource", NAMES)
def test_construction_does_not_tie_scope_to_resource(resource, scope):
    made = sdk.SyncCheckpoint(resource=resource, scope=scope, value="v")
    assert made.scope == scope
    assert sdk.SyncCheckpoint.from_json(made.to_json()) == made


def test_checkpoint_value_is_required():
    with pytest.raises(TypeError):
        sdk.SyncCheckpoint(resource="tags", scope=())
    with pytest.raises(TypeError):
        sdk.SyncCheckpoint(resource="tags")


@pytest.mark.parametrize("resource", NAMES)
def test_json_round_trip(resource):
    made = sdk.SyncCheckpoint(
        resource=resource,
        scope=SCOPES[resource] or (("k", ODD_VALUE),),
        value=ODD_VALUE,
    )
    text = made.to_json()
    assert type(text) is str
    decoded = json.loads(text)
    assert decoded == {
        "version": 1,
        "resource": resource,
        "scope": [list(pair) for pair in made.scope],
        "value": ODD_VALUE,
    }
    assert type(decoded["version"]) is int
    back = sdk.SyncCheckpoint.from_json(text)
    assert type(back) is sdk.SyncCheckpoint
    assert back == made
    assert type(back.scope) is tuple
    assert all(type(pair) is tuple for pair in back.scope)
    assert back.to_json() == text


@pytest.mark.parametrize("resource", PLAIN)
def test_json_empty_scope(resource):
    made = checkpoint(resource, "v")
    assert json.loads(made.to_json()) == {
        "version": 1,
        "resource": resource,
        "scope": [],
        "value": "v",
    }
    assert sdk.SyncCheckpoint.from_json(made.to_json()) == made
    assert sdk.SyncCheckpoint.from_json(made.to_json()).scope == ()


VALID_JSON = {
    "version": 1,
    "resource": "entries",
    "scope": [["from", "2026-01-01"], ["to", "2026-01-31"]],
    "value": "v",
}


def test_from_json_accepts_hand_written_shape():
    made = sdk.SyncCheckpoint.from_json(json.dumps(VALID_JSON))
    assert made == sdk.SyncCheckpoint(resource="entries", scope=ENTRY_SCOPE, value="v")


@pytest.mark.parametrize(
    "text",
    [
        " " + json.dumps(VALID_JSON),
        json.dumps(VALID_JSON) + "\n",
        "\n\t " + json.dumps(VALID_JSON, indent=2) + " \r\n",
        json.dumps(VALID_JSON, separators=(",", ":")),
    ],
    ids=["leading", "trailing", "both-indented", "compact"],
)
def test_from_json_allows_surrounding_whitespace(text):
    made = sdk.SyncCheckpoint.from_json(text)
    assert made == sdk.SyncCheckpoint(resource="entries", scope=ENTRY_SCOPE, value="v")


def without(key):
    return {k: v for k, v in VALID_JSON.items() if k != key}


MALFORMED_JSON = {
    "not-json": "not json",
    "empty-text": "",
    "truncated": json.dumps(VALID_JSON)[:-1],
    "array": json.dumps([VALID_JSON]),
    "string": json.dumps("v"),
    "null": "null",
    "number": "1",
    "missing-version": json.dumps(without("version")),
    "missing-resource": json.dumps(without("resource")),
    "missing-scope": json.dumps(without("scope")),
    "missing-value": json.dumps(without("value")),
    "extra-key": json.dumps(VALID_JSON | {"extra": 1}),
    "extra-null-key": json.dumps(VALID_JSON | {"since": None}),
    "version-2": json.dumps(VALID_JSON | {"version": 2}),
    "version-0": json.dumps(VALID_JSON | {"version": 0}),
    "version-str": json.dumps(VALID_JSON | {"version": "1"}),
    "version-true": json.dumps(VALID_JSON | {"version": True}),
    "version-null": json.dumps(VALID_JSON | {"version": None}),
    "version-float": json.dumps(VALID_JSON | {"version": 1.0}),
    "version-exponent": json.dumps(VALID_JSON).replace(
        '"version": 1', '"version": 1e0'
    ),
    "duplicate-version": json.dumps(VALID_JSON).replace(
        '"version": 1,', '"version": 1, "version": 1,'
    ),
    "duplicate-value": json.dumps(VALID_JSON).replace(
        '"value": "v"', '"value": "v", "value": "v"'
    ),
    "duplicate-resource": json.dumps(VALID_JSON).replace(
        '"resource": "entries",', '"resource": "entries", "resource": "entries",'
    ),
    "scope-swapped": json.dumps(
        VALID_JSON | {"scope": [["to", "2026-01-31"], ["from", "2026-01-01"]]}
    ),
    "scope-duplicate-key": json.dumps(
        VALID_JSON | {"scope": [["from", "a"], ["from", "b"]]}
    ),
    "scope-duplicate-pair": json.dumps(
        VALID_JSON | {"scope": [["from", "a"], ["from", "a"]]}
    ),
    "resource-unknown": json.dumps(VALID_JSON | {"resource": "entry"}),
    "resource-int": json.dumps(VALID_JSON | {"resource": 1}),
    "resource-null": json.dumps(VALID_JSON | {"resource": None}),
    "scope-object": json.dumps(VALID_JSON | {"scope": {"from": "2026-01-01"}}),
    "scope-string": json.dumps(VALID_JSON | {"scope": "from"}),
    "scope-null": json.dumps(VALID_JSON | {"scope": None}),
    "scope-pair-short": json.dumps(VALID_JSON | {"scope": [["from"]]}),
    "scope-pair-long": json.dumps(VALID_JSON | {"scope": [["from", "a", "b"]]}),
    "scope-pair-object": json.dumps(VALID_JSON | {"scope": [{"from": "a"}]}),
    "scope-pair-string": json.dumps(VALID_JSON | {"scope": ["ab"]}),
    "scope-value-int": json.dumps(VALID_JSON | {"scope": [["from", 1]]}),
    "scope-key-null": json.dumps(VALID_JSON | {"scope": [[None, "a"]]}),
    "value-empty": json.dumps(VALID_JSON | {"value": ""}),
    "value-blank": json.dumps(VALID_JSON | {"value": "  "}),
    "value-int": json.dumps(VALID_JSON | {"value": 1}),
    "value-null": json.dumps(VALID_JSON | {"value": None}),
    "value-list": json.dumps(VALID_JSON | {"value": ["v"]}),
}


@pytest.mark.parametrize("text", MALFORMED_JSON.values(), ids=list(MALFORMED_JSON))
def test_from_json_rejects_anything_else(text):
    with pytest.raises(ValueError):
        sdk.SyncCheckpoint.from_json(text)


@pytest.mark.parametrize(
    "argument",
    [None, b'{"version": 1}', bytearray(b"{}"), VALID_JSON, 1],
    ids=["none", "bytes", "bytearray", "dict", "int"],
)
def test_from_json_requires_str(argument):
    with pytest.raises(TypeError):
        sdk.SyncCheckpoint.from_json(argument)


def test_checkpoint_repr_shows_only_resource():
    made = sdk.SyncCheckpoint(
        resource="entries",
        scope=(("from", SECRET + "-from"), ("to", SECRET + "-to")),
        value=SECRET + "-value",
    )
    for rendered in (repr(made), str(made)):
        assert "entries" in rendered
        assert SECRET not in rendered
        assert "from" not in rendered
        assert "2026" not in rendered


@pytest.mark.parametrize(
    "name",
    ["extra-key", "value-int", "scope-value-int", "version-2", "not-json"],
)
def test_from_json_errors_are_fixed_text(name):
    rendered = []
    for marker in (SECRET + "-a", SECRET + "-b"):
        payload = {
            "extra-key": VALID_JSON | {"value": marker, "extra": marker},
            "value-int": VALID_JSON | {"scope": [["from", marker]], "value": 1},
            "scope-value-int": VALID_JSON | {"scope": [["from", 1]], "value": marker},
            "version-2": VALID_JSON | {"version": 2, "value": marker},
        }.get(name)
        text = marker + " not json" if payload is None else json.dumps(payload)
        with pytest.raises(ValueError) as caught:
            sdk.SyncCheckpoint.from_json(text)
        assert SECRET not in texts(caught.value)
        rendered.append(texts(caught.value))
    assert rendered[0] == rendered[1]


def test_construction_errors_are_fixed_text():
    for change in (
        {"scope": (("from", 1),)},
        {"value": " "},
        {"resource": "unknown"},
    ):
        rendered = []
        for marker in (SECRET + "-a", SECRET + "-b"):
            arguments = {
                "resource": "entries",
                "scope": (("from", marker),),
                "value": marker,
            } | change
            with pytest.raises((TypeError, ValueError)) as caught:
                sdk.SyncCheckpoint(**arguments)
            assert SECRET not in texts(caught.value)
            rendered.append(texts(caught.value))
        assert rendered[0] == rendered[1]


# Wire query


@pytest.mark.parametrize("resource", NAMES)
def test_full_read_wire_query(resource):
    wire = Wire([page("a", "b", modified="2012-09-04 13:55:27.123")])
    with make(wire) as client:
        run = start(client, resource)
        assert isinstance(run, sdk.SyncRun)
        assert isinstance(run, collections.abc.Iterator)
        assert iter(run) is run
        assert wire.requests == []
        items = list(run)
        assert [type(item) for item in items] == [model(resource)] * 2
        assert [item.id for item in items] == ["a", "b"]
        made = run.checkpoint
    assert type(made) is sdk.SyncCheckpoint
    assert made == sdk.SyncCheckpoint(
        resource=resource, scope=SCOPES[resource], value="2012-09-04 13:55:27.123"
    )
    assert queries(wire) == [base_query(resource)]
    assert "since" not in wire.requests[0].url.params
    assert_on_origin(wire, resource)
    assert all(stream.closed for stream in wire.streams)
    assert wire.closed


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("value", ["c0", "0", ODD_VALUE, "a;b, c=d"])
def test_checkpoint_sends_since_verbatim(resource, value):
    wire = Wire([page("a", modified="next")])
    with make(wire) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, value))
        assert [item.id for item in run] == ["a"]
        assert run.checkpoint == checkpoint(resource, "next")
    assert queries(wire) == [base_query(resource) | {"since": value}]
    assert_on_origin(wire, resource)


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("with_checkpoint", [False, True])
def test_every_page_keeps_the_full_query(resource, with_checkpoint):
    # since, include_deleted, from and to never come from a link, even on
    # resources or reads where they are not effective keys; other link-only
    # keys are appended (#4).
    links = [
        f"/{resource}?page=1&since=link&include_deleted=false&per_page=10",
        f"https://api.toshl.com/{resource}?page=2&from=1999-01-01&to=1999-12-31",
        "?page=3&cursor=x&since=late&include_deleted=false&from=a&to=b",
    ]
    wire = Wire(
        [
            page("a", modified="first", link=links[0]),
            page(modified="second", link=links[1]),
            page("b", modified="third", link=links[2]),
            page("c", modified="fourth"),
        ]
    )
    kwargs = {"per_page": 37}
    if with_checkpoint:
        kwargs["checkpoint"] = checkpoint(resource, ODD_VALUE)
    with make(wire) as client:
        run = start(client, resource, **kwargs)
        assert [item.id for item in run] == ["a", "b", "c"]
        assert run.checkpoint == checkpoint(resource, "first")
    since = {"since": ODD_VALUE} if with_checkpoint else {}
    expected = [base_query(resource, n, per_page=37) | since for n in range(4)]
    expected[3]["cursor"] = "x"
    assert queries(wire) == expected
    assert_on_origin(wire, resource)


# Multi-page checkpoint semantics


LATER_HEADERS = {
    "larger": ("2026-01-03", "2026-01-04"),
    "smaller": ("2026-01-01", "2025-12-31"),
    "missing": (None, None),
    "mixed": (None, "2026-01-04"),
    "empty": ("", ""),
    "same": ("2026-01-02", "2026-01-02"),
}


@pytest.mark.parametrize("later", LATER_HEADERS.values(), ids=list(LATER_HEADERS))
@pytest.mark.parametrize("resource", NAMES)
def test_checkpoint_is_page_zero_header(resource, later):
    future = json.dumps([{"id": "b", "modified": "2099-01-01 00:00:00.000"}]).encode()
    wire = Wire(
        [
            page("a", modified="2026-01-02", link=f"/{resource}?page=1"),
            page(
                modified=later[0],
                link=f"/{resource}?page=2",
                content=future,
                headers=[("Date", "Wed, 01 Jan 2099 00:00:00 GMT")],
            ),
            page("c", modified=later[1]),
        ]
    )
    with make(wire) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, "old"))
        assert [item.id for item in run] == ["a", "b", "c"]
        assert run.checkpoint == checkpoint(resource, "2026-01-02")
    assert len(wire.requests) == 3


@pytest.mark.parametrize("resource", NAMES)
def test_checkpoint_from_empty_page_zero(resource):
    wire = Wire(
        [
            page(modified="zero", link=f"/{resource}?page=1"),
            page("a", modified="one"),
        ]
    )
    with make(wire) as client:
        run = start(client, resource)
        assert [item.id for item in run] == ["a"]
        assert run.checkpoint.value == "zero"


@pytest.mark.parametrize("resource", NAMES)
def test_empty_full_read_still_yields_checkpoint(resource):
    wire = Wire([page(modified="v")])
    with make(wire) as client:
        run = start(client, resource)
        assert list(run) == []
        assert run.checkpoint == checkpoint(resource, "v")
        assert run.checkpoint == checkpoint(resource, "v")


@pytest.mark.parametrize("resource", NAMES)
def test_header_name_is_case_insensitive(resource):
    wire = Wire([page("a", modified=None, headers=[("toshl-modified", "lower")])])
    with make(wire) as client:
        run = start(client, resource)
        assert [item.id for item in run] == ["a"]
        assert run.checkpoint.value == "lower"


PAGE_ZERO_DEFECTS = {
    "absent": [],
    "empty": [("Toshl-Modified", "")],
    "space": [("Toshl-Modified", " ")],
    "spaces": [("Toshl-Modified", "   ")],
    "tab": [("Toshl-Modified", "\t")],
    "mixed-blank": [("Toshl-Modified", " \t ")],
    "repeated-equal": [("Toshl-Modified", "a"), ("Toshl-Modified", "a")],
    "repeated-different": [
        ("Toshl-Modified", SECRET + "-a"),
        ("Toshl-Modified", SECRET + "-b"),
    ],
}


@pytest.mark.parametrize(
    "headers", PAGE_ZERO_DEFECTS.values(), ids=list(PAGE_ZERO_DEFECTS)
)
@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("has_next", [False, True])
def test_page_zero_header_defect_raises_before_yield(resource, headers, has_next):
    link = f"/{resource}?page=1" if has_next else None
    defect = page(
        "a",
        "b",
        modified=None,
        link=link,
        headers=headers + [("Date", "Wed, 01 Jan 2099 00:00:00 GMT")],
        content=json.dumps([{"id": "a", "modified": "2099"}, {"id": "b"}]).encode(),
    )
    wire = Wire([defect, page("c", modified="later")])
    with make(wire) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, "old"))
        assert wire.requests == []
        yielded, exc = drain(run)
        assert yielded == []
        assert type(exc) is errors.CheckpointError
        assert isinstance(exc, errors.ResponseDecodeError)
        assert SECRET not in texts(exc)
        no_checkpoint(run)
        finished(run, wire)
    assert len(wire.requests) == 1
    all_closed(wire)


@pytest.mark.parametrize("resource", NAMES)
def test_empty_page_zero_without_header_raises(resource):
    wire = Wire([page(modified=None)])
    with make(wire) as client:
        run = start(client, resource)
        with pytest.raises(errors.CheckpointError):
            next(run)
        no_checkpoint(run)
    assert len(wire.requests) == 1


def test_checkpoint_errors_are_fixed_text():
    rendered = []
    for marker in (SECRET + "-a", SECRET + "-b"):
        headers = [("Toshl-Modified", marker), ("Toshl-Modified", marker + "x")]
        wire = Wire([page("a", modified=None, headers=headers)])
        with make(wire) as client:
            _, exc = drain(start(client, "tags", checkpoint=checkpoint("tags", marker)))
        assert type(exc) is errors.CheckpointError
        assert SECRET not in texts(exc)
        rendered.append(texts(exc))
    assert rendered[0] == rendered[1]


# Checkpoint availability


@pytest.mark.parametrize("resource", NAMES)
def test_checkpoint_unavailable_until_exhausted(resource):
    wire = Wire(
        [
            page("a", "b", modified="zero", link=f"/{resource}?page=1"),
            page("c", modified="one"),
        ]
    )
    with make(wire) as client:
        run = start(client, resource)
        no_checkpoint(run)
        assert next(run).id == "a"
        no_checkpoint(run)
        assert next(run).id == "b"
        no_checkpoint(run)
        assert len(wire.requests) == 1
        assert next(run).id == "c"
        no_checkpoint(run)
        with pytest.raises(StopIteration):
            next(run)
        assert run.checkpoint == checkpoint(resource, "zero")
        with pytest.raises(StopIteration):
            next(run)
        assert run.checkpoint == checkpoint(resource, "zero")
    assert len(wire.requests) == 2


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("after", [0, 1, 2])
def test_break_gives_no_checkpoint(resource, after):
    wire = Wire(
        [
            page("a", "b", modified="zero", link=f"/{resource}?page=1"),
            page("c", modified="one"),
        ]
    )
    with make(wire) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, "old"))
        seen = []
        for item in run:
            seen.append(item.id)
            if len(seen) > after:
                break
        assert seen == ["a", "b", "c"][: after + 1]
        no_checkpoint(run)
    assert len(wire.requests) == (1 if after < 2 else 2)


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("consumed", [0, 1, 2])
def test_close_stops_the_run(resource, consumed, caplog):
    caplog.set_level(logging.DEBUG)
    wire = Wire(
        [
            page("a", "b", modified="zero", link=f"/{resource}?page=1"),
            page("c", modified="one"),
        ]
    )
    with make(wire) as client:
        run = start(client, resource)
        for _ in range(consumed):
            next(run)
        sent = len(wire.requests)
        run.close()
        assert len(wire.requests) == sent
        no_checkpoint(run)
        finished(run, wire)
        if consumed:
            all_closed(wire)
    assert len(wire.requests) == (0 if consumed == 0 else 1)
    assert sdk_logs(caplog) == []


def failing_runs(resource):
    """Runs that fail on page 1 after page 0 yielded ``a``: (name, steps, error)."""
    hostile = "https://evil.invalid/" + resource + "?page=2"
    return [
        ("http-404", [fail(404)], errors.NotFoundError),
        ("http-500", [fail(500)], errors.ServerError),
        ("http-304", [fail(304)], errors.HTTPError),
        ("transport", [httpx.ConnectError], errors.ConnectionError),
        ("timeout", [httpx.ReadTimeout], errors.TimeoutError),
        ("decode-json", [page(content=b"not-json")], errors.ResponseDecodeError),
        ("decode-shape", [page(content=b"{}")], errors.ResponseDecodeError),
        (
            "decode-model",
            [page(content=json.dumps([{"id": 1}]).encode())],
            errors.ResponseDecodeError,
        ),
        ("unsafe-link", [page("b", link=hostile)], errors.PaginationError),
        (
            "repeated-link",
            [page("b", link=f"/{resource}?page=0")],
            errors.PaginationError,
        ),
    ]


FAILURE_NAMES = [name for name, _, _ in failing_runs("tags")]


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("failure", FAILURE_NAMES)
def test_mid_run_failure_gives_no_checkpoint(resource, failure):
    _, steps, error = next(f for f in failing_runs(resource) if f[0] == failure)
    wire = Wire([page("a", modified="zero", link=f"/{resource}?page=1"), *steps])
    with make(wire, retry=NO_RETRY) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, "old"))
        yielded, exc = drain(run)
        assert type(exc) is error
        assert [item.id for item in yielded] in (["a"], ["a", "b"])
        no_checkpoint(run)
        finished(run, wire)
    assert len(wire.requests) == 2
    assert all(stream.closed for stream in wire.streams)
    assert all(request.url.host == "api.toshl.com" for request in wire.requests)
    assert queries(wire) == [
        base_query(resource) | {"since": "old"},
        base_query(resource, 1) | {"since": "old"},
    ]


@pytest.mark.parametrize("resource", NAMES)
def test_304_on_page_zero_is_http_error(resource):
    wire = Wire([fail(304, headers=[("Toshl-Modified", "zero")])])
    with make(wire) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, "old"))
        yielded, exc = drain(run)
        assert yielded == []
        assert type(exc) is errors.HTTPError
        assert exc.status_code == 304
        no_checkpoint(run)
    assert len(wire.requests) == 1
    assert_on_origin(wire, resource)


@pytest.mark.parametrize("resource", NAMES)
def test_max_pages_limit_gives_no_checkpoint(resource):
    wire = Wire(
        [
            page("a", modified="zero", link=f"/{resource}?page=1"),
            page("b", modified="one", link=f"/{resource}?page=2"),
        ]
    )
    with make(wire) as client:
        run = start(client, resource, max_pages=2)
        yielded, exc = drain(run)
        assert type(exc) is errors.PaginationError
        assert exc.reason == "limit"
        # Unspecified (#4): the limit error may come before or after page 1 yields.
        assert [item.id for item in yielded] in (["a"], ["a", "b"])
        no_checkpoint(run)
        finished(run, wire)
    assert len(wire.requests) == 2
    all_closed(wire)


@pytest.mark.parametrize("resource", NAMES)
def test_max_pages_equal_to_page_count_completes(resource):
    wire = Wire(
        [
            page("a", modified="zero", link=f"/{resource}?page=1"),
            page("b", modified="one"),
        ]
    )
    with make(wire) as client:
        run = start(client, resource, max_pages=2)
        assert [item.id for item in run] == ["a", "b"]
        assert run.checkpoint.value == "zero"


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("injected", [False, True])
def test_client_close_mid_run_gives_no_checkpoint(resource, injected):
    wire = Wire([page("a", "b", modified="zero", link=f"/{resource}?page=1")])
    outer = httpx.Client(transport=wire) if injected else None
    client = (
        sdk.ToshlClient(token=TOKEN, http_client=outer, retry=NO_SLEEP)
        if injected
        else make(wire)
    )
    run = start(client, resource)
    assert next(run).id == "a"
    client.close()
    assert next(run).id == "b"
    with pytest.raises(RuntimeError):
        next(run)
    no_checkpoint(run)
    assert len(wire.requests) == 1
    if injected:
        assert not outer.is_closed
        outer.close()


@pytest.mark.parametrize("resource", NAMES)
def test_closed_client_sends_nothing(resource):
    wire = Wire([])
    client = make(wire)
    client.close()
    with pytest.raises(RuntimeError):
        run = start(client, resource)
        next(run)
    assert wire.requests == []


# Retries per page


@pytest.mark.parametrize("resource", NAMES)
def test_page_retries_resend_the_same_query(resource):
    sleeps = []
    policy = sdk.RetryPolicy(
        max_retries=1, sleep=sleeps.append, clock=lambda: 0.0, jitter=lambda: 0.0
    )
    wire = Wire(
        [
            page("a", modified="zero", link=f"/{resource}?page=1"),
            fail(503, headers=[("Retry-After", "0"), ("Toshl-Modified", "stale")]),
            page("b", modified="one"),
        ]
    )
    cursor = checkpoint(resource, ODD_VALUE)
    with make(wire, retry=policy) as client:
        run = start(client, resource, checkpoint=cursor)
        assert [item.id for item in run] == ["a", "b"]
        assert run.checkpoint == checkpoint(resource, "zero")
    assert sleeps == [0]
    since = {"since": ODD_VALUE}
    assert queries(wire) == [
        base_query(resource) | since,
        base_query(resource, 1) | since,
        base_query(resource, 1) | since,
    ]
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("resource", NAMES)
def test_decode_failure_is_not_retried(resource):
    wire = Wire([page(content=b"not-json")])
    with make(wire) as client:
        run = start(client, resource)
        _, exc = drain(run)
        assert type(exc) is errors.ResponseDecodeError
        no_checkpoint(run)
    assert len(wire.requests) == 1


# Interruption and replay


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("interruption", ["error", "break", "close"])
def test_interruption_then_replay(resource, interruption):
    first_run = [page("a", "b", modified="new", link=f"/{resource}?page=1")]
    if interruption == "error":
        first_run.append(fail(500))
    replay = [
        page("a", "b", modified="newer", link=f"/{resource}?page=1"),
        page("b", "c", modified="ignored"),
    ]
    wire = Wire(first_run + replay)
    cursor = checkpoint(resource, ODD_VALUE)
    before = cursor.to_json()
    with make(wire, retry=NO_RETRY) as client:
        run = start(client, resource, checkpoint=cursor)
        if interruption == "error":
            yielded, exc = drain(run)
            assert type(exc) is errors.ServerError
            assert [item.id for item in yielded] == ["a", "b"]
        else:
            assert next(run).id == "a"
            if interruption == "close":
                run.close()
        no_checkpoint(run)
        assert cursor.to_json() == before
        sent = len(wire.requests)
        again = start(client, resource, checkpoint=cursor)
        assert [item.id for item in again] == ["a", "b", "b", "c"]
        assert again.checkpoint == checkpoint(resource, "newer")
    assert sent == len(first_run)
    assert str(wire.requests[sent].url) == str(wire.requests[0].url)
    assert queries(wire)[sent:] == [
        base_query(resource) | {"since": ODD_VALUE},
        base_query(resource, 1) | {"since": ODD_VALUE},
    ]
    if interruption == "error":
        assert str(wire.requests[sent + 1].url) == str(wire.requests[1].url)
    assert_on_origin(wire, resource)


@pytest.mark.parametrize("resource", NAMES)
def test_next_run_chains_the_returned_checkpoint(resource):
    wire = Wire([page("a", modified="one"), page("b", modified="two")])
    with make(wire) as client:
        run = start(client, resource)
        list(run)
        stored = run.checkpoint.to_json()
        restored = sdk.SyncCheckpoint.from_json(stored)
        second = start(client, resource, checkpoint=restored)
        assert [item.id for item in second] == ["b"]
        assert second.checkpoint == checkpoint(resource, "two")
    assert queries(wire) == [
        base_query(resource),
        base_query(resource) | {"since": "one"},
    ]


# Scope checks


def scope_mismatches():
    entry = ENTRY_SCOPE
    cases = []
    for resource in NAMES:
        for other in NAMES:
            if other != resource:
                cases.append((f"{other}-on-{resource}", resource, other, SCOPES[other]))
    cases += [
        ("entries-from", "entries", "entries", (("from", "2025-12-31"), entry[1])),
        ("entries-to", "entries", "entries", (entry[0], ("to", "2026-02-01"))),
        ("entries-empty-scope", "entries", "entries", ()),
        ("entries-extra-pair", "entries", "entries", entry + (("type", "expense"),)),
        ("entries-only-from", "entries", "entries", entry[:1]),
        ("accounts-with-scope", "accounts", "accounts", (("status", "active"),)),
        ("tags-with-scope", "tags", "tags", entry),
        ("categories-with-scope", "categories", "categories", (("type", "income"),)),
    ]
    return cases


SCOPE_MISMATCHES = scope_mismatches()


@pytest.mark.parametrize(
    "name,resource,owner,scope",
    SCOPE_MISMATCHES,
    ids=[case[0] for case in SCOPE_MISMATCHES],
)
def test_scope_mismatch_raises_before_any_request(name, resource, owner, scope, caplog):
    caplog.set_level(logging.DEBUG)
    wire = Wire([page("a")])
    cursor = sdk.SyncCheckpoint(resource=owner, scope=scope, value=SECRET)
    with make(wire) as client:
        with pytest.raises(ValueError) as caught:
            start(client, resource, checkpoint=cursor)
        assert SECRET not in texts(caught.value)
        assert "2026" not in texts(caught.value)
    assert wire.requests == []
    assert sdk_logs(caplog) == []


def test_scope_mismatch_messages_are_fixed_text():
    rendered = []
    for day in (2, 3):
        wire = Wire([])
        stored = sdk.SyncCheckpoint(
            resource="entries",
            scope=(("from", f"2026-01-0{day}"), ("to", "2026-01-31")),
            value=SECRET + str(day),
        )
        with make(wire) as client:
            with pytest.raises(ValueError) as caught:
                client.entries.sync(**DATES, checkpoint=stored)
        assert wire.requests == []
        rendered.append(texts(caught.value))
    assert rendered[0] == rendered[1]


@pytest.mark.parametrize(
    "start_day,end_day",
    [
        (datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)),
        (datetime.date(2024, 2, 29), datetime.date(2024, 2, 29)),
        (datetime.date(1, 1, 1), datetime.date(9999, 12, 31)),
        (LocalDate(2026, 3, 4), LocalDate(2026, 5, 6)),
    ],
    ids=["month", "equal", "extremes", "subclass"],
)
def test_entries_scope_follows_date_bounds(start_day, end_day):
    scope = (("from", start_day.isoformat()), ("to", end_day.isoformat()))
    wire = Wire([page("a", modified="one"), page("b", modified="two")])
    with make(wire) as client:
        run = client.entries.sync(from_date=start_day, to_date=end_day)
        assert [item.id for item in run] == ["a"]
        made = run.checkpoint
        assert made == sdk.SyncCheckpoint(resource="entries", scope=scope, value="one")
        again = client.entries.sync(
            from_date=start_day, to_date=end_day, checkpoint=made
        )
        assert [item.id for item in again] == ["b"]
    assert queries(wire) == [
        {
            "page": "0",
            "per_page": "200",
            "include_deleted": "true",
            "from": start_day.isoformat(),
            "to": end_day.isoformat(),
        },
        {
            "page": "0",
            "per_page": "200",
            "include_deleted": "true",
            "from": start_day.isoformat(),
            "to": end_day.isoformat(),
            "since": "one",
        },
    ]


def test_changed_bounds_need_a_full_read():
    wire = Wire([page("a", modified="one"), page("b", modified="two")])
    with make(wire) as client:
        run = client.entries.sync(**DATES)
        list(run)
        made = run.checkpoint
        wider = {"from_date": FROM, "to_date": datetime.date(2026, 2, 28)}
        with pytest.raises(ValueError):
            client.entries.sync(**wider, checkpoint=made)
        assert len(wire.requests) == 1
        full = client.entries.sync(**wider)
        assert [item.id for item in full] == ["b"]
        assert full.checkpoint.scope == (("from", "2026-01-01"), ("to", "2026-02-28"))
    assert "since" not in query(wire.requests[1])


# Argument validation


INVALID_DATES = [
    ("datetime-from", {"from_date": datetime.datetime(2026, 1, 1)}, TypeError),
    ("datetime-to", {"to_date": datetime.datetime(2026, 1, 31)}, TypeError),
    ("str-from", {"from_date": "2026-01-01"}, TypeError),
    ("str-to", {"to_date": "2026-01-31"}, TypeError),
    ("none-from", {"from_date": None}, TypeError),
    ("int-to", {"to_date": 20260131}, TypeError),
    ("order", {"from_date": TO, "to_date": FROM}, ValueError),
]


@pytest.mark.parametrize(
    "name,change,exc", INVALID_DATES, ids=[n for n, _, _ in INVALID_DATES]
)
@pytest.mark.parametrize("with_checkpoint", [False, True])
def test_entry_dates_validated_at_call_time(name, change, exc, with_checkpoint):
    wire = Wire([page("a")])
    kwargs = DATES | change
    if with_checkpoint:
        kwargs["checkpoint"] = checkpoint("entries")
    with make(wire) as client:
        with pytest.raises(exc) as caught:
            client.entries.sync(**kwargs)
        assert "2026" not in texts(caught.value)
    assert wire.requests == []


@pytest.mark.parametrize("missing", ["from_date", "to_date"])
def test_entry_dates_required(missing):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            client.entries.sync(**{k: v for k, v in DATES.items() if k != missing})
    assert wire.requests == []


INVALID_OPTIONS = [
    ("per_page-bool", {"per_page": True}, TypeError),
    ("per_page-str", {"per_page": "50"}, TypeError),
    ("per_page-float", {"per_page": 50.0}, TypeError),
    ("per_page-low", {"per_page": 9}, ValueError),
    ("per_page-high", {"per_page": 501}, ValueError),
    ("max_pages-bool", {"max_pages": True}, TypeError),
    ("max_pages-str", {"max_pages": "1"}, TypeError),
    ("max_pages-float", {"max_pages": 1.0}, TypeError),
    ("max_pages-zero", {"max_pages": 0}, ValueError),
    ("max_pages-negative", {"max_pages": -1}, ValueError),
]


@pytest.mark.parametrize(
    "name,change,exc", INVALID_OPTIONS, ids=[n for n, _, _ in INVALID_OPTIONS]
)
@pytest.mark.parametrize("resource", NAMES)
def test_options_validated_at_call_time(resource, name, change, exc):
    wire = Wire([page("a")])
    with make(wire) as client:
        with pytest.raises(exc):
            start(client, resource, **change)
    assert wire.requests == []


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("per_page", [10, 500])
def test_per_page_bounds_are_valid(resource, per_page):
    wire = Wire([page("a")])
    with make(wire) as client:
        assert [item.id for item in start(client, resource, per_page=per_page)] == ["a"]
    assert queries(wire) == [base_query(resource, per_page=per_page)]


# Tombstones and entries


@pytest.mark.parametrize("resource", NAMES)
def test_tombstones_are_yielded_unchanged(resource):
    content = json.dumps(
        [
            {"id": "live", "deleted": False, "modified": "m1"},
            {"id": "gone", "deleted": True},
            {"id": "legacy", "deleted": 1},
            {"id": "live", "modified": "m2"},
        ]
    ).encode()
    wire = Wire(
        [
            page(content=content, modified="zero", link=f"/{resource}?page=1"),
            page(content=json.dumps([{"id": "late", "deleted": True}]).encode()),
        ]
    )
    with make(wire) as client:
        run = start(client, resource)
        items = list(run)
        assert run.checkpoint.value == "zero"
    assert [type(item) for item in items] == [model(resource)] * 5
    assert [item.id for item in items] == ["live", "gone", "legacy", "live", "late"]
    assert [item.deleted for item in items] == [False, True, True, None, True]
    assert items[1].modified is None
    assert items[1].extra == {}
    assert [item.modified for item in items] == ["m1", None, None, "m2", None]


def test_entries_outside_bounds_are_not_filtered():
    content = json.dumps(
        [
            {"id": "before", "date": "2025-12-31"},
            {"id": "inside", "date": "2026-01-15"},
            {"id": "after", "date": "2026-02-01"},
            {"id": "gone", "deleted": True},
        ]
    ).encode()
    wire = Wire([page(content=content, modified="zero")])
    with make(wire) as client:
        run = client.entries.sync(**DATES, checkpoint=checkpoint("entries", "old"))
        items = list(run)
        assert run.checkpoint == checkpoint("entries", "zero")
    assert [item.id for item in items] == ["before", "inside", "after", "gone"]
    assert [item.date for item in items] == [
        datetime.date(2025, 12, 31),
        datetime.date(2026, 1, 15),
        datetime.date(2026, 2, 1),
        None,
    ]
    assert queries(wire) == [base_query("entries") | {"since": "old"}]


@pytest.mark.parametrize("resource", NAMES)
def test_duplicates_kept_in_server_order(resource):
    wire = Wire(
        [
            page("b", "a", "b", modified="zero", link=f"/{resource}?page=1"),
            page("a", "c", modified="one"),
        ]
    )
    with make(wire) as client:
        assert [item.id for item in start(client, resource)] == [
            "b",
            "a",
            "b",
            "a",
            "c",
        ]


# Laziness


@pytest.mark.parametrize("resource", NAMES)
def test_run_is_lazy(resource):
    wire = Wire(
        [
            page("a", "b", modified="zero", link=f"/{resource}?page=1"),
            page("c", modified="one"),
        ]
    )
    with make(wire) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, "old"))
        assert wire.requests == []
        assert next(run).id == "a"
        assert len(wire.requests) == 1
        assert next(run).id == "b"
        assert len(wire.requests) == 1
        assert next(run).id == "c"
        assert len(wire.requests) == 2


# Privacy and logs


@pytest.mark.parametrize("resource", NAMES)
def test_runs_and_errors_are_private(resource, caplog):
    caplog.set_level(logging.DEBUG)
    marker = SECRET + "-since"
    wire = Wire(
        [
            page(SECRET + "-id", modified=SECRET + "-next", link=f"/{resource}?page=1"),
            fail(404, content=json.dumps({"description": SECRET}).encode()),
        ]
    )
    with make(wire, retry=NO_RETRY) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, marker))
        rendered = [repr(run), str(run)]
        first = next(run)
        rendered += [repr(run), str(run)]
        with pytest.raises(errors.NotFoundError) as caught:
            next(run)
        rendered += [
            repr(run),
            str(run),
            texts(caught.value),
            texts(no_checkpoint(run)),
        ]
        assert first.id == SECRET + "-id"
    for text in rendered:
        assert SECRET not in text
        assert "2026-01" not in text
    assert sdk_logs(caplog) == []


@pytest.mark.parametrize("resource", NAMES)
def test_completed_run_is_private(resource, caplog):
    caplog.set_level(logging.DEBUG)
    wire = Wire([page("a", modified=SECRET + "-next")])
    with make(wire) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, SECRET))
        list(run)
        made = run.checkpoint
        rendered = [repr(run), str(run), repr(made), str(made)]
    assert made.value == SECRET + "-next"
    for text in rendered:
        assert SECRET not in text
        assert "2026-01" not in text
    assert resource in repr(made)
    assert sdk_logs(caplog) == []


def test_runtime_error_is_fixed_text():
    rendered = []
    for marker in (SECRET + "-a", SECRET + "-b"):
        wire = Wire([page("a", modified=marker)])
        with make(wire) as client:
            run = client.tags.sync(checkpoint=checkpoint("tags", marker))
            rendered.append(texts(no_checkpoint(run)))
            next(run)
            rendered.append(texts(no_checkpoint(run)))
            run.close()
            rendered.append(texts(no_checkpoint(run)))
    assert all(SECRET not in text for text in rendered)
    assert rendered[:3] == rendered[3:]


# Decided gaps: page 0 retries and ignored headers


PAGE_ZERO_FAILURES = {
    "503-with-header": fail(
        503, headers=[("Retry-After", "0"), ("Toshl-Modified", "failed")]
    ),
    "500-with-header": fail(
        500, headers=[("Retry-After", "0"), ("Toshl-Modified", "failed")]
    ),
    "429-with-header": fail(
        429, headers=[("Retry-After", "0"), ("Toshl-Modified", "failed")]
    ),
    "transport": httpx.ConnectError,
}


@pytest.mark.parametrize(
    "failure", PAGE_ZERO_FAILURES.values(), ids=list(PAGE_ZERO_FAILURES)
)
@pytest.mark.parametrize("resource", NAMES)
def test_page_zero_retry_uses_the_successful_attempt(resource, failure):
    sleeps = []
    policy = sdk.RetryPolicy(
        max_retries=1, sleep=sleeps.append, clock=lambda: 0.0, jitter=lambda: 0.0
    )
    wire = Wire([failure, page("a", modified="succeeded")])
    with make(wire, retry=policy) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, "old"))
        assert [item.id for item in run] == ["a"]
        assert run.checkpoint == checkpoint(resource, "succeeded")
    assert sleeps == [0]
    assert queries(wire) == [base_query(resource) | {"since": "old"}] * 2
    all_closed(wire)


@pytest.mark.parametrize("resource", NAMES)
def test_failed_attempt_header_is_not_a_fallback(resource):
    policy = sdk.RetryPolicy(
        max_retries=1, sleep=lambda _: None, clock=lambda: 0.0, jitter=lambda: 0.0
    )
    wire = Wire(
        [
            fail(503, headers=[("Retry-After", "0"), ("Toshl-Modified", "failed")]),
            page("a", modified=None, link=f"/{resource}?page=1"),
            page("b", modified="later"),
        ]
    )
    with make(wire, retry=policy) as client:
        run = start(client, resource)
        yielded, exc = drain(run)
        assert yielded == []
        assert type(exc) is errors.CheckpointError
        no_checkpoint(run)
    assert len(wire.requests) == 2
    all_closed(wire)


OTHER_HEADERS = [
    ("Date", "Wed, 01 Jan 2099 00:00:00 GMT"),
    ("Last-Modified", "Wed, 01 Jan 2098 00:00:00 GMT"),
    ("ETag", '"etag-value"'),
    ("X-Toshl-Modified", "x-value"),
    ("Toshl-Modified-Since", "since-value"),
]


@pytest.mark.parametrize("resource", NAMES)
def test_other_headers_are_never_used(resource):
    wire = Wire([page("a", modified="header-value", headers=OTHER_HEADERS)])
    with make(wire) as client:
        run = start(client, resource)
        assert [item.id for item in run] == ["a"]
        assert run.checkpoint == checkpoint(resource, "header-value")


@pytest.mark.parametrize("resource", NAMES)
def test_other_headers_do_not_replace_a_missing_one(resource):
    wire = Wire([page("a", modified=None, headers=OTHER_HEADERS)])
    with make(wire) as client:
        _, exc = drain(start(client, resource))
    assert type(exc) is errors.CheckpointError


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("value", [" v", "v ", " v ", "\tv\t", " 2026-01-02 10:00 "])
def test_padded_header_is_kept_verbatim(resource, value):
    wire = Wire([page("a", modified=value), page("b", modified="next")])
    with make(wire) as client:
        run = start(client, resource)
        assert [item.id for item in run] == ["a"]
        made = run.checkpoint
        assert made.value == value
        again = start(client, resource, checkpoint=made)
        assert [item.id for item in again] == ["b"]
    assert query(wire.requests[1])["since"] == value


@pytest.mark.parametrize("resource", NAMES)
def test_checkpoint_error_path_has_no_logs(resource, caplog):
    caplog.set_level(logging.DEBUG)
    wire = Wire([page("a", modified=" ")])
    with make(wire) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, SECRET))
        _, exc = drain(run)
        assert type(exc) is errors.CheckpointError
        no_checkpoint(run)
    assert sdk_logs(caplog) == []
    all_closed(wire)


# Decided gaps: checkpoint argument type


class Lookalike:
    """Has the attributes of a checkpoint but is not a SyncCheckpoint."""

    def __init__(self, resource):
        self.resource = resource
        self.scope = SCOPES[resource]
        self.value = "v"


WRONG_CHECKPOINTS = {
    "str": lambda resource: "v",
    "json": lambda resource: json.dumps(
        {"version": 1, "resource": resource, "scope": [], "value": "v"}
    ),
    "dict": lambda resource: {"resource": resource, "scope": (), "value": "v"},
    "tuple": lambda resource: (resource, SCOPES[resource], "v"),
    "lookalike": Lookalike,
    "false": lambda resource: False,
    "zero": lambda resource: 0,
    "class": lambda resource: sdk.SyncCheckpoint,
}


@pytest.mark.parametrize(
    "build", WRONG_CHECKPOINTS.values(), ids=list(WRONG_CHECKPOINTS)
)
@pytest.mark.parametrize("resource", NAMES)
def test_checkpoint_argument_must_be_a_checkpoint(resource, build):
    wire = Wire([page("a")])
    with make(wire) as client:
        with pytest.raises(TypeError):
            start(client, resource, checkpoint=build(resource))
    assert wire.requests == []


@pytest.mark.parametrize("via", ["construction", "from_json"])
def test_swapped_scope_is_rejected_before_any_request(via, caplog):
    caplog.set_level(logging.DEBUG)
    wire = Wire([page("a")])
    swapped = (("to", "2026-01-31"), ("from", "2026-01-01"))
    with make(wire) as client:
        with pytest.raises(ValueError):
            if via == "construction":
                stored = sdk.SyncCheckpoint(
                    resource="entries", scope=swapped, value="v"
                )
            else:
                stored = sdk.SyncCheckpoint.from_json(
                    json.dumps(VALID_JSON | {"scope": [list(pair) for pair in swapped]})
                )
            client.entries.sync(**DATES, checkpoint=stored)
    assert wire.requests == []
    assert sdk_logs(caplog) == []


# Decided gaps: run lifecycle


@pytest.mark.parametrize("resource", NAMES)
def test_paused_run_resumed_to_exhaustion_releases_checkpoint(resource):
    wire = Wire(
        [
            page("a", "b", modified="zero", link=f"/{resource}?page=1"),
            page("c", modified="one"),
        ]
    )
    with make(wire) as client:
        run = start(client, resource, checkpoint=checkpoint(resource, "old"))
        for item in run:
            assert item.id == "a"
            break
        no_checkpoint(run)
        assert len(wire.requests) == 1
        assert next(run).id == "b"
        no_checkpoint(run)
        assert [item.id for item in run] == ["c"]
        assert run.checkpoint == checkpoint(resource, "zero")
    assert len(wire.requests) == 2
    all_closed(wire)


@pytest.mark.parametrize("resource", NAMES)
def test_exhausted_run_keeps_checkpoint_after_close(resource, caplog):
    caplog.set_level(logging.DEBUG)
    wire = Wire([page("a", modified="zero")])
    with make(wire) as client:
        run = start(client, resource)
        assert [item.id for item in run] == ["a"]
        made = run.checkpoint
        run.close()
        assert run.checkpoint == made == checkpoint(resource, "zero")
        with pytest.raises(StopIteration):
            next(run)
        assert run.checkpoint == made
    assert len(wire.requests) == 1
    all_closed(wire)
    assert sdk_logs(caplog) == []


@pytest.mark.parametrize("resource", NAMES)
def test_checkpoint_error_finishes_the_run(resource):
    wire = Wire([page("a", modified=None), page("b", modified="later")])
    with make(wire) as client:
        run = start(client, resource)
        with pytest.raises(errors.CheckpointError):
            next(run)
        finished(run, wire)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("resource", NAMES)
def test_client_closure_error_finishes_the_run(resource):
    wire = Wire([page("a", modified="zero", link=f"/{resource}?page=1")])
    client = make(wire)
    run = start(client, resource)
    assert next(run).id == "a"
    client.close()
    with pytest.raises(RuntimeError):
        next(run)
    finished(run, wire)
    assert len(wire.requests) == 1
    all_closed(wire)
