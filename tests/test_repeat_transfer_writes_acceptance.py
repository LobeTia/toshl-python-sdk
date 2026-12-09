"""Issue #28: writes of repeating entries and transfers.

Synthetic data only: recorded mock transports, injected retry policies, no
network, sleeps or wall clock. Shared #8 write behavior (errors, retries,
outcome classification) gets one representative test here; the rest covers
the scope, delete_after, transfer and refusal rules specific to #28.
"""

import base64
import datetime
import inspect
import logging
from decimal import Decimal

import httpx
import pytest

import toshl_sdk as sdk
from toshl_sdk import errors

from _support import (
    LocalDate,
    LocalDateTime,
    Num,
    Stream,
    assert_quiet,
    assert_unchained,
    reply,
    texts,
    wire_json,
)

TOKEN = "synthetic-private-token-issue28"
SECRET = "synthetic-private-marker-issue28"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ENTRY_ID = "e-1"
DAY = datetime.date(2026, 1, 2)
SCOPES = ["one", "tail", "all"]
KEYWORD = inspect.Parameter.KEYWORD_ONLY
EMPTY = inspect.Parameter.empty


class Wire(httpx.MockTransport):
    """Answers scripted steps in order and records every request it receives."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.requests = []
        self.streams = []
        self.raised = []
        super().__init__(self.handle)

    def handle(self, request):
        self.requests.append(request)
        assert len(self.requests) <= len(self.steps), "unexpected request"
        step = self.steps[len(self.requests) - 1]
        if isinstance(step, type) and issubclass(step, Exception):
            exc = step(SECRET, request=request)
            self.raised.append(exc)
            raise exc
        status, content, headers = step
        stream = Stream(content)
        self.streams.append(stream)
        return httpx.Response(status, stream=stream, headers=headers)


def make(wire, sleeps=None, max_retries=3):
    sleeps = [] if sleeps is None else sleeps
    retry = sdk.RetryPolicy(
        max_retries=max_retries,
        sleep=sleeps.append,
        clock=lambda: 1_700_000_000.0,
        jitter=lambda: 0.5,
    )
    return sdk.ToshlClient(token=TOKEN, transport=wire, retry=retry)


def query(request):
    """Decoded query, checking that no key is repeated."""
    items = request.url.params.multi_items()
    assert len({key for key, _ in items}) == len(items)
    return dict(items)


def assert_request(request, method, expected_query):
    assert request.method == method
    assert request.url.host == "api.toshl.com"
    assert request.headers["authorization"] == AUTH
    assert request.url.raw_path.split(b"?")[0] == (
        b"/entries" if method == "POST" else b"/entries/" + ENTRY_ID.encode()
    )
    assert query(request) == expected_query
    if not expected_query:
        assert request.url.query == b""


def methods(wire):
    return [request.method for request in wire.requests]


# Read fixtures: raw JSON texts so that every number keeps its token.

BASE_PARTS = {
    "id": '"e-1"',
    "modified": '"m-1"',
    "amount": "-12.30",
    "currency": '{"code": "EUR"}',
    "date": '"2026-01-02"',
    "account": '"acc-1"',
    "category": '"cat-1"',
}
BASE_BODY = {
    "id": "e-1",
    "modified": "m-1",
    "amount": Num("-12.30"),
    "currency": {"code": "EUR"},
    "date": "2026-01-02",
    "account": "acc-1",
    "category": "cat-1",
}
MIN_REPEAT = '{"start": "2026-01-02", "frequency": "weekly", "interval": 1}'
MIN_REPEAT_BODY = {"start": "2026-01-02", "frequency": "weekly", "interval": Num("1")}
FULL_REPEAT = (
    '{"id": "r-1", "start": "2026-01-02", "end": "2026-12-31",'
    ' "frequency": "monthly", "interval": 2, "count": 6, "iteration": 3,'
    ' "byday": "1MO,-1FR", "bymonthday": "28,29,30,31", "bysetpos": "-1",'
    ' "entries": ["e-0", "e-9"], "type": "automatic", "status": "ok",'
    ' "template": false, "template_start": "2026-01-02",'
    ' "template_end": "2026-12-31"}'
)
FULL_REPEAT_BODY = {
    "id": "r-1",
    "start": "2026-01-02",
    "end": "2026-12-31",
    "frequency": "monthly",
    "interval": Num("2"),
    "count": Num("6"),
    "iteration": Num("3"),
    "byday": "1MO,-1FR",
    "bymonthday": "28,29,30,31",
    "bysetpos": "-1",
    "entries": ["e-0", "e-9"],
    "type": "automatic",
    "status": "ok",
}
TRANSFER = (
    '{"id": "e-2", "account": "acc-2", "amount": 12.30, "currency":'
    ' {"code": "USD", "rate": 1.10, "main_rate": 0.95, "fixed": true,'
    ' "future": "kept"}}'
)
TRANSFER_BODY = {
    "id": "e-2",
    "account": "acc-2",
    "amount": Num("12.30"),
    "currency": {"code": "USD", "rate": Num("1.10"), "fixed": True, "future": "kept"},
}


def entry_text(**parts):
    """Entry JSON from raw value texts; a None part leaves the key out."""
    merged = {**BASE_PARTS, **parts}
    return "{" + ", ".join(f'"{k}": {v}' for k, v in merged.items() if v) + "}"


def read_entry(**parts):
    """Parse an entry through the public #5 read, as an application would."""
    wire = Wire([reply(entry_text(**parts))])
    with make(wire) as client:
        return client.entries.get(ENTRY_ID)


def repeating(**parts):
    return read_entry(repeat=MIN_REPEAT, **parts)


def sent_update(entry, *, status=204, content=b"", **kwargs):
    """The PUT sent for ``update(from_entry(entry), **kwargs)``."""
    wire = Wire([reply(content, status)])
    with make(wire) as client:
        result = client.entries.update(sdk.EntryUpdate.from_entry(entry), **kwargs)
    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert request.headers["content-type"] == "application/json"
    return request, wire_json(request.content), result


def rule(**overrides):
    fields = {"start": DAY, "frequency": "monthly", "interval": 1}
    fields.update(overrides)
    return sdk.EntryRepeatSpec(**fields)


def companion(**overrides):
    fields = {"account": "acc-2", "currency": "USD"}
    fields.update(overrides)
    return sdk.EntryTransactionSpec(**fields)


def create_request(**overrides):
    fields = {
        "amount": Decimal("-12.30"),
        "currency": "EUR",
        "date": DAY,
        "account": "acc-1",
        "category": "cat-1",
    }
    fields.update(overrides)
    return sdk.EntryCreate(**fields)


def created_body(request_model):
    wire = Wire([reply(status=201, headers=[("Location", "/entries/new-1")])])
    with make(wire) as client:
        assert client.entries.create(request_model).id == "new-1"
    assert len(wire.requests) == 1
    assert_request(wire.requests[0], "POST", {})
    return wire_json(wire.requests[0].content)


def refused(call):
    """``call`` raises UnsupportedEntryError, raised without chaining."""
    with pytest.raises(errors.UnsupportedEntryError) as caught:
        call()
    assert type(caught.value) is errors.UnsupportedEntryError
    assert_unchained(caught.value)


# Public API shape


def test_new_names_are_exported():
    for name in ["EntryRepeatSpec", "EntryTransactionSpec"]:
        assert isinstance(getattr(sdk, name), type)
        assert name in sdk.__all__


def test_signatures():
    create = inspect.signature(sdk.EntryCreate).parameters
    for name in ["repeat", "transaction"]:
        assert (create[name].kind, create[name].default) == (KEYWORD, None)
    rule_params = inspect.signature(sdk.EntryRepeatSpec).parameters
    assert {name: p.default for name, p in rule_params.items()} == {
        "start": EMPTY,
        "frequency": EMPTY,
        "interval": EMPTY,
        "end": None,
        "count": None,
        "byday": None,
        "bymonthday": None,
        "bysetpos": None,
    }
    companion_params = inspect.signature(sdk.EntryTransactionSpec).parameters
    assert {name: p.default for name, p in companion_params.items()} == {
        "account": EMPTY,
        "currency": EMPTY,
        "rate": None,
        "fixed": None,
    }
    for parameters in (rule_params, companion_params):
        assert all(p.kind is KEYWORD for p in parameters.values())
    with make(Wire([])) as client:
        update = inspect.signature(client.entries.update).parameters
        delete = inspect.signature(client.entries.delete).parameters
        create_method = inspect.signature(client.entries.create).parameters
    assert list(update) == [
        "request",
        "scope",
        "delete_after_date",
        "delete_after_count",
    ]
    for name in ["scope", "delete_after_date", "delete_after_count"]:
        assert (update[name].kind, update[name].default) == (KEYWORD, None)
    assert list(delete) == ["id", "scope", "confirm_linked_effects"]
    assert (delete["scope"].kind, delete["scope"].default) == (KEYWORD, None)
    confirm = delete["confirm_linked_effects"]
    assert (confirm.kind, confirm.default) == (KEYWORD, False)
    assert confirm.default is False
    assert list(create_method) == ["request"]


def test_rule_models_are_frozen():
    for model, name in [(rule(), "interval"), (companion(), "account")]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(model, name, "x")
        with pytest.raises((AttributeError, TypeError)):
            model.new_attribute = 1
    assert rule().interval == 1
    assert companion().account == "acc-2"


def test_write_methods_take_no_other_repeat_arguments():
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            client.entries.create(create_request(), scope="all")
        with pytest.raises(TypeError):
            client.entries.delete(ENTRY_ID, scope="all", delete_after_count=1)
        with pytest.raises(TypeError):
            client.entries.update(sdk.EntryUpdate.from_entry(repeating()), "all")
    assert wire.requests == []


# Create


def test_create_repeating_minimal_body_is_exact():
    body = created_body(create_request(repeat=rule()))
    assert body.pop("repeat") == {
        "start": "2026-01-02",
        "frequency": "monthly",
        "interval": Num("1"),
    }
    assert "transaction" not in body


@pytest.mark.parametrize(
    "extra, expected",
    [
        ({"end": datetime.date(2026, 12, 31)}, {"end": "2026-12-31"}),
        ({"count": 12}, {"count": Num("12")}),
        (
            {"byday": "1MO,-1FR", "bymonthday": "28,29,30,31", "bysetpos": "-1"},
            {"byday": "1MO,-1FR", "bymonthday": "28,29,30,31", "bysetpos": "-1"},
        ),
    ],
)
def test_create_repeating_optional_fields(extra, expected):
    body = created_body(create_request(repeat=rule(frequency="yearly", **extra)))
    assert body["repeat"] == {
        "start": "2026-01-02",
        "frequency": "yearly",
        "interval": Num("1"),
        **expected,
    }


@pytest.mark.parametrize(
    "extra, currency",
    [
        ({}, {"code": "USD"}),
        (
            {"rate": Decimal("1.10"), "fixed": False},
            {"code": "USD", "rate": Num("1.10"), "fixed": False},
        ),
        ({"rate": 2, "fixed": True}, {"code": "USD", "rate": Num("2"), "fixed": True}),
        ({"rate": Decimal("1E-7")}, {"code": "USD", "rate": Num("1E-7")}),
    ],
)
def test_create_transfer_body_is_exact(extra, currency):
    body = created_body(create_request(transaction=companion(**extra)))
    assert body.pop("transaction") == {"account": "acc-2", "currency": currency}
    assert body == {
        "amount": Num("-12.30"),
        "currency": {"code": "EUR"},
        "date": "2026-01-02",
        "account": "acc-1",
        "category": "cat-1",
    }


def test_create_repeating_transfer_sends_both():
    body = created_body(create_request(repeat=rule(count=3), transaction=companion()))
    assert body["repeat"]["count"] == Num("3")
    assert body["transaction"] == {"account": "acc-2", "currency": {"code": "USD"}}


@pytest.mark.parametrize(
    "field, value",
    [
        ("start", None),
        ("start", "2026-01-02"),
        ("start", LocalDateTime(2026, 1, 2)),
        ("frequency", None),
        ("frequency", "Monthly"),
        ("frequency", "hourly"),
        ("frequency", ""),
        ("frequency", 1),
        ("interval", None),
        ("interval", 0),
        ("interval", 128),
        ("interval", -1),
        ("interval", True),
        ("interval", 1.0),
        ("interval", "2"),
        ("interval", Decimal(2)),
        ("end", "2026-12-31"),
        ("end", LocalDateTime(2026, 12, 31)),
        ("count", 0),
        ("count", -3),
        ("count", True),
        ("count", 2.0),
        ("byday", ""),
        ("byday", "   "),
        ("byday", 1),
        ("bymonthday", ""),
        ("bymonthday", ["1"]),
        ("bysetpos", "\t"),
        ("bysetpos", -1),
    ],
)
def test_repeat_rule_validation(field, value):
    with pytest.raises((TypeError, ValueError)):
        rule(**{field: value})


@pytest.mark.parametrize(
    "field, value",
    [
        ("interval", 1),
        ("interval", 127),
        ("count", 1),
        ("end", DAY),
        ("start", LocalDate(2026, 1, 2)),
        ("frequency", "daily"),
        ("frequency", "weekly"),
    ],
)
def test_repeat_rule_accepts_boundaries(field, value):
    assert getattr(rule(**{field: value}), field) == value


@pytest.mark.parametrize(
    "field, value",
    [
        ("account", None),
        ("account", ""),
        ("account", "  "),
        ("account", 1),
        ("currency", None),
        ("currency", "usd"),
        ("currency", "U"),
        ("currency", "USDOLLARS12"),
        ("currency", "US-D"),
        ("rate", 0),
        ("rate", Decimal("-1")),
        ("rate", Decimal("0.0")),
        ("rate", 1.1),
        ("rate", True),
        ("rate", Decimal("NaN")),
        ("rate", Decimal("Infinity")),
        ("rate", "1.1"),
        ("fixed", 1),
        ("fixed", "true"),
    ],
)
def test_transfer_companion_validation(field, value):
    with pytest.raises((TypeError, ValueError)):
        companion(**{field: value})


@pytest.mark.parametrize(
    "build",
    [
        lambda: rule(end=datetime.date(2026, 12, 31), count=3),
        lambda: rule(end=datetime.date(2026, 1, 1)),
        lambda: create_request(transaction=companion(account="acc-1")),
    ],
    ids=["end-and-count", "end-before-start", "same-account"],
)
def test_invalid_combinations_raise_value_error(build):
    with pytest.raises(ValueError):
        build()


@pytest.mark.parametrize(
    "field, value",
    [
        ("repeat", lambda: {"start": DAY, "frequency": "monthly", "interval": 1}),
        ("repeat", lambda: companion()),
        ("repeat", lambda: "monthly"),
        ("transaction", lambda: {"account": "acc-2", "currency": "USD"}),
        ("transaction", lambda: rule()),
        ("transaction", lambda: "acc-2"),
    ],
)
def test_create_wrong_rule_types_raise_type_error(field, value):
    value = value()
    with pytest.raises(TypeError):
        create_request(**{field: value})


# Update: scope


@pytest.mark.parametrize("scope", SCOPES)
def test_update_repeating_sends_explicit_scope(scope):
    request, body, result = sent_update(repeating(), scope=scope)
    assert_request(request, "PUT", {"update": scope})
    assert body == {**BASE_BODY, "repeat": MIN_REPEAT_BODY}
    assert result is None


def test_update_repeating_returns_parsed_entry():
    content = entry_text(repeat=MIN_REPEAT, desc='"after"').encode()
    _, _, result = sent_update(repeating(), status=200, content=content, scope="tail")
    assert isinstance(result, sdk.Entry)
    assert (result.id, result.desc, result.repeat.interval) == (ENTRY_ID, "after", 1)


@pytest.mark.parametrize(
    "entry",
    [
        lambda: repeating(),
        lambda: read_entry(repeat=FULL_REPEAT, transaction=TRANSFER),
        lambda: sdk.Entry(
            id=ENTRY_ID,
            amount=Decimal("1"),
            currency=sdk.Currency(code="EUR"),
            date=DAY,
            account="acc-1",
            category="cat-1",
            modified="m-1",
            repeat=sdk.EntryRepeat(start=DAY, frequency="daily", interval=1),
        ),
    ],
    ids=["read", "read-transfer", "constructed"],
)
def test_update_repeating_without_scope_sends_nothing(entry, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    update = sdk.EntryUpdate.from_entry(entry())
    wire = Wire([])
    with make(wire) as client:
        refused(lambda: client.entries.update(update))
        refused(lambda: client.entries.update(update, scope=None))
    assert wire.requests == []
    assert_quiet(caplog, capsys, recwarn)


@pytest.mark.parametrize("scope", SCOPES)
@pytest.mark.parametrize(
    "entry",
    [lambda: read_entry(), lambda: read_entry(transaction=TRANSFER)],
    ids=["plain", "transfer"],
)
def test_update_scope_on_non_repeating_entry_sends_nothing(entry, scope):
    update = sdk.EntryUpdate.from_entry(entry())
    wire = Wire([])
    with make(wire) as client:
        refused(lambda: client.entries.update(update, scope=scope))
    assert wire.requests == []


BAD_SCOPES = [
    ("ALL", ValueError),
    ("All", ValueError),
    (" all", ValueError),
    ("all ", ValueError),
    ("", ValueError),
    ("none", ValueError),
    ("future", ValueError),
    ("one,tail", ValueError),
    (b"all", TypeError),
    (1, TypeError),
    (True, TypeError),
    (["all"], TypeError),
]


@pytest.mark.parametrize("scope, exception", BAD_SCOPES)
def test_update_invalid_scope_sends_nothing(scope, exception):
    update = sdk.EntryUpdate.from_entry(repeating())
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(exception):
            client.entries.update(update, scope=scope)
    assert wire.requests == []


# Update: delete_after


@pytest.mark.parametrize("scope", SCOPES)
@pytest.mark.parametrize(
    "kwargs, expected",
    [
        (
            {"delete_after_date": datetime.date(2026, 6, 30)},
            {"delete_after_date": "2026-06-30"},
        ),
        (
            {"delete_after_date": LocalDate(2026, 6, 30)},
            {"delete_after_date": "2026-06-30"},
        ),
        ({"delete_after_count": 1}, {"delete_after_count": "1"}),
        ({"delete_after_count": 12}, {"delete_after_count": "12"}),
    ],
)
def test_update_sends_delete_after_with_scope(scope, kwargs, expected):
    request, body, _ = sent_update(repeating(), scope=scope, **kwargs)
    assert_request(request, "PUT", {"update": scope, **expected})
    assert body["repeat"] == MIN_REPEAT_BODY


@pytest.mark.parametrize(
    "kwargs, exception",
    [
        ({"delete_after_date": "2026-06-30"}, TypeError),
        ({"delete_after_date": datetime.datetime(2026, 6, 30)}, TypeError),
        ({"delete_after_date": LocalDateTime(2026, 6, 30)}, TypeError),
        ({"delete_after_count": 0}, ValueError),
        ({"delete_after_count": -1}, ValueError),
        ({"delete_after_count": True}, TypeError),
        ({"delete_after_count": 2.0}, TypeError),
        ({"delete_after_count": "2"}, TypeError),
        ({"delete_after_count": Decimal(2)}, TypeError),
        ({"delete_after_date": DAY, "delete_after_count": 2}, ValueError),
    ],
)
def test_update_invalid_delete_after_sends_nothing(kwargs, exception):
    update = sdk.EntryUpdate.from_entry(repeating())
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(exception):
            client.entries.update(update, scope="all", **kwargs)
    assert wire.requests == []


@pytest.mark.parametrize(
    "entry, scope",
    [
        (lambda: read_entry(), None),
        (lambda: read_entry(transaction=TRANSFER), None),
        (lambda: repeating(), None),
    ],
    ids=["plain", "transfer", "repeating-without-scope"],
)
@pytest.mark.parametrize(
    "kwargs", [{"delete_after_date": DAY}, {"delete_after_count": 3}]
)
def test_delete_after_needs_a_repeat_and_a_scope(entry, scope, kwargs):
    update = sdk.EntryUpdate.from_entry(entry())
    wire = Wire([])
    with make(wire) as client:
        refused(lambda: client.entries.update(update, scope=scope, **kwargs))
    assert wire.requests == []


# Update: bodies of repeats and transfers


def test_update_sends_every_writable_repeat_field_back():
    _, body, _ = sent_update(read_entry(repeat=FULL_REPEAT), scope="one")
    assert body == {**BASE_BODY, "repeat": FULL_REPEAT_BODY}
    for read_only in ["template", "template_start", "template_end"]:
        assert read_only not in body["repeat"]


@pytest.mark.parametrize(
    "key, text, expected",
    [
        ("byday", '"MO"', "MO"),
        ("bymonthday", '"+1"', "+1"),
        ("bysetpos", '"-1"', "-1"),
        ("entries", "[]", []),
        ("template_start", '"2026-01-02"', None),
        ("template_end", '"2026-12-31"', None),
    ],
)
def test_update_accepts_each_documented_repeat_extra(key, text, expected):
    repeat = MIN_REPEAT[:-1] + f', "{key}": {text}}}'
    _, body, _ = sent_update(read_entry(repeat=repeat), scope="all")
    if expected is None:
        assert body["repeat"] == MIN_REPEAT_BODY
    else:
        assert body["repeat"] == {**MIN_REPEAT_BODY, key: expected}


def test_update_transfer_copies_companion_without_confirmation():
    request, body, _ = sent_update(read_entry(transaction=TRANSFER))
    assert_request(request, "PUT", {})
    assert body == {**BASE_BODY, "transaction": TRANSFER_BODY}
    assert "main_rate" not in body["transaction"]["currency"]


def test_update_transfer_changes_leave_companion_verbatim():
    entry = read_entry(transaction=TRANSFER)
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        client.entries.update(
            sdk.EntryUpdate.from_entry(entry, amount=Decimal("-20"), desc="moved")
        )
    body = wire_json(wire.requests[0].content)
    assert (body["amount"], body["desc"]) == (Num("-20"), "moved")
    assert body["transaction"] == TRANSFER_BODY
    assert query(wire.requests[0]) == {}


@pytest.mark.parametrize("scope", SCOPES)
def test_update_repeating_transfer_sends_both_and_the_scope(scope):
    request, body, _ = sent_update(
        read_entry(repeat=FULL_REPEAT, transaction=TRANSFER), scope=scope
    )
    assert_request(request, "PUT", {"update": scope})
    assert body == {
        **BASE_BODY,
        "repeat": FULL_REPEAT_BODY,
        "transaction": TRANSFER_BODY,
    }


def test_update_transfer_minimal_companion():
    transfer = '{"account": "acc-2", "currency": {"code": "USD"}}'
    _, body, _ = sent_update(read_entry(transaction=transfer))
    assert body["transaction"] == {"account": "acc-2", "currency": {"code": "USD"}}


@pytest.mark.parametrize(
    "key, text",
    [
        ("repeat", '{"frequency": "weekly", "interval": 1}'),
        ("repeat", '{"start": "2026-01-02", "interval": 1}'),
        ("repeat", '{"start": "2026-01-02", "frequency": "weekly"}'),
        ("repeat", '{"id": "r-1"}'),
        ("repeat", MIN_REPEAT[:-1] + ', "future": 1}'),
        ("repeat", MIN_REPEAT[:-1] + ', "rrule": "FREQ=WEEKLY"}'),
        ("transaction", '{"currency": {"code": "USD"}}'),
        ("transaction", '{"id": "e-2", "account": "acc-2"}'),
        ("transaction", '{"account": "acc-2", "currency": {"code": "USD"}, "x": 1}'),
        ("transaction", '{"account": "acc-2", "currency": {"code": "USD"}, "y": null}'),
    ],
)
def test_from_entry_refuses_incomplete_or_unknown_rules(key, text):
    entry = read_entry(**{key: text})
    with pytest.raises(errors.UnsupportedEntryError) as caught:
        sdk.EntryUpdate.from_entry(entry)
    assert type(caught.value) is errors.UnsupportedEntryError
    assert_unchained(caught.value)


@pytest.mark.parametrize(
    "parts",
    [
        {"deleted": "true", "repeat": MIN_REPEAT},
        {"modified": None, "repeat": MIN_REPEAT},
        {"future_field": "1", "transaction": TRANSFER},
        {"account": None, "transaction": TRANSFER},
    ],
)
def test_from_entry_keeps_the_8_refusals_for_repeats_and_transfers(parts):
    entry = read_entry(**parts)
    with pytest.raises(errors.UnsupportedEntryError):
        sdk.EntryUpdate.from_entry(entry)


@pytest.mark.parametrize(
    "steps, exception",
    [
        ([reply(b"", 409)], errors.ConflictError),
        ([httpx.ReadTimeout], errors.WriteOutcomeUnknown),
    ],
)
def test_repeating_update_errors_follow_8_once_without_sleep(steps, exception):
    sleeps = []
    update = sdk.EntryUpdate.from_entry(repeating())
    wire = Wire(steps)
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(exception) as caught:
            client.entries.update(update, scope="tail")
    assert methods(wire) == ["PUT"]
    assert query(wire.requests[0]) == {"update": "tail"}
    assert sleeps == []
    if exception is errors.WriteOutcomeUnknown:
        assert caught.value.method == "PUT"
        assert caught.value.resource_id == ENTRY_ID


# Delete


def delete_wire(parts, status=204):
    return Wire([reply(entry_text(**parts)), reply(b"", status)])


def assert_delete(wire, expected_query):
    get, delete = wire.requests
    assert_request(get, "GET", {})
    assert_request(delete, "DELETE", expected_query)
    assert delete.content == b""


@pytest.mark.parametrize("scope", SCOPES)
@pytest.mark.parametrize("status", [200, 204])
def test_delete_repeating_sends_explicit_scope(scope, status):
    wire = delete_wire({"repeat": MIN_REPEAT}, status=status)
    with make(wire) as client:
        assert client.entries.delete(ENTRY_ID, scope=scope) is None
    assert_delete(wire, {"delete": scope})


@pytest.mark.parametrize(
    "parts, kwargs",
    [
        ({"repeat": MIN_REPEAT}, {}),
        ({"repeat": MIN_REPEAT}, {"scope": None}),
        ({"repeat": "{}"}, {"confirm_linked_effects": True}),
        (
            {"repeat": FULL_REPEAT, "transaction": TRANSFER},
            {"confirm_linked_effects": True},
        ),
        ({}, {"scope": "all"}),
        ({}, {"scope": "one", "confirm_linked_effects": True}),
        ({"transaction": TRANSFER}, {"scope": "one", "confirm_linked_effects": True}),
        ({"transaction": TRANSFER}, {}),
        ({"transaction": "{}"}, {"confirm_linked_effects": False}),
        ({"repeat": MIN_REPEAT, "transaction": TRANSFER}, {"scope": "all"}),
    ],
    ids=[
        "repeat-no-scope",
        "repeat-none-scope",
        "empty-repeat-no-scope",
        "repeating-transfer-no-scope",
        "plain-with-scope",
        "plain-with-scope-and-confirm",
        "transfer-with-scope",
        "transfer-unconfirmed",
        "empty-transfer-unconfirmed",
        "repeating-transfer-unconfirmed",
    ],
)
def test_delete_refusals_send_only_the_pre_read(parts, kwargs, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    wire = Wire([reply(entry_text(**parts))])
    with make(wire) as client:
        refused(lambda: client.entries.delete(ENTRY_ID, **kwargs))
    assert methods(wire) == ["GET"]
    assert query(wire.requests[0]) == {}
    assert all(stream.closed for stream in wire.streams)
    assert_quiet(caplog, capsys, recwarn)


@pytest.mark.parametrize(
    "parts, kwargs, expected_query",
    [
        ({"transaction": TRANSFER}, {"confirm_linked_effects": True}, {}),
        ({"transaction": "{}"}, {"confirm_linked_effects": True}, {}),
        (
            {"repeat": MIN_REPEAT, "transaction": TRANSFER},
            {"scope": "one", "confirm_linked_effects": True},
            {"delete": "one"},
        ),
        ({}, {"confirm_linked_effects": True}, {}),
        ({}, {"confirm_linked_effects": False}, {}),
        ({"repeat": "{}"}, {"scope": "all"}, {"delete": "all"}),
    ],
    ids=[
        "transfer",
        "empty-transfer",
        "repeating-transfer",
        "plain-confirm-ignored",
        "plain-explicit-false",
        "empty-repeat",
    ],
)
def test_delete_proceeds_with_the_required_arguments(parts, kwargs, expected_query):
    wire = delete_wire(parts)
    with make(wire) as client:
        assert client.entries.delete(ENTRY_ID, **kwargs) is None
    assert_delete(wire, expected_query)


@pytest.mark.parametrize("scope, exception", BAD_SCOPES)
def test_delete_invalid_scope_sends_nothing(scope, exception):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(exception):
            client.entries.delete(ENTRY_ID, scope=scope)
    assert wire.requests == []


@pytest.mark.parametrize("confirm", [None, 1, 0, "yes", "True", [True]])
def test_delete_confirmation_must_be_a_bool(confirm):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            client.entries.delete(ENTRY_ID, confirm_linked_effects=confirm)
    assert wire.requests == []


def test_repeating_delete_error_is_sent_once_without_sleep():
    sleeps = []
    wire = Wire([reply(entry_text(repeat=MIN_REPEAT)), reply(b"", 503)])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.ServerError):
            client.entries.delete(ENTRY_ID, scope="all")
    assert methods(wire) == ["GET", "DELETE"]
    assert query(wire.requests[1]) == {"delete": "all"}
    assert sleeps == []


# Privacy


def test_rules_and_scopes_are_private(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    marked_rule = sdk.EntryRepeatSpec(
        start=datetime.date(1987, 3, 14),
        frequency="monthly",
        interval=97,
        count=31415,
        byday="byday-marker28",
        bymonthday="bymonthday-marker28",
        bysetpos="bysetpos-marker28",
    )
    marked_companion = sdk.EntryTransactionSpec(
        account="acc-marker28", currency="MRKCUR", rate=Decimal("9265.358")
    )
    marked = create_request(
        account="own-marker28", repeat=marked_rule, transaction=marked_companion
    )
    repeat = (
        '{"id": "rid-marker28", "start": "1987-03-14", "frequency": "monthly",'
        ' "interval": 97, "byday": "byday-marker28"}'
    )
    transfer = (
        '{"id": "tid-marker28", "account": "acc-marker28",'
        ' "currency": {"code": "MRKCUR", "rate": 9265.358}}'
    )
    update = sdk.EntryUpdate.from_entry(read_entry(repeat=repeat, transaction=transfer))
    failures = []
    for call in [
        lambda client: client.entries.update(update),
        lambda client: client.entries.update(
            update, scope="tail", delete_after_count=0
        ),
        lambda client: client.entries.update(update, scope="tail-marker28"),
        lambda client: client.entries.delete(ENTRY_ID, scope="all"),
    ]:
        wire = Wire([reply(entry_text(repeat=repeat, transaction=transfer))])
        with make(wire) as client:
            try:
                call(client)
            except (errors.ToshlError, TypeError, ValueError) as error:
                failures.append(error)
            else:  # pragma: no cover
                pytest.fail("expected a refusal")
    rendered = texts(marked_rule, marked_companion, marked, update, *failures)
    for marker in ["marker28", "1987", "31415", "9265", "MRKCUR"]:
        assert marker not in rendered, marker
    assert SECRET not in rendered
    assert_quiet(caplog, capsys, recwarn)
