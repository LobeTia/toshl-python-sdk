"""Issue #26: account create, update and delete.

Synthetic data only: recorded mock transports, injected retry policies, no
network, sleeps or wall clock. Request bodies are parsed from the exact raw
bytes, with every JSON number kept as its literal token. New SDK names are
looked up at run time, so the file collects against an SDK without them.

Shared write behavior (#8) is covered here by one representative test per
concern; the rest targets the account-specific rules of issue-26.md.
"""

import base64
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
    Num,
    Stream,
    assert_not_chained,
    assert_quiet,
    assert_unchained,
    reply,
    texts,
    wire_json,
)

TOKEN = "synthetic-private-token-issue26"
SECRET = "synthetic-private-marker-issue26"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ACCEPT = "application/vnd.toshl+json; version=1, application/json"
DEFAULT_TIMEOUT = {"connect": 5, "pool": 5, "read": 30, "write": 30}
CLOCK = 1_700_000_000.0
JITTER = 0.5
AID = "a-1"
OPS = ["create", "update", "delete"]
WRITE_METHOD = {"create": "POST", "update": "PUT", "delete": "DELETE"}
WRITABLE_TYPES = [
    "custom",
    "depository",
    "credit_card",
    "loan",
    "mortgage",
    "brokerage",
    "other",
]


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
            exc = step(SECRET, request=request)
            self.raised.append(exc)
            raise exc
        status, content, headers = step
        stream = Stream(content)
        self.streams.append(stream)
        return httpx.Response(status, stream=stream, headers=headers)

    def close(self):
        self.closed = True
        super().close()


def make(wire, sleeps=None, max_retries=3):
    sleeps = [] if sleeps is None else sleeps
    policy = sdk.RetryPolicy(
        max_retries=max_retries,
        sleep=sleeps.append,
        clock=lambda: CLOCK,
        jitter=lambda: JITTER,
    )
    return sdk.ToshlClient(token=TOKEN, transport=wire, retry=policy)


def assert_on_origin(request, method):
    assert request.method == method
    assert request.url.scheme == "https"
    assert request.url.host == "api.toshl.com"
    assert request.url.port is None
    assert request.headers["authorization"] == AUTH
    assert request.headers["accept"] == ACCEPT
    assert request.extensions["timeout"] == DEFAULT_TIMEOUT
    assert request.url.query == b""
    assert b"?" not in request.url.raw_path


def assert_account_path(request, account_id):
    raw = request.url.raw_path
    assert raw.startswith(b"/accounts/")
    segment = raw[len(b"/accounts/") :]
    assert segment and b"/" not in segment
    assert unquote(segment.decode("ascii")) == account_id


def assert_json_request(request, method):
    assert_on_origin(request, method)
    assert request.headers["content-type"] == "application/json"
    body = wire_json(request.content)
    for key, value in body.items():
        assert value is not None, key
    return body


# Builders. Every new SDK name is looked up at call time.


def create_model(**overrides):
    fields = {"name": "Wallet", "currency": "EUR", **overrides}
    return sdk.AccountCreate(**fields)


def base_account(**overrides):
    fields = {
        "id": AID,
        "name": "Wallet",
        "modified": "m-1",
        "currency": sdk.Currency(code="EUR"),
    }
    fields.update(overrides)
    return sdk.Account(**fields)


BASE_BODY = {
    "id": AID,
    "modified": "m-1",
    "name": "Wallet",
    "currency": {"code": "EUR"},
}


def build_update(account, **changes):
    return sdk.AccountUpdate.from_account(account, **changes)


def read_account(text):
    """Parse an account through the public #3 get, as an application would."""
    wire = Wire([reply(text)])
    with make(wire) as client:
        return client.accounts.get(json.loads(text)["id"])


def created_body(request_model):
    wire = Wire([reply(status=201, headers=[("Location", "/accounts/new-1")])])
    with make(wire) as client:
        result = client.accounts.create(request_model)
    assert result.id == "new-1"
    assert result.account is None
    assert len(wire.requests) == 1
    assert wire.requests[0].url.raw_path == b"/accounts"
    return assert_json_request(wire.requests[0], "POST")


def updated_body(account, **changes):
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        assert client.accounts.update(build_update(account, **changes)) is None
    assert len(wire.requests) == 1
    assert_account_path(wire.requests[0], account.id)
    return assert_json_request(wire.requests[0], "PUT")


MINIMAL_READ = json.dumps({"id": AID, "name": "Wallet"})


def write_steps(op, *steps):
    if op == "delete":
        return [reply(MINIMAL_READ), *steps]
    return list(steps)


def run_write(client, op):
    if op == "create":
        return client.accounts.create(create_model())
    if op == "update":
        return client.accounts.update(build_update(base_account()))
    return client.accounts.delete(AID, confirm_linked_effects=True)


def write_requests(op, wire):
    gets = [request for request in wire.requests if request.method == "GET"]
    assert len(gets) == (1 if op == "delete" else 0)
    return [request for request in wire.requests if request.method != "GET"]


# Read fixture: raw JSON so that every number keeps its token.

EXTRA_TEXT = '{"note": "n", "weight": 1.50, "nested": {"k": 0E+1, "neg": -0.0}}'
EXTRA_EXPECTED = {
    "note": "n",
    "weight": Num("1.50"),
    "nested": {"k": Num("0E+1"), "neg": Num("-0.0")},
}
MODIFIED = "2026-01-02 10:00:00.123456"
FULL_PARTS = {
    "id": '"a-1"',
    "name": '"Wallet \\u2615 caf\\u00e9"',
    "name_override": "false",
    "parent": '"a-0"',
    "type": '"depository"',
    "balance": "3000.25",
    "initial_balance": "1000.50",
    "limit": "-500.00",
    "order": "2",
    "status": '"active"',
    "modified": json.dumps(MODIFIED),
    "count": "7",
    "review": "1",
    "deleted": "false",
    "recalculated": "true",
    "currency": (
        '{"code": "EUR", "rate": 1.10, "main_rate": 0.90, "fixed": false,'
        ' "future_cur": "k"}'
    ),
    "daily_sum_median": '{"expenses": 1.5, "incomes": 0}',
    "median": '{"expenses": 1.5, "incomes": 0}',
    "avg": '{"expenses": 10.00, "incomes": 20.00}',
    "goal": '{"amount": 63570.00, "start": "2013-07-01", "end": "2015-07-01"}',
    "connection": (
        '{"id": "conn-1", "name": "Bank", "status": "connected",'
        ' "logo": "https://example.invalid/logo.png", "future_conn": 1}'
    ),
    "settle": '{"byday": "1MO", "bymonthday": "1", "bysetpos": "1"}',
    "billing": '{"bymonthday": "-1"}',
    "extra": EXTRA_TEXT,
}
FULL_BODY = {
    "id": "a-1",
    "modified": MODIFIED,
    "name": "Wallet ☕ café",
    "name_override": False,
    "parent": "a-0",
    "type": "depository",
    "initial_balance": Num("1000.50"),
    "limit": Num("-500.00"),
    "order": Num("2"),
    "count": Num("7"),
    "currency": {"code": "EUR", "rate": Num("1.10"), "fixed": False, "future_cur": "k"},
    "goal": {"amount": Num("63570.00"), "start": "2013-07-01", "end": "2015-07-01"},
    "connection": {
        "id": "conn-1",
        "name": "Bank",
        "status": "connected",
        "future_conn": Num("1"),
    },
    "settle": {"byday": "1MO", "bymonthday": "1", "bysetpos": "1"},
    "billing": {"bymonthday": "-1"},
    "extra": EXTRA_EXPECTED,
}
READ_ONLY_KEYS = [
    "balance",
    "status",
    "deleted",
    "review",
    "recalculated",
    "daily_sum_median",
    "median",
    "avg",
]
OPTIONAL_KEYS = [
    "name_override",
    "parent",
    "type",
    "initial_balance",
    "limit",
    "order",
    "count",
    "goal",
    "connection",
    "settle",
    "billing",
    "extra",
]
ALLOWED_EXTRA_KEYS = [
    "parent",
    "name_override",
    "order",
    "count",
    "review",
    "recalculated",
    "goal",
    "connection",
    "settle",
    "billing",
    "avg",
    "daily_sum_median",
    "median",
    "extra",
]


def model_text(**parts):
    """Account JSON text from raw value texts; a None part leaves the key out."""
    return "{" + ", ".join(f'"{k}": {v}' for k, v in parts.items() if v) + "}"


def full_account(**overrides):
    return read_account(model_text(**{**FULL_PARTS, **overrides}))


# Public API shape


def test_new_names_are_exported():
    for name in ["AccountCreate", "AccountUpdate", "AccountCreated"]:
        assert isinstance(getattr(sdk, name), type), name
        assert name in sdk.__all__, name
    assert issubclass(errors.UnsupportedResourceError, errors.ToshlError)


def test_create_model_signature_is_keyword_only():
    parameters = inspect.signature(sdk.AccountCreate).parameters
    assert set(parameters) == {
        "name",
        "currency",
        "type",
        "initial_balance",
        "parent",
        "custom",
    }
    for field, parameter in parameters.items():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, field
        if field in ("name", "currency"):
            assert parameter.default is inspect.Parameter.empty, field
        else:
            assert parameter.default is None, field


def test_create_model_rejects_positional_and_missing_arguments():
    with pytest.raises(TypeError):
        sdk.AccountCreate("Wallet", "EUR")
    with pytest.raises(TypeError):
        sdk.AccountCreate(name="Wallet")
    with pytest.raises(TypeError):
        sdk.AccountCreate(currency="EUR")


@pytest.mark.parametrize(
    "name",
    ["balance", "status", "limit", "order", "goal", "extra", "rate", "connection"],
)
def test_create_model_has_no_such_field(name):
    with pytest.raises(TypeError):
        create_model(**{name: "x"})


def test_create_model_exposes_and_freezes_fields():
    request = create_model(
        type="loan", initial_balance=Decimal("1.50"), parent="a-0", custom={"k": 1}
    )
    assert (request.name, request.currency, request.type, request.parent) == (
        "Wallet",
        "EUR",
        "loan",
        "a-0",
    )
    assert request.initial_balance == Decimal("1.50")
    assert dict(request.custom) == {"k": 1}
    for name in ["name", "currency", "initial_balance", "new_attribute"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(request, name, "x")
    assert request.name == "Wallet"


def test_update_model_cannot_be_constructed_directly():
    for args, kwargs in [
        ((), {}),
        ((base_account(),), {}),
        ((), {"account": base_account()}),
        ((), {"id": AID, "modified": "m-1", "name": "n", "currency": "EUR"}),
    ]:
        with pytest.raises(TypeError):
            sdk.AccountUpdate(*args, **kwargs)


def test_from_account_signature():
    parameters = list(
        inspect.signature(sdk.AccountUpdate.from_account).parameters.values()
    )
    first, rest = parameters[0], parameters[1:]
    assert first.kind in (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    )
    assert {parameter.name for parameter in rest} == {
        "name",
        "currency",
        "type",
        "initial_balance",
        "parent",
    }
    for parameter in rest:
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, parameter.name
    with pytest.raises(TypeError):
        sdk.AccountUpdate.from_account(base_account(), "New name")


@pytest.mark.parametrize(
    "name",
    ["balance", "status", "limit", "order", "custom", "goal", "connection", "modified"],
)
def test_from_account_takes_no_other_change(name):
    with pytest.raises(TypeError):
        build_update(base_account(), **{name: "x"})


@pytest.mark.parametrize("wrong", [None, {}, "account"])
def test_from_account_rejects_wrong_source_type(wrong):
    with pytest.raises(TypeError):
        build_update(wrong)
    with pytest.raises(TypeError):
        build_update(sdk.Category(id=AID, name="Food", modified="m-1", type="expense"))


def test_update_model_is_frozen():
    request = build_update(base_account())
    for name in ["id", "modified", "name", "currency", "new_attribute"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(request, name, "x")
    assert updated_body(base_account()) == BASE_BODY


def test_write_methods_reject_wrong_request_types_without_request():
    category = sdk.Category(id="c-1", name="Food", modified="m-1", type="expense")
    wire = Wire([])
    with make(wire) as client:
        for bad in [
            None,
            {"name": "Wallet", "currency": "EUR"},
            sdk.CategoryCreate(name="Food", type="expense"),
            build_update(base_account()),
        ]:
            with pytest.raises(TypeError):
                client.accounts.create(bad)
        for bad in [
            None,
            {"id": AID},
            base_account(),
            create_model(),
            sdk.CategoryUpdate.from_category(category),
        ]:
            with pytest.raises(TypeError):
                client.accounts.update(bad)
    assert wire.requests == []


def test_delete_signature_requires_keyword_confirmation():
    wire = Wire([])
    with make(wire) as client:
        parameters = inspect.signature(client.accounts.delete).parameters
        assert list(parameters) == ["id", "confirm_linked_effects"]
        confirm = parameters["confirm_linked_effects"]
        assert confirm.kind is inspect.Parameter.KEYWORD_ONLY
        assert confirm.default is inspect.Parameter.empty
        with pytest.raises(TypeError):
            client.accounts.delete(AID)
        with pytest.raises(TypeError):
            client.accounts.delete(AID, True)
    assert wire.requests == []


NOT_TRUE = [False, None, 1, 0, 1.0, "True"]


@pytest.mark.parametrize("value", NOT_TRUE, ids=[repr(v) for v in NOT_TRUE])
def test_delete_confirmation_other_than_true_raises_value_error(value):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(ValueError):
            client.accounts.delete(AID, confirm_linked_effects=value)
    assert wire.requests == []


@pytest.mark.parametrize(
    "bad, exception",
    [
        (None, TypeError),
        (1, TypeError),
        (b"a-1", TypeError),
        ("", ValueError),
        ("   ", ValueError),
        (".", ValueError),
        ("..", ValueError),
    ],
)
def test_delete_rejects_invalid_ids_without_request(bad, exception):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(exception):
            client.accounts.delete(bad, confirm_linked_effects=True)
    assert wire.requests == []


@pytest.mark.parametrize("bad", ["", "   ", ".", ".."])
def test_update_rejects_invalid_ids_without_request(bad):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(ValueError):
            client.accounts.update(build_update(base_account(id=bad)))
    assert wire.requests == []


# Create: wire body


def test_create_minimal_body_is_exact():
    assert created_body(create_model()) == {
        "name": "Wallet",
        "currency": {"code": "EUR"},
    }


def test_create_full_body_is_exact():
    request = sdk.AccountCreate(
        name="Wallet ☕ café",
        currency="USD_X",
        type="credit_card",
        initial_balance=Decimal("-1234.50"),
        parent="a-0",
        custom={"note": "n", "weight": Decimal("1.50")},
    )
    assert created_body(request) == {
        "name": "Wallet ☕ café",
        "currency": {"code": "USD_X"},
        "type": "credit_card",
        "initial_balance": Num("-1234.50"),
        "parent": "a-0",
        "extra": {"note": "n", "weight": Num("1.50")},
    }


@pytest.mark.parametrize(
    "value, token",
    [
        (Decimal("0.10"), "0.10"),
        (Decimal("-0.0"), "-0.0"),
        (Decimal("1E+2"), "1E+2"),
        (7, "7"),
        (Decimal("999999999999999.99"), "999999999999999.99"),
        (Decimal("-999999999999999.99"), "-999999999999999.99"),
    ],
)
def test_create_initial_balance_is_an_exact_token(value, token):
    body = created_body(create_model(initial_balance=value))
    assert body["initial_balance"] == Num(token)


@pytest.mark.parametrize("value", WRITABLE_TYPES)
def test_create_accepts_each_writable_type(value):
    assert created_body(create_model(type=value))["type"] == value


@pytest.mark.parametrize("name", ["type", "initial_balance", "parent", "custom"])
def test_create_omits_unset_optional_fields(name):
    body = created_body(create_model(**{name: None}))
    assert body == {"name": "Wallet", "currency": {"code": "EUR"}}


def test_create_accepts_boundary_values():
    body = created_body(create_model(name="n" * 255, currency="AB"))
    assert body["name"] == "n" * 255
    assert created_body(create_model(currency="A" * 10))["currency"] == {
        "code": "A" * 10
    }


INVALID_CREATE = [
    ("name", ""),
    ("name", "  \t"),
    ("name", "n" * 256),
    ("name", 3),
    ("name", None),
    ("currency", "eur"),
    ("currency", "E"),
    ("currency", "A" * 11),
    ("currency", "EU R"),
    ("currency", 1),
    ("currency", None),
    ("type", "savings"),
    ("type", "investment"),
    ("type", "Custom"),
    ("type", ""),
    ("type", 1),
    ("initial_balance", 1.5),
    ("initial_balance", True),
    ("initial_balance", "10"),
    ("initial_balance", Decimal("NaN")),
    ("initial_balance", Decimal("Infinity")),
    ("initial_balance", Decimal("1E+15")),
    ("initial_balance", Decimal("-1E+15")),
    ("parent", ""),
    ("parent", " "),
    ("parent", 1),
    ("custom", {1: 2}),
]


@pytest.mark.parametrize(
    "field, value",
    INVALID_CREATE,
    ids=[f"{f}-{i}" for i, (f, _) in enumerate(INVALID_CREATE)],
)
def test_create_validation_failure_raises_at_construction(field, value):
    with pytest.raises((TypeError, ValueError)):
        create_model(**{field: value})


def test_create_currency_object_is_rejected():
    with pytest.raises(TypeError):
        create_model(currency=sdk.Currency(code="EUR"))


def test_create_deep_copies_custom():
    custom = {"list": [1], "nested": {"k": "v"}}
    request = create_model(custom=custom)
    custom["list"].append(2)
    custom["nested"]["k"] = "changed"
    custom["new"] = True
    assert created_body(request)["extra"] == {
        "list": [Num("1")],
        "nested": {"k": "v"},
    }


# Create: responses


@pytest.mark.parametrize(
    "location, expected",
    [
        ("https://api.toshl.com/accounts/42", "42"),
        ("/accounts/42", "42"),
        ("/accounts/a%2Fb%20c", "a/b c"),
    ],
)
def test_create_id_comes_from_location(location, expected):
    wire = Wire([reply(b"", 201, [("Location", location)])])
    with make(wire) as client:
        result = client.accounts.create(create_model())
    assert isinstance(result, sdk.AccountCreated)
    assert (result.id, result.account) == (expected, None)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("status", [200, 201, 202, 204])
def test_create_any_2xx_is_success(status):
    wire = Wire([reply(b"", status, [("Location", "/accounts/42")])])
    with make(wire) as client:
        assert client.accounts.create(create_model()).id == "42"


def test_create_body_is_parsed_as_account():
    text = model_text(**{**FULL_PARTS, "id": '"42"'})
    wire = Wire([reply(text, 201, [("Location", "/accounts/42")])])
    with make(wire) as client:
        result = client.accounts.create(create_model())
    account = result.account
    assert type(account) is sdk.Account
    assert result.id == account.id == "42"
    # Balances pass through exactly; the SDK never recomputes them.
    assert account.balance == Decimal("3000.25")
    assert str(account.balance) == "3000.25"
    assert str(account.initial_balance) == "1000.50"
    assert account.currency.code == "EUR"
    assert account.extra["recalculated"] is True


def test_create_without_location_takes_id_from_body():
    wire = Wire([reply(json.dumps({"id": "42", "name": "Wallet"}), 201)])
    with make(wire) as client:
        result = client.accounts.create(create_model())
    assert result.id == "42"
    assert result.account.name == "Wallet"


def assert_create_unusable(steps):
    wire = Wire(steps)
    sleeps = []
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            client.accounts.create(create_model())
    error = caught.value
    assert error.status_code == steps[0][0]
    assert error.resource_id is None
    assert not hasattr(error, "entry_id")
    assert_unchained(error)
    assert len(wire.requests) == 1
    assert sleeps == []


HOSTILE = [
    "https://evil.example/accounts/42",
    "http://api.toshl.com/accounts/42",
    "https://api.toshl.com:443/accounts/42",
    "https://user@api.toshl.com/accounts/42",
    "/accounts/42?x=1",
    "/accounts/42/",
    "/accounts/a/b",
    "/accounts/%2E%2E",
    "/account/42",
    "/categories/42",
    "/tags/42",
    "https://api.toshl.com/entries/42",
    "",
]


@pytest.mark.parametrize("location", HOSTILE)
def test_create_hostile_location_is_unusable(location):
    body = json.dumps({"id": "42"})
    assert_create_unusable([reply(body, 201, [("Location", location)])])


def test_create_location_and_body_mismatch_is_unusable():
    body = json.dumps({"id": "43"})
    assert_create_unusable([reply(body, 201, [("Location", "/accounts/42")])])


@pytest.mark.parametrize(
    "content",
    [
        b"not json",
        b'{"id": 42}',
        b'{"id": "42", "balance": "3"}',
        b'{"id": "42", "initial_balance": true}',
        b'{"id": "42", "currency": {"rate": 1}}',
        b'{"id": "42", "status": 1}',
    ],
)
def test_create_unusable_body_is_unusable(content):
    assert_create_unusable([reply(content, 201, [("Location", "/accounts/42")])])


def test_create_without_location_or_body_is_unusable():
    assert_create_unusable([reply(b"", 201)])


def test_create_over_the_free_account_limit_is_permission_denied():
    # The fields page: over the free limit the server answers 403 and
    # discards the new account.
    body = json.dumps({"id": "error.limit", "description": "limit"}).encode()
    sleeps = []
    wire = Wire([reply(body, 403)])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.PermissionDeniedError) as caught:
            client.accounts.create(create_model())
    assert caught.value.status_code == 403
    assert caught.value.error_id == "error.limit"
    assert len(wire.requests) == 1
    assert sleeps == []


def test_created_result_is_frozen():
    wire = Wire([reply(b"", 201, [("Location", "/accounts/42")])])
    with make(wire) as client:
        result = client.accounts.create(create_model())
    for name in ["id", "account"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(result, name, "x")


# Update: wire body


def test_update_sends_every_writable_field_read():
    assert updated_body(full_account()) == FULL_BODY


def test_update_never_sends_read_only_fields():
    body = updated_body(full_account())
    for key in READ_ONLY_KEYS:
        assert key not in body, key
    assert "main_rate" not in body["currency"]
    assert "logo" not in body["connection"]


def test_update_of_a_minimal_read():
    text = json.dumps(
        {"id": AID, "name": "Wallet", "modified": "m-1", "currency": {"code": "EUR"}}
    )
    assert updated_body(read_account(text)) == BASE_BODY


@pytest.mark.parametrize("key", OPTIONAL_KEYS)
def test_update_omits_fields_read_as_null(key):
    body = updated_body(full_account(**{key: "null"}))
    expected = {k: v for k, v in FULL_BODY.items() if k != key}
    assert body == expected


@pytest.mark.parametrize("key", OPTIONAL_KEYS)
def test_update_omits_fields_missing_from_the_read(key):
    parts = {k: v for k, v in FULL_PARTS.items() if k != key}
    body = updated_body(read_account(model_text(**parts)))
    assert body == {k: v for k, v in FULL_BODY.items() if k != key}


@pytest.mark.parametrize(
    "key, text, expected",
    [
        ("type", '"savings"', "savings"),
        ("type", '"investment"', "investment"),
        ("type", '"future_type"', "future_type"),
        ("initial_balance", "1E+2", Num("1E+2")),
        ("initial_balance", "-0.0", Num("-0.0")),
        ("limit", "0.10", Num("0.10")),
        ("parent", '" p "', " p "),
        ("name", json.dumps("n" * 300), "n" * 300),
        ("name", '""', ""),
        ("order", "300", Num("300")),
        ("connection", '"conn-x"', "conn-x"),
    ],
)
def test_update_copies_read_values_verbatim(key, text, expected):
    assert updated_body(full_account(**{key: text}))[key] == expected


@pytest.mark.parametrize("status", ["active", "inactive", "archived", "future"])
def test_update_never_sends_status_and_does_not_refuse_it(status):
    body = updated_body(full_account(status=json.dumps(status)))
    assert body == FULL_BODY


@pytest.mark.parametrize("modified", [" m-1 ", "2026-01-02T10:00:00Z", "ünïcode"])
def test_update_sends_modified_verbatim(modified):
    body = updated_body(base_account(modified=modified))
    assert body["modified"] == modified


@pytest.mark.parametrize("account_id", ["a/b", "a?b#c", "café", " x "])
def test_update_id_is_verbatim_and_one_path_segment(account_id):
    assert updated_body(base_account(id=account_id))["id"] == account_id


def test_update_has_no_query_and_one_request():
    wire = Wire([reply(b"", 204)])
    with make(wire) as client:
        client.accounts.update(build_update(base_account()))
    assert len(wire.requests) == 1
    assert_on_origin(wire.requests[0], "PUT")


def test_update_deep_copies_read_values():
    account = full_account()
    request = build_update(account)
    account.extra["connection"]["name"] = "changed"
    account.extra["extra"]["note"] = "changed"
    account.extra["future"] = "x"
    account.name = "changed"
    wire = Wire([reply(b"", 204)])
    with make(wire) as client:
        client.accounts.update(request)
    assert wire_json(wire.requests[0].content) == FULL_BODY


# Update: changes


@pytest.mark.parametrize(
    "name, value, expected",
    [
        ("name", "Savings", "Savings"),
        ("type", "loan", "loan"),
        ("initial_balance", Decimal("-0.10"), Num("-0.10")),
        ("initial_balance", 0, Num("0")),
        ("parent", "a-9", "a-9"),
    ],
)
def test_update_change_replaces_only_that_field(name, value, expected):
    body = updated_body(full_account(), **{name: value})
    assert body == {**FULL_BODY, name: expected}
    assert "balance" not in body


def test_update_currency_change_sends_only_the_code():
    body = updated_body(full_account(), currency="USD")
    assert body == {**FULL_BODY, "currency": {"code": "USD"}}


def test_update_same_currency_keeps_rate_fixed_and_extra():
    assert updated_body(full_account(), currency="EUR") == FULL_BODY


@pytest.mark.parametrize("name", ["type", "parent"])
def test_update_none_clears_type_or_parent(name):
    body = updated_body(full_account(), **{name: None})
    assert body == {k: v for k, v in FULL_BODY.items() if k != name}


@pytest.mark.parametrize("name", ["name", "currency", "initial_balance"])
def test_update_none_on_required_or_initial_balance_raises_value_error(name):
    with pytest.raises(ValueError):
        build_update(full_account(), **{name: None})


INVALID_CHANGES = [
    ("name", ""),
    ("name", "n" * 256),
    ("name", 1),
    ("currency", "eur"),
    ("currency", sdk.Currency(code="EUR")),
    ("type", "savings"),
    ("type", "investment"),
    ("initial_balance", 2.5),
    ("initial_balance", False),
    ("initial_balance", Decimal("1E+15")),
    ("parent", " "),
]


@pytest.mark.parametrize(
    "name, value",
    INVALID_CHANGES,
    ids=[f"{n}-{i}" for i, (n, _) in enumerate(INVALID_CHANGES)],
)
def test_update_invalid_change_raises_at_construction(name, value):
    with pytest.raises((TypeError, ValueError)):
        build_update(full_account(), **{name: value})


@pytest.mark.parametrize(
    "missing, change, expected",
    [
        ("name", {"name": "New"}, {"name": "New"}),
        ("currency", {"currency": "GBP"}, {"currency": {"code": "GBP"}}),
    ],
)
def test_update_change_supplies_a_missing_required_field(missing, change, expected):
    account = base_account(**{missing: None})
    assert updated_body(account, **change) == {**BASE_BODY, **expected}


UNSUPPORTED = {
    "deleted": {"deleted": True},
    "modified-none": {"modified": None},
    "modified-blank": {"modified": " "},
    "modified-empty": {"modified": ""},
    "no-name": {"name": None},
    "no-currency": {"currency": None},
    "unknown-extra": {"extra": {"future": 1}},
    "unknown-extra-key-among-known": {"extra": {"order": 1, "medium": {}}},
}


@pytest.mark.parametrize("case", list(UNSUPPORTED))
def test_from_account_refuses_unsupported_accounts(case, caplog, capsys, recwarn):
    with pytest.raises(errors.UnsupportedResourceError) as caught:
        build_update(base_account(**UNSUPPORTED[case]))
    assert type(caught.value) is errors.UnsupportedResourceError
    assert_unchained(caught.value)
    assert_quiet(caplog, capsys, recwarn)


def test_from_account_refuses_a_legacy_deleted_read():
    with pytest.raises(errors.UnsupportedResourceError):
        build_update(full_account(deleted="1"))


@pytest.mark.parametrize("case", ["deleted", "modified-none", "unknown-extra"])
def test_from_account_refusal_is_not_lifted_by_changes(case):
    with pytest.raises(errors.UnsupportedResourceError):
        build_update(
            base_account(**UNSUPPORTED[case]),
            name="New",
            currency="USD",
            type="other",
            initial_balance=Decimal("1"),
            parent="a-2",
        )


def test_from_account_accepts_each_allowed_extra_key():
    for key in ALLOWED_EXTRA_KEYS:
        build_update(base_account(extra={key: {} if key != "extra" else {"k": 1}}))


# Update: responses


UPDATED_TEXT = model_text(**FULL_PARTS)


def test_update_returns_the_parsed_account():
    wire = Wire([reply(UPDATED_TEXT, 200)])
    with make(wire) as client:
        result = client.accounts.update(build_update(full_account()))
    assert type(result) is sdk.Account
    assert result.id == AID
    assert str(result.balance) == "3000.25"


@pytest.mark.parametrize("content", [b"", b" \r\n"])
def test_update_empty_body_returns_none(content):
    wire = Wire([reply(content, 200)])
    with make(wire) as client:
        assert client.accounts.update(build_update(base_account())) is None


@pytest.mark.parametrize(
    "content",
    [
        b"not json",
        json.dumps({"id": "a-2"}).encode(),
        json.dumps({"id": AID, "balance": "1"}).encode(),
    ],
)
def test_update_unusable_body_carries_the_account_id(content):
    sleeps = []
    wire = Wire([reply(content, 200)])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            client.accounts.update(build_update(base_account()))
    error = caught.value
    assert error.status_code == 200
    assert error.resource_id == AID
    assert not hasattr(error, "entry_id")
    assert_unchained(error)
    assert len(wire.requests) == 1
    assert sleeps == []


# Delete


def assert_delete_flow(wire, account_id=AID):
    get, delete = wire.requests
    assert_on_origin(get, "GET")
    assert_on_origin(delete, "DELETE")
    assert_account_path(get, account_id)
    assert get.url.raw_path == delete.url.raw_path
    assert delete.content == b""


@pytest.mark.parametrize("status", [200, 204])
def test_delete_pre_reads_then_deletes(status):
    wire = Wire([reply(UPDATED_TEXT), reply(b"", status)])
    with make(wire) as client:
        assert client.accounts.delete(AID, confirm_linked_effects=True) is None
    assert_delete_flow(wire)
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": '"inactive"'},
        {"status": '"archived"'},
        {"recalculated": "false"},
        {"connection": None, "goal": None},
        {"deleted": "0"},
    ],
    ids=["inactive", "archived", "not-recalculated", "plain", "legacy-not-deleted"],
)
def test_delete_proceeds_for_live_accounts(overrides):
    text = model_text(**{**FULL_PARTS, **overrides})
    wire = Wire([reply(text), reply(b"", 204)])
    with make(wire) as client:
        client.accounts.delete(AID, confirm_linked_effects=True)
    assert_delete_flow(wire)


@pytest.mark.parametrize(
    "text",
    [
        json.dumps({"id": AID, "deleted": True}),
        json.dumps({"id": AID, "deleted": 1}),
        model_text(**{**FULL_PARTS, "deleted": "true"}),
    ],
    ids=["tombstone", "legacy", "full"],
)
def test_delete_refuses_a_deleted_pre_read(text):
    sleeps = []
    wire = Wire([reply(text)])
    with make(wire, sleeps) as client:
        with pytest.raises(errors.UnsupportedResourceError) as caught:
            client.accounts.delete(AID, confirm_linked_effects=True)
    assert type(caught.value) is errors.UnsupportedResourceError
    assert_unchained(caught.value)
    assert [request.method for request in wire.requests] == ["GET"]
    assert sleeps == []


@pytest.mark.parametrize("other", ["a-2", " a-1", "A-1"])
def test_delete_pre_read_with_another_id_sends_no_delete(other):
    wire = Wire([reply(json.dumps({"id": other}))])
    with make(wire) as client:
        with pytest.raises(errors.ResponseDecodeError) as caught:
            client.accounts.delete(AID, confirm_linked_effects=True)
    assert not isinstance(caught.value, errors.WriteResponseError)
    assert [request.method for request in wire.requests] == ["GET"]


def test_delete_pre_read_retries_under_policy():
    sleeps = []
    wire = Wire([reply(b"", 503), reply(MINIMAL_READ), reply(b"", 204)])
    with make(wire, sleeps) as client:
        client.accounts.delete(AID, confirm_linked_effects=True)
    assert [request.method for request in wire.requests] == ["GET", "GET", "DELETE"]
    assert sleeps == [JITTER * 0.5]


@pytest.mark.parametrize(
    "step, exception",
    [
        (reply(b'{"id": "error.missing"}', 404), errors.NotFoundError),
        (reply(b"not json"), errors.ResponseDecodeError),
        (reply(b"", 204), errors.ResponseDecodeError),
        (reply(b'{"id": "a-1", "balance": "x"}'), errors.ResponseDecodeError),
    ],
    ids=["404", "not-json", "204", "bad-balance"],
)
def test_delete_pre_read_failure_sends_no_delete(step, exception):
    wire = Wire([step])
    with make(wire) as client:
        with pytest.raises(exception) as caught:
            client.accounts.delete(AID, confirm_linked_effects=True)
    assert type(caught.value) is exception
    assert [request.method for request in wire.requests] == ["GET"]


@pytest.mark.parametrize(
    "status, exception",
    [
        (400, errors.ValidationError),
        (403, errors.PermissionDeniedError),
        (409, errors.ConflictError),
    ],
)
def test_delete_server_refusal_of_last_account_passes_through(status, exception):
    # The docs say the only account cannot be deleted, without a status code.
    # The SDK makes no local check: whatever the server answers is mapped
    # once under M1a and never retried.
    sleeps = []
    body = json.dumps({"id": "error.last", "description": "only account"}).encode()
    wire = Wire([reply(MINIMAL_READ), reply(body, status)])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(exception) as caught:
            client.accounts.delete(AID, confirm_linked_effects=True)
    assert caught.value.error_id == "error.last"
    assert [request.method for request in wire.requests] == ["GET", "DELETE"]
    assert sleeps == []


@pytest.mark.parametrize("account_id", ["a/b", "a?b", "%41", "café"])
def test_delete_id_is_one_path_segment(account_id):
    wire = Wire([reply(json.dumps({"id": account_id})), reply(b"", 204)])
    with make(wire) as client:
        client.accounts.delete(account_id, confirm_linked_effects=True)
    assert_delete_flow(wire, account_id)


# Shared #8 behavior: one representative check each


ERROR_BODY = json.dumps(
    {
        "id": "error.synthetic",
        "description": "synthetic description",
        "fields": [{"field": "modified", "error": "changed"}],
    }
).encode()


@pytest.mark.parametrize("op", OPS)
def test_write_http_error_is_mapped_once_without_sleep(op):
    sleeps = []
    headers = [
        ("Retry-After", "2"),
        ("X-RateLimit-Limit", "100"),
        ("X-RateLimit-Remaining", "7"),
    ]
    wire = Wire(write_steps(op, reply(ERROR_BODY, 503, headers)))
    with patch("time.sleep", side_effect=AssertionError("write slept")) as sleep:
        with make(wire, sleeps, max_retries=5) as client:
            with pytest.raises(errors.ServerError) as caught:
                run_write(client, op)
            assert client.rate_limit == sdk.RateLimit(limit=100, remaining=7)
    error = caught.value
    assert error.status_code == 503
    assert error.error_id == "error.synthetic"
    assert error.retry_after == 2
    assert [r.method for r in write_requests(op, wire)] == [WRITE_METHOD[op]]
    assert sleeps == []
    sleep.assert_not_called()
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("op", OPS)
def test_write_uncertain_outcome_carries_the_account_id(op):
    sleeps = []
    wire = Wire(write_steps(op, httpx.ReadTimeout))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteOutcomeUnknown) as caught:
            run_write(client, op)
    error = caught.value
    assert type(error) is errors.WriteOutcomeUnknown
    assert error.method == WRITE_METHOD[op]
    assert error.resource_id == (None if op == "create" else AID)
    assert not hasattr(error, "entry_id")
    assert error.transport_error is wire.raised[-1]
    assert_unchained(error)
    assert len(write_requests(op, wire)) == 1
    assert sleeps == []


def test_write_not_sent_failure_is_the_m1a_error_once():
    sleeps = []
    wire = Wire([httpx.ConnectError])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.ConnectionError) as caught:
            run_write(client, "update")
    assert not isinstance(caught.value, errors.WriteOutcomeUnknown)
    assert caught.value.transport_error is wire.raised[-1]
    assert_not_chained(caught.value)
    assert len(wire.requests) == 1
    assert sleeps == []


@pytest.mark.parametrize("op", OPS)
def test_closed_client_sends_nothing(op):
    wire = Wire([])
    client = make(wire)
    create = create_model()
    update = build_update(base_account())
    client.close()
    with pytest.raises(RuntimeError):
        if op == "create":
            client.accounts.create(create)
        elif op == "update":
            client.accounts.update(update)
        else:
            client.accounts.delete(AID, confirm_linked_effects=True)
    assert wire.requests == []
    assert wire.closed


# Privacy, logs and output


MARKERS = [
    "name-marker26",
    "id-marker26",
    "mod-marker26",
    "parent-marker26",
    "conn-marker26",
    "custom-key26",
    "custom-val26",
    "loc-marker26",
    "body-marker26",
    "XQZ",
    "31415",
    "27182",
    TOKEN,
    SECRET,
]
MARKED_BODY = json.dumps(
    {
        "id": "id-marker26",
        "name": "name-marker26 body-marker26",
        "modified": "mod-marker26",
        "parent": "parent-marker26",
        "balance": 31415.9,
        "initial_balance": 27182.8,
        "limit": 31415,
        "currency": {"code": "XQZ"},
        "connection": {"id": "conn-marker26"},
        "extra": {"custom-key26": "custom-val26"},
    }
).encode()


def marked_create():
    return sdk.AccountCreate(
        name="name-marker26",
        currency="XQZ",
        initial_balance=Decimal("27182.8"),
        parent="parent-marker26",
        custom={"custom-key26": "custom-val26", "n": Decimal("31415.9")},
    )


def marked_account(**overrides):
    fields = {
        "id": "id-marker26",
        "name": "name-marker26",
        "modified": "mod-marker26",
        "balance": Decimal("31415.9"),
        "initial_balance": Decimal("27182.8"),
        "limit": Decimal("31415"),
        "currency": sdk.Currency(code="XQZ"),
        "extra": {
            "parent": "parent-marker26",
            "connection": {"id": "conn-marker26"},
            "extra": {"custom-key26": "custom-val26"},
        },
    }
    fields.update(overrides)
    return sdk.Account(**fields)


def assert_private(*values):
    rendered = texts(*values)
    for marker in MARKERS:
        assert marker not in rendered, marker


def test_models_results_and_errors_are_private_and_quiet(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    create = marked_create()
    update = build_update(marked_account())
    changed = build_update(
        marked_account(), name="name-marker26 x", parent="parent-marker26 x"
    )
    wire = Wire(
        [
            reply(MARKED_BODY, 201, [("Location", "/accounts/id-marker26")]),
            reply(MARKED_BODY, 200),
            reply(MARKED_BODY),
            reply(b"", 204),
        ]
    )
    with make(wire) as client:
        created = client.accounts.create(create)
        updated = client.accounts.update(update)
        client.accounts.delete("id-marker26", confirm_linked_effects=True)
        assert_private(create, update, changed, created, updated, client.accounts)
    assert created.id == updated.id == "id-marker26"

    hostile = "https://evil.example/accounts/loc-marker26?q=body-marker26"
    failures = []
    for op, steps in [
        ("create", [reply(MARKED_BODY, 400, [("Location", hostile)])]),
        ("create", [reply(b"body-marker26 31415", 201, [("Location", hostile)])]),
        ("update", [reply(MARKED_BODY.replace(b"id-marker26", b"loc-marker26"))]),
        ("update", [httpx.RemoteProtocolError]),
        ("delete", [reply(MARKED_BODY), httpx.WriteError]),
        ("delete", [reply(b'{"id": "id-marker26", "deleted": true}')]),
        ("delete", [reply(MARKED_BODY), reply(MARKED_BODY, 409)]),
    ]:
        wire = Wire(steps)
        with make(wire) as client:
            try:
                if op == "create":
                    client.accounts.create(marked_create())
                elif op == "update":
                    client.accounts.update(build_update(marked_account()))
                else:
                    client.accounts.delete("id-marker26", confirm_linked_effects=True)
            except errors.ToshlError as error:
                failures.append(error)
            else:  # pragma: no cover
                pytest.fail("expected a write failure")
    for overrides in [{"extra": {"future": "custom-val26"}}, {"deleted": True}]:
        with pytest.raises(errors.UnsupportedResourceError) as caught:
            build_update(marked_account(**overrides))
        failures.append(caught.value)
    for kwargs in [{"name": ""}, {"currency": "xqz"}, {"initial_balance": 31415.9}]:
        with pytest.raises((TypeError, ValueError)) as caught:
            sdk.AccountCreate(**{"name": "name-marker26", "currency": "XQZ", **kwargs})
        failures.append(caught.value)
    assert len(failures) == 12
    for error in failures:
        assert_private(error, *error.args)
    assert_quiet(caplog, capsys, recwarn)
