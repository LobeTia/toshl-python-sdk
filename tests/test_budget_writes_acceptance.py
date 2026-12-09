"""Issue #27: budget create, update and delete.

Synthetic data only: recorded mock transports, injected retry policies, no
network, sleeps or wall clock. Request bodies are parsed from the exact raw
bytes, with every JSON number kept as its literal token. New SDK names are
looked up at run time, so the file collects against an SDK without them.

Shared write behavior (#8, #25) is tested once here on a representative
method; the depth goes to budget rules: recurrence, update scope, the
currency and limit rules, amounts as exact tokens and the six filters.
"""

import base64
import builtins
import datetime
import inspect
import json
import logging
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import unquote

import httpx
import pytest

import toshl_sdk as sdk
from toshl_sdk import errors

from _support import (
    LocalDate,
    LocalDateTime,
    Num,
    Stream,
    assert_not_chained,
    assert_quiet,
    assert_unchained,
    reply,
    texts,
    wire_json,
)

TOKEN = "synthetic-private-token-issue27"
SECRET = "synthetic-private-marker-issue27"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ACCEPT = "application/vnd.toshl+json; version=1, application/json"
DEFAULT_TIMEOUT = {"connect": 5, "pool": 5, "read": 30, "write": 30}
CLOCK = 1_700_000_000.0
JITTER = 0.5
BID = "b-1"
OPS = ["create", "update", "delete"]
WRITE_METHOD = {"create": "POST", "update": "PUT", "delete": "DELETE"}
SCOPES = ["one", "tail", "all"]
FILTERS = {
    "tags": "tags",
    "categories": "categories",
    "accounts": "accounts",
    "exclude_tags": "!tags",
    "exclude_categories": "!categories",
    "exclude_accounts": "!accounts",
}


class Wire(httpx.MockTransport):
    """Answers scripted steps in order and records every request it receives.

    A step is ``(status, content, headers)`` or an exception class to raise
    (the raised instance is kept in ``raised``).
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
        status, content, headers = step
        stream = Stream(content)
        self.streams.append(stream)
        return httpx.Response(status, stream=stream, headers=headers)

    def close(self):
        self.closed = True
        super().close()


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


def assert_on_origin(request, method, query=b"", timeout=None):
    assert request.method == method
    assert request.url.scheme == "https"
    assert request.url.host == "api.toshl.com"
    assert request.url.port is None
    assert request.url.userinfo == b""
    assert request.headers["authorization"] == AUTH
    assert request.headers["accept"] == ACCEPT
    assert request.extensions["timeout"] == (timeout or DEFAULT_TIMEOUT)
    assert request.url.query == query


def assert_budget_path(request, budget_id):
    raw = request.url.raw_path.split(b"?")[0]
    assert raw.startswith(b"/budgets/")
    segment = raw[len(b"/budgets/") :]
    assert segment and b"/" not in segment
    assert unquote(segment.decode("ascii")) == budget_id


def scope_query(scope):
    return b"update=" + scope.encode()


def assert_json_request(request, method, query=b"", timeout=None):
    assert_on_origin(request, method, query, timeout)
    assert request.headers["content-type"] == "application/json"
    assert int(request.headers["content-length"]) == len(request.content)
    body = wire_json(request.content)
    for key, value in body.items():
        assert value is not None, key
    return body


# Builders. Every new SDK name is looked up at call time.

CREATE_REQUIRED = {
    "name": "Monthly",
    "type": "regular",
    "limit": Decimal("100"),
    "currency": "EUR",
}
CREATE_BODY = {
    "name": "Monthly",
    "type": "regular",
    "limit": Num("100"),
    "currency": {"code": "EUR"},
}


def create_model(**overrides):
    return sdk.BudgetCreate(**{**CREATE_REQUIRED, **overrides})


def spec(**fields):
    fields.setdefault("frequency", "monthly")
    return sdk.BudgetRecurrenceSpec(**fields)


def base_model(**overrides):
    fields = {
        "id": BID,
        "name": "Monthly",
        "modified": "m-1",
        "type": "regular",
        "limit": Decimal("100"),
        "currency": sdk.Currency(code="EUR"),
    }
    fields.update(overrides)
    return sdk.Budget(**fields)


BASE_BODY = {
    "id": BID,
    "modified": "m-1",
    "name": "Monthly",
    "type": "regular",
    "limit": Num("100"),
    "currency": {"code": "EUR"},
}


def recurring_model(**overrides):
    recurrence = sdk.BudgetRecurrence(frequency="monthly", interval=1)
    return base_model(recurrence=recurrence, **overrides)


def build_update(model, **changes):
    return sdk.BudgetUpdate.from_budget(model, **changes)


def created_body(request_model):
    """POST body sent for a create model (201 with a Location reply)."""
    wire = Wire([reply(status=201, headers=[("Location", "/budgets/new-1")])])
    with make(wire) as client:
        result = client.budgets.create(request_model)
    assert result.id == "new-1"
    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert request.url.raw_path == b"/budgets"
    return assert_json_request(request, "POST")


def updated_body(model, scope="all", **changes):
    """PUT body sent for ``from_budget(model, **changes)`` (204 reply)."""
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        result = client.budgets.update(build_update(model, **changes), scope=scope)
    assert result is None
    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert_budget_path(request, model.id)
    return assert_json_request(request, "PUT", scope_query(scope))


def read_budget(text):
    """Parse a budget through the public #7 get, as an application would."""
    wire = Wire([reply(text)])
    with make(wire) as client:
        return client.budgets.get(json.loads(text)["id"])


def run_write(client, op):
    if op == "create":
        return client.budgets.create(create_model())
    if op == "update":
        return client.budgets.update(build_update(base_model()), scope="all")
    return client.budgets.delete(BID, confirm_linked_effects=True)


# Public API shape

NEW_TYPES = ["BudgetCreate", "BudgetRecurrenceSpec", "BudgetUpdate", "BudgetCreated"]
CREATE_FIELDS = {
    "name",
    "type",
    "limit",
    "currency",
    "percent",
    "delta",
    "rollover",
    "rollover_override",
    "rollover_amount",
    "recurrence",
    "tags",
    "categories",
    "accounts",
    "exclude_tags",
    "exclude_categories",
    "exclude_accounts",
    "custom",
}
SPEC_FIELDS = {
    "frequency",
    "interval",
    "start",
    "end",
    "byday",
    "bymonthday",
    "bysetpos",
}
CHANGE_FIELDS = CREATE_FIELDS - {"recurrence", "custom"}


def test_new_names_are_exported():
    for name in NEW_TYPES:
        assert isinstance(getattr(sdk, name), type), name
        assert name in sdk.__all__, name
    assert issubclass(errors.UnsupportedResourceError, errors.ToshlError)


@pytest.mark.parametrize(
    "name, fields, required",
    [
        ("BudgetCreate", CREATE_FIELDS, {"name", "type", "limit", "currency"}),
        ("BudgetRecurrenceSpec", SPEC_FIELDS, {"frequency"}),
    ],
)
def test_request_model_signature_is_keyword_only(name, fields, required):
    parameters = inspect.signature(getattr(sdk, name)).parameters
    assert set(parameters) == fields
    for field, parameter in parameters.items():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, field
        if field in required:
            assert parameter.default is inspect.Parameter.empty, field
        else:
            assert parameter.default is None, field


def test_from_budget_signature():
    parameters = list(
        inspect.signature(sdk.BudgetUpdate.from_budget).parameters.values()
    )
    first, rest = parameters[0], parameters[1:]
    assert first.kind in (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    )
    assert {parameter.name for parameter in rest} == CHANGE_FIELDS
    for parameter in rest:
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, parameter.name
    with pytest.raises(TypeError):
        sdk.BudgetUpdate.from_budget(base_model(), "New name")


@pytest.mark.parametrize(
    "name", ["recurrence", "order", "custom", "extra", "id", "modified", "status"]
)
def test_from_budget_takes_no_other_change(name):
    with pytest.raises(TypeError):
        build_update(base_model(), **{name: "x"})


def test_write_method_signatures():
    wire = Wire([])
    with make(wire) as client:
        update = inspect.signature(client.budgets.update).parameters
        delete = inspect.signature(client.budgets.delete).parameters
        create = inspect.signature(client.budgets.create).parameters
    assert list(create) == ["request"]
    assert list(update) == ["request", "scope"]
    assert update["scope"].kind is inspect.Parameter.KEYWORD_ONLY
    assert update["scope"].default is inspect.Parameter.empty
    assert list(delete) == ["id", "confirm_linked_effects"]
    assert delete["confirm_linked_effects"].kind is inspect.Parameter.KEYWORD_ONLY
    assert delete["confirm_linked_effects"].default is inspect.Parameter.empty


def test_update_model_cannot_be_constructed_directly():
    for args, kwargs in [
        ((), {}),
        ((base_model(),), {}),
        ((), {"budget": base_model()}),
        ((), {"id": BID, "modified": "m-1", "name": "n", "type": "regular"}),
    ]:
        with pytest.raises(TypeError):
            sdk.BudgetUpdate(*args, **kwargs)


def test_request_models_are_frozen():
    recurrence = spec(interval=2)
    create = create_model(recurrence=recurrence, tags=["t"])
    assert (create.name, create.type, create.limit, create.currency) == (
        "Monthly",
        "regular",
        Decimal("100"),
        "EUR",
    )
    assert create.recurrence is recurrence
    assert list(create.tags) == ["t"]
    assert (recurrence.frequency, recurrence.interval) == ("monthly", 2)
    update = build_update(base_model())
    for target, names in [
        (create, ["name", "limit", "recurrence", "tags", "new_attribute"]),
        (recurrence, ["frequency", "interval", "new_attribute"]),
        (update, ["id", "modified", "limit", "new_attribute"]),
    ]:
        for name in names:
            with pytest.raises((AttributeError, TypeError)):
                setattr(target, name, "x")
    assert updated_body(base_model()) == BASE_BODY


def test_create_optional_fields_default_to_none():
    request = create_model()
    for name in CREATE_FIELDS - set(CREATE_REQUIRED):
        assert getattr(request, name) is None, name
    recurrence = spec()
    for name in SPEC_FIELDS - {"frequency"}:
        assert getattr(recurrence, name) is None, name


def test_write_methods_reject_wrong_request_types_without_request():
    wire = Wire([])
    with make(wire) as client:
        for bad in [
            None,
            dict(CREATE_REQUIRED),
            build_update(base_model()),
            base_model(),
        ]:
            with pytest.raises(TypeError):
                client.budgets.create(bad)
        for bad in [None, {"id": BID}, base_model(), create_model()]:
            with pytest.raises(TypeError):
                client.budgets.update(bad, scope="all")
    assert wire.requests == []


@pytest.mark.parametrize(
    "wrong",
    [None, {}, "budget", lambda: sdk.Category(id=BID, name="n", modified="m-1")],
    ids=["none", "dict", "str", "category"],
)
def test_from_budget_rejects_wrong_source_type(wrong):
    with pytest.raises(TypeError):
        build_update(wrong() if callable(wrong) else wrong)


# Create: wire body


def test_create_minimal_body_is_exact():
    assert created_body(create_model()) == CREATE_BODY


def test_create_full_body_is_exact():
    request = sdk.BudgetCreate(
        name="Food ☕ café",
        type="percent",
        limit=Decimal("1000.10"),
        currency="USD",
        percent=Decimal("12.50"),
        delta=Decimal("-5.0"),
        rollover=True,
        rollover_override=False,
        rollover_amount=Decimal("-0.0"),
        recurrence=spec(
            frequency="monthly",
            interval=2,
            start=datetime.date(2026, 1, 31),
            end=datetime.date(2027, 1, 31),
            bymonthday="28,29,30,31",
            bysetpos="-1",
        ),
        tags=["t-1", "t-1"],
        categories=["c-1"],
        accounts=["a-1", "a-2"],
        exclude_tags=["t-2"],
        exclude_categories=["c-2"],
        exclude_accounts=["a-3"],
        custom={"note": "n", "weight": Decimal("1.50"), "list": [1, None, True]},
    )
    assert created_body(request) == {
        "name": "Food ☕ café",
        "type": "percent",
        "limit": Num("1000.10"),
        "currency": {"code": "USD"},
        "percent": Num("12.50"),
        "delta": Num("-5.0"),
        "rollover": True,
        "rollover_override": False,
        "rollover_amount": Num("-0.0"),
        "recurrence": {
            "frequency": "monthly",
            "interval": Num("2"),
            "start": "2026-01-31",
            "end": "2027-01-31",
            "bymonthday": "28,29,30,31",
            "bysetpos": "-1",
        },
        "tags": ["t-1", "t-1"],
        "categories": ["c-1"],
        "accounts": ["a-1", "a-2"],
        "!tags": ["t-2"],
        "!categories": ["c-2"],
        "!accounts": ["a-3"],
        "extra": {"note": "n", "weight": Num("1.50"), "list": [Num("1"), None, True]},
    }


AMOUNT_TOKENS = [
    ("limit", Decimal("1000.10"), "1000.10"),
    ("limit", Decimal("-0.0"), "-0.0"),
    ("limit", Decimal("1E+2"), "1E+2"),
    ("limit", 5, "5"),
    ("limit", Decimal("999999999999999.99"), "999999999999999.99"),
    ("limit", Decimal("-999999999999999.99"), "-999999999999999.99"),
    ("rollover_amount", Decimal("0.000001"), "0.000001"),
    ("rollover_amount", -3, "-3"),
    ("percent", Decimal("0.0001"), "0.0001"),
    ("percent", 150, "150"),
    ("delta", Decimal("-1E+20"), "-1E+20"),
    ("delta", Decimal("0"), "0"),
]


@pytest.mark.parametrize(
    "field, value, token", AMOUNT_TOKENS, ids=[f"{f}-{t}" for f, v, t in AMOUNT_TOKENS]
)
def test_create_amounts_are_exact_tokens(field, value, token):
    wire = Wire([reply(status=201, headers=[("Location", "/budgets/n")])])
    with make(wire) as client:
        client.budgets.create(create_model(**{field: value}))
    content = wire.requests[0].content
    assert wire_json(content)[field] == Num(token)
    assert f'"{field}"'.encode() in content
    assert token.encode() in content


@pytest.mark.parametrize("field", FILTERS)
def test_create_filter_wire_names_and_empty_filters(field):
    assert created_body(create_model(**{field: ["x-1", "x-2"]})) == {
        **CREATE_BODY,
        FILTERS[field]: ["x-1", "x-2"],
    }
    assert created_body(create_model(**{field: []})) == {
        **CREATE_BODY,
        FILTERS[field]: [],
    }


@pytest.mark.parametrize("field", sorted(CREATE_FIELDS - set(CREATE_REQUIRED)))
def test_create_omits_unset_optional_fields(field):
    assert created_body(create_model(**{field: None})) == CREATE_BODY


@pytest.mark.parametrize(
    "type_, field, value, token",
    [
        ("percent", "percent", Decimal("25"), "25"),
        ("delta", "delta", Decimal("-50.5"), "-50.5"),
        ("regular", "percent", Decimal("10"), "10"),
        ("regular", "delta", Decimal("3"), "3"),
        ("delta", "percent", Decimal("7"), "7"),
    ],
)
def test_create_percent_and_delta_are_sent_as_given(type_, field, value, token):
    overrides = {"type": type_, field: value}
    if type_ == "delta" and field != "delta":
        overrides["delta"] = Decimal("1")
    body = created_body(create_model(**overrides))
    assert body["type"] == type_
    assert body[field] == Num(token)


@pytest.mark.parametrize("type_", ["percent", "delta"])
def test_create_type_requires_its_amount(type_):
    wire = Wire([])
    with make(wire):
        with pytest.raises(ValueError):
            create_model(type=type_)
        other = "delta" if type_ == "percent" else "percent"
        with pytest.raises(ValueError):
            create_model(type=type_, **{other: Decimal("5")})
    assert wire.requests == []


def test_create_respects_explicit_timeout_and_sends_no_query():
    wire = Wire([reply(status=201, headers=[("Location", "/budgets/n")])])
    with make(wire, timeout=7) as client:
        client.budgets.create(create_model(name="日本 ☕"))
    timeout = {"connect": 7, "pool": 7, "read": 7, "write": 7}
    body = assert_json_request(wire.requests[0], "POST", timeout=timeout)
    assert body["name"] == "日本 ☕"
    assert b"?" not in wire.requests[0].url.raw_path


def test_create_copies_filters_and_custom():
    tags = ["t-1"]
    custom = {"a": {"b": [Decimal("1.5")]}}
    request = create_model(tags=tags, custom=custom)
    tags.append("t-2")
    custom["a"]["b"].append(Decimal("9"))
    custom["late"] = 1
    assert created_body(request) == {
        **CREATE_BODY,
        "tags": ["t-1"],
        "extra": {"a": {"b": [Num("1.5")]}},
    }


VALID_CREATE = [
    ("name", "x" * 255),
    ("name", "☕" * 255),
    ("name", "  padded  "),
    ("limit", Decimal("0")),
    ("limit", Decimal("-999999999999999")),
    ("rollover_amount", Decimal("999999999999999")),
    ("currency", "BTC_X"),
    ("currency", "AB"),
    ("currency", "A" * 10),
]


@pytest.mark.parametrize("field, value", VALID_CREATE, ids=range(len(VALID_CREATE)))
def test_create_accepts_boundary_values(field, value):
    body = created_body(create_model(**{field: value}))
    expected = {"code": value} if field == "currency" else value
    if isinstance(value, Decimal):
        expected = Num(str(value))
    assert body[field] == expected


INVALID_CREATE = [
    ("name", None),
    ("name", ""),
    ("name", " \t"),
    ("name", "é" * 256),
    ("name", 1),
    ("type", None),
    ("type", ""),
    ("type", "Regular"),
    ("type", "monthly"),
    ("type", "expense"),
    ("type", 1),
    ("limit", None),
    ("limit", 1.5),
    ("limit", True),
    ("limit", "10"),
    ("limit", Decimal("NaN")),
    ("limit", Decimal("Infinity")),
    ("limit", 10**15),
    ("limit", -(10**15)),
    ("limit", Decimal("1E+15")),
    ("currency", None),
    ("currency", "eur"),
    ("currency", "E"),
    ("currency", "A" * 11),
    ("currency", "EU R"),
    ("currency", 1),
    ("currency", sdk.Currency(code="EUR")),
    ("percent", Decimal("0")),
    ("percent", Decimal("-1")),
    ("percent", 1.5),
    ("percent", True),
    ("percent", Decimal("NaN")),
    ("delta", 1.5),
    ("delta", False),
    ("delta", "1"),
    ("delta", Decimal("Infinity")),
    ("rollover", 1),
    ("rollover", "true"),
    ("rollover_override", 0),
    ("rollover_amount", 10**15),
    ("rollover_amount", 1.5),
    ("recurrence", {"frequency": "monthly"}),
    ("recurrence", "monthly"),
    ("recurrence", sdk.BudgetRecurrence(frequency="monthly")),
    ("custom", {"a": 1.5}),
    ("custom", {"a": Decimal("NaN")}),
    *[(field, "x-1") for field in FILTERS],
    ("tags", ["a,b"]),
    ("categories", [""]),
    ("accounts", [" "]),
    ("exclude_tags", [1]),
    ("exclude_categories", {"c-1"}),
    ("exclude_accounts", b"a-1"),
]


@pytest.mark.parametrize(
    "field, value",
    INVALID_CREATE,
    ids=[f"{f}-{i}" for i, (f, _) in enumerate(INVALID_CREATE)],
)
def test_create_validation_failure_sends_nothing(field, value):
    wire = Wire([])
    with make(wire):
        with pytest.raises((TypeError, ValueError)):
            create_model(**{field: value})
    assert wire.requests == []


# Recurrence specs

VALID_SPECS = [
    *[
        ({"frequency": f}, {"frequency": f})
        for f in ["one-time", "daily", "weekly", "monthly", "yearly"]
    ],
    ({"interval": 1}, {"interval": Num("1")}),
    ({"interval": 127}, {"interval": Num("127")}),
    ({"start": datetime.date(2026, 2, 28)}, {"start": "2026-02-28"}),
    ({"start": LocalDate(2026, 3, 1)}, {"start": "2026-03-01"}),
    ({"end": datetime.date(2030, 12, 31)}, {"end": "2030-12-31"}),
    (
        {"start": datetime.date(2026, 1, 1), "end": datetime.date(2026, 1, 1)},
        {"start": "2026-01-01", "end": "2026-01-01"},
    ),
    *[
        ({"byday": d}, {"byday": d})
        for d in ["MO", "SU", "1MO", "-1MO", "+2TU", "53FR", "-10WE"]
    ],
    *[({"bymonthday": d}, {"bymonthday": d}) for d in ["1", "31", "+5", "-1"]],
    *[
        ({"bymonthday": d, "bysetpos": "-1"}, {"bymonthday": d, "bysetpos": "-1"})
        for d in ["28,29,30,31", "28,29,30", "28,29"]
    ],
]


@pytest.mark.parametrize(
    "fields, expected", VALID_SPECS, ids=[str(i) for i in range(len(VALID_SPECS))]
)
def test_recurrence_spec_is_sent_with_only_set_fields(fields, expected):
    body = created_body(create_model(recurrence=spec(**fields)))
    assert body["recurrence"] == {"frequency": "monthly", **expected}


INVALID_SPECS = [
    {"frequency": None},
    {"frequency": ""},
    {"frequency": "Monthly"},
    {"frequency": "biweekly"},
    {"frequency": "one_time"},
    {"frequency": 1},
    {"interval": 0},
    {"interval": 128},
    {"interval": -1},
    {"interval": True},
    {"interval": 1.0},
    {"interval": "1"},
    {"interval": Decimal("1")},
    {"start": datetime.datetime(2026, 1, 1)},
    {"start": LocalDateTime(2026, 1, 1)},
    {"start": "2026-01-01"},
    {"end": datetime.datetime(2026, 1, 1)},
    {"end": "2026-01-01"},
    {"start": datetime.date(2026, 1, 2), "end": datetime.date(2026, 1, 1)},
    {"byday": ""},
    {"byday": "mo"},
    {"byday": "MON"},
    {"byday": "XX"},
    {"byday": "MO,TU"},
    {"byday": "1MO,2TU"},
    {"byday": "0MO"},
    {"byday": "01MO"},
    {"byday": "100MO"},
    {"byday": " MO"},
    {"byday": "1"},
    {"byday": 1},
    {"bymonthday": ""},
    {"bymonthday": "0"},
    {"bymonthday": "32"},
    {"bymonthday": "01"},
    {"bymonthday": "++1"},
    {"bymonthday": "1,2"},
    {"bymonthday": "29,30,31", "bysetpos": "-1"},
    {"bymonthday": "28,29,30,31"},
    {"bymonthday": "28,29,30,31", "bysetpos": "1"},
    {"bymonthday": "28,29,30,31", "bysetpos": "-2"},
    {"bymonthday": "28,29,30,31", "bysetpos": -1},
    {"bymonthday": 1},
    {"bysetpos": "-1"},
    {"bymonthday": "5", "bysetpos": "-1"},
    {"bysetpos": ""},
]


@pytest.mark.parametrize("fields", INVALID_SPECS, ids=range(len(INVALID_SPECS)))
def test_recurrence_spec_validation_failure(fields):
    with pytest.raises((TypeError, ValueError)):
        spec(**fields)


def test_recurrence_spec_requires_keyword_frequency():
    with pytest.raises(TypeError):
        sdk.BudgetRecurrenceSpec()
    with pytest.raises(TypeError):
        sdk.BudgetRecurrenceSpec("monthly")


def test_recurrence_end_before_start_is_value_error():
    with pytest.raises(ValueError):
        spec(start=datetime.date(2026, 5, 2), end=datetime.date(2026, 5, 1))


# Update: wire body

MODIFIED = "2026-01-02 10:00:00.123456"
EXTRA_TEXT = (
    '{"note": "n", "weight": 1.50, "flag": true, "none": null,'
    ' "list": [1, 2.0, "x", null], "nested": {"k": 0E+1, "neg": -0.0}}'
)
EXTRA_EXPECTED = {
    "note": "n",
    "weight": Num("1.50"),
    "flag": True,
    "none": None,
    "list": [Num("1"), Num("2.0"), "x", None],
    "nested": {"k": Num("0E+1"), "neg": Num("-0.0")},
}
FULL_PARTS = {
    "id": '"b-1"',
    "parent": '"b-0"',
    "name": '"Monthly \\u2615 caf\\u00e9"',
    "modified": json.dumps(MODIFIED),
    "type": '"regular"',
    "status": '"active"',
    "from": '"2026-01-01"',
    "to": '"2026-01-31"',
    "limit": "1000.10",
    "limit_planned": "900",
    "amount": "78.40",
    "planned": "12.6",
    "history_amount_median": "22",
    "rollover_amount": "-0.0",
    "rollover_amount_planned": "0",
    "percent": "12.50",
    "delta": "-5.0",
    "currency": (
        '{"code": "EUR", "rate": 1.10, "main_rate": 0.90, "fixed": true, "src": "x"}'
    ),
    "rollover": "true",
    "rollover_override": "false",
    "recalculated": "true",
    "deleted": "false",
    "order": "3",
    "recurrence": (
        '{"frequency": "monthly", "interval": 1, "start": "2012-06-01",'
        ' "end": "2030-02-30", "iteration": 4, "bymonthday": "28,29,30,31",'
        ' "bysetpos": "-1"}'
    ),
    "tags": '["t-1", "t-1"]',
    "!tags": '["t-2"]',
    "categories": '["c-1"]',
    "!categories": "[]",
    "accounts": '["a-1"]',
    "!accounts": '["a-2"]',
    "extra": EXTRA_TEXT,
    "problem": '{"id": "p-1", "description": "d", "deleted_tags": ["t-9"]}',
    "median": "22",
}
FULL_BODY = {
    "id": "b-1",
    "modified": MODIFIED,
    "name": "Monthly ☕ café",
    "type": "regular",
    "limit": Num("1000.10"),
    "currency": {"code": "EUR", "rate": Num("1.10"), "fixed": True, "src": "x"},
    "percent": Num("12.50"),
    "delta": Num("-5.0"),
    "rollover": True,
    "rollover_override": False,
    "rollover_amount": Num("-0.0"),
    "order": Num("3"),
    "recurrence": {
        "frequency": "monthly",
        "interval": Num("1"),
        "start": "2012-06-01",
        "end": "2030-02-30",
        "bymonthday": "28,29,30,31",
        "bysetpos": "-1",
    },
    "tags": ["t-1", "t-1"],
    "!tags": ["t-2"],
    "categories": ["c-1"],
    "!categories": [],
    "accounts": ["a-1"],
    "!accounts": ["a-2"],
    "extra": EXTRA_EXPECTED,
}
READ_ONLY_KEYS = [
    "parent",
    "status",
    "from",
    "to",
    "limit_planned",
    "amount",
    "planned",
    "history_amount_median",
    "rollover_amount_planned",
    "recalculated",
    "deleted",
    "problem",
    "median",
]


def model_text(**parts):
    """Budget JSON text from raw value texts; a None part leaves the key out."""
    return "{" + ", ".join(f'"{k}": {v}' for k, v in parts.items() if v) + "}"


def full_model():
    return read_budget(model_text(**FULL_PARTS))


@pytest.mark.parametrize("scope", SCOPES)
def test_update_sends_every_writable_field_read(scope):
    assert updated_body(full_model(), scope) == FULL_BODY


def test_update_never_sends_read_only_or_diagnostic_fields():
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        client.budgets.update(build_update(full_model()), scope="tail")
    content = wire.requests[0].content
    body = wire_json(content)
    for key in READ_ONLY_KEYS:
        assert key not in body, key
    assert "main_rate" not in body["currency"]
    assert "iteration" not in body["recurrence"]
    for marker in [b"p-1", b"t-9", b"78.40", b"0.90", b"b-0"]:
        assert marker not in content


def test_update_omits_fields_read_as_null_or_missing():
    nulls = {key: "null" for key in FULL_PARTS if key not in BASE_BODY}
    text = model_text(
        id='"b-1"',
        modified='"m-1"',
        name='"Monthly"',
        type='"regular"',
        limit="100",
        currency='{"code": "EUR", "rate": null, "fixed": null}',
        **nulls,
    )
    assert updated_body(read_budget(text)) == BASE_BODY


def test_update_sends_order_and_recurrence_as_read():
    recurrence = sdk.BudgetRecurrence(
        frequency="weekly", iteration=9, extra={"byday": "-1MO"}
    )
    body = updated_body(base_model(order=0, recurrence=recurrence), "one")
    assert body == {
        **BASE_BODY,
        "order": Num("0"),
        "recurrence": {"frequency": "weekly", "byday": "-1MO"},
    }


VERBATIM_READS = [
    ("name", '"' + "x" * 300 + '"', "x" * 300),
    ("name", '" padded "', " padded "),
    ("limit", "1E+20", Num("1E+20")),
    ("rollover_amount", "-1000000000000000", Num("-1000000000000000")),
    ("percent", "0", Num("0")),
    ("order", "999", Num("999")),
    ("tags", '["", "a,b"]', ["", "a,b"]),
    (
        "recurrence",
        '{"frequency": "fortnightly", "interval": 500, "bymonthday": "0"}',
        {"frequency": "fortnightly", "interval": Num("500"), "bymonthday": "0"},
    ),
    ("currency", '{"code": "eur", "rate": 0}', {"code": "eur", "rate": Num("0")}),
]


@pytest.mark.parametrize(
    "key, text, expected",
    VERBATIM_READS,
    ids=[f"{k}-{i}" for i, (k, _, _) in enumerate(VERBATIM_READS)],
)
def test_update_copies_read_values_verbatim(key, text, expected):
    parts = {
        "id": '"b-1"',
        "modified": '"m-1"',
        "name": '"Monthly"',
        "type": '"regular"',
        "limit": "100",
        "currency": '{"code": "EUR"}',
        key: text,
    }
    assert updated_body(read_budget(model_text(**parts)))[key] == expected


@pytest.mark.parametrize("budget_id", ["a/b c", "café", "?#%", " b "])
def test_update_id_and_modified_are_verbatim(budget_id):
    model = base_model(id=budget_id, modified=" 2026-01-01T00:00:00+00:00Z ")
    body = updated_body(model, "one")
    assert body["id"] == budget_id
    assert body["modified"] == " 2026-01-01T00:00:00+00:00Z "


def test_update_copies_read_values_when_built():
    model = base_model(tags=["t-1"], extra={"extra": {"k": [1]}})
    request = build_update(model)
    model.tags.append("t-2")
    model.extra["extra"]["k"].append(2)
    model.name = "Changed"
    body = updated_body_for(request)
    assert body == {**BASE_BODY, "tags": ["t-1"], "extra": {"k": [Num("1")]}}


def updated_body_for(request, scope="all"):
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        client.budgets.update(request, scope=scope)
    return assert_json_request(wire.requests[0], "PUT", scope_query(scope))


# Update: scope


@pytest.mark.parametrize("recurring", [False, True])
@pytest.mark.parametrize("scope", SCOPES)
def test_update_sends_scope_as_the_only_query_key(scope, recurring):
    model = recurring_model() if recurring else base_model()
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        client.budgets.update(build_update(model), scope=scope)
    request = wire.requests[0]
    assert request.url.params.multi_items() == [("update", scope)]
    assert request.url.query == scope_query(scope)
    assert len(wire.requests) == 1


def test_update_without_scope_raises_type_error():
    wire = Wire([])
    with make(wire) as client:
        request = build_update(recurring_model())
        with pytest.raises(TypeError):
            client.budgets.update(request)
        with pytest.raises(TypeError):
            client.budgets.update(request, "all")
    assert wire.requests == []


INVALID_SCOPES = [
    None,
    "",
    "ALL",
    "All",
    " all",
    "all ",
    "both",
    "future",
    1,
    True,
    b"all",
]


@pytest.mark.parametrize("scope", INVALID_SCOPES, ids=[repr(s) for s in INVALID_SCOPES])
def test_update_invalid_scope_raises_value_error(scope):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(ValueError):
            client.budgets.update(build_update(recurring_model()), scope=scope)
    assert wire.requests == []


# Update: currency and limit rules


@pytest.mark.parametrize("scope", ["one", "tail"])
@pytest.mark.parametrize("recurring", [False, True])
def test_currency_change_requires_scope_all(scope, recurring):
    model = recurring_model() if recurring else base_model()
    request = build_update(model, currency="USD")
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(ValueError):
            client.budgets.update(request, scope=scope)
    assert wire.requests == []


def test_currency_change_with_scope_all_sends_only_the_new_code():
    currency = sdk.Currency(
        code="EUR",
        rate=Decimal("1.1"),
        main_rate=Decimal("2"),
        fixed=True,
        extra={"k": 1},
    )
    body = updated_body(recurring_model(currency=currency), "all", currency="USD")
    assert body["currency"] == {"code": "USD"}


@pytest.mark.parametrize("scope", SCOPES)
def test_same_currency_code_is_no_change(scope):
    currency = sdk.Currency(
        code="EUR", rate=Decimal("1.10"), fixed=True, extra={"k": 1}
    )
    body = updated_body(recurring_model(currency=currency), scope, currency="EUR")
    assert body["currency"] == {
        "code": "EUR",
        "rate": Num("1.10"),
        "fixed": True,
        "k": Num("1"),
    }


@pytest.mark.parametrize("code", ["usd", "U", "", None, 1])
def test_invalid_currency_change_raises(code):
    with pytest.raises((TypeError, ValueError)):
        build_update(base_model(), currency=code)


@pytest.mark.parametrize(
    "read, changes",
    [
        ({"type": "delta", "delta": Decimal("5")}, {}),
        ({"type": "percent", "percent": Decimal("5")}, {}),
        ({}, {"type": "delta", "delta": Decimal("5")}),
        ({}, {"type": "percent", "percent": Decimal("5")}),
    ],
    ids=["read-delta", "read-percent", "to-delta", "to-percent"],
)
def test_limit_change_on_non_regular_budget_raises(read, changes):
    with pytest.raises(ValueError):
        build_update(base_model(**read), limit=Decimal("5"), **changes)


def test_limit_change_on_regular_budget_is_sent():
    read = base_model(type="delta", delta=Decimal("5"))
    body = updated_body(read, type="regular", limit=Decimal("2.50"))
    assert (body["type"], body["limit"], body["delta"]) == (
        "regular",
        Num("2.50"),
        Num("5"),
    )
    assert updated_body(base_model(), limit=7)["limit"] == Num("7")


@pytest.mark.parametrize("type_, field", [("percent", "percent"), ("delta", "delta")])
def test_type_change_keeps_the_read_limit(type_, field):
    body = updated_body(base_model(), type=type_, **{field: Decimal("12.5")})
    assert body == {**BASE_BODY, "type": type_, field: Num("12.5")}


# Update: changes

CHANGES = [
    ("name", "Renamed ☕", "name", "Renamed ☕"),
    ("limit", Decimal("2.50"), "limit", Num("2.50")),
    ("rollover", True, "rollover", True),
    ("rollover_override", False, "rollover_override", False),
    ("rollover_amount", Decimal("-3.0"), "rollover_amount", Num("-3.0")),
    ("percent", Decimal("12.5"), "percent", Num("12.5")),
    ("delta", Decimal("-1E+20"), "delta", Num("-1E+20")),
    *[(field, ["n-1", "n-2"], wire, ["n-1", "n-2"]) for field, wire in FILTERS.items()],
    ("tags", [], "tags", []),
]


@pytest.mark.parametrize(
    "name, value, key, expected",
    CHANGES,
    ids=[f"{c[0]}-{i}" for i, c in enumerate(CHANGES)],
)
def test_update_change_replaces_only_that_field(name, value, key, expected):
    model = base_model(tags=["old"], exclude_accounts=["old-a"])
    body = updated_body(model, **{name: value})
    expected_body = {
        **BASE_BODY,
        "tags": ["old"],
        "!accounts": ["old-a"],
        key: expected,
    }
    assert body == expected_body


CLEARABLE = [
    "percent",
    "delta",
    "rollover",
    "rollover_override",
    "rollover_amount",
    *FILTERS,
]


@pytest.mark.parametrize("name", CLEARABLE)
def test_update_none_clears_optional_field(name):
    model = base_model(
        percent=Decimal("1"),
        delta=Decimal("2"),
        rollover=True,
        rollover_override=True,
        rollover_amount=Decimal("3"),
        **{field: ["x"] for field in FILTERS},
    )
    full = updated_body(model)
    key = FILTERS.get(name, name)
    assert key in full
    cleared = updated_body(model, **{name: None})
    assert cleared == {k: v for k, v in full.items() if k != key}


@pytest.mark.parametrize("name", ["name", "limit", "currency", "type"])
def test_update_none_on_required_field_raises_value_error(name):
    with pytest.raises(ValueError):
        build_update(base_model(), **{name: None})


INVALID_CHANGES = [
    ("name", ""),
    ("name", "x" * 256),
    ("type", "monthly"),
    ("type", "Regular"),
    ("limit", 1.5),
    ("limit", 10**15),
    ("limit", True),
    ("percent", Decimal("0")),
    ("delta", 1.5),
    ("rollover", 1),
    ("rollover_override", "false"),
    ("rollover_amount", Decimal("NaN")),
    ("tags", "t-1"),
    ("accounts", ["a,b"]),
    ("exclude_categories", [""]),
    ("exclude_tags", {"t"}),
]


@pytest.mark.parametrize(
    "name, value",
    INVALID_CHANGES,
    ids=[f"{n}-{i}" for i, (n, _) in enumerate(INVALID_CHANGES)],
)
def test_update_invalid_change_raises(name, value):
    with pytest.raises((TypeError, ValueError)):
        build_update(base_model(), **{name: value})


def test_update_change_supplies_missing_fields():
    assert updated_body(base_model(name=None), name="Named")["name"] == "Named"
    model = base_model(type="percent")
    body = updated_body(model, percent=Decimal("5"))
    assert (body["type"], body["percent"]) == ("percent", Num("5"))


# Update: refusals

REFUSALS = {
    "deleted": {"deleted": True},
    "modified-none": {"modified": None},
    "modified-empty": {"modified": ""},
    "modified-blank": {"modified": " \t"},
    "type-none": {"type": None},
    "type-unknown": {"type": "rolling"},
    "type-case": {"type": "Regular"},
    "name-none": {"name": None},
    "limit-none": {"limit": None},
    "currency-none": {"currency": None},
    "percent-missing": {"type": "percent"},
    "delta-missing": {"type": "delta"},
    "extra-unknown": {"extra": {"future": 1}},
    "recurrence-unknown": {
        "recurrence": sdk.BudgetRecurrence(frequency="monthly", extra={"byweekno": "1"})
    },
}


@pytest.mark.parametrize("case", REFUSALS)
def test_from_budget_refuses_unsupported_records(case, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(errors.UnsupportedResourceError) as caught:
        build_update(base_model(**REFUSALS[case]))
    assert type(caught.value) is errors.UnsupportedResourceError
    assert_unchained(caught.value)
    assert_quiet(caplog, capsys, recwarn)


@pytest.mark.parametrize(
    "read, changes",
    [
        ({"type": "rolling"}, {"type": "regular"}),
        ({"type": None}, {"type": "regular"}),
        ({"deleted": True}, {"name": "x"}),
        ({"modified": None}, {"name": "x"}),
        ({"extra": {"future": 1}}, {"name": "x"}),
        ({}, {"type": "percent"}),
        ({}, {"type": "delta"}),
        ({"type": "percent", "percent": Decimal("5")}, {"percent": None}),
    ],
)
def test_refusals_are_not_lifted_by_changes(read, changes):
    with pytest.raises(errors.UnsupportedResourceError):
        build_update(base_model(**read), **changes)


@pytest.mark.parametrize("key", ["extra", "problem", "median"])
def test_from_budget_accepts_allowed_extra_keys(key):
    body = updated_body(base_model(extra={key: {"k": "v"}}))
    if key == "extra":
        assert body == {**BASE_BODY, "extra": {"k": "v"}}
    else:
        assert body == BASE_BODY


@pytest.mark.parametrize("key", ["byday", "bymonthday", "bysetpos"])
def test_from_budget_accepts_allowed_recurrence_keys(key):
    recurrence = sdk.BudgetRecurrence(frequency="monthly", extra={key: "v"})
    body = updated_body(base_model(recurrence=recurrence))
    assert body["recurrence"] == {"frequency": "monthly", key: "v"}


@pytest.mark.parametrize(
    "type_, extra",
    [
        ("regular", {}),
        ("percent", {"percent": Decimal("5")}),
        ("delta", {"delta": Decimal("-5")}),
    ],
)
def test_from_budget_accepts_each_writable_type(type_, extra):
    assert updated_body(base_model(type=type_, **extra))["type"] == type_


# Update: responses

UPDATED_TEXT = (
    '{"id": "b-1", "name": "Monthly", "type": "regular", "limit": 1000.10,'
    ' "amount": 78.4, "currency": {"code": "EUR"}, "modified": "m-2",'
    ' "recurrence": {"frequency": "monthly", "iteration": 4, "byday": "MO"},'
    ' "median": 22}'
)


@pytest.mark.parametrize("status", [200, 201, 202])
def test_update_returns_parsed_budget(status):
    wire = Wire([reply(UPDATED_TEXT, status)])
    with make(wire) as client:
        result = client.budgets.update(build_update(base_model()), scope="one")
    assert type(result) is sdk.Budget
    assert (result.id, result.modified, result.limit) == (
        "b-1",
        "m-2",
        Decimal("1000.10"),
    )
    assert str(result.limit) == "1000.10"
    assert result.recurrence.iteration == 4
    assert result.recurrence.extra == {"byday": "MO"}
    assert result.extra == {"median": 22}
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("status, content", [(204, b""), (200, b""), (200, b" \r\n")])
def test_update_empty_body_returns_none(status, content):
    wire = Wire([reply(content, status)])
    with make(wire) as client:
        assert client.budgets.update(build_update(base_model()), scope="tail") is None


def assert_update_unusable(error, status):
    assert type(error) is errors.WriteResponseError
    assert error.status_code == status
    assert error.resource_id == BID
    assert not hasattr(error, "entry_id")
    assert_unchained(error)


@pytest.mark.parametrize(
    "content",
    [
        b"[",
        b"[]",
        b'{"id": 1}',
        b'{"id": "b-2", "name": "Monthly"}',
        b'{"id": "b-1", "limit": "x"}',
    ],
)
def test_update_unusable_body(content):
    sleeps = []
    wire = Wire([reply(content, 200)])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            client.budgets.update(build_update(base_model()), scope="all")
    assert_update_unusable(caught.value, 200)
    assert len(wire.requests) == 1
    assert sleeps == []


# Create: responses


@pytest.mark.parametrize(
    "location, expected",
    [
        ("https://api.toshl.com/budgets/42", "42"),
        ("/budgets/42", "42"),
        ("/budgets/a%2Fb", "a/b"),
        ("/budgets/caf%C3%A9", "café"),
    ],
)
def test_create_id_comes_from_location(location, expected):
    wire = Wire([reply(status=201, headers=[("Location", location)])])
    with make(wire) as client:
        result = client.budgets.create(create_model())
    assert type(result) is sdk.BudgetCreated
    assert (result.id, result.budget) == (expected, None)
    for name in ["id", "budget"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(result, name, "x")
    assert len(wire.requests) == 1


CREATED_TEXT = (
    '{"id": "42", "name": "Monthly", "type": "regular", "limit": 100.50,'
    ' "currency": {"code": "EUR", "rate": 1}, "modified": "m-2",'
    ' "recurrence": {"frequency": "monthly", "iteration": 0}, "problem": {"id": "x"}}'
)


@pytest.mark.parametrize("location", [None, "/budgets/42"])
def test_create_body_is_parsed_as_budget(location):
    headers = [] if location is None else [("Location", location)]
    wire = Wire([reply(CREATED_TEXT, 201, headers)])
    with make(wire) as client:
        result = client.budgets.create(create_model())
    budget = result.budget
    assert result.id == "42"
    assert type(budget) is sdk.Budget
    assert (budget.id, budget.limit, budget.currency.code) == (
        "42",
        Decimal("100.50"),
        "EUR",
    )
    assert str(budget.limit) == "100.50"
    assert budget.recurrence.iteration == 0
    assert budget.extra == {"problem": {"id": "x"}}


def unusable_create(steps):
    sleeps = []
    wire = Wire(steps)
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            client.budgets.create(create_model())
    error = caught.value
    assert type(error) is errors.WriteResponseError
    assert error.status_code == steps[0][0]
    assert error.resource_id is None
    assert not hasattr(error, "entry_id")
    assert_unchained(error)
    assert len(wire.requests) == 1
    assert sleeps == []


HOSTILE_LOCATIONS = [
    "https://evil.example/budgets/42",
    "http://api.toshl.com/budgets/42",
    "https://api.toshl.com:443/budgets/42",
    "https://user@api.toshl.com/budgets/42",
    "/budgets/42?update=all",
    "/budgets/42#f",
    "/budgets/42/history",
    "/budgets/",
    "/budgets/%2E%2E",
    "/budget/42",
    "/categories/42",
    "/entries/42",
    "https://api.toshl.com/tags/42",
    "",
]


@pytest.mark.parametrize("location", HOSTILE_LOCATIONS)
def test_create_hostile_location_is_unusable(location):
    unusable_create([reply(CREATED_TEXT, 201, [("Location", location)])])


@pytest.mark.parametrize(
    "step",
    [
        reply(b"", 201),
        reply(b" \n", 201),
        reply(b"[", 201),
        reply(CREATED_TEXT, 201, [("Location", "/budgets/43")]),
        reply(b'{"id": 42}', 201, [("Location", "/budgets/42")]),
    ],
    ids=["empty", "blank", "bad-json", "mismatch", "bad-body"],
)
def test_create_unusable_responses(step):
    unusable_create([step])


# Delete


@pytest.mark.parametrize("status", [200, 202, 204])
def test_delete_sends_one_delete_and_nothing_else(status):
    wire = Wire([reply(b"", status)])
    with make(wire) as client:
        assert client.budgets.delete(BID, confirm_linked_effects=True) is None
    assert [request.method for request in wire.requests] == ["DELETE"]
    assert_on_origin(wire.requests[0], "DELETE")
    assert wire.requests[0].content == b""
    assert_budget_path(wire.requests[0], BID)


@pytest.mark.parametrize("budget_id", ["a/b", "x?y=1#z", "café", "%2F", " b "])
def test_delete_id_is_one_path_segment(budget_id):
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        client.budgets.delete(budget_id, confirm_linked_effects=True)
    assert_on_origin(wire.requests[0], "DELETE")
    assert_budget_path(wire.requests[0], budget_id)


def test_delete_without_confirmation_raises_type_error():
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            client.budgets.delete(BID)
        with pytest.raises(TypeError):
            client.budgets.delete(BID, True)
    assert wire.requests == []


NOT_TRUE = [False, None, 1, 1.0, "True", "all"]


@pytest.mark.parametrize("value", NOT_TRUE, ids=[repr(v) for v in NOT_TRUE])
def test_delete_confirmation_other_than_true_raises_value_error(value):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(ValueError):
            client.budgets.delete(BID, confirm_linked_effects=value)
    assert wire.requests == []


@pytest.mark.parametrize(
    "op, bad, exception",
    [
        ("delete", None, TypeError),
        ("delete", 1, TypeError),
        ("delete", "", ValueError),
        ("delete", " ", ValueError),
        ("delete", "..", ValueError),
        ("update", "", ValueError),
        ("update", ".", ValueError),
    ],
)
def test_invalid_ids_send_nothing(op, bad, exception):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(exception):
            if op == "delete":
                client.budgets.delete(bad, confirm_linked_effects=True)
            else:
                client.budgets.update(build_update(base_model(id=bad)), scope="all")
    assert wire.requests == []


# Shared write behavior: one representative test each (#8, #25)

ERROR_BODY = json.dumps(
    {
        "id": "error.synthetic",
        "description": "synthetic description",
        "fields": [{"field": "limit", "error": "invalid"}],
    }
).encode()
STATUS_ERRORS = [
    (400, errors.ValidationError),
    (401, errors.AuthenticationError),
    (403, errors.PermissionDeniedError),
    (404, errors.NotFoundError),
    (409, errors.ConflictError),
    (429, errors.RateLimitError),
    (500, errors.ServerError),
    (503, errors.ServerError),
]


@pytest.mark.parametrize("status, exception", STATUS_ERRORS)
def test_create_http_errors_are_never_retried(status, exception):
    # 403 is the documented answer to a second general monthly budget and to
    # a third budget on a free account.
    sleeps = []
    headers = [
        ("Retry-After", "2"),
        ("X-RateLimit-Limit", "100"),
        ("X-RateLimit-Remaining", "7"),
    ]
    wire = Wire([reply(ERROR_BODY, status, headers)])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(exception) as caught:
            client.budgets.create(create_model())
        assert client.rate_limit == sdk.RateLimit(limit=100, remaining=7)
    error = caught.value
    assert type(error) is exception
    assert error.status_code == status
    assert error.error_id == "error.synthetic"
    assert error.fields == [{"field": "limit", "error": "invalid"}]
    assert error.retry_after == 2
    assert len(wire.requests) == 1
    assert sleeps == []
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("op", OPS)
def test_each_write_http_failure_is_sent_once_without_sleep(op):
    wire = Wire([reply(ERROR_BODY, 503, [("Retry-After", "1")])])
    sleeps = []
    with patch("time.sleep", side_effect=AssertionError("write slept")) as sleep:
        with make(wire, sleeps, max_retries=5) as client:
            with pytest.raises(errors.ServerError):
                run_write(client, op)
    assert [request.method for request in wire.requests] == [WRITE_METHOD[op]]
    assert sleeps == []
    sleep.assert_not_called()


@pytest.mark.parametrize("op", OPS)
@pytest.mark.parametrize(
    "exc_type, exception",
    [
        (httpx.ConnectError, errors.ConnectionError),
        (httpx.ConnectTimeout, errors.TimeoutError),
        (httpx.PoolTimeout, errors.TimeoutError),
    ],
)
def test_not_sent_failures_raise_m1a_errors_once(op, exc_type, exception):
    sleeps = []
    wire = Wire([exc_type])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(exception) as caught:
            run_write(client, op)
    assert type(caught.value) is exception
    assert caught.value.transport_error is wire.raised[-1]
    assert_not_chained(caught.value)
    assert len(wire.requests) == 1
    assert sleeps == []


@pytest.mark.parametrize("op", OPS)
@pytest.mark.parametrize(
    "exc_type",
    [httpx.ReadTimeout, httpx.WriteError, httpx.RemoteProtocolError, OSError],
)
def test_other_transport_failures_are_outcome_unknown(op, exc_type):
    sleeps = []
    wire = Wire([exc_type])
    with patch("time.sleep", side_effect=AssertionError("write slept")):
        with make(wire, sleeps, max_retries=5) as client:
            with pytest.raises(errors.WriteOutcomeUnknown) as caught:
                run_write(client, op)
    error = caught.value
    assert type(error) is errors.WriteOutcomeUnknown
    assert not isinstance(error, (errors.ConnectionError, errors.TimeoutError))
    assert not isinstance(error, (builtins.ConnectionError, builtins.TimeoutError))
    assert error.method == WRITE_METHOD[op]
    assert error.resource_id == (None if op == "create" else BID)
    assert not hasattr(error, "entry_id")
    assert error.transport_error is wire.raised[-1]
    assert_unchained(error)
    assert SECRET not in texts(error)
    assert len(wire.requests) == 1
    assert sleeps == []


def test_write_redirect_is_not_followed():
    location = "https://evil.example/budgets/b-1"
    wire = Wire([reply(b"", 307, [("Location", location)])])
    with make(wire) as client:
        with pytest.raises(errors.HTTPError) as caught:
            client.budgets.update(build_update(base_model()), scope="all")
    assert type(caught.value) is errors.HTTPError
    assert len(wire.requests) == 1


# Privacy, logs and output

MARKERS = [
    "name-marker27",
    "id-marker27",
    "mod-marker27",
    "tag-marker27",
    "acct-marker27",
    "cat-marker27",
    "custom-key27",
    "custom-val27",
    "day-marker27",
    "loc-marker27",
    "body-marker27",
    "31415",
    "27182",
    TOKEN,
    SECRET,
]


def marked_create():
    return sdk.BudgetCreate(
        name="name-marker27",
        type="regular",
        limit=Decimal("31415.92"),
        currency="EUR",
        rollover_amount=Decimal("27182.8"),
        recurrence=spec(
            frequency="weekly", start=datetime.date(2031, 4, 15), byday="-1MO"
        ),
        tags=["tag-marker27"],
        exclude_accounts=["acct-marker27"],
        categories=["cat-marker27"],
        custom={"custom-key27": "custom-val27"},
    )


def marked_model(**overrides):
    fields = {
        "id": "id-marker27",
        "name": "name-marker27",
        "modified": "mod-marker27",
        "type": "regular",
        "limit": Decimal("31415.92"),
        "currency": sdk.Currency(code="EUR"),
        "tags": ["tag-marker27"],
        "exclude_accounts": ["acct-marker27"],
        "recurrence": sdk.BudgetRecurrence(
            frequency="weekly", extra={"byday": "day-marker27"}
        ),
        "extra": {"extra": {"custom-key27": "custom-val27"}},
    }
    fields.update(overrides)
    return sdk.Budget(**fields)


MARKED_BODY = json.dumps(
    {
        "id": "id-marker27",
        "name": "name-marker27 body-marker27",
        "modified": "mod-marker27",
        "type": "regular",
        "limit": 31415.92,
        "categories": ["cat-marker27"],
        "extra": {"custom-key27": "custom-val27"},
    }
).encode()


def assert_private(*values):
    rendered = texts(*values)
    for marker in MARKERS:
        assert marker not in rendered, marker


def test_models_and_results_are_private(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    create = marked_create()
    update = build_update(marked_model())
    changed = build_update(
        marked_model(), name="name-marker27 x", tags=["tag-marker27 x"], limit=27182
    )
    wire = Wire(
        [
            reply(MARKED_BODY, 201, [("Location", "/budgets/id-marker27")]),
            reply(MARKED_BODY, 200),
            reply(b"", 204),
        ]
    )
    with make(wire) as client:
        created = client.budgets.create(create)
        updated = client.budgets.update(update, scope="one")
        client.budgets.delete("id-marker27", confirm_linked_effects=True)
        assert_private(
            create, create.recurrence, update, changed, created, client, client.budgets
        )
    assert created.id == "id-marker27" and updated.id == "id-marker27"
    assert_quiet(caplog, capsys, recwarn)


def test_write_errors_are_private(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    hostile = "https://evil.example/budgets/loc-marker27?q=body-marker27"
    failures = []
    for op, steps in [
        ("create", [reply(MARKED_BODY, 400, [("Location", hostile)])]),
        ("create", [reply(MARKED_BODY, 201, [("Location", "/budgets/loc-marker27")])]),
        ("create", [httpx.ReadTimeout]),
        ("update", [reply(MARKED_BODY.replace(b"id-marker27", b"loc-marker27"))]),
        ("update", [httpx.RemoteProtocolError]),
        ("update", [reply(MARKED_BODY, 403)]),
        ("delete", [httpx.WriteError]),
        ("delete", [reply(MARKED_BODY, 409)]),
    ]:
        wire = Wire(steps)
        with make(wire) as client:
            try:
                if op == "create":
                    client.budgets.create(marked_create())
                elif op == "update":
                    client.budgets.update(build_update(marked_model()), scope="tail")
                else:
                    client.budgets.delete("id-marker27", confirm_linked_effects=True)
            except errors.ToshlError as error:
                failures.append(error)
            else:  # pragma: no cover
                pytest.fail("expected a write failure")
    for overrides in [
        {"extra": {"future": "custom-val27"}},
        {"deleted": True},
        {"type": "percent"},
    ]:
        with pytest.raises(errors.UnsupportedResourceError) as caught:
            build_update(marked_model(**overrides))
        failures.append(caught.value)
    assert len(failures) == 11
    for error in failures:
        assert_private(error, *error.args)
    assert_quiet(caplog, capsys, recwarn)


def test_validation_messages_are_fixed_text(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    messages = []
    cases = [
        lambda: create_model(name="name-marker27" * 30),
        lambda: create_model(type="name-marker27"),
        lambda: create_model(limit=Decimal("31415E+20")),
        lambda: create_model(currency="name-marker27"),
        lambda: create_model(tags=["tag-marker27,x"]),
        lambda: spec(byday="day-marker27"),
        lambda: spec(bymonthday="31415"),
        lambda: spec(start=datetime.date(2031, 4, 15), end=datetime.date(2027, 1, 8)),
        lambda: build_update(marked_model(), limit=31415.9),
        lambda: build_update(marked_model(), currency="cat-marker27"),
        lambda: build_update(
            marked_model(type="delta", delta=Decimal("27182")), limit=1
        ),
    ]
    for case in cases:
        with pytest.raises((TypeError, ValueError)) as caught:
            case()
        messages.append(texts(caught.value, *caught.value.args))
    wire = Wire([])
    with make(wire) as client:
        for call in [
            lambda: client.budgets.update(
                build_update(marked_model()), scope="name-marker27"
            ),
            lambda: client.budgets.update(
                build_update(marked_model(), currency="USD"), scope="one"
            ),
            lambda: client.budgets.delete(
                "id-marker27", confirm_linked_effects="id-marker27"
            ),
        ]:
            with pytest.raises(ValueError) as caught:
                call()
            messages.append(texts(caught.value, *caught.value.args))
    assert wire.requests == []
    rendered = "".join(messages)
    for marker in MARKERS:
        assert marker not in rendered, marker
    assert "2031" not in rendered
    assert_quiet(caplog, capsys, recwarn)


# Lifecycle and closure


@pytest.mark.parametrize("op", OPS)
def test_closed_client_sends_nothing(op):
    wire = Wire([])
    client = make(wire)
    client.close()
    with pytest.raises(RuntimeError):
        run_write(client, op)
    assert wire.requests == []
    assert wire.closed


@pytest.mark.parametrize("op", OPS)
def test_write_success_closes_every_stream_and_updates_rate_limit(op):
    headers = [
        ("Location", f"/budgets/{BID}"),
        ("X-RateLimit-Limit", "50"),
        ("X-RateLimit-Remaining", "49"),
    ]
    wire = Wire([reply(b"", 204, headers)])
    with make(wire) as client:
        run_write(client, op)
        assert wire.streams and all(stream.closed for stream in wire.streams)
        assert client.rate_limit == sdk.RateLimit(limit=50, remaining=49)
    assert len(wire.requests) == 1


def test_injected_client_cannot_change_origin_auth_scope_or_redirects():
    wire = Wire([reply(b"", 307, [("Location", "https://evil.example/budgets/b-1")])])
    injected = httpx.Client(
        transport=wire,
        base_url="https://evil.example/base",
        auth=("other", "secret"),
        follow_redirects=True,
        params={"update": "all", "force": "1"},
    )
    client = sdk.ToshlClient(
        token=TOKEN,
        http_client=injected,
        retry=sdk.RetryPolicy(max_retries=0, sleep=[].append),
    )
    with pytest.raises(errors.HTTPError):
        client.budgets.update(build_update(recurring_model()), scope="one")
    client.close()
    assert not wire.closed and not injected.is_closed
    assert len(wire.requests) == 1
    assert_on_origin(wire.requests[0], "PUT", scope_query("one"))
    injected.close()
