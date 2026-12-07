"""Issue #8 slice 1: entry create, update and delete.

Synthetic data only: recorded mock transports, injected retry policies, no
network, sleeps or wall clock. Request bodies are parsed from the exact raw
bytes, with every JSON number kept as its literal token.
"""

import base64
import builtins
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

TOKEN = "synthetic-private-token-issue8"
SECRET = "synthetic-private-marker-issue8"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ACCEPT = "application/vnd.toshl+json; version=1, application/json"
DEFAULT_TIMEOUT = {"connect": 5, "pool": 5, "read": 30, "write": 30}
CLOCK = 1_700_000_000.0
JITTER = 0.5
WRITES = ["create", "update", "delete"]
WRITE_METHOD = {"create": "POST", "update": "PUT", "delete": "DELETE"}
ENTRY_ID = "e-1"
DAY = datetime.date(2026, 1, 2)


class LocalDate(datetime.date):
    """A date subclass that is not a datetime: accepted (#5)."""


class LocalDateTime(datetime.datetime):
    """A datetime subclass: rejected (#5)."""


@dataclasses.dataclass(frozen=True)
class Num:
    """A JSON number token exactly as written on the wire."""

    token: str


def _reject_constant(name):
    raise AssertionError(f"non-finite JSON constant {name}")


def _unique_pairs(pairs):
    keys = [key for key, _ in pairs]
    assert len(set(keys)) == len(keys), "duplicate JSON key"
    return dict(pairs)


def wire_json(content):
    """Parse raw JSON bytes strictly: UTF-8, unique keys, literal number tokens."""
    return json.loads(
        content.decode("utf-8"),
        parse_float=Num,
        parse_int=Num,
        parse_constant=_reject_constant,
        object_pairs_hook=_unique_pairs,
    )


class Stream(httpx.SyncByteStream):
    """Response body that records whether the client closed it."""

    def __init__(self, content):
        self.content = content
        self.closed = False

    def __iter__(self):
        yield self.content

    def close(self):
        self.closed = True


class FailingStream(Stream):
    """Response body whose read fails with an HTTPX transport error."""

    def __init__(self, exc_type):
        super().__init__(b"")
        self.exc_type = exc_type

    def __iter__(self):
        raise self.exc_type(SECRET)
        yield b""  # pragma: no cover


class Wire(httpx.MockTransport):
    """Answers scripted steps in order and records every request it receives.

    A step is ``(status, content, headers)``, an HTTPX exception class to raise
    (the raised instance is kept in ``raised``) or
    ``("body-fails", exc_type[, status])`` for a response whose body read fails.
    """

    def __init__(self, steps):
        self.steps = list(steps)
        self.requests = []
        self.streams = []
        self.raised = []
        self.closed = False
        super().__init__(self.handle)

    def handle(self, request):
        self.requests.append(request)
        assert len(self.requests) <= len(self.steps), "unexpected request"
        step = self.steps[len(self.requests) - 1]
        if isinstance(step, type) and issubclass(step, Exception):
            if issubclass(step, httpx.RequestError):
                exc = step(SECRET, request=request)
            else:
                exc = step(SECRET)
            self.raised.append(exc)
            raise exc
        if step[0] == "body-fails":
            status = step[2] if len(step) > 2 else 200
            stream = FailingStream(step[1])
            self.streams.append(stream)
            return httpx.Response(status, stream=stream)
        status, content, headers = step
        stream = Stream(content)
        self.streams.append(stream)
        return httpx.Response(status, stream=stream, headers=headers)

    def close(self):
        self.closed = True
        super().close()


def reply(content=b"", status=200, headers=()):
    if isinstance(content, str):
        content = content.encode()
    return status, content, list(headers)


def make(wire, sleeps=None, max_retries=3, **kwargs):
    """Client whose RetryPolicy records sleeps and uses a fixed clock and jitter."""
    sleeps = [] if sleeps is None else sleeps
    kwargs.setdefault(
        "retry",
        sdk.RetryPolicy(
            max_retries=max_retries,
            sleep=sleeps.append,
            clock=lambda: CLOCK,
            jitter=lambda: JITTER,
        ),
    )
    return sdk.ToshlClient(token=TOKEN, transport=wire, **kwargs)


def texts(*values):
    rendered = "".join(repr(value) + str(value) for value in values)
    # Default reprs embed memory addresses, whose hex digits can contain the
    # numeric leak markers by chance. Addresses are not data: drop them.
    return re.sub(r"0x[0-9a-fA-F]+", "0x", rendered)


def sdk_logs(caplog):
    """Records on any logger other than httpx and httpcore; must be none."""
    return [
        record
        for record in caplog.records
        if record.name.split(".")[0] not in ("httpx", "httpcore")
    ]


def assert_quiet(caplog, capsys, recwarn):
    """No SDK log records, no stdout or stderr output and no warnings."""
    assert sdk_logs(caplog) == []
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")
    assert [str(w.message) for w in recwarn] == []


def assert_not_chained(exc):
    """M1a errors: no cause, and no reachable context."""
    assert exc.__cause__ is None
    assert exc.__context__ is None or exc.__suppress_context__ is True


def assert_unchained(exc):
    """#8 errors: raised without chaining, cause None and context suppressed."""
    assert exc.__cause__ is None
    assert exc.__suppress_context__ is True


def assert_on_origin(request, method, timeout=None):
    assert request.method == method
    assert request.url.scheme == "https"
    assert request.url.host == "api.toshl.com"
    assert request.url.port is None
    assert request.url.userinfo == b""
    assert request.headers["authorization"] == AUTH
    assert request.headers["accept"] == ACCEPT
    assert request.extensions["timeout"] == (timeout or DEFAULT_TIMEOUT)
    # No query string at all: the repeat-only update/delete modes never travel.
    assert request.url.query == b""
    assert b"?" not in request.url.raw_path
    assert "update" not in request.url.params
    assert "delete" not in request.url.params


def assert_entry_path(request, entry_id):
    raw = request.url.raw_path
    assert raw.startswith(b"/entries/")
    segment = raw[len(b"/entries/") :]
    assert segment and b"/" not in segment
    assert unquote(segment.decode("ascii")) == entry_id


def assert_json_request(request, method, timeout=None):
    assert_on_origin(request, method, timeout)
    assert request.headers["content-type"] == "application/json"
    return wire_json(request.content)


def assert_no_entry_nulls(body):
    for key, value in body.items():
        assert value is not None, key
        if key in ("currency", "split", "import"):
            assert None not in value.values(), key


# Read fixtures: raw JSON texts so that every number keeps its token.

FULL_PARTS = {
    "id": '"e-1"',
    "amount": "-12.30",
    "currency": '{"code": "EUR", "rate": 1.10, "main_rate": 0.95, "fixed": false}',
    "date": '"2026-01-02"',
    "desc": '"lunch \\u2615 caf\\u00e9"',
    "account": '"acc-1"',
    "category": '"cat-1"',
    "tags": '["t-1", "t-2", "t-1"]',
    "created": '"2026-01-02 09:00:00"',
    "modified": '"2026-01-02 10:00:00.123456"',
    "completed": "false",
    "deleted": "false",
    "split": '{"parent": "p-1", "children": ["c-1", "c-2"]}',
    "import": (
        '{"id": "imp-1", "connection": "conn-1", "memo": "memo-1",'
        ' "payee": "payee-1", "pending": false}'
    ),
    "location": '{"id": "loc-1", "latitude": 46.0569, "longitude": 14.5058}',
    "images": (
        '[{"id": "img-1", "path": "/img/1.png", "filename": "1.png",'
        ' "type": "image/png", "status": "uploaded", "caption": "receipt"}]'
    ),
    "reminders": '[{"period": "day", "number": 1, "at": "10:00"}]',
    "review": '{"type": "bank", "status": "pending"}',
    "settle": '{"status": "open", "amount": 2.50}',
    "extra": (
        '{"note": "n", "weight": 1.50, "flag": true, "none": null,'
        ' "list": [1, 2.0, "x", null], "nested": {"k": 0E+1, "neg": -0.0}}'
    ),
}
FULL_EXPECTED = {
    "id": "e-1",
    "modified": "2026-01-02 10:00:00.123456",
    "amount": Num("-12.30"),
    "currency": {"code": "EUR", "rate": Num("1.10"), "fixed": False},
    "date": "2026-01-02",
    "desc": "lunch ☕ café",
    "account": "acc-1",
    "category": "cat-1",
    "tags": ["t-1", "t-2", "t-1"],
    "completed": False,
    "split": {"parent": "p-1", "children": ["c-1", "c-2"]},
    "import": {
        "id": "imp-1",
        "connection": "conn-1",
        "memo": "memo-1",
        "payee": "payee-1",
        "pending": False,
    },
    "location": {
        "id": "loc-1",
        "latitude": Num("46.0569"),
        "longitude": Num("14.5058"),
    },
    "images": [{"id": "img-1", "caption": "receipt"}],
    "reminders": [{"period": "day", "number": Num("1"), "at": "10:00"}],
    "review": {"type": "bank", "status": "pending"},
    "settle": {"status": "open", "amount": Num("2.50")},
    "extra": {
        "note": "n",
        "weight": Num("1.50"),
        "flag": True,
        "none": None,
        "list": [Num("1"), Num("2.0"), "x", None],
        "nested": {"k": Num("0E+1"), "neg": Num("-0.0")},
    },
}
REQUIRED = ["id", "modified", "amount", "currency", "date", "account", "category"]
OPTIONAL_WRITABLE = [
    "desc",
    "tags",
    "completed",
    "split",
    "import",
    "location",
    "images",
    "reminders",
    "review",
    "settle",
    "extra",
]
REQUIRED_EXPECTED = {key: FULL_EXPECTED[key] for key in REQUIRED}
ALLOWED_EXTRA = ["location", "images", "reminders", "review", "settle", "extra"]


def entry_text(**parts):
    """Entry JSON text from raw value texts; a None part leaves the key out."""
    return "{" + ", ".join(f'"{k}": {v}' for k, v in parts.items() if v) + "}"


def required_parts(**overrides):
    parts = {key: FULL_PARTS[key] for key in REQUIRED}
    parts.update(overrides)
    return parts


def read_entry(text):
    """Parse an entry through the public #5 read, as an application would."""
    entry_id = json.loads(text)["id"]
    wire = Wire([reply(text)])
    with make(wire) as client:
        return client.entries.get(entry_id)


def base_entry(**overrides):
    fields = {
        "id": ENTRY_ID,
        "amount": Decimal("-12.30"),
        "currency": sdk.Currency(code="EUR"),
        "date": DAY,
        "account": "acc-1",
        "category": "cat-1",
        "modified": "m-1",
    }
    fields.update(overrides)
    return sdk.Entry(**fields)


BASE_BODY = {
    "id": ENTRY_ID,
    "modified": "m-1",
    "amount": Num("-12.30"),
    "currency": {"code": "EUR"},
    "date": "2026-01-02",
    "account": "acc-1",
    "category": "cat-1",
}
CREATE_REQUIRED = {
    "amount": Decimal("-12.30"),
    "currency": "EUR",
    "date": DAY,
    "account": "acc-1",
    "category": "cat-1",
}
CREATE_BODY = {
    "amount": Num("-12.30"),
    "currency": {"code": "EUR"},
    "date": "2026-01-02",
    "account": "acc-1",
    "category": "cat-1",
}
MINIMAL_READ = '{"id": "e-1", "modified": "m-1"}'


def create_request(**overrides):
    return sdk.EntryCreate(**{**CREATE_REQUIRED, **overrides})


def update_request(**changes):
    return sdk.EntryUpdate.from_entry(base_entry(), **changes)


def updated_body(entry, **changes):
    """PUT body sent for ``from_entry(entry, **changes)`` (204 reply)."""
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        assert (
            client.entries.update(sdk.EntryUpdate.from_entry(entry, **changes)) is None
        )
    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert_entry_path(request, entry.id)
    body = assert_json_request(request, "PUT")
    assert_no_entry_nulls(body)
    return body


def created_body(request_model):
    """POST body sent for an EntryCreate (201 with a Location reply)."""
    wire = Wire([reply(status=201, headers=[("Location", "/entries/new-1")])])
    with make(wire) as client:
        result = client.entries.create(request_model)
    assert result.id == "new-1"
    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert request.url.raw_path == b"/entries"
    body = assert_json_request(request, "POST")
    assert_no_entry_nulls(body)
    return body


def write_steps(kind, *steps):
    """Delete pre-reads the entry first; the other writes send one request."""
    if kind == "delete":
        return [reply(MINIMAL_READ), *steps]
    return list(steps)


def run_write(client, kind):
    if kind == "create":
        return client.entries.create(create_request())
    if kind == "update":
        return client.entries.update(update_request())
    return client.entries.delete(ENTRY_ID)


def write_requests(kind, wire):
    """The write requests, checking the pre-read count per kind."""
    gets = [request for request in wire.requests if request.method == "GET"]
    assert len(gets) == (1 if kind == "delete" else 0)
    return [request for request in wire.requests if request.method != "GET"]


# Public API shape


def test_new_names_are_exported():
    for name in ["EntryCreate", "EntryUpdate", "EntryCreated"]:
        assert isinstance(getattr(sdk, name), type)
    for name in ["UnsupportedEntryError", "WriteOutcomeUnknown"]:
        assert issubclass(getattr(errors, name), errors.ToshlError)
    assert issubclass(errors.WriteResponseError, errors.ResponseDecodeError)
    for name in ["UnsupportedEntryError", "WriteOutcomeUnknown", "WriteResponseError"]:
        assert not issubclass(getattr(errors, name), errors.HTTPError)


def test_write_outcome_unknown_is_not_a_transport_failure_subclass():
    unknown = errors.WriteOutcomeUnknown
    for base in (
        errors.ConnectionError,
        errors.TimeoutError,
        builtins.ConnectionError,
        builtins.TimeoutError,
        OSError,
        errors.HTTPError,
        errors.ResponseDecodeError,
    ):
        assert not issubclass(unknown, base), base


def test_unsupported_entry_error_is_not_an_http_or_decode_error():
    assert not issubclass(errors.UnsupportedEntryError, errors.HTTPError)
    assert not issubclass(errors.UnsupportedEntryError, errors.ResponseDecodeError)


def test_entry_create_signature_is_keyword_only():
    parameters = inspect.signature(sdk.EntryCreate).parameters
    assert set(parameters) == {
        "amount",
        "currency",
        "date",
        "account",
        "category",
        "desc",
        "tags",
        "completed",
        "custom",
    }
    for name, parameter in parameters.items():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, name
    for name in ["amount", "currency", "date", "account", "category"]:
        assert parameters[name].default is inspect.Parameter.empty, name
    for name in ["desc", "tags", "completed", "custom"]:
        assert parameters[name].default is None, name


def test_entry_create_rejects_positional_and_missing_arguments():
    with pytest.raises(TypeError):
        sdk.EntryCreate(Decimal("1"), "EUR", DAY, "a", "c")
    for name in CREATE_REQUIRED:
        kwargs = {key: value for key, value in CREATE_REQUIRED.items() if key != name}
        with pytest.raises(TypeError):
            sdk.EntryCreate(**kwargs)


@pytest.mark.parametrize(
    "name", ["repeat", "transaction", "id", "modified", "extra", "currency_code"]
)
def test_entry_create_has_no_such_field(name):
    with pytest.raises(TypeError):
        sdk.EntryCreate(**CREATE_REQUIRED, **{name: "x"})


def test_entry_create_exposes_and_freezes_fields():
    request = create_request(desc="d", tags=["t"], completed=True, custom={"k": 1})
    assert request.amount == Decimal("-12.30")
    assert request.currency == "EUR"
    assert request.date == DAY
    assert (request.account, request.category, request.desc) == ("acc-1", "cat-1", "d")
    assert list(request.tags) == ["t"]
    assert request.completed is True
    assert dict(request.custom) == {"k": 1}
    for name in ["amount", "currency", "desc", "tags", "custom", "new_attribute"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(request, name, "x")
    with pytest.raises((AttributeError, TypeError)):
        del request.amount
    assert request.amount == Decimal("-12.30")


def test_entry_create_optional_fields_default_to_none():
    request = create_request()
    assert (request.desc, request.tags, request.completed, request.custom) == (
        None,
        None,
        None,
        None,
    )


def test_entry_update_cannot_be_constructed_directly():
    for args, kwargs in [
        ((), {}),
        ((base_entry(),), {}),
        ((), {"entry": base_entry()}),
        ((), {"id": ENTRY_ID, "modified": "m-1"}),
    ]:
        with pytest.raises(TypeError):
            sdk.EntryUpdate(*args, **kwargs)


def test_from_entry_signature():
    parameters = list(inspect.signature(sdk.EntryUpdate.from_entry).parameters.values())
    first, rest = parameters[0], parameters[1:]
    assert first.kind in (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    )
    assert {parameter.name for parameter in rest} == {
        "amount",
        "currency",
        "date",
        "account",
        "category",
        "desc",
        "tags",
        "completed",
    }
    for parameter in rest:
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, parameter.name


@pytest.mark.parametrize(
    "name", ["custom", "extra", "id", "modified", "repeat", "split", "location"]
)
def test_from_entry_takes_no_other_change(name):
    with pytest.raises(TypeError):
        sdk.EntryUpdate.from_entry(base_entry(), **{name: "x"})


def test_from_entry_changes_are_keyword_only():
    with pytest.raises(TypeError):
        sdk.EntryUpdate.from_entry(base_entry(), Decimal("1"))


def test_entry_update_is_frozen():
    request = update_request()
    for name in ["id", "modified", "amount", "tags", "new_attribute"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(request, name, "x")
    assert updated_body(base_entry()) == BASE_BODY


def test_write_methods_reject_wrong_request_types_without_request():
    wire = Wire([])
    with make(wire) as client:
        for bad in [
            None,
            {"amount": Decimal("1")},
            update_request(),
            base_entry(),
        ]:
            with pytest.raises(TypeError):
                client.entries.create(bad)
        for bad in [None, base_entry(), create_request(), {"id": ENTRY_ID}]:
            with pytest.raises(TypeError):
                client.entries.update(bad)
    assert wire.requests == []


@pytest.mark.parametrize(
    "bad, exception",
    [
        (None, TypeError),
        (1, TypeError),
        (b"e-1", TypeError),
        ("", ValueError),
        ("   ", ValueError),
        ("\t\n", ValueError),
        (".", ValueError),
        ("..", ValueError),
    ],
)
def test_delete_rejects_invalid_ids_without_request(bad, exception):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(exception):
            client.entries.delete(bad)
    assert wire.requests == []


@pytest.mark.parametrize("bad", ["", "   ", ".", ".."])
def test_update_rejects_invalid_entry_ids_without_request(bad):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises((ValueError, errors.UnsupportedEntryError)):
            client.entries.update(sdk.EntryUpdate.from_entry(base_entry(id=bad)))
    assert wire.requests == []


# Create: wire body


def test_create_minimal_body_is_exact():
    assert created_body(create_request()) == CREATE_BODY


def test_create_full_body_is_exact():
    body = created_body(
        create_request(
            desc="lunch ☕ café",
            tags=["t-1", "t-2", "t-1"],
            completed=False,
            custom={"note": "n", "weight": Decimal("1.50")},
        )
    )
    assert body == {
        **CREATE_BODY,
        "desc": "lunch ☕ café",
        "tags": ["t-1", "t-2", "t-1"],
        "completed": False,
        "extra": {"note": "n", "weight": Num("1.50")},
    }


@pytest.mark.parametrize(
    "field, value, wire_key, expected",
    [
        ("desc", "d", "desc", "d"),
        ("desc", "é" * 255, "desc", "é" * 255),
        ("tags", ["x"], "tags", ["x"]),
        ("tags", ("x", "y", "x"), "tags", ["x", "y", "x"]),
        ("completed", True, "completed", True),
        ("completed", False, "completed", False),
        ("custom", {"k": "v"}, "extra", {"k": "v"}),
    ],
)
def test_create_sends_each_set_optional_field_only(field, value, wire_key, expected):
    body = created_body(create_request(**{field: value}))
    assert body == {**CREATE_BODY, wire_key: expected}


@pytest.mark.parametrize("field", ["desc", "tags", "completed", "custom"])
def test_create_omits_unset_optional_fields(field):
    body = created_body(create_request(**{field: None}))
    assert body == CREATE_BODY


@pytest.mark.parametrize(
    "field, value, wire_key",
    [("tags", [], "tags"), ("desc", "", "desc"), ("custom", {}, "extra")],
)
def test_create_sends_empty_values_as_given(field, value, wire_key):
    body = created_body(create_request(**{field: value}))
    assert body == {**CREATE_BODY, wire_key: value}


@pytest.mark.parametrize(
    "amount, token",
    [
        (5, "5"),
        (0, "0"),
        (-7, "-7"),
        (999_999_999_999_999, "999999999999999"),
        (-999_999_999_999_999, "-999999999999999"),
    ],
)
def test_create_int_amount_is_converted_exactly(amount, token):
    wire = Wire([reply(status=201, headers=[("Location", "/entries/n")])])
    with make(wire) as client:
        client.entries.create(create_request(amount=amount))
    assert wire_json(wire.requests[0].content)["amount"] == Num(token)


@pytest.mark.parametrize("amount", [10**15, -(10**15), 10**20])
def test_create_int_amount_outside_range_sends_nothing(amount):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises((TypeError, ValueError)):
            client.entries.create(create_request(amount=amount))
    assert wire.requests == []


@pytest.mark.parametrize("amount", [1.0, 1.5, -0.0, float("inf")])
def test_create_float_amount_is_rejected(amount):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises((TypeError, ValueError)):
            client.entries.create(create_request(amount=amount))
    assert wire.requests == []


def test_create_date_subclass_is_accepted():
    body = created_body(create_request(date=LocalDate(2026, 3, 4)))
    assert body == {**CREATE_BODY, "date": "2026-03-04"}


def test_create_datetime_subclass_is_rejected():
    with pytest.raises((TypeError, ValueError)):
        create_request(date=LocalDateTime(2026, 3, 4))


def cycle_dict():
    value = {"a": 1}
    value["self"] = value
    return value


def cycle_list():
    value = [1]
    value.append({"k": value})
    return {"list": value}


NON_FINITE_CUSTOM = [
    {"a": Decimal("NaN")},
    {"a": Decimal("-NaN")},
    {"a": Decimal("sNaN")},
    {"a": Decimal("Infinity")},
    {"a": Decimal("-Infinity")},
    {"a": {"b": [Decimal("Infinity")]}},
    {"a": [1, {"b": Decimal("NaN")}]},
]


@pytest.mark.parametrize(
    "custom",
    [cycle_dict, cycle_list, *[lambda c=c: c for c in NON_FINITE_CUSTOM]],
    ids=["cycle-dict", "cycle-list", *map(str, range(len(NON_FINITE_CUSTOM)))],
)
def test_create_custom_cycles_and_non_finite_raise_value_error(custom):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(ValueError):
            client.entries.create(create_request(custom=custom()))
    assert wire.requests == []


def test_create_deep_copies_tags_and_custom():
    tags = ["t-1"]
    custom = {"a": {"b": [Decimal("1.5")]}, "c": "d"}
    request = create_request(tags=tags, custom=custom)
    tags.append("late")
    tags[0] = "changed"
    custom["a"]["b"].append(Decimal("9"))
    custom["a"]["new"] = True
    custom["late"] = 1
    body = created_body(request)
    assert body == {
        **CREATE_BODY,
        "tags": ["t-1"],
        "extra": {"a": {"b": [Num("1.5")]}, "c": "d"},
    }


def test_update_deep_copies_changes_and_read_values():
    entry = base_entry(
        extra={"location": {"id": "l", "n": [1]}, "extra": {"k": {"v": "x"}}}
    )
    tags = ["t-1"]
    request = sdk.EntryUpdate.from_entry(entry, tags=tags)
    tags.append("late")
    entry.extra["location"]["n"].append(2)
    entry.extra["location"]["late"] = True
    entry.extra["extra"]["k"]["v"] = "changed"
    entry.extra["review"] = {"late": True}
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        client.entries.update(request)
    assert wire_json(wire.requests[0].content) == {
        **BASE_BODY,
        "tags": ["t-1"],
        "location": {"id": "l", "n": [Num("1")]},
        "extra": {"k": {"v": "x"}},
    }


DECIMAL_TOKENS = [
    "1.10",
    "-0.0",
    "1E+2",
    "0",
    "-0",
    "-5",
    "0.000001",
    "1E-7",
    "123456789012345.123456789",
    "-999999999999999.999999",
    "999999999999999.99",
    "0.1000000000000000055511151231257827",
    "2.500",
    "-1E-30",
]


@pytest.mark.parametrize("token", DECIMAL_TOKENS)
def test_create_amount_token_is_exact(token):
    wire = Wire([reply(status=201, headers=[("Location", "/entries/n")])])
    with make(wire) as client:
        client.entries.create(create_request(amount=Decimal(token)))
    content = wire.requests[0].content
    assert wire_json(content)["amount"] == Num(str(Decimal(token)))
    assert str(Decimal(token)).encode() in content
    assert b'"' + str(Decimal(token)).encode() + b'"' not in content


def test_create_custom_tree_is_written_verbatim():
    custom = {
        "a": Decimal("2.50"),
        "b": [Decimal("-0.0"), {"c": Decimal("1E+2")}, 3, "s", True, None],
        "d": None,
        "e": False,
        "f": {"g": {"h": [Decimal("0.000001"), -7]}},
        "": "empty key",
        "é": "☕",
    }
    body = created_body(create_request(custom=custom))
    assert body["extra"] == {
        "a": Num("2.50"),
        "b": [Num("-0.0"), {"c": Num("1E+2")}, Num("3"), "s", True, None],
        "d": None,
        "e": False,
        "f": {"g": {"h": [Num("0.000001"), Num("-7")]}},
        "": "empty key",
        "é": "☕",
    }


def test_create_body_is_utf8_json_with_headers():
    wire = Wire([reply(status=201, headers=[("Location", "/entries/n")])])
    with make(wire) as client:
        client.entries.create(create_request(desc="日本 ☕"))
    request = wire.requests[0]
    assert request.headers["content-type"] == "application/json"
    assert int(request.headers["content-length"]) == len(request.content)
    assert wire_json(request.content)["desc"] == "日本 ☕"


def test_create_respects_explicit_timeout():
    wire = Wire([reply(status=201, headers=[("Location", "/entries/n")])])
    with make(wire, timeout=7) as client:
        client.entries.create(create_request())
    timeout = {"connect": 7, "pool": 7, "read": 7, "write": 7}
    assert_json_request(wire.requests[0], "POST", timeout=timeout)


# Create: validation, nothing sent


INVALID_CREATE = [
    ("amount", None),
    ("amount", 1.5),
    ("amount", "1.5"),
    ("amount", True),
    ("amount", Decimal("NaN")),
    ("amount", Decimal("-NaN")),
    ("amount", Decimal("sNaN")),
    ("amount", Decimal("Infinity")),
    ("amount", Decimal("-Infinity")),
    ("amount", Decimal("1E+15")),
    ("amount", Decimal("-1E+15")),
    ("amount", Decimal("1000000000000000.000")),
    ("amount", Decimal("1000000000000000.01")),
    ("amount", Decimal("-1000000000000000.5")),
    ("amount", Decimal("1E+100")),
    ("currency", None),
    ("currency", ""),
    ("currency", "eur"),
    ("currency", "Eur"),
    ("currency", "E"),
    ("currency", "ABCDEFGHIJK"),
    ("currency", "EU R"),
    ("currency", " EUR"),
    ("currency", "EUR\n"),
    ("currency", "EU-R"),
    ("currency", "€UR"),
    ("currency", "EU٣"),
    ("currency", "ＥＵＲ"),
    ("currency", b"EUR"),
    ("currency", 1),
    ("date", None),
    ("date", "2026-01-02"),
    ("date", datetime.datetime(2026, 1, 2)),
    ("date", datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc)),
    ("date", 20260102),
    ("account", None),
    ("account", ""),
    ("account", " "),
    ("account", "\t\n"),
    ("account", 1),
    ("account", b"acc"),
    ("category", None),
    ("category", ""),
    ("category", "  "),
    ("category", 1),
    ("desc", "x" * 256),
    ("desc", "é" * 256),
    ("desc", 1),
    ("desc", b"d"),
    ("tags", "t"),
    ("tags", b"t"),
    ("tags", {"t"}),
    ("tags", frozenset({"t"})),
    ("tags", {"t": 1}),
    ("tags", iter(["t"])),
    ("tags", [1]),
    ("tags", [None]),
    ("tags", [b"t"]),
    ("tags", [""]),
    ("tags", [" "]),
    ("tags", ["a,b"]),
    ("tags", ["ok", ","]),
    ("completed", 1),
    ("completed", 0),
    ("completed", "true"),
    ("completed", "false"),
]


@pytest.mark.parametrize(
    "field, value",
    INVALID_CREATE,
    ids=[f"{f}-{i}" for i, (f, _) in enumerate(INVALID_CREATE)],
)
def test_create_validation_failure_sends_nothing(field, value):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises((TypeError, ValueError)):
            client.entries.create(create_request(**{field: value}))
    assert wire.requests == []


INVALID_CUSTOM = [
    {1: "x"},
    {None: "x"},
    {"a": 1.5},
    {"a": (1, 2)},
    {"a": {1, 2}},
    {"a": b"x"},
    {"a": datetime.date(2026, 1, 1)},
    {"a": object()},
    {"a": {"b": 1.5}},
    {"a": [1.5]},
    {"a": {2: "x"}},
    {"a": [{"b": [b"x"]}]},
    {"a": 1j},
    "not a mapping",
    ["a"],
    1,
]


@pytest.mark.parametrize("custom", INVALID_CUSTOM, ids=range(len(INVALID_CUSTOM)))
def test_create_custom_outside_the_tree_raises_type_error(custom):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            client.entries.create(create_request(custom=custom))
    assert wire.requests == []


VALID_CREATE = [
    ("amount", Decimal("999999999999999.99"), Num("999999999999999.99")),
    ("amount", Decimal("-999999999999999.99"), Num("-999999999999999.99")),
    ("amount", Decimal("9.99999999999999E+14"), Num("999999999999999")),
    ("amount", Decimal("1E+14"), Num("1E+14")),
    ("amount", Decimal("-0.0"), Num("-0.0")),
    ("currency", "AB", {"code": "AB"}),
    ("currency", "ABCDEFGHIJ", {"code": "ABCDEFGHIJ"}),
    ("currency", "X_1", {"code": "X_1"}),
    ("currency", "_9", {"code": "_9"}),
    ("currency", "BTC", {"code": "BTC"}),
    ("currency", "1234567890", {"code": "1234567890"}),
    ("date", datetime.date(1999, 12, 31), "1999-12-31"),
    ("date", datetime.date(2028, 2, 29), "2028-02-29"),
    ("account", "acc é 1", "acc é 1"),
    ("category", "c/1?#", "c/1?#"),
]


@pytest.mark.parametrize(
    "field, value, expected",
    VALID_CREATE,
    ids=[str(i) for i in range(len(VALID_CREATE))],
)
def test_create_accepts_boundary_values(field, value, expected):
    body = created_body(create_request(**{field: value}))
    assert body == {**CREATE_BODY, field: expected}


def test_validation_messages_are_fixed_text(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    markers = ["31415", "secretmark", "SECRETMARKX", "markertag", "27182"]
    cases = [
        {"amount": Decimal("31415926535897932384")},
        {"currency": "secretmark"},
        {"currency": "SECRETMARKX"},
        {"desc": "secretmark" * 30},
        {"tags": ["marker,tag"]},
        {"tags": [" ", "markertag"]},
        {"custom": {"secretmark": 27182.818}},
        {"account": " ", "category": "secretmark"},
    ]
    messages = []
    for case in cases:
        with pytest.raises((TypeError, ValueError)) as caught:
            create_request(**case)
        messages.append(texts(caught.value))
    entry = base_entry(desc="secretmark", tags=["markertag"])
    for change in [
        {"amount": Decimal("31415926535897932384")},
        {"currency": "secretmark"},
        {"amount": None},
        {"desc": "secretmark" * 30},
    ]:
        with pytest.raises((TypeError, ValueError)) as caught:
            sdk.EntryUpdate.from_entry(entry, **change)
        messages.append(texts(caught.value))
    rendered = "".join(messages)
    for marker in markers:
        assert marker not in rendered
    assert_quiet(caplog, capsys, recwarn)


# Create: responses


@pytest.mark.parametrize(
    "location, expected",
    [
        ("https://api.toshl.com/entries/42", "42"),
        ("/entries/42", "42"),
        ("/entries/a%2Fb", "a/b"),
        ("/entries/caf%C3%A9", "café"),
        ("/entries/a+b", "a+b"),
        ("/entries/a%2Bb", "a+b"),
        ("/entries/%3F%23", "?#"),
        ("/entries/x%25y", "x%y"),
        ("https://api.toshl.com/entries/a%20b", "a b"),
    ],
)
def test_create_id_comes_from_location(location, expected):
    wire = Wire([reply(status=201, headers=[("Location", location)])])
    with make(wire) as client:
        result = client.entries.create(create_request())
    assert type(result) is sdk.EntryCreated
    assert result.id == expected
    assert result.entry is None
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("status", [200, 201, 202, 203, 204, 299])
def test_create_any_2xx_is_success(status):
    wire = Wire([reply(status=status, headers=[("Location", "/entries/42")])])
    with make(wire) as client:
        result = client.entries.create(create_request())
    assert (result.id, result.entry) == ("42", None)
    assert len(wire.requests) == 1


CREATED_BODY = (
    '{"id": "42", "amount": -12.30, "currency": {"code": "EUR", "rate": 1.10},'
    ' "date": "2026-01-02", "account": "acc-1", "category": "cat-1",'
    ' "tags": ["t-1"], "modified": "m-2", "unknown": 1.50}'
)


def assert_created_entry(entry, entry_id="42"):
    assert type(entry) is sdk.Entry
    assert entry.id == entry_id
    assert str(entry.amount) == "-12.30"
    assert entry.currency.code == "EUR" and str(entry.currency.rate) == "1.10"
    assert entry.date == DAY
    assert entry.tags == ["t-1"]
    assert entry.modified == "m-2"
    assert entry.extra == {"unknown": Decimal("1.50")}


@pytest.mark.parametrize("status", [200, 201, 202])
def test_create_body_is_parsed_as_entry(status):
    wire = Wire([reply(CREATED_BODY, status, [("Location", "/entries/42")])])
    with make(wire) as client:
        result = client.entries.create(create_request())
    assert result.id == "42"
    assert_created_entry(result.entry)
    assert len(wire.requests) == 1


def test_create_without_location_takes_id_from_body():
    wire = Wire([reply(CREATED_BODY, 201)])
    with make(wire) as client:
        result = client.entries.create(create_request())
    assert result.id == "42"
    assert_created_entry(result.entry)


def test_create_location_and_body_ids_match_after_decoding():
    text = CREATED_BODY.replace('"id": "42"', '"id": "a/b c"')
    wire = Wire([reply(text, 201, [("Location", "/entries/a%2Fb%20c")])])
    with make(wire) as client:
        result = client.entries.create(create_request())
    assert result.id == "a/b c"
    assert_created_entry(result.entry, "a/b c")


def unusable_create(steps, entry_ids=(None,)):
    sleeps = []
    wire = Wire(steps)
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            client.entries.create(create_request())
    assert sleeps == []
    error = caught.value
    assert type(error) is errors.WriteResponseError
    assert isinstance(error, errors.ResponseDecodeError)
    assert error.status_code == steps[0][0]
    assert error.entry_id in entry_ids
    assert_unchained(error)
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)
    return error


HOSTILE_LOCATIONS = [
    "https://evil.example/entries/42",
    "http://api.toshl.com/entries/42",
    "ftp://api.toshl.com/entries/42",
    "https://api.toshl.com:443/entries/42",
    "https://api.toshl.com:8443/entries/42",
    "https://user@api.toshl.com/entries/42",
    "https://user:pw@api.toshl.com/entries/42",
    "https://api.toshl.com/entries/42?x=1",
    "/entries/42?update=all",
    "/entries/42#frag",
    "https://api.toshl.com.evil.example/entries/42",
    "https://api.toshl.com./entries/42",
    "//evil.example/entries/42",
    "entries/42",
    "/entries/",
    "/entries",
    "/entries/42/",
    "/entries/a/b",
    "/entries//42",
    "/accounts/42",
    "/v1/entries/42",
    "/Entries/42",
    "https://api.toshl.com/",
    "/entries/%2E%2E",
    "/entries/%2E",
    "/entries/..",
    "/entries/%20",
    "/entries/%09%20",
    "",
]


@pytest.mark.parametrize("location", HOSTILE_LOCATIONS)
def test_create_hostile_location_without_body_is_unusable(location):
    error = unusable_create([reply(b"", 201, [("Location", location)])])
    assert error.entry_id is None


@pytest.mark.parametrize("location", HOSTILE_LOCATIONS)
def test_create_hostile_location_with_usable_body_is_unusable(location):
    error = unusable_create([reply(CREATED_BODY, 201, [("Location", location)])])
    assert error.entry_id is None


@pytest.mark.parametrize("content", [b" ", b"\r\n", b" \t\r\n "])
def test_create_whitespace_body_counts_as_empty(content):
    wire = Wire([reply(content, 201, [("Location", "/entries/42")])])
    with make(wire) as client:
        result = client.entries.create(create_request())
    assert (result.id, result.entry) == ("42", None)


def test_create_whitespace_body_without_location_is_unusable():
    unusable_create([reply(b"  \n", 201)])


@pytest.mark.parametrize("status", [200, 201, 202, 204])
def test_create_without_location_or_body_is_unusable(status):
    error = unusable_create([reply(b"", status)])
    assert error.entry_id is None


def test_create_location_and_body_mismatch_is_unusable():
    text = CREATED_BODY.replace('"id": "42"', '"id": "43"')
    unusable_create(
        [reply(text, 201, [("Location", "/entries/42")])],
    )


def test_create_location_mismatch_is_not_percent_insensitive():
    text = CREATED_BODY.replace('"id": "42"', '"id": "a%2Fb"')
    unusable_create(
        [reply(text, 201, [("Location", "/entries/a%2Fb")])],
    )


UNUSABLE_BODIES = [
    b"not json",
    b"[]",
    b'[{"id": "42"}]',
    b'"42"',
    b"null",
    b"42",
    b'{"amount": 1}',
    b'{"id": 42}',
    b'{"id": "42", "date": "2026-13-01"}',
    b'{"id": "42", "amount": "1.0"}',
    b'{"id": "42", "amount": NaN}',
    b'{"id": "42"',
    b"\xff\xfe",
]


@pytest.mark.parametrize("content", UNUSABLE_BODIES, ids=range(len(UNUSABLE_BODIES)))
def test_create_unusable_body_with_location(content):
    unusable_create([reply(content, 201, [("Location", "/entries/42")])])


@pytest.mark.parametrize("content", UNUSABLE_BODIES, ids=range(len(UNUSABLE_BODIES)))
def test_create_unusable_body_without_location(content):
    error = unusable_create([reply(content, 201)])
    assert error.entry_id is None


def test_create_never_follows_location():
    for location in [
        "https://evil.example/entries/42",
        "https://api.toshl.com/entries/42",
    ]:
        wire = Wire([reply(CREATED_BODY, 201, [("Location", location)])])
        with make(wire) as client:
            try:
                client.entries.create(create_request())
            except errors.WriteResponseError:
                pass
        assert len(wire.requests) == 1
        assert wire.requests[0].method == "POST"
        assert wire.requests[0].url.host == "api.toshl.com"


def test_entry_created_is_frozen():
    wire = Wire([reply(CREATED_BODY, 201, [("Location", "/entries/42")])])
    with make(wire) as client:
        result = client.entries.create(create_request())
    for name in ["id", "entry", "new_attribute"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(result, name, "x")
    assert result.id == "42"


# Update: wire body


def test_update_sends_every_writable_field_read():
    entry = read_entry(entry_text(**FULL_PARTS))
    assert updated_body(entry) == FULL_EXPECTED


def test_update_of_a_constructed_entry():
    entry = base_entry(
        currency=sdk.Currency(code="EUR", rate=Decimal("1.10"), fixed=True),
        desc="d",
        tags=["t"],
        completed=True,
        split=sdk.EntrySplit(parent="p", children=["c"]),
        import_=sdk.EntryImport(id="i", pending=True),
        extra={"location": {"id": "l"}, "extra": {"k": Decimal("1.0")}},
    )
    assert updated_body(entry) == {
        **BASE_BODY,
        "currency": {"code": "EUR", "rate": Num("1.10"), "fixed": True},
        "desc": "d",
        "tags": ["t"],
        "completed": True,
        "split": {"parent": "p", "children": ["c"]},
        "import": {"id": "i", "pending": True},
        "location": {"id": "l"},
        "extra": {"k": Num("1.0")},
    }


@pytest.mark.parametrize("key", OPTIONAL_WRITABLE)
def test_update_preserves_each_writable_field(key):
    entry = read_entry(entry_text(**required_parts(**{key: FULL_PARTS[key]})))
    assert updated_body(entry) == {**REQUIRED_EXPECTED, key: FULL_EXPECTED[key]}


@pytest.mark.parametrize(
    "key, text, expected",
    [
        ("amount", "0", Num("0")),
        ("amount", "-0.0", Num("-0.0")),
        ("amount", "1E+2", Num("1E+2")),
        ("amount", "12345678901234.567890", Num("12345678901234.567890")),
        (
            "currency",
            '{"code": "EUR", "rate": 1.5}',
            {"code": "EUR", "rate": Num("1.5")},
        ),
        ("currency", '{"code": "EUR", "fixed": true}', {"code": "EUR", "fixed": True}),
        ("currency", '{"code": "X_1", "main_rate": 2}', {"code": "X_1"}),
        ("completed", "true", True),
        ("completed", "0", False),
        ("tags", '["only"]', ["only"]),
        ("split", '{"parent": "p", "children": null}', {"parent": "p"}),
        (
            "import",
            '{"id": "i", "memo": null, "pending": true}',
            {"id": "i", "pending": True},
        ),
        ("images", "[]", []),
        ("reminders", "[]", []),
        ("extra", "{}", {}),
        (
            "extra",
            '{"deep": {"n": [1.10, {"m": -0.0}]}}',
            {"deep": {"n": [Num("1.10"), {"m": Num("-0.0")}]}},
        ),
    ],
)
def test_update_round_trips_falsy_and_exact_values(key, text, expected):
    parts = required_parts()
    parts[key] = text
    body = updated_body(read_entry(entry_text(**parts)))
    assert body[key] == expected
    assert {k: v for k, v in body.items() if k != key} == {
        k: v for k, v in REQUIRED_EXPECTED.items() if k != key
    }


def test_update_never_sends_read_only_fields():
    parts = required_parts(
        created='"2026-01-01 00:00:00"',
        deleted="false",
        currency='{"code": "EUR", "rate": 1.1, "main_rate": 0.9, "fixed": false}',
        images=(
            '[{"id": "a", "path": "/p", "filename": "f", "type": "t", "status": "s"},'
            ' {"path": "/q", "status": "s", "kept": 1}]'
        ),
    )
    body = updated_body(read_entry(entry_text(**parts)))
    assert "created" not in body and "deleted" not in body
    assert body["currency"] == {"code": "EUR", "rate": Num("1.1"), "fixed": False}
    assert body["images"] == [{"id": "a"}, {"kept": Num("1")}]
    for legacy in ["0", "null"]:
        body = updated_body(read_entry(entry_text(**required_parts(deleted=legacy))))
        assert body == REQUIRED_EXPECTED


def test_update_omits_fields_read_as_null():
    nulls = {key: "null" for key in OPTIONAL_WRITABLE}
    nulls.update(created="null", deleted="null")
    body = updated_body(read_entry(entry_text(**required_parts(**nulls))))
    assert body == REQUIRED_EXPECTED


def test_update_omits_fields_missing_from_the_read():
    body = updated_body(read_entry(entry_text(**required_parts())))
    assert body == REQUIRED_EXPECTED


@pytest.mark.parametrize(
    "entry_id",
    ["e-1", "a/b", "a?b", "a#b", "%41", "café", " x ", "a+b", "...", "a.b"],
)
def test_update_id_is_verbatim_and_one_path_segment(entry_id):
    body = updated_body(base_entry(id=entry_id))
    assert body["id"] == entry_id


@pytest.mark.parametrize(
    "modified",
    ["m-1", "2026-01-02 10:00:00.123456", " padded ", "2026-01-02T10:00:00+00:00", "é"],
)
def test_update_sends_modified_verbatim(modified):
    body = updated_body(base_entry(modified=modified))
    assert body["modified"] == modified


def test_update_sends_currency_extra_raw():
    currency = sdk.Currency(
        code="EUR",
        rate=Decimal("1.10"),
        main_rate=Decimal("0.9"),
        fixed=False,
        extra={"symbolic": "x", "weight": Decimal("2.50")},
    )
    body = updated_body(base_entry(currency=currency))
    assert body["currency"] == {
        "code": "EUR",
        "rate": Num("1.10"),
        "fixed": False,
        "symbolic": "x",
        "weight": Num("2.50"),
    }


def test_update_has_no_query_and_one_request():
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        client.entries.update(update_request())
    assert [request.method for request in wire.requests] == ["PUT"]
    request = wire.requests[0]
    assert_on_origin(request, "PUT")
    assert request.url.raw_path == b"/entries/e-1"


# Update: changes


FULL_CHANGES = [
    ("amount", Decimal("7.000"), "amount", Num("7.000")),
    ("amount", Decimal("-0.0"), "amount", Num("-0.0")),
    ("date", datetime.date(2026, 2, 3), "date", "2026-02-03"),
    ("account", "acc-2", "account", "acc-2"),
    ("category", "cat-2", "category", "cat-2"),
    ("desc", "new", "desc", "new"),
    ("desc", "é" * 255, "desc", "é" * 255),
    ("tags", ("x", "y", "x"), "tags", ["x", "y", "x"]),
    ("completed", True, "completed", True),
]


@pytest.mark.parametrize(
    "name, value, key, expected",
    FULL_CHANGES,
    ids=[str(i) for i in range(len(FULL_CHANGES))],
)
def test_update_change_replaces_only_that_field(name, value, key, expected):
    entry = read_entry(entry_text(**FULL_PARTS))
    assert updated_body(entry, **{name: value}) == {**FULL_EXPECTED, key: expected}


def test_update_with_no_changes_keeps_everything():
    entry = read_entry(entry_text(**FULL_PARTS))
    assert updated_body(entry) == FULL_EXPECTED


@pytest.mark.parametrize("name", ["desc", "tags", "completed"])
def test_update_none_clears_and_omits(name):
    entry = read_entry(entry_text(**FULL_PARTS))
    expected = {key: value for key, value in FULL_EXPECTED.items() if key != name}
    assert updated_body(entry, **{name: None}) == expected


@pytest.mark.parametrize("name, value", [("tags", []), ("desc", "")])
def test_update_empty_change_is_sent_as_given(name, value):
    entry = read_entry(entry_text(**FULL_PARTS))
    assert updated_body(entry, **{name: value}) == {**FULL_EXPECTED, name: value}


@pytest.mark.parametrize(
    "key, text, expected",
    [
        ("desc", '""', ""),
        ("desc", json.dumps("x" * 300), "x" * 300),
        ("desc", '"  padded  "', "  padded  "),
        ("tags", "[]", []),
        ("tags", '[" t-1 ", "\\t", "", "a,b"]', [" t-1 ", "\t", "", "a,b"]),
        ("account", '" acc-1 "', " acc-1 "),
        ("category", '"\\tcat-1\\n"', "\tcat-1\n"),
        ("currency", '{"code": "eur"}', {"code": "eur"}),
        ("currency", '{"code": "EUR", "rate": 0}', {"code": "EUR", "rate": Num("0")}),
        (
            "currency",
            '{"code": "EUR", "rate": 0.0}',
            {"code": "EUR", "rate": Num("0.0")},
        ),
        ("amount", "1E+20", Num("1E+20")),
        ("split", '{"parent": "p", "children": []}', {"parent": "p", "children": []}),
        ("split", '{"children": []}', {"children": []}),
        ("import", '{"memo": "", "payee": " "}', {"memo": "", "payee": " "}),
    ],
)
def test_update_copies_read_values_verbatim(key, text, expected):
    parts = required_parts()
    parts[key] = text
    body = updated_body(read_entry(entry_text(**parts)))
    assert body == {**REQUIRED_EXPECTED, key: expected}


def test_update_keeps_unknown_nested_keys():
    parts = required_parts(
        currency=(
            '{"code": "EUR", "rate": 1.10, "main_rate": 0.9, "fixed": true,'
            ' "symbol": "E", "weight": 2.50, "deep": {"n": null}}'
        ),
        split='{"parent": "p", "children": ["c"], "future": 1.5, "flag": false}',
        **{"import": '{"id": "i", "pending": true, "bank": "b", "extra": {"x": 1}}'},
    )
    body = updated_body(read_entry(entry_text(**parts)))
    assert body == {
        **REQUIRED_EXPECTED,
        "currency": {
            "code": "EUR",
            "rate": Num("1.10"),
            "fixed": True,
            "symbol": "E",
            "weight": Num("2.50"),
            "deep": {"n": None},
        },
        "split": {
            "parent": "p",
            "children": ["c"],
            "future": Num("1.5"),
            "flag": False,
        },
        "import": {"id": "i", "pending": True, "bank": "b", "extra": {"x": Num("1")}},
    }


def test_update_same_currency_code_is_no_change():
    currency = sdk.Currency(
        code="EUR",
        rate=Decimal("1.10"),
        main_rate=Decimal("0.9"),
        fixed=True,
        extra={"symbol": "E"},
    )
    body = updated_body(base_entry(currency=currency), currency="EUR")
    assert body["currency"] == {
        "code": "EUR",
        "rate": Num("1.10"),
        "fixed": True,
        "symbol": "E",
    }


def test_update_new_currency_code_sends_only_the_code():
    currency = sdk.Currency(
        code="EUR", rate=Decimal("1.10"), fixed=True, extra={"symbol": "E"}
    )
    body = updated_body(base_entry(currency=currency), currency="USD")
    assert body == {**BASE_BODY, "currency": {"code": "USD"}}


def test_update_int_amount_change_is_exact():
    body = updated_body(base_entry(), amount=123_456_789_012_345)
    assert body == {**BASE_BODY, "amount": Num("123456789012345")}


def test_update_date_subclass_change_is_accepted():
    body = updated_body(base_entry(), date=LocalDate(2026, 3, 4))
    assert body == {**BASE_BODY, "date": "2026-03-04"}


def test_update_currency_change_drops_rate_and_fixed():
    entry = read_entry(entry_text(**FULL_PARTS))
    body = updated_body(entry, currency="USD")
    assert body == {**FULL_EXPECTED, "currency": {"code": "USD"}}


def test_update_several_changes():
    entry = read_entry(entry_text(**FULL_PARTS))
    body = updated_body(
        entry,
        amount=Decimal("1E+2"),
        currency="GBP",
        date=datetime.date(2025, 12, 31),
        account="a2",
        category="c2",
        desc=None,
        tags=["z"],
        completed=None,
    )
    expected = {
        key: value
        for key, value in FULL_EXPECTED.items()
        if key not in ("desc", "completed")
    }
    expected.update(
        amount=Num("1E+2"),
        currency={"code": "GBP"},
        date="2025-12-31",
        account="a2",
        category="c2",
        tags=["z"],
    )
    assert body == expected


@pytest.mark.parametrize("name", ["amount", "currency", "date", "account", "category"])
def test_update_none_on_required_field_raises_value_error(name):
    with pytest.raises(ValueError):
        sdk.EntryUpdate.from_entry(base_entry(), **{name: None})


INVALID_CHANGES = [
    ("amount", 1.5),
    ("amount", 2.0),
    ("amount", 10**15),
    ("amount", "1"),
    ("amount", True),
    ("amount", Decimal("NaN")),
    ("amount", Decimal("Infinity")),
    ("amount", Decimal("1E+15")),
    ("amount", Decimal("-1E+15")),
    ("currency", "usd"),
    ("currency", "U"),
    ("currency", "USD\n"),
    ("currency", "ABCDEFGHIJK"),
    ("currency", 1),
    ("date", "2026-01-02"),
    ("date", datetime.datetime(2026, 1, 2)),
    ("date", LocalDateTime(2026, 1, 2)),
    ("account", ""),
    ("account", " "),
    ("account", 1),
    ("category", ""),
    ("category", "\n"),
    ("desc", "x" * 256),
    ("desc", 1),
    ("tags", "t"),
    ("tags", {"t"}),
    ("tags", [""]),
    ("tags", ["a,b"]),
    ("tags", [1]),
    ("completed", 1),
    ("completed", "true"),
]


@pytest.mark.parametrize(
    "name, value",
    INVALID_CHANGES,
    ids=[f"{n}-{i}" for i, (n, _) in enumerate(INVALID_CHANGES)],
)
def test_update_invalid_change_raises_without_request(name, value):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises((TypeError, ValueError)):
            client.entries.update(
                sdk.EntryUpdate.from_entry(base_entry(), **{name: value})
            )
    assert wire.requests == []


# Update: unsupported entries


UNSUPPORTED = {
    "repeat": {"repeat": sdk.EntryRepeat(id="r")},
    "empty-repeat": {"repeat": sdk.EntryRepeat()},
    "transaction": {"transaction": sdk.EntryTransaction(id="t")},
    "empty-transaction": {"transaction": sdk.EntryTransaction()},
    "deleted": {"deleted": True},
    "no-modified": {"modified": None},
    "empty-modified": {"modified": ""},
    "blank-modified": {"modified": "   "},
    "whitespace-modified": {"modified": "\t\n"},
    "no-amount": {"amount": None},
    "no-currency": {"currency": None},
    "no-date": {"date": None},
    "no-account": {"account": None},
    "no-category": {"category": None},
    "unknown-extra": {"extra": {"unknown": 1}},
    "name-extra": {"extra": {"name": "n"}},
    "created-extra": {"extra": {"created": "c"}},
    "mixed-extra": {"extra": {"location": {}, "future": True}},
    "null-unknown-extra": {"extra": {"future": None}},
}


@pytest.mark.parametrize("case", list(UNSUPPORTED))
def test_from_entry_refuses_unsupported_entries(case, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    wire = Wire([])
    with make(wire):
        with pytest.raises(errors.UnsupportedEntryError) as caught:
            sdk.EntryUpdate.from_entry(base_entry(**UNSUPPORTED[case]))
    assert type(caught.value) is errors.UnsupportedEntryError
    assert_unchained(caught.value)
    assert wire.requests == []
    assert_quiet(caplog, capsys, recwarn)


@pytest.mark.parametrize(
    "key, text",
    [
        ("repeat", '{"id": "r", "frequency": "monthly"}'),
        ("repeat", "{}"),
        ("transaction", '{"id": "t", "account": "a2"}'),
        ("deleted", "true"),
        ("deleted", "1"),
        ("modified", '""'),
        ("modified", "null"),
        ("future_field", '"x"'),
        ("name", '"n"'),
    ],
)
def test_from_entry_refuses_unsupported_reads(key, text):
    parts = required_parts()
    parts[key] = text
    entry = read_entry(entry_text(**parts))
    with pytest.raises(errors.UnsupportedEntryError):
        sdk.EntryUpdate.from_entry(entry)


@pytest.mark.parametrize("key", ["amount", "currency", "date", "account", "category"])
def test_from_entry_refuses_missing_required_read_without_change(key):
    parts = required_parts()
    del parts[key]
    entry = read_entry(entry_text(**parts))
    with pytest.raises(errors.UnsupportedEntryError):
        sdk.EntryUpdate.from_entry(entry)


@pytest.mark.parametrize(
    "key, change, expected",
    [
        ("amount", Decimal("5"), Num("5")),
        ("currency", "USD", {"code": "USD"}),
        ("date", datetime.date(2026, 3, 4), "2026-03-04"),
        ("account", "acc-9", "acc-9"),
        ("category", "cat-9", "cat-9"),
    ],
)
def test_from_entry_change_supplies_missing_required_field(key, change, expected):
    entry = base_entry(**{key: None})
    assert updated_body(entry, **{key: change}) == {**BASE_BODY, key: expected}


@pytest.mark.parametrize("key", ALLOWED_EXTRA)
def test_from_entry_accepts_each_allowed_extra_key(key):
    if key in ("images", "reminders"):
        value, expected = [{"raw": Decimal("1.10")}], [{"raw": Num("1.10")}]
    else:
        value, expected = {"raw": Decimal("1.10")}, {"raw": Num("1.10")}
    body = updated_body(base_entry(extra={key: value}))
    assert body == {**BASE_BODY, key: expected}


def test_from_entry_accepts_not_deleted_flags():
    for deleted in (False, None):
        assert updated_body(base_entry(deleted=deleted)) == BASE_BODY


# Update: responses


UPDATED_BODY = CREATED_BODY.replace('"id": "42"', '"id": "e-1"')


@pytest.mark.parametrize("status", [200, 201, 202, 203])
def test_update_returns_parsed_entry(status):
    wire = Wire([reply(UPDATED_BODY, status)])
    with make(wire) as client:
        result = client.entries.update(update_request())
    assert_created_entry(result, "e-1")
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("status", [200, 202, 204, 299])
def test_update_empty_body_returns_none(status):
    wire = Wire([reply(b"", status)])
    with make(wire) as client:
        assert client.entries.update(update_request()) is None
    assert len(wire.requests) == 1


@pytest.mark.parametrize("content", UNUSABLE_BODIES, ids=range(len(UNUSABLE_BODIES)))
def test_update_unusable_body(content):
    sleeps = []
    wire = Wire([reply(content, 200)])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            client.entries.update(update_request())
    assert sleeps == []
    assert type(caught.value) is errors.WriteResponseError
    assert caught.value.status_code == 200
    assert caught.value.entry_id == ENTRY_ID
    assert_unchained(caught.value)
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("status", [200, 201, 202])
@pytest.mark.parametrize("other", ["e-2", "E-1", " e-1", "e-1 "])
def test_update_response_with_another_id_is_unusable(status, other):
    text = UPDATED_BODY.replace('"id": "e-1"', json.dumps({"id": other})[1:-1])
    wire = Wire([reply(text, status)])
    with make(wire) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            client.entries.update(update_request())
    assert type(caught.value) is errors.WriteResponseError
    assert caught.value.status_code == status
    assert_unchained(caught.value)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("status", [200, 202, 204])
@pytest.mark.parametrize("content", [b" ", b"\n", b" \t\r\n "])
def test_update_whitespace_body_returns_none(status, content):
    wire = Wire([reply(content, status)])
    with make(wire) as client:
        assert client.entries.update(update_request()) is None
    assert len(wire.requests) == 1


def test_update_never_follows_location():
    wire = Wire([reply(b"", 204, [("Location", "https://evil.example/entries/e-1")])])
    with make(wire) as client:
        assert client.entries.update(update_request()) is None
    assert len(wire.requests) == 1


# Delete


def assert_delete_flow(wire, entry_id=ENTRY_ID):
    get, delete = wire.requests
    assert_on_origin(get, "GET")
    assert_on_origin(delete, "DELETE")
    assert_entry_path(get, entry_id)
    assert_entry_path(delete, entry_id)
    assert get.url.raw_path == delete.url.raw_path
    assert delete.content == b""


@pytest.mark.parametrize("status", [200, 202, 204, 299])
def test_delete_pre_reads_then_deletes(status):
    wire = Wire([reply(entry_text(**FULL_PARTS)), reply(b"", status)])
    with make(wire) as client:
        assert client.entries.delete(ENTRY_ID) is None
    assert_delete_flow(wire)
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("entry_id", ["a/b", "a?b", "a#b", "%41", "café", " x ", "a+b"])
def test_delete_id_is_one_path_segment(entry_id):
    text = json.dumps({"id": entry_id})
    wire = Wire([reply(text), reply(b"", 204)])
    with make(wire) as client:
        client.entries.delete(entry_id)
    assert_delete_flow(wire, entry_id)


@pytest.mark.parametrize(
    "key, text",
    [
        ("repeat", '{"id": "r", "frequency": "monthly"}'),
        ("repeat", "{}"),
        ("transaction", '{"id": "t", "account": "a2"}'),
        ("transaction", "{}"),
    ],
)
def test_delete_refuses_repeats_and_transfers(key, text):
    wire = Wire([reply(entry_text(**required_parts(**{key: text})))])
    with make(wire) as client:
        with pytest.raises(errors.UnsupportedEntryError) as caught:
            client.entries.delete(ENTRY_ID)
    assert type(caught.value) is errors.UnsupportedEntryError
    assert_unchained(caught.value)
    assert [request.method for request in wire.requests] == ["GET"]
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize(
    "text",
    [
        '{"id": "e-1", "repeat": null, "transaction": null}',
        '{"id": "e-1"}',
        '{"id": "e-1", "future_field": 1, "name": "n"}',
        '{"id": "e-1", "modified": ""}',
    ],
)
def test_delete_checks_only_repeat_and_transaction(text):
    wire = Wire([reply(text), reply(b"", 204)])
    with make(wire) as client:
        assert client.entries.delete(ENTRY_ID) is None
    assert_delete_flow(wire)


@pytest.mark.parametrize("other", ["e-2", "E-1", " e-1", "e-1 ", ""])
def test_delete_pre_read_with_another_id_sends_no_delete(other):
    sleeps = []
    wire = Wire([reply(json.dumps({"id": other}))])
    with make(wire, sleeps) as client:
        with pytest.raises(errors.ResponseDecodeError) as caught:
            client.entries.delete(ENTRY_ID)
    assert not isinstance(caught.value, errors.WriteResponseError)
    assert [request.method for request in wire.requests] == ["GET"]
    assert sleeps == []


@pytest.mark.parametrize(
    "first, expected_sleep",
    [
        (reply(b"", 503), JITTER * 0.5),
        (reply(b"", 429, [("Retry-After", "2")]), 2.0),
        (httpx.ConnectError, JITTER * 0.5),
        (httpx.ReadTimeout, JITTER * 0.5),
    ],
    ids=["503", "429", "connect", "read-timeout"],
)
def test_delete_pre_read_retries_under_policy(first, expected_sleep):
    sleeps = []
    wire = Wire([first, reply(MINIMAL_READ), reply(b"", 204)])
    with make(wire, sleeps) as client:
        assert client.entries.delete(ENTRY_ID) is None
    assert [request.method for request in wire.requests] == ["GET", "GET", "DELETE"]
    assert sleeps == [expected_sleep]


def test_delete_pre_read_exhaustion_sends_no_delete():
    sleeps = []
    wire = Wire([reply(b"", 503)] * 3)
    with make(wire, sleeps, max_retries=2) as client:
        with pytest.raises(errors.ServerError):
            client.entries.delete(ENTRY_ID)
    assert [request.method for request in wire.requests] == ["GET"] * 3
    assert len(sleeps) == 2


@pytest.mark.parametrize(
    "step, exception",
    [
        (reply(b'{"id": "error.missing"}', 404), errors.NotFoundError),
        (reply(b"", 403), errors.PermissionDeniedError),
        (reply(b"", 409), errors.ConflictError),
        (reply(b"[]"), errors.ResponseDecodeError),
        (reply(b"not json"), errors.ResponseDecodeError),
        (reply(MINIMAL_READ, 204), errors.ResponseDecodeError),
    ],
    ids=["404", "403", "409", "array", "not-json", "204"],
)
def test_delete_pre_read_failure_sends_no_delete(step, exception):
    sleeps = []
    wire = Wire([step])
    with make(wire, sleeps) as client:
        with pytest.raises(exception) as caught:
            client.entries.delete(ENTRY_ID)
    assert type(caught.value) is exception
    assert [request.method for request in wire.requests] == ["GET"]
    assert sleeps == []


# Errors: exactly one write request, no sleep


ERROR_BODY = json.dumps(
    {
        "id": "error.synthetic",
        "description": "synthetic description",
        "fields": [{"field": "modified", "error": "changed"}],
    }
).encode()
STATUS_ERRORS = [
    (400, errors.ValidationError),
    (401, errors.AuthenticationError),
    (403, errors.PermissionDeniedError),
    (404, errors.NotFoundError),
    (409, errors.ConflictError),
    (418, errors.HTTPError),
    (429, errors.RateLimitError),
    (500, errors.ServerError),
    (501, errors.ServerError),
    (502, errors.ServerError),
    (503, errors.ServerError),
    (504, errors.ServerError),
    (507, errors.ServerError),
    (301, errors.HTTPError),
    (302, errors.HTTPError),
    (303, errors.HTTPError),
    (307, errors.HTTPError),
    (308, errors.HTTPError),
]


@pytest.mark.parametrize("kind", WRITES)
@pytest.mark.parametrize("status, exception", STATUS_ERRORS)
def test_write_http_errors_are_never_retried(kind, status, exception):
    sleeps = []
    headers = [
        ("Retry-After", "2"),
        ("Location", "https://api.toshl.com/entries/e-1"),
        ("X-RateLimit-Limit", "100"),
        ("X-RateLimit-Remaining", "7"),
    ]
    wire = Wire(write_steps(kind, reply(ERROR_BODY, status, headers)))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(exception) as caught:
            run_write(client, kind)
        assert client.rate_limit == sdk.RateLimit(limit=100, remaining=7)
    error = caught.value
    assert type(error) is exception
    assert error.status_code == status
    assert error.error_id == "error.synthetic"
    assert error.description == "synthetic description"
    assert error.fields == [{"field": "modified", "error": "changed"}]
    assert error.retry_after == 2
    writes = write_requests(kind, wire)
    assert [request.method for request in writes] == [WRITE_METHOD[kind]]
    assert sleeps == []
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("kind", WRITES)
@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize(
    "value, parsed",
    [("0", 0), ("2", 2), ("Tue, 14 Nov 2023 22:13:30 GMT", 10)],
)
def test_write_retry_after_is_parsed_without_sleep(kind, status, value, parsed):
    # The HTTP-date is CLOCK + 10 seconds.
    sleeps = []
    wire = Wire(write_steps(kind, reply(b"", status, [("Retry-After", value)])))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.HTTPError) as caught:
            run_write(client, kind)
    assert caught.value.retry_after == parsed
    assert len(write_requests(kind, wire)) == 1
    assert sleeps == []


@pytest.mark.parametrize("kind", WRITES)
@pytest.mark.parametrize("status", [429, 500, 503])
def test_write_errors_without_retry_after_never_sleep(kind, status):
    sleeps = []
    wire = Wire(write_steps(kind, reply(b"<html>", status)))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.HTTPError) as caught:
            run_write(client, kind)
    assert caught.value.status_code == status
    assert caught.value.error_id is None and caught.value.fields == []
    assert len(write_requests(kind, wire)) == 1
    assert sleeps == []


@pytest.mark.parametrize("kind", WRITES)
def test_write_redirect_is_not_followed(kind):
    wire = Wire(
        write_steps(kind, reply(b"", 307, [("Location", "https://evil.example/x")]))
    )
    with make(wire) as client:
        with pytest.raises(errors.HTTPError) as caught:
            run_write(client, kind)
    assert type(caught.value) is errors.HTTPError
    assert all(request.url.host == "api.toshl.com" for request in wire.requests)
    assert len(write_requests(kind, wire)) == 1


# Transport failures


NOT_SENT = [
    (httpx.ConnectError, errors.ConnectionError),
    (httpx.ConnectTimeout, errors.TimeoutError),
    (httpx.PoolTimeout, errors.TimeoutError),
]
OUTCOME_UNKNOWN = [
    httpx.ReadTimeout,
    httpx.WriteTimeout,
    httpx.ReadError,
    httpx.WriteError,
    httpx.CloseError,
    httpx.RemoteProtocolError,
    httpx.LocalProtocolError,
    httpx.ProxyError,
    httpx.UnsupportedProtocol,
    httpx.TransportError,
    httpx.NetworkError,
    httpx.TimeoutException,
    httpx.ProtocolError,
    httpx.DecodingError,
    httpx.TooManyRedirects,
    httpx.RequestError,
    OSError,
    builtins.ConnectionError,
    builtins.TimeoutError,
    ConnectionResetError,
    BrokenPipeError,
]


@pytest.mark.parametrize("kind", WRITES)
@pytest.mark.parametrize("exc_type, exception", NOT_SENT)
def test_write_not_sent_failures_raise_m1a_errors_once(kind, exc_type, exception):
    sleeps = []
    wire = Wire(write_steps(kind, exc_type))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(exception) as caught:
            run_write(client, kind)
    error = caught.value
    assert type(error) is exception
    assert error.transport_error is wire.raised[-1]
    assert_not_chained(error)
    assert not isinstance(error, errors.WriteOutcomeUnknown)
    assert len(write_requests(kind, wire)) == 1
    assert sleeps == []


def assert_outcome_unknown(error, kind, transport_error):
    assert type(error) is errors.WriteOutcomeUnknown
    assert not isinstance(error, (errors.ConnectionError, errors.TimeoutError))
    assert not isinstance(error, (builtins.ConnectionError, builtins.TimeoutError))
    assert error.method == WRITE_METHOD[kind]
    assert error.entry_id == (None if kind == "create" else ENTRY_ID)
    assert error.transport_error is transport_error
    assert_unchained(error)
    assert SECRET not in texts(error)


@pytest.mark.parametrize("kind", WRITES)
@pytest.mark.parametrize("exc_type", OUTCOME_UNKNOWN)
def test_write_other_transport_failures_are_outcome_unknown(kind, exc_type):
    sleeps = []
    wire = Wire(write_steps(kind, exc_type))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteOutcomeUnknown) as caught:
            run_write(client, kind)
    assert_outcome_unknown(caught.value, kind, wire.raised[-1])
    assert len(write_requests(kind, wire)) == 1
    assert sleeps == []


@pytest.mark.parametrize("kind", WRITES)
@pytest.mark.parametrize("status", [200, 201, 204, 400, 404, 409, 429, 500, 503])
@pytest.mark.parametrize(
    "exc_type", [httpx.ReadError, httpx.ReadTimeout, httpx.RemoteProtocolError, OSError]
)
def test_write_failure_while_reading_the_response_is_outcome_unknown(
    kind, status, exc_type
):
    sleeps = []
    wire = Wire(write_steps(kind, ("body-fails", exc_type, status)))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteOutcomeUnknown) as caught:
            run_write(client, kind)
    error = caught.value
    assert type(error) is errors.WriteOutcomeUnknown
    assert error.method == WRITE_METHOD[kind]
    assert error.entry_id == (None if kind == "create" else ENTRY_ID)
    assert isinstance(error.transport_error, exc_type)
    assert_unchained(error)
    assert len(write_requests(kind, wire)) == 1
    assert sleeps == []


def test_outcome_unknown_is_not_caught_by_read_retry_handlers():
    wire = Wire([httpx.ReadTimeout])
    with make(wire) as client:
        try:
            client.entries.create(create_request())
        except (errors.ConnectionError, errors.TimeoutError):  # pragma: no cover
            pytest.fail("outcome-unknown write caught as a transport failure")
        except errors.WriteOutcomeUnknown:
            pass
    assert len(wire.requests) == 1


# Privacy, logs and output


MARK_AMOUNT = Decimal("31415.9265")
MARK_DATE = datetime.date(1987, 6, 5)
MARKERS = [
    "31415",
    "9265",
    "1987",
    "desc-marker8",
    "tag-marker8",
    "acct-marker8",
    "cat-marker8",
    "id-marker8",
    "mod-marker8",
    "custom-key8",
    "custom-val8",
    "loc-marker8",
    "body-marker8",
    TOKEN,
    SECRET,
]


def marked_create():
    return sdk.EntryCreate(
        amount=MARK_AMOUNT,
        currency="EUR",
        date=MARK_DATE,
        account="acct-marker8",
        category="cat-marker8",
        desc="desc-marker8",
        tags=["tag-marker8"],
        completed=True,
        custom={"custom-key8": "custom-val8"},
    )


def marked_entry():
    return sdk.Entry(
        id="id-marker8",
        amount=MARK_AMOUNT,
        currency=sdk.Currency(code="EUR"),
        date=MARK_DATE,
        desc="desc-marker8",
        account="acct-marker8",
        category="cat-marker8",
        modified="mod-marker8",
        tags=["tag-marker8"],
        extra={"extra": {"custom-key8": "custom-val8"}, "location": "loc-marker8"},
    )


MARKED_BODY = json.dumps(
    {
        "id": "id-marker8",
        "amount": 31415.9265,
        "desc": "desc-marker8 body-marker8",
        "date": "1987-06-05",
        "tags": ["tag-marker8"],
        "modified": "mod-marker8",
    }
).encode()


def assert_private(*values):
    rendered = texts(*values)
    for marker in MARKERS:
        assert marker not in rendered, marker


def test_models_and_results_are_private(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    create = marked_create()
    update = sdk.EntryUpdate.from_entry(marked_entry())
    changed = sdk.EntryUpdate.from_entry(
        marked_entry(), desc="desc-marker8", amount=MARK_AMOUNT, tags=["tag-marker8"]
    )
    wire = Wire(
        [
            reply(MARKED_BODY, 201, [("Location", "/entries/id-marker8")]),
            reply(MARKED_BODY, 200),
            reply(MARKED_BODY, 200),
            reply(b"", 204),
        ]
    )
    with make(wire) as client:
        created = client.entries.create(create)
        updated = client.entries.update(update)
        client.entries.delete("id-marker8")
        assert_private(
            create, update, changed, created, updated, client, client.entries
        )
    assert created.id == "id-marker8" and updated.id == "id-marker8"
    assert_quiet(caplog, capsys, recwarn)


def write_errors():
    """One error of each kind raised by a write, built from marked data."""
    hostile = "https://evil.example/entries/loc-marker8?q=body-marker8"
    failures = []
    for kind, steps in [
        ("create", [reply(MARKED_BODY, 400, [("Location", hostile)])]),
        ("update", [reply(b'{"id": "id-marker8", "date": "body-marker8"}', 200)]),
        ("create", [reply(b"body-marker8 31415", 201, [("Location", hostile)])]),
        ("create", [reply(MARKED_BODY, 201, [("Location", "/entries/loc-marker8")])]),
        ("create", [httpx.ReadTimeout]),
        ("update", [httpx.RemoteProtocolError]),
        ("update", [httpx.ConnectError]),
        ("delete", [reply(MARKED_BODY), httpx.WriteError]),
        ("delete", [reply(b'{"id": "id-marker8", "repeat": {"id": "loc-marker8"}}')]),
        ("delete", [reply(MARKED_BODY), reply(MARKED_BODY, 409)]),
        ("update", [reply(MARKED_BODY, 503)]),
    ]:
        wire = Wire(steps)
        with make(wire) as client:
            try:
                if kind == "create":
                    client.entries.create(marked_create())
                elif kind == "update":
                    client.entries.update(sdk.EntryUpdate.from_entry(marked_entry()))
                else:
                    client.entries.delete("id-marker8")
            except errors.ToshlError as error:
                failures.append(error)
            else:  # pragma: no cover
                pytest.fail("expected a write failure")
    for change in [{"extra": {"future": "custom-val8"}}, {"deleted": True}]:
        entry = dataclasses.replace(marked_entry(), **change)
        with pytest.raises(errors.UnsupportedEntryError) as caught:
            sdk.EntryUpdate.from_entry(entry)
        failures.append(caught.value)
    return failures


def test_write_errors_are_private(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    failures = write_errors()
    assert len(failures) == 13
    for error in failures:
        assert_private(error)
        assert_private(*error.args)
    assert_quiet(caplog, capsys, recwarn)


@pytest.mark.parametrize("kind", WRITES)
def test_writes_are_quiet_on_every_path(kind, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    paths = [
        [reply(b"", 204, [("Location", "/entries/e-1")])],
        [reply(ERROR_BODY, 400)],
        [reply(ERROR_BODY, 503, [("Retry-After", "0")])],
        [httpx.ConnectError],
        [httpx.ReadTimeout],
    ]
    for steps in paths:
        wire = Wire(write_steps(kind, *steps))
        with make(wire) as client:
            try:
                run_write(client, kind)
            except errors.ToshlError:
                pass
    assert_quiet(caplog, capsys, recwarn)


# Lifecycle and closure


@pytest.mark.parametrize("kind", WRITES)
def test_closed_client_sends_nothing(kind):
    wire = Wire([])
    client = make(wire)
    request = {"create": create_request(), "update": update_request()}.get(kind)
    client.close()
    with pytest.raises(RuntimeError):
        if kind == "delete":
            client.entries.delete(ENTRY_ID)
        elif kind == "create":
            client.entries.create(request)
        else:
            client.entries.update(request)
    assert wire.requests == []
    assert wire.closed


@pytest.mark.parametrize("kind", WRITES)
def test_owned_context_closes_after_write_error(kind):
    wire = Wire(write_steps(kind, reply(ERROR_BODY, 500)))
    with pytest.raises(errors.ServerError):
        with make(wire) as client:
            run_write(client, kind)
    assert wire.closed
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("kind", WRITES)
def test_injected_client_cannot_change_origin_auth_query_or_redirects(kind):
    wire = Wire(
        write_steps(
            kind,
            reply(b"", 307, [("Location", "https://evil.example/entries/e-1")]),
        )
    )
    injected = httpx.Client(
        transport=wire,
        base_url="https://evil.example/base",
        auth=("other", "secret"),
        follow_redirects=True,
        params={"update": "all", "delete": "all"},
    )
    client = sdk.ToshlClient(
        token=TOKEN,
        http_client=injected,
        retry=sdk.RetryPolicy(max_retries=0, sleep=[].append),
    )
    with pytest.raises(errors.HTTPError):
        run_write(client, kind)
    client.close()
    assert not wire.closed and not injected.is_closed
    for request in wire.requests:
        assert_on_origin(request, request.method)
    assert len(write_requests(kind, wire)) == 1
    injected.close()


@pytest.mark.parametrize("kind", WRITES)
def test_write_success_closes_every_stream_and_updates_rate_limit(kind):
    headers = [
        ("Location", "/entries/e-1"),
        ("X-RateLimit-Limit", "50"),
        ("X-RateLimit-Remaining", "49"),
    ]
    wire = Wire(write_steps(kind, reply(b"", 204, headers)))
    with make(wire) as client:
        run_write(client, kind)
        assert client.rate_limit == sdk.RateLimit(limit=50, remaining=49)
    assert all(stream.closed for stream in wire.streams)
    assert len(write_requests(kind, wire)) == 1
