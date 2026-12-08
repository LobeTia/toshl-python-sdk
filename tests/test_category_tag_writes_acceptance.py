"""Issue #25: category and tag create, update and delete.

Synthetic data only: recorded mock transports, injected retry policies, no
network, sleeps or wall clock. Request bodies are parsed from the exact raw
bytes, with every JSON number kept as its literal token. New SDK names are
looked up at run time, so the file collects against an SDK without them.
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
from unittest.mock import patch

import httpx
import pytest

import toshl_sdk as sdk
from toshl_sdk import errors

TOKEN = "synthetic-private-token-issue25"
SECRET = "synthetic-private-marker-issue25"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ACCEPT = "application/vnd.toshl+json; version=1, application/json"
DEFAULT_TIMEOUT = {"connect": 5, "pool": 5, "read": 30, "write": 30}
CLOCK = 1_700_000_000.0
JITTER = 0.5
RESOURCES = ["categories", "tags"]
OPS = ["create", "update", "delete"]
RES_OPS = [(res, op) for res in RESOURCES for op in OPS]
RES_OP_IDS = [f"{res}-{op}" for res, op in RES_OPS]
WRITE_METHOD = {"create": "POST", "update": "PUT", "delete": "DELETE"}
RID = {"categories": "c-1", "tags": "t-1"}
OTHER = {"categories": "tags", "tags": "categories"}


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
    """Response body whose read fails with a transport error."""

    def __init__(self, exc_type):
        super().__init__(b"")
        self.exc_type = exc_type

    def __iter__(self):
        raise self.exc_type(SECRET)
        yield b""  # pragma: no cover


class Wire(httpx.MockTransport):
    """Answers scripted steps in order and records every request it receives.

    A step is ``(status, content, headers)``, an exception class to raise (the
    raised instance is kept in ``raised``) or ``("body-fails", exc_type[,
    status])`` for a response whose body read fails.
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
    # No query string at all.
    assert request.url.query == b""
    assert b"?" not in request.url.raw_path


def assert_resource_path(request, res, resource_id):
    raw = request.url.raw_path
    prefix = f"/{res}/".encode()
    assert raw.startswith(prefix)
    segment = raw[len(prefix) :]
    assert segment and b"/" not in segment
    assert unquote(segment.decode("ascii")) == resource_id


def assert_json_request(request, method, timeout=None):
    assert_on_origin(request, method, timeout)
    assert request.headers["content-type"] == "application/json"
    return wire_json(request.content)


def assert_no_top_level_nulls(body):
    for key, value in body.items():
        assert value is not None, key


# Request and model builders. Every new SDK name is looked up at call time.


def model_type(res):
    return sdk.Category if res == "categories" else sdk.Tag


def update_type(res):
    return sdk.CategoryUpdate if res == "categories" else sdk.TagUpdate


def created_type(res):
    return sdk.CategoryCreated if res == "categories" else sdk.TagCreated


def created_model(res, result):
    return result.category if res == "categories" else result.tag


def from_name(res):
    return "from_category" if res == "categories" else "from_tag"


CREATE_REQUIRED = {"name": "Food", "type": "expense"}
CREATE_BODY = {"name": "Food", "type": "expense"}


def create_model(res, **overrides):
    fields = {**CREATE_REQUIRED, **overrides}
    if res == "categories":
        return sdk.CategoryCreate(**fields)
    return sdk.TagCreate(**fields)


def build_update(res, model, **changes):
    if res == "categories":
        return sdk.CategoryUpdate.from_category(model, **changes)
    return sdk.TagUpdate.from_tag(model, **changes)


def base_model(res, **overrides):
    fields = {"id": RID[res], "name": "Food", "modified": "m-1", "type": "expense"}
    fields.update(overrides)
    return model_type(res)(**fields)


def base_body(res):
    return {"id": RID[res], "modified": "m-1", "name": "Food", "type": "expense"}


def update_model(res, **changes):
    return build_update(res, base_model(res), **changes)


def resource(client, res):
    return getattr(client, res)


# Read fixtures: raw JSON texts so that every number keeps its token.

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
MODIFIED = "2026-01-02 10:00:00.123456"
FULL_PARTS = {
    "categories": {
        "id": '"c-1"',
        "name": '"Food \\u2615 caf\\u00e9"',
        "name_override": "true",
        "modified": json.dumps(MODIFIED),
        "type": '"expense"',
        "deleted": "false",
        "counts": (
            '{"entries": 3, "income_entries": 0, "expense_entries": 3,'
            ' "tags_used_with_category": 1, "tags": 2, "budgets": 1}'
        ),
        "extra": EXTRA_TEXT,
    },
    "tags": {
        "id": '"t-1"',
        "name": '"Lunch \\u2615"',
        "name_override": "false",
        "modified": json.dumps(MODIFIED),
        "type": '"income"',
        "category": '"cat-1"',
        "deleted": "0",
        "count": "3",
        "meta_tag": "false",
        "counts": '{"entries": 3, "budgets": 0}',
        "extra": EXTRA_TEXT,
    },
}
FULL_EXPECTED = {
    "categories": {
        "id": "c-1",
        "modified": MODIFIED,
        "name": "Food ☕ café",
        "type": "expense",
        "name_override": True,
        "extra": EXTRA_EXPECTED,
    },
    "tags": {
        "id": "t-1",
        "modified": MODIFIED,
        "name": "Lunch ☕",
        "type": "income",
        "category": "cat-1",
        "name_override": False,
        "extra": EXTRA_EXPECTED,
    },
}
REQUIRED_KEYS = ["id", "modified", "name", "type"]
OPTIONAL_KEYS = {
    "categories": ["name_override", "extra"],
    "tags": ["category", "name_override", "extra"],
}
READ_ONLY_KEYS = {
    "categories": ["deleted", "counts"],
    "tags": ["deleted", "counts", "count", "meta_tag"],
}
RES_OPTIONAL = [(res, key) for res in RESOURCES for key in OPTIONAL_KEYS[res]]
RES_READ_ONLY = [(res, key) for res in RESOURCES for key in READ_ONLY_KEYS[res]]


def required_parts(res, **overrides):
    parts = {key: FULL_PARTS[res][key] for key in REQUIRED_KEYS}
    parts.update(overrides)
    return parts


def required_expected(res):
    return {key: FULL_EXPECTED[res][key] for key in REQUIRED_KEYS}


def model_text(**parts):
    """Resource JSON text from raw value texts; a None part leaves the key out."""
    return "{" + ", ".join(f'"{k}": {v}' for k, v in parts.items() if v) + "}"


def read_model(res, text):
    """Parse a record through the public #3 get, as an application would."""
    resource_id = json.loads(text)["id"]
    wire = Wire([reply(text)])
    with make(wire) as client:
        return resource(client, res).get(resource_id)


def full_model(res):
    return read_model(res, model_text(**FULL_PARTS[res]))


def updated_body(res, model, **changes):
    """PUT body sent for ``from_*(model, **changes)`` (204 reply)."""
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        result = resource(client, res).update(build_update(res, model, **changes))
    assert result is None
    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert_resource_path(request, res, model.id)
    body = assert_json_request(request, "PUT")
    assert_no_top_level_nulls(body)
    return body


def created_body(res, request_model):
    """POST body sent for a create model (201 with a Location reply)."""
    wire = Wire([reply(status=201, headers=[("Location", f"/{res}/new-1")])])
    with make(wire) as client:
        result = resource(client, res).create(request_model)
    assert result.id == "new-1"
    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert request.url.raw_path == f"/{res}".encode()
    body = assert_json_request(request, "POST")
    assert_no_top_level_nulls(body)
    return body


MINIMAL_READ = {
    "categories": '{"id": "c-1", "type": "expense"}',
    "tags": '{"id": "t-1", "type": "expense"}',
}


def write_steps(res, op, *steps):
    """Delete pre-reads the record first; the other writes send one request."""
    if op == "delete":
        return [reply(MINIMAL_READ[res]), *steps]
    return list(steps)


def run_write(client, res, op):
    if op == "create":
        return resource(client, res).create(create_model(res))
    if op == "update":
        return resource(client, res).update(update_model(res))
    return resource(client, res).delete(RID[res], confirm_linked_effects=True)


def write_requests(op, wire):
    """The write requests, checking the pre-read count per operation."""
    gets = [request for request in wire.requests if request.method == "GET"]
    assert len(gets) == (1 if op == "delete" else 0)
    return [request for request in wire.requests if request.method != "GET"]


# Public API shape

NEW_MODELS = [
    "CategoryCreate",
    "CategoryUpdate",
    "CategoryCreated",
    "TagCreate",
    "TagUpdate",
    "TagCreated",
]


def test_new_names_are_exported():
    for name in NEW_MODELS:
        assert isinstance(getattr(sdk, name), type), name
    assert issubclass(errors.UnsupportedResourceError, errors.ToshlError)
    assert not issubclass(errors.UnsupportedResourceError, errors.HTTPError)
    assert not issubclass(errors.UnsupportedResourceError, errors.ResponseDecodeError)


CREATE_SIGNATURES = [
    ("CategoryCreate", {"name", "type", "custom"}),
    ("TagCreate", {"name", "type", "category", "custom"}),
]


@pytest.mark.parametrize("name, fields", CREATE_SIGNATURES)
def test_create_model_signature_is_keyword_only(name, fields):
    parameters = inspect.signature(getattr(sdk, name)).parameters
    assert set(parameters) == fields
    for field, parameter in parameters.items():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, field
        if field in ("name", "type"):
            assert parameter.default is inspect.Parameter.empty, field
        else:
            assert parameter.default is None, field


@pytest.mark.parametrize("res", RESOURCES)
def test_create_model_rejects_positional_and_missing_arguments(res):
    model = sdk.CategoryCreate if res == "categories" else sdk.TagCreate
    with pytest.raises(TypeError):
        model("Food", "expense")
    for name in CREATE_REQUIRED:
        kwargs = {key: value for key, value in CREATE_REQUIRED.items() if key != name}
        with pytest.raises(TypeError):
            model(**kwargs)


NO_SUCH_CREATE_FIELD = {
    "categories": ["category", "extra"],
    "tags": ["meta_tag", "extra"],
}


@pytest.mark.parametrize(
    "res, name",
    [(res, name) for res in RESOURCES for name in NO_SUCH_CREATE_FIELD[res]],
)
def test_create_model_has_no_such_field(res, name):
    with pytest.raises(TypeError):
        create_model(res, **{name: "x"})


def test_category_create_exposes_and_freezes_fields():
    request = sdk.CategoryCreate(name="Food", type="income", custom={"k": 1})
    assert (request.name, request.type) == ("Food", "income")
    assert dict(request.custom) == {"k": 1}
    for name in ["name", "type", "custom", "new_attribute"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(request, name, "x")
    with pytest.raises((AttributeError, TypeError)):
        del request.name
    assert request.name == "Food"


def test_tag_create_exposes_and_freezes_fields():
    request = sdk.TagCreate(name="Lunch", type="expense", category="c-1", custom={})
    assert (request.name, request.type, request.category) == (
        "Lunch",
        "expense",
        "c-1",
    )
    assert dict(request.custom) == {}
    for name in ["name", "type", "category", "custom", "new_attribute"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(request, name, "x")
    assert request.category == "c-1"


@pytest.mark.parametrize("res", RESOURCES)
def test_create_model_optional_fields_default_to_none(res):
    request = create_model(res)
    assert request.custom is None
    if res == "tags":
        assert request.category is None


@pytest.mark.parametrize("res", RESOURCES)
def test_update_model_cannot_be_constructed_directly(res):
    cls = update_type(res)
    for args, kwargs in [
        ((), {}),
        ((base_model(res),), {}),
        ((), {"category": base_model(res)}),
        ((), {"tag": base_model(res)}),
        ((), {"id": RID[res], "modified": "m-1", "name": "n", "type": "expense"}),
    ]:
        with pytest.raises(TypeError):
            cls(*args, **kwargs)


FROM_CHANGES = {
    "categories": {"name", "type"},
    "tags": {"name", "type", "category"},
}


@pytest.mark.parametrize("res", RESOURCES)
def test_from_signature(res):
    method = getattr(update_type(res), from_name(res))
    parameters = list(inspect.signature(method).parameters.values())
    first, rest = parameters[0], parameters[1:]
    assert first.kind in (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    )
    assert {parameter.name for parameter in rest} == FROM_CHANGES[res]
    for parameter in rest:
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, parameter.name


NO_SUCH_CHANGE = {
    "categories": ["custom", "name_override"],
    "tags": ["custom", "name_override"],
}


@pytest.mark.parametrize(
    "res, name", [(res, name) for res in RESOURCES for name in NO_SUCH_CHANGE[res]]
)
def test_from_takes_no_other_change(res, name):
    with pytest.raises(TypeError):
        build_update(res, base_model(res), **{name: "x"})


@pytest.mark.parametrize("res", RESOURCES)
def test_from_changes_are_keyword_only(res):
    method = getattr(update_type(res), from_name(res))
    with pytest.raises(TypeError):
        method(base_model(res), "New name")


@pytest.mark.parametrize("res", RESOURCES)
def test_update_model_is_frozen(res):
    request = update_model(res)
    for name in ["id", "modified", "name", "type", "new_attribute"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(request, name, "x")
    assert updated_body(res, base_model(res)) == base_body(res)


@pytest.mark.parametrize("res", RESOURCES)
def test_write_methods_reject_wrong_request_types_without_request(res):
    other = OTHER[res]
    wire = Wire([])
    with make(wire) as client:
        for bad in [
            None,
            {"name": "Food", "type": "expense"},
            create_model(other),
            update_model(res),
            base_model(res),
        ]:
            with pytest.raises(TypeError):
                resource(client, res).create(bad)
        for bad in [
            None,
            {"id": RID[res]},
            base_model(res),
            create_model(res),
            update_model(other),
        ]:
            with pytest.raises(TypeError):
                resource(client, res).update(bad)
    assert wire.requests == []


@pytest.mark.parametrize("res", RESOURCES)
def test_delete_signature_requires_keyword_confirmation(res):
    wire = Wire([])
    with make(wire) as client:
        parameters = inspect.signature(resource(client, res).delete).parameters
    assert list(parameters) == ["id", "confirm_linked_effects"]
    confirm = parameters["confirm_linked_effects"]
    assert confirm.kind is inspect.Parameter.KEYWORD_ONLY
    assert confirm.default is inspect.Parameter.empty


@pytest.mark.parametrize("res", RESOURCES)
def test_delete_without_confirmation_raises_type_error(res):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            resource(client, res).delete(RID[res])
        with pytest.raises(TypeError):
            resource(client, res).delete(RID[res], True)
    assert wire.requests == []


NOT_TRUE = [False, None, 1, 0, 1.0, "True"]


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("value", NOT_TRUE, ids=[repr(v) for v in NOT_TRUE])
def test_delete_confirmation_other_than_true_raises_value_error(res, value):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(ValueError):
            resource(client, res).delete(RID[res], confirm_linked_effects=value)
    assert wire.requests == []


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize(
    "bad, exception",
    [
        (None, TypeError),
        (1, TypeError),
        (b"c-1", TypeError),
        ("", ValueError),
        ("   ", ValueError),
        ("\t\n", ValueError),
        (".", ValueError),
        ("..", ValueError),
    ],
)
def test_delete_rejects_invalid_ids_without_request(res, bad, exception):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(exception):
            resource(client, res).delete(bad, confirm_linked_effects=True)
    assert wire.requests == []


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("bad", ["", "   ", ".", ".."])
def test_update_rejects_invalid_ids_without_request(res, bad):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(ValueError):
            resource(client, res).update(build_update(res, base_model(res, id=bad)))
    assert wire.requests == []


# Create: wire body


@pytest.mark.parametrize("res", RESOURCES)
def test_create_minimal_body_is_exact(res):
    assert created_body(res, create_model(res)) == CREATE_BODY


def test_category_create_full_body_is_exact():
    request = sdk.CategoryCreate(
        name="Food ☕ café",
        type="income",
        custom={"note": "n", "weight": Decimal("1.50")},
    )
    assert created_body("categories", request) == {
        "name": "Food ☕ café",
        "type": "income",
        "extra": {"note": "n", "weight": Num("1.50")},
    }


def test_tag_create_full_body_is_exact():
    request = sdk.TagCreate(
        name="Lunch ☕",
        type="income",
        category="cat-1",
        custom={"note": "n", "weight": Decimal("1.50")},
    )
    assert created_body("tags", request) == {
        "name": "Lunch ☕",
        "type": "income",
        "category": "cat-1",
        "extra": {"note": "n", "weight": Num("1.50")},
    }


SET_OPTIONAL = [
    ("categories", "custom", {"k": "v"}, "extra", {"k": "v"}),
    ("categories", "custom", {}, "extra", {}),
    ("tags", "custom", {"k": "v"}, "extra", {"k": "v"}),
    ("tags", "custom", {}, "extra", {}),
    ("tags", "category", "cat-1", "category", "cat-1"),
    ("tags", "category", "c/1?#", "category", "c/1?#"),
    ("tags", "category", " cat é ", "category", " cat é "),
]


@pytest.mark.parametrize(
    "res, field", [("categories", "custom"), ("tags", "custom"), ("tags", "category")]
)
def test_create_omits_unset_optional_fields(res, field):
    body = created_body(res, create_model(res, **{field: None}))
    assert body == CREATE_BODY


VALID_CREATE = [
    ("name", "a", "a"),
    ("name", "x" * 255, "x" * 255),
    ("name", "é" * 255, "é" * 255),
    ("name", "☕" * 255, "☕" * 255),
    ("name", "  padded  ", "  padded  "),
    ("name", "Food, drinks & more / 100%", "Food, drinks & more / 100%"),
    ("type", "expense", "expense"),
    ("type", "income", "income"),
]


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize(
    "field, value, expected",
    VALID_CREATE,
    ids=[str(i) for i in range(len(VALID_CREATE))],
)
def test_create_accepts_boundary_values(res, field, value, expected):
    body = created_body(res, create_model(res, **{field: value}))
    assert body == {**CREATE_BODY, field: expected}


@pytest.mark.parametrize("res", ["categories"])
def test_create_custom_tree_is_written_verbatim(res):
    custom = {
        "a": Decimal("2.50"),
        "b": [Decimal("-0.0"), {"c": Decimal("1E+2")}, 3, "s", True, None],
        "d": None,
        "e": False,
        "f": {"g": {"h": [Decimal("0.000001"), -7]}},
        "": "empty key",
        "é": "☕",
    }
    wire = Wire([reply(status=201, headers=[("Location", f"/{res}/n")])])
    with make(wire) as client:
        resource(client, res).create(create_model(res, custom=custom))
    content = wire.requests[0].content
    for token in [b"2.50", b"-0.0", b"1E+2", b"0.000001"]:
        assert token in content
    assert wire_json(content) == {
        **CREATE_BODY,
        "extra": {
            "a": Num("2.50"),
            "b": [Num("-0.0"), {"c": Num("1E+2")}, Num("3"), "s", True, None],
            "d": None,
            "e": False,
            "f": {"g": {"h": [Num("0.000001"), Num("-7")]}},
            "": "empty key",
            "é": "☕",
        },
    }


@pytest.mark.parametrize("res", ["categories"])
def test_create_body_is_utf8_json_with_headers(res):
    wire = Wire([reply(status=201, headers=[("Location", f"/{res}/n")])])
    with make(wire) as client:
        resource(client, res).create(create_model(res, name="日本 ☕"))
    request = wire.requests[0]
    assert request.headers["content-type"] == "application/json"
    assert int(request.headers["content-length"]) == len(request.content)
    assert wire_json(request.content) == {**CREATE_BODY, "name": "日本 ☕"}


@pytest.mark.parametrize("res", ["categories"])
def test_create_respects_explicit_timeout(res):
    wire = Wire([reply(status=201, headers=[("Location", f"/{res}/n")])])
    with make(wire, timeout=7) as client:
        resource(client, res).create(create_model(res))
    timeout = {"connect": 7, "pool": 7, "read": 7, "write": 7}
    assert_json_request(wire.requests[0], "POST", timeout=timeout)


@pytest.mark.parametrize("res", ["categories"])
def test_create_deep_copies_custom(res):
    custom = {"a": {"b": [Decimal("1.5")]}, "c": "d"}
    request = create_model(res, custom=custom)
    custom["a"]["b"].append(Decimal("9"))
    custom["a"]["new"] = True
    custom["late"] = 1
    body = created_body(res, request)
    assert body == {**CREATE_BODY, "extra": {"a": {"b": [Num("1.5")]}, "c": "d"}}


# Create: validation, nothing sent


INVALID_NAMES = [None, "", " ", "é" * 256, 1]
INVALID_TYPES = [None, "", "Expense", " expense", "system", 1, True]

INVALID_CATEGORIES = ["", " ", 1, True]
INVALID_CREATE = [
    *[(res, "name", value) for res in RESOURCES for value in INVALID_NAMES],
    *[(res, "type", value) for res in RESOURCES for value in INVALID_TYPES],
    *[("tags", "category", value) for value in INVALID_CATEGORIES],
]


@pytest.mark.parametrize(
    "res, field, value",
    INVALID_CREATE,
    ids=[f"{r}-{f}-{i}" for i, (r, f, _) in enumerate(INVALID_CREATE)],
)
def test_create_validation_failure_sends_nothing(res, field, value):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises((TypeError, ValueError)):
            resource(client, res).create(create_model(res, **{field: value}))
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


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize("custom", INVALID_CUSTOM, ids=range(len(INVALID_CUSTOM)))
def test_create_custom_outside_the_tree_raises_type_error(res, custom):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(TypeError):
            resource(client, res).create(create_model(res, custom=custom))
    assert wire.requests == []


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
    {"a": Decimal("sNaN")},
    {"a": Decimal("Infinity")},
    {"a": Decimal("-Infinity")},
    {"a": {"b": [Decimal("Infinity")]}},
]


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize(
    "custom",
    [cycle_dict, cycle_list, *[lambda c=c: c for c in NON_FINITE_CUSTOM]],
    ids=["cycle-dict", "cycle-list", *map(str, range(len(NON_FINITE_CUSTOM)))],
)
def test_create_custom_cycles_and_non_finite_raise_value_error(res, custom):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises(ValueError):
            resource(client, res).create(create_model(res, custom=custom()))
    assert wire.requests == []


def test_validation_messages_are_fixed_text(caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    markers = ["secretmark", "markercat", "27182"]
    messages = []
    for res in RESOURCES:
        for case in [
            {"name": "secretmark" * 30},
            {"name": " ", "type": "secretmark"},
            {"type": "secretmark"},
            {"custom": {"secretmark": 27182.818}},
        ]:
            with pytest.raises((TypeError, ValueError)) as caught:
                create_model(res, **case)
            messages.append(texts(caught.value))
        for change in [
            {"name": "secretmark" * 30},
            {"type": "secretmark"},
            {"name": None},
        ]:
            with pytest.raises((TypeError, ValueError)) as caught:
                build_update(res, base_model(res, name="secretmark"), **change)
            messages.append(texts(caught.value))
    for case in [{"category": " "}, {"category": 27182}]:
        with pytest.raises((TypeError, ValueError)) as caught:
            create_model("tags", name="secretmark", **case)
        messages.append(texts(caught.value))
    tag = base_model("tags", category="markercat")
    with pytest.raises((TypeError, ValueError)) as caught:
        build_update("tags", tag, category="")
    messages.append(texts(caught.value))
    rendered = "".join(messages)
    for marker in markers:
        assert marker not in rendered
    assert_quiet(caplog, capsys, recwarn)


# Create: responses


def valid_locations(res):
    return [
        (f"https://api.toshl.com/{res}/42", "42"),
        (f"/{res}/42", "42"),
        (f"/{res}/a%2Fb", "a/b"),
        (f"/{res}/caf%C3%A9", "café"),
        (f"/{res}/a+b", "a+b"),
        (f"/{res}/a%2Bb", "a+b"),
        (f"/{res}/%3F%23", "?#"),
        (f"/{res}/x%25y", "x%y"),
        (f"https://api.toshl.com/{res}/a%20b", "a b"),
    ]


VALID_LOCATIONS = [
    (res, location, expected)
    for res in RESOURCES
    for location, expected in valid_locations(res)
]


@pytest.mark.parametrize("res, location, expected", VALID_LOCATIONS)
def test_create_id_comes_from_location(res, location, expected):
    wire = Wire([reply(status=201, headers=[("Location", location)])])
    with make(wire) as client:
        result = resource(client, res).create(create_model(res))
    assert type(result) is created_type(res)
    assert result.id == expected
    assert created_model(res, result) is None
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize("status", [200, 201, 202, 203, 204, 299])
def test_create_any_2xx_is_success(res, status):
    wire = Wire([reply(status=status, headers=[("Location", f"/{res}/42")])])
    with make(wire) as client:
        result = resource(client, res).create(create_model(res))
    assert (result.id, created_model(res, result)) == ("42", None)
    assert len(wire.requests) == 1


CREATED_TEXT = {
    "categories": (
        '{"id": "42", "name": "Food", "type": "expense", "modified": "m-2",'
        ' "name_override": false, "counts": {"entries": 1}, "unknown": 1.50}'
    ),
    "tags": (
        '{"id": "42", "name": "Food", "type": "expense", "modified": "m-2",'
        ' "category": "cat-1", "meta_tag": false, "count": 0, "unknown": 1.50}'
    ),
}
CREATED_EXTRA = {
    "categories": {
        "name_override": False,
        "counts": {"entries": 1},
        "unknown": Decimal("1.50"),
    },
    "tags": {"meta_tag": False, "count": 0, "unknown": Decimal("1.50")},
}


def assert_created_record(res, model, resource_id="42"):
    assert type(model) is model_type(res)
    assert model.id == resource_id
    assert (model.name, model.type, model.modified) == ("Food", "expense", "m-2")
    assert model.extra == CREATED_EXTRA[res]
    if res == "tags":
        assert model.category == "cat-1"


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("status", [200, 201, 202])
def test_create_body_is_parsed_as_model(res, status):
    wire = Wire([reply(CREATED_TEXT[res], status, [("Location", f"/{res}/42")])])
    with make(wire) as client:
        result = resource(client, res).create(create_model(res))
    assert result.id == "42"
    assert_created_record(res, created_model(res, result))
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("res", RESOURCES)
def test_create_without_location_takes_id_from_body(res):
    wire = Wire([reply(CREATED_TEXT[res], 201)])
    with make(wire) as client:
        result = resource(client, res).create(create_model(res))
    assert result.id == "42"
    assert_created_record(res, created_model(res, result))


@pytest.mark.parametrize("res", RESOURCES)
def test_create_location_and_body_ids_match_after_decoding(res):
    text = CREATED_TEXT[res].replace('"id": "42"', '"id": "a/b c"')
    wire = Wire([reply(text, 201, [("Location", f"/{res}/a%2Fb%20c")])])
    with make(wire) as client:
        result = resource(client, res).create(create_model(res))
    assert result.id == "a/b c"
    assert_created_record(res, created_model(res, result), "a/b c")


def unusable_create(res, steps):
    sleeps = []
    wire = Wire(steps)
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            resource(client, res).create(create_model(res))
    assert sleeps == []
    error = caught.value
    assert type(error) is errors.WriteResponseError
    assert isinstance(error, errors.ResponseDecodeError)
    assert error.status_code == steps[0][0]
    # The id is never verified here: both attributes are None.
    assert error.resource_id is None
    assert error.entry_id is None
    assert_unchained(error)
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)
    return error


def hostile_locations(res):
    other = OTHER[res]
    return [
        f"https://evil.example/{res}/42",
        f"http://api.toshl.com/{res}/42",
        f"ftp://api.toshl.com/{res}/42",
        f"https://api.toshl.com:443/{res}/42",
        f"https://api.toshl.com:8443/{res}/42",
        f"https://user@api.toshl.com/{res}/42",
        f"https://user:pw@api.toshl.com/{res}/42",
        f"https://api.toshl.com/{res}/42?x=1",
        f"/{res}/42?confirm=1",
        f"/{res}/42#frag",
        f"https://api.toshl.com.evil.example/{res}/42",
        f"https://api.toshl.com./{res}/42",
        f"//evil.example/{res}/42",
        f"{res}/42",
        f"/{res}/",
        f"/{res}",
        f"/{res}/42/",
        f"/{res}/a/b",
        f"/{res}//42",
        f"/v1/{res}/42",
        f"/{res.capitalize()}/42",
        f"/{res}/%2E%2E",
        f"/{res}/%2E",
        f"/{res}/..",
        f"/{res}/%20",
        f"/{res}/%09%20",
        # Locations naming another resource.
        f"/{other}/42",
        f"https://api.toshl.com/{other}/42",
        "/entries/42",
        "https://api.toshl.com/entries/42",
        "/accounts/42",
        f"/{res[:-1]}/42",
        "https://api.toshl.com/",
        "",
    ]


HOSTILE = [("categories", location) for location in hostile_locations("categories")] + [
    ("tags", location) for location in ["/categories/42", "/entries/42", "/tag/42", ""]
]


@pytest.mark.parametrize(
    "res, location",
    [
        ("categories", "/tags/42"),
        ("tags", "/categories/42"),
        ("categories", ""),
        ("tags", ""),
    ],
)
def test_create_hostile_location_without_body_is_unusable(res, location):
    unusable_create(res, [reply(b"", 201, [("Location", location)])])


@pytest.mark.parametrize("res, location", HOSTILE)
def test_create_hostile_location_with_usable_body_is_unusable(res, location):
    unusable_create(res, [reply(CREATED_TEXT[res], 201, [("Location", location)])])


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize("content", [b" ", b"\r\n", b" \t\r\n "])
def test_create_whitespace_body_counts_as_empty(res, content):
    wire = Wire([reply(content, 201, [("Location", f"/{res}/42")])])
    with make(wire) as client:
        result = resource(client, res).create(create_model(res))
    assert (result.id, created_model(res, result)) == ("42", None)


@pytest.mark.parametrize("res", RESOURCES)
def test_create_whitespace_body_without_location_is_unusable(res):
    unusable_create(res, [reply(b"  \n", 201)])


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize("status", [201])
def test_create_without_location_or_body_is_unusable(res, status):
    unusable_create(res, [reply(b"", status)])


@pytest.mark.parametrize("res", RESOURCES)
def test_create_location_and_body_mismatch_is_unusable(res):
    text = CREATED_TEXT[res].replace('"id": "42"', '"id": "43"')
    unusable_create(res, [reply(text, 201, [("Location", f"/{res}/42")])])


@pytest.mark.parametrize("res", RESOURCES)
def test_create_location_mismatch_is_not_percent_insensitive(res):
    text = CREATED_TEXT[res].replace('"id": "42"', '"id": "a%2Fb"')
    unusable_create(res, [reply(text, 201, [("Location", f"/{res}/a%2Fb")])])


UNUSABLE_BODIES = [
    b"not json",
    b"[]",
    b'[{"id": "42"}]',
    b'"42"',
    b"null",
    b"42",
    b'{"name": "Food"}',
    b'{"id": 42}',
    b'{"id": "42", "name": 5}',
    b'{"id": "42", "type": 1}',
    b'{"id": "42", "modified": false}',
    b'{"id": "42", "deleted": 0.5}',
    b'{"id": "42", "deleted": "false"}',
    b'{"id": "42"',
    b"\xff\xfe",
]
TAG_UNUSABLE_BODIES = [b'{"id": "42", "category": 1}', b'{"id": "42", "category": []}']
RES_UNUSABLE = [
    *[("categories", content) for content in UNUSABLE_BODIES],
    ("tags", b"not json"),
    *[("tags", content) for content in TAG_UNUSABLE_BODIES],
]
RES_UNUSABLE_IDS = [f"{res}-{i}" for i, (res, _) in enumerate(RES_UNUSABLE)]


@pytest.mark.parametrize("res, content", RES_UNUSABLE, ids=RES_UNUSABLE_IDS)
def test_create_unusable_body_with_location(res, content):
    unusable_create(res, [reply(content, 201, [("Location", f"/{res}/42")])])


@pytest.mark.parametrize(
    "res, content", [("categories", b"not json"), ("tags", b"not json")]
)
def test_create_unusable_body_without_location(res, content):
    unusable_create(res, [reply(content, 201)])


@pytest.mark.parametrize("res", RESOURCES)
def test_create_never_follows_location(res):
    for location in [
        f"https://evil.example/{res}/42",
        f"https://api.toshl.com/{res}/42",
        f"/{OTHER[res]}/42",
    ]:
        wire = Wire([reply(CREATED_TEXT[res], 201, [("Location", location)])])
        with make(wire) as client:
            try:
                resource(client, res).create(create_model(res))
            except errors.WriteResponseError:
                pass
        assert len(wire.requests) == 1
        assert wire.requests[0].method == "POST"
        assert wire.requests[0].url.host == "api.toshl.com"


@pytest.mark.parametrize("res", RESOURCES)
def test_created_result_is_frozen(res):
    wire = Wire([reply(CREATED_TEXT[res], 201, [("Location", f"/{res}/42")])])
    with make(wire) as client:
        result = resource(client, res).create(create_model(res))
    attribute = "category" if res == "categories" else "tag"
    for name in ["id", attribute, "new_attribute"]:
        with pytest.raises((AttributeError, TypeError)):
            setattr(result, name, "x")
    assert result.id == "42"


# Update: wire body


@pytest.mark.parametrize("res", RESOURCES)
def test_update_sends_every_writable_field_read(res):
    assert updated_body(res, full_model(res)) == FULL_EXPECTED[res]


@pytest.mark.parametrize("res", RESOURCES)
def test_update_of_a_constructed_model(res):
    extra = {
        "name_override": True,
        "extra": {"k": Decimal("1.0"), "n": None},
        "counts": {"entries": 1},
    }
    if res == "tags":
        extra.update(count=4, meta_tag=False)
        model = base_model(res, category="cat-1", deleted=False, extra=extra)
    else:
        model = base_model(res, deleted=False, extra=extra)
    expected = {
        **base_body(res),
        "name_override": True,
        "extra": {"k": Num("1.0"), "n": None},
    }
    if res == "tags":
        expected["category"] = "cat-1"
    assert updated_body(res, model) == expected


ROUND_TRIPS = [
    ("name_override", "true", True),
    ("name_override", "false", False),
    ("name_override", "0", Num("0")),
    ("name_override", '""', ""),
    ("name_override", '"Custom name"', "Custom name"),
    ("name_override", '{"a": 1.10, "b": [null]}', {"a": Num("1.10"), "b": [None]}),
    ("extra", "{}", {}),
    ("extra", "[]", []),
    ("extra", '"raw"', "raw"),
    ("extra", "-0.0", Num("-0.0")),
    (
        "extra",
        '{"deep": {"n": [1.10, {"m": -0.0, "z": null}]}}',
        {"deep": {"n": [Num("1.10"), {"m": Num("-0.0"), "z": None}]}},
    ),
]


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize(
    "key, text, expected", ROUND_TRIPS, ids=[str(i) for i in range(len(ROUND_TRIPS))]
)
def test_update_round_trips_raw_values(res, key, text, expected):
    parts = required_parts(res, **{key: text})
    body = updated_body(res, read_model(res, model_text(**parts)))
    assert body == {**required_expected(res), key: expected}


@pytest.mark.parametrize("res", RESOURCES)
def test_update_never_sends_read_only_fields(res):
    body = updated_body(res, full_model(res))
    for key in READ_ONLY_KEYS[res]:
        assert key not in body, key
    assert set(body) == set(FULL_EXPECTED[res])


@pytest.mark.parametrize("res", RESOURCES)
def test_update_omits_fields_read_as_null(res):
    nulls = {key: "null" for key in OPTIONAL_KEYS[res] + READ_ONLY_KEYS[res]}
    body = updated_body(
        res, read_model(res, model_text(**required_parts(res, **nulls)))
    )
    assert body == required_expected(res)


@pytest.mark.parametrize("res", RESOURCES)
def test_update_omits_fields_missing_from_the_read(res):
    body = updated_body(res, read_model(res, model_text(**required_parts(res))))
    assert body == required_expected(res)


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize(
    "resource_id",
    ["c-1", "a/b", "a?b", "a#b", "%41", "café", " x ", "a+b", "...", "a.b"],
)
def test_update_id_is_verbatim_and_one_path_segment(res, resource_id):
    body = updated_body(res, base_model(res, id=resource_id))
    assert body == {**base_body(res), "id": resource_id}


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize(
    "modified",
    ["m-1", MODIFIED, " padded ", "2026-01-02T10:00:00+00:00", "é", "0"],
)
def test_update_sends_modified_verbatim(res, modified):
    body = updated_body(res, base_model(res, modified=modified))
    assert body == {**base_body(res), "modified": modified}


COPIED_VERBATIM = [
    ("categories", "name", '""', ""),
    ("tags", "name", '"  "', "  "),
    ("tags", "category", '""', ""),
    ("categories", "name", json.dumps("x" * 300), "x" * 300),
    ("categories", "name", '"  padded  "', "  padded  "),
    ("categories", "name", '"\\tFood\\n"', "\tFood\n"),
    ("tags", "name", json.dumps("é" * 300), "é" * 300),
    ("tags", "name", '" padded "', " padded "),
    ("tags", "category", '" cat-1 "', " cat-1 "),
    ("tags", "category", '"a,b"', "a,b"),
    ("tags", "category", '"c/1?#"', "c/1?#"),
]


@pytest.mark.parametrize(
    "res, key, text, expected",
    COPIED_VERBATIM,
    ids=[str(i) for i in range(len(COPIED_VERBATIM))],
)
def test_update_copies_read_values_verbatim(res, key, text, expected):
    parts = required_parts(res, **{key: text})
    body = updated_body(res, read_model(res, model_text(**parts)))
    assert body == {**required_expected(res), key: expected}


@pytest.mark.parametrize("res", RESOURCES)
def test_update_has_no_query_and_one_request(res):
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        resource(client, res).update(update_model(res))
    assert [request.method for request in wire.requests] == ["PUT"]
    request = wire.requests[0]
    assert_on_origin(request, "PUT")
    assert request.url.raw_path == f"/{res}/{RID[res]}".encode()
    assert request.headers["content-type"] == "application/json"


@pytest.mark.parametrize("res", ["categories"])
def test_update_deep_copies_read_values(res):
    extra = {"extra": {"k": {"v": "x"}}, "name_override": {"n": [1]}}
    model = base_model(res, extra=extra)
    request = build_update(res, model)
    model.extra["extra"]["k"]["v"] = "changed"
    model.extra["extra"]["late"] = True
    model.extra["name_override"]["n"].append(2)
    wire = Wire([reply(status=204)])
    with make(wire) as client:
        resource(client, res).update(request)
    assert wire_json(wire.requests[0].content) == {
        **base_body(res),
        "extra": {"k": {"v": "x"}},
        "name_override": {"n": [Num("1")]},
    }


# Update: changes


CHANGES = [
    ("categories", "name", "Groceries", "Groceries"),
    ("categories", "name", "é" * 255, "é" * 255),
    ("categories", "name", " padded ", " padded "),
    ("categories", "type", "income", "income"),
    ("categories", "type", "expense", "expense"),
    ("tags", "name", "Dinner", "Dinner"),
    ("tags", "name", "x" * 255, "x" * 255),
    ("tags", "type", "expense", "expense"),
    ("tags", "category", "cat-2", "cat-2"),
    ("tags", "category", " c/2?# ", " c/2?# "),
]


@pytest.mark.parametrize(
    "res, name, value, expected", CHANGES, ids=[str(i) for i in range(len(CHANGES))]
)
def test_update_change_replaces_only_that_field(res, name, value, expected):
    body = updated_body(res, full_model(res), **{name: value})
    assert body == {**FULL_EXPECTED[res], name: expected}


@pytest.mark.parametrize("res", RESOURCES)
def test_update_several_changes(res):
    changes = {"name": "New", "type": "income"}
    if res == "tags":
        changes["category"] = "cat-9"
    body = updated_body(res, full_model(res), **changes)
    assert body == {**FULL_EXPECTED[res], **changes}


def test_tag_update_none_clears_category():
    expected = {k: v for k, v in FULL_EXPECTED["tags"].items() if k != "category"}
    assert updated_body("tags", full_model("tags"), category=None) == expected
    unlinked = base_model("tags", category=None)
    assert updated_body("tags", unlinked, category=None) == base_body("tags")


def test_tag_update_change_supplies_missing_category():
    body = updated_body("tags", base_model("tags"), category="cat-3")
    assert body == {**base_body("tags"), "category": "cat-3"}


@pytest.mark.parametrize("res", RESOURCES)
def test_update_change_supplies_missing_name(res):
    body = updated_body(res, base_model(res, name=None), name="Named")
    assert body == {**base_body(res), "name": "Named"}


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("read_type", ["system", None, 1, ""])
@pytest.mark.parametrize("new_type", ["income"])
def test_update_type_change_does_not_lift_refusal(res, read_type, new_type):
    wire = Wire([])
    with make(wire):
        with pytest.raises(errors.UnsupportedResourceError):
            build_update(res, base_model(res, type=read_type), type=new_type)
    assert wire.requests == []


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("name", ["name", "type"])
def test_update_none_on_name_or_type_raises_value_error(res, name):
    wire = Wire([])
    with make(wire):
        with pytest.raises(ValueError):
            build_update(res, base_model(res), **{name: None})
    assert wire.requests == []


INVALID_CHANGES = [
    *[("categories", "name", value) for value in INVALID_NAMES[1:]],
    ("tags", "name", ""),
    *[("categories", "type", value) for value in INVALID_TYPES[1:]],
    ("tags", "type", "system"),
    *[("tags", "category", value) for value in INVALID_CATEGORIES],
]


@pytest.mark.parametrize(
    "res, name, value",
    INVALID_CHANGES,
    ids=[f"{r}-{n}-{i}" for i, (r, n, _) in enumerate(INVALID_CHANGES)],
)
def test_update_invalid_change_raises_without_request(res, name, value):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises((TypeError, ValueError)):
            resource(client, res).update(
                build_update(res, base_model(res), **{name: value})
            )
    assert wire.requests == []


# Update: unsupported records


COMMON_UNSUPPORTED = {
    "deleted": {"deleted": True},
    "no-modified": {"modified": None},
    "empty-modified": {"modified": ""},
    "blank-modified": {"modified": "   "},
    "system-type": {"type": "system"},
    "padded-type": {"type": " expense"},
    "empty-type": {"type": ""},
    "missing-type": {"type": None},
    "nonstring-type": {"type": 1},
    "no-name": {"name": None},
    "unknown-extra": {"extra": {"unknown": 1}},
    "mixed-extra": {"extra": {"counts": {}, "future": True}},
}
RES_UNSUPPORTED = {
    "categories": {
        **COMMON_UNSUPPORTED,
        "count-extra": {"extra": {"count": 1}},
        "meta-tag-extra": {"extra": {"meta_tag": False}},
        "category-extra": {"extra": {"category": "c"}},
    },
    "tags": {
        **COMMON_UNSUPPORTED,
        "meta-tag": {"extra": {"meta_tag": True}},
        "meta-tag-with-allowed": {
            "extra": {"meta_tag": True, "count": 1, "counts": {}},
        },
    },
}
UNSUPPORTED_CASES = [(res, case) for res in RESOURCES for case in RES_UNSUPPORTED[res]]


@pytest.mark.parametrize("res, case", UNSUPPORTED_CASES)
def test_from_refuses_unsupported_records(res, case, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    wire = Wire([])
    with make(wire):
        with pytest.raises(errors.UnsupportedResourceError) as caught:
            build_update(res, base_model(res, **RES_UNSUPPORTED[res][case]))
    assert type(caught.value) is errors.UnsupportedResourceError
    assert_unchained(caught.value)
    assert wire.requests == []
    assert_quiet(caplog, capsys, recwarn)


NOT_LIFTED = {
    "deleted": {"deleted": True},
    "blank-modified": {"modified": " "},
    "unknown-extra": {"extra": {"unknown": 1}},
}


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("case", list(NOT_LIFTED))
def test_from_refusal_is_not_lifted_by_changes(res, case):
    changes = {"name": "New", "type": "income"}
    if res == "tags":
        changes["category"] = "cat-2"
    with pytest.raises(errors.UnsupportedResourceError):
        build_update(res, base_model(res, **NOT_LIFTED[case]), **changes)


def test_from_tag_refuses_meta_tag_whatever_the_changes():
    tag = base_model("tags", extra={"meta_tag": True})
    for changes in [
        {},
        {"name": "New"},
        {"type": "income"},
        {"category": None},
        {"name": "New", "type": "expense", "category": "cat-2"},
    ]:
        with pytest.raises(errors.UnsupportedResourceError):
            sdk.TagUpdate.from_tag(tag, **changes)


READ_REFUSALS = [("deleted", "1"), ("type", "null")]

RES_READ_REFUSALS = [
    *[(res, key, text) for res in RESOURCES for key, text in READ_REFUSALS],
    ("categories", "count", "1"),
    ("categories", "meta_tag", "false"),
    ("categories", "category", '"c"'),
    ("tags", "meta_tag", "true"),
]


@pytest.mark.parametrize(
    "res, key, text",
    RES_READ_REFUSALS,
    ids=[f"{r}-{k}-{i}" for i, (r, k, _) in enumerate(RES_READ_REFUSALS)],
)
def test_from_refuses_unsupported_reads(res, key, text):
    parts = {**FULL_PARTS[res], key: text}
    model = read_model(res, model_text(**parts))
    with pytest.raises(errors.UnsupportedResourceError):
        build_update(res, model)


ALLOWED_EXTRA = [
    ("categories", "name_override", "abc", {"name_override": "abc"}),
    ("categories", "extra", {"raw": Decimal("1.10")}, {"extra": {"raw": Num("1.10")}}),
    ("categories", "counts", {"entries": 1}, {}),
    ("tags", "name_override", True, {"name_override": True}),
    ("tags", "extra", {"raw": Decimal("1.10")}, {"extra": {"raw": Num("1.10")}}),
    ("tags", "counts", {"entries": 1}, {}),
    ("tags", "count", 7, {}),
    ("tags", "meta_tag", False, {}),
]


@pytest.mark.parametrize(
    "res, key, value, sent",
    ALLOWED_EXTRA,
    ids=[f"{r}-{k}" for r, k, _, _ in ALLOWED_EXTRA],
)
def test_from_accepts_each_allowed_extra_key(res, key, value, sent):
    body = updated_body(res, base_model(res, extra={key: value}))
    assert body == {**base_body(res), **sent}


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("read_type", ["expense", "income"])
def test_from_accepts_writable_read_types(res, read_type):
    body = updated_body(res, base_model(res, type=read_type))
    assert body == {**base_body(res), "type": read_type}


# Update: responses


UPDATED_TEXT = {
    res: CREATED_TEXT[res].replace('"id": "42"', f'"id": "{RID[res]}"')
    for res in RESOURCES
}


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("status", [200])
def test_update_returns_parsed_model(res, status):
    wire = Wire([reply(UPDATED_TEXT[res], status)])
    with make(wire) as client:
        result = resource(client, res).update(update_model(res))
    assert_created_record(res, result, RID[res])
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize("status", [200, 202, 204, 299])
def test_update_empty_body_returns_none(res, status):
    wire = Wire([reply(b"", status)])
    with make(wire) as client:
        assert resource(client, res).update(update_model(res)) is None
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("status", [204])
@pytest.mark.parametrize("content", [b" \t\r\n "])
def test_update_whitespace_body_returns_none(res, status, content):
    wire = Wire([reply(content, status)])
    with make(wire) as client:
        assert resource(client, res).update(update_model(res)) is None
    assert len(wire.requests) == 1


def assert_update_unusable(res, error, status):
    assert type(error) is errors.WriteResponseError
    assert error.status_code == status
    assert error.resource_id == RID[res]
    assert error.entry_id is None
    assert_unchained(error)


@pytest.mark.parametrize(
    "res, content", [("categories", b"not json"), ("tags", b"not json")]
)
def test_update_unusable_body(res, content):
    sleeps = []
    wire = Wire([reply(content, 200)])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            resource(client, res).update(update_model(res))
    assert sleeps == []
    assert_update_unusable(res, caught.value, 200)
    assert len(wire.requests) == 1
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize("status", [200])
@pytest.mark.parametrize("other", ["x-2", "upper", "lead", "trail"])
def test_update_response_with_another_id_is_unusable(res, status, other):
    other_id = {
        "x-2": "x-2",
        "upper": RID[res].upper(),
        "lead": " " + RID[res],
        "trail": RID[res] + " ",
    }[other]
    text = UPDATED_TEXT[res].replace(
        f'"id": "{RID[res]}"', json.dumps({"id": other_id})[1:-1]
    )
    sleeps = []
    wire = Wire([reply(text, status)])
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            resource(client, res).update(update_model(res))
    assert_update_unusable(res, caught.value, status)
    assert len(wire.requests) == 1
    assert sleeps == []


@pytest.mark.parametrize("res", RESOURCES)
def test_update_never_follows_location(res):
    location = f"https://evil.example/{res}/{RID[res]}"
    wire = Wire([reply(b"", 204, [("Location", location)])])
    with make(wire) as client:
        assert resource(client, res).update(update_model(res)) is None
    assert len(wire.requests) == 1


# Delete


def assert_delete_flow(wire, res, resource_id=None):
    resource_id = RID[res] if resource_id is None else resource_id
    get, delete = wire.requests
    assert_on_origin(get, "GET")
    assert_on_origin(delete, "DELETE")
    assert_resource_path(get, res, resource_id)
    assert_resource_path(delete, res, resource_id)
    assert get.url.raw_path == delete.url.raw_path
    assert delete.content == b""


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("status", [200, 202, 204, 299])
def test_delete_pre_reads_then_deletes(res, status):
    wire = Wire([reply(model_text(**FULL_PARTS[res])), reply(b"", status)])
    with make(wire) as client:
        assert (
            resource(client, res).delete(RID[res], confirm_linked_effects=True) is None
        )
    assert_delete_flow(wire, res)
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize(
    "resource_id", ["a/b", "a?b", "a#b", "%41", "café", " x ", "a+b", "..."]
)
def test_delete_id_is_one_path_segment(res, resource_id):
    text = json.dumps({"id": resource_id, "type": "expense"})
    wire = Wire([reply(text), reply(b"", 204)])
    with make(wire) as client:
        resource(client, res).delete(resource_id, confirm_linked_effects=True)
    assert_delete_flow(wire, res, resource_id)


DELETE_REFUSALS = [
    *[
        (res, json.dumps({"id": RID[res], "type": value}))
        for res in RESOURCES
        for value in [None, "system"]
    ],
    *[(res, json.dumps({"id": RID[res]})) for res in RESOURCES],
    *[
        (res, json.dumps({"id": RID[res], "type": "expense", "deleted": value}))
        for res in RESOURCES
        for value in [True, 1]
    ],
    *[
        ("tags", json.dumps({"id": "t-1", "type": "expense", "meta_tag": value}))
        for value in [1, "false", [], {}]
    ],
    *[
        ("categories", json.dumps({"id": "c-1", "type": value}))
        for value in ["system", "Expense", "", "transfer", " income"]
    ],
    ("categories", model_text(**{**FULL_PARTS["categories"], "type": '"system"'})),
    ("tags", '{"id": "t-1", "type": "expense", "meta_tag": true}'),
    ("tags", model_text(**{**FULL_PARTS["tags"], "meta_tag": "true"})),
]


@pytest.mark.parametrize(
    "res, text", DELETE_REFUSALS, ids=[str(i) for i in range(len(DELETE_REFUSALS))]
)
def test_delete_refuses_system_categories_and_meta_tags(res, text):
    sleeps = []
    wire = Wire([reply(text)])
    with make(wire, sleeps) as client:
        with pytest.raises(errors.UnsupportedResourceError) as caught:
            resource(client, res).delete(RID[res], confirm_linked_effects=True)
    assert type(caught.value) is errors.UnsupportedResourceError
    assert_unchained(caught.value)
    assert [request.method for request in wire.requests] == ["GET"]
    assert_resource_path(wire.requests[0], res, RID[res])
    assert sleeps == []
    assert all(stream.closed for stream in wire.streams)


DELETE_PROCEEDS = [
    *[
        ("tags", json.dumps({"id": "t-1", "type": "expense", "meta_tag": value}))
        for value in [0, None]
    ],
    ("categories", '{"id": "c-1", "type": "expense"}'),
    ("categories", '{"id": "c-1", "type": "income", "counts": {"entries": 9}}'),
    ("categories", model_text(**FULL_PARTS["categories"])),
    ("tags", '{"id": "t-1", "type": "expense", "meta_tag": false}'),
    ("tags", '{"id": "t-1", "type": "income", "category": "c-1", "count": 2}'),
    ("tags", model_text(**FULL_PARTS["tags"])),
]


@pytest.mark.parametrize(
    "res, text", DELETE_PROCEEDS, ids=[str(i) for i in range(len(DELETE_PROCEEDS))]
)
def test_delete_proceeds_for_writable_records(res, text):
    wire = Wire([reply(text), reply(b"", 204)])
    with make(wire) as client:
        assert (
            resource(client, res).delete(RID[res], confirm_linked_effects=True) is None
        )
    assert_delete_flow(wire, res)


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize("other", ["x-2", "upper", "lead", "trail", "empty"])
def test_delete_pre_read_with_another_id_sends_no_delete(res, other):
    other_id = {
        "x-2": "x-2",
        "upper": RID[res].upper(),
        "lead": " " + RID[res],
        "trail": RID[res] + " ",
        "empty": "",
    }[other]
    sleeps = []
    wire = Wire([reply(json.dumps({"id": other_id, "type": "expense"}))])
    with make(wire, sleeps) as client:
        with pytest.raises(errors.ResponseDecodeError) as caught:
            resource(client, res).delete(RID[res], confirm_linked_effects=True)
    assert not isinstance(caught.value, errors.WriteResponseError)
    assert [request.method for request in wire.requests] == ["GET"]
    assert sleeps == []


@pytest.mark.parametrize("res", ["categories"])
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
def test_delete_pre_read_retries_under_policy(res, first, expected_sleep):
    sleeps = []
    wire = Wire([first, reply(MINIMAL_READ[res]), reply(b"", 204)])
    with make(wire, sleeps) as client:
        assert (
            resource(client, res).delete(RID[res], confirm_linked_effects=True) is None
        )
    assert [request.method for request in wire.requests] == ["GET", "GET", "DELETE"]
    assert sleeps == [expected_sleep]


@pytest.mark.parametrize("res", RESOURCES)
def test_delete_pre_read_exhaustion_sends_no_delete(res):
    sleeps = []
    wire = Wire([reply(b"", 503)] * 3)
    with make(wire, sleeps, max_retries=2) as client:
        with pytest.raises(errors.ServerError):
            resource(client, res).delete(RID[res], confirm_linked_effects=True)
    assert [request.method for request in wire.requests] == ["GET"] * 3
    assert len(sleeps) == 2


@pytest.mark.parametrize("res", ["categories"])
@pytest.mark.parametrize(
    "step, exception",
    [
        (reply(b'{"id": "error.missing"}', 404), errors.NotFoundError),
        (reply(b"", 403), errors.PermissionDeniedError),
        (reply(b"", 409), errors.ConflictError),
        (reply(b"[]"), errors.ResponseDecodeError),
        (reply(b"not json"), errors.ResponseDecodeError),
        (reply(b'{"id": 7}'), errors.ResponseDecodeError),
        (reply(b"", 204), errors.ResponseDecodeError),
    ],
    ids=["404", "403", "409", "array", "not-json", "bad-id", "204"],
)
def test_delete_pre_read_failure_sends_no_delete(res, step, exception):
    sleeps = []
    wire = Wire([step])
    with make(wire, sleeps) as client:
        with pytest.raises(exception) as caught:
            resource(client, res).delete(RID[res], confirm_linked_effects=True)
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
    (307, errors.HTTPError),
    (308, errors.HTTPError),
]


@pytest.mark.parametrize("res, op", [("categories", "create")])
@pytest.mark.parametrize("status, exception", STATUS_ERRORS)
def test_write_http_errors_are_never_retried(res, op, status, exception):
    sleeps = []
    headers = [
        ("Retry-After", "2"),
        ("Location", f"https://api.toshl.com/{res}/{RID[res]}"),
        ("X-RateLimit-Limit", "100"),
        ("X-RateLimit-Remaining", "7"),
    ]
    wire = Wire(write_steps(res, op, reply(ERROR_BODY, status, headers)))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(exception) as caught:
            run_write(client, res, op)
        assert client.rate_limit == sdk.RateLimit(limit=100, remaining=7)
    error = caught.value
    assert type(error) is exception
    assert error.status_code == status
    assert error.error_id == "error.synthetic"
    assert error.description == "synthetic description"
    assert error.fields == [{"field": "modified", "error": "changed"}]
    assert error.retry_after == 2
    writes = write_requests(op, wire)
    assert [request.method for request in writes] == [WRITE_METHOD[op]]
    assert sleeps == []
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("res, op", [("categories", "create")])
@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize(
    "value, parsed",
    [("0", 0), ("2", 2), ("Tue, 14 Nov 2023 22:13:30 GMT", 10)],
)
def test_write_retry_after_is_parsed_without_sleep(res, op, status, value, parsed):
    # The HTTP-date is CLOCK + 10 seconds.
    sleeps = []
    wire = Wire(write_steps(res, op, reply(b"", status, [("Retry-After", value)])))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.HTTPError) as caught:
            run_write(client, res, op)
    assert caught.value.retry_after == parsed
    assert len(write_requests(op, wire)) == 1
    assert sleeps == []


@pytest.mark.parametrize("res, op", RES_OPS, ids=RES_OP_IDS)
def test_write_redirect_is_not_followed(res, op):
    location = "https://evil.example/x"
    wire = Wire(write_steps(res, op, reply(b"", 307, [("Location", location)])))
    with make(wire) as client:
        with pytest.raises(errors.HTTPError) as caught:
            run_write(client, res, op)
    assert type(caught.value) is errors.HTTPError
    assert all(request.url.host == "api.toshl.com" for request in wire.requests)
    assert len(write_requests(op, wire)) == 1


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


@pytest.mark.parametrize("res, op", [("categories", "create")])
@pytest.mark.parametrize("exc_type, exception", NOT_SENT)
def test_write_not_sent_failures_raise_m1a_errors_once(res, op, exc_type, exception):
    sleeps = []
    wire = Wire(write_steps(res, op, exc_type))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(exception) as caught:
            run_write(client, res, op)
    error = caught.value
    assert type(error) is exception
    assert error.transport_error is wire.raised[-1]
    assert_not_chained(error)
    assert not isinstance(error, errors.WriteOutcomeUnknown)
    assert len(write_requests(op, wire)) == 1
    assert sleeps == []


def assert_outcome_unknown(error, res, op):
    assert type(error) is errors.WriteOutcomeUnknown
    assert not isinstance(error, (errors.ConnectionError, errors.TimeoutError))
    assert not isinstance(error, (builtins.ConnectionError, builtins.TimeoutError))
    assert error.method == WRITE_METHOD[op]
    assert error.resource_id == (None if op == "create" else RID[res])
    assert error.entry_id is None
    assert_unchained(error)
    assert SECRET not in texts(error)


@pytest.mark.parametrize("res, op", [("categories", "create")])
@pytest.mark.parametrize("exc_type", OUTCOME_UNKNOWN)
def test_write_other_transport_failures_are_outcome_unknown(res, op, exc_type):
    sleeps = []
    wire = Wire(write_steps(res, op, exc_type))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteOutcomeUnknown) as caught:
            run_write(client, res, op)
    assert_outcome_unknown(caught.value, res, op)
    assert caught.value.transport_error is wire.raised[-1]
    assert len(write_requests(op, wire)) == 1
    assert sleeps == []


@pytest.mark.parametrize("res, op", [("categories", "create")])
@pytest.mark.parametrize("status", [200, 503])
@pytest.mark.parametrize(
    "exc_type", [httpx.ReadError, httpx.ReadTimeout, httpx.RemoteProtocolError, OSError]
)
def test_write_failure_while_reading_the_response_is_outcome_unknown(
    res, op, status, exc_type
):
    sleeps = []
    wire = Wire(write_steps(res, op, ("body-fails", exc_type, status)))
    with make(wire, sleeps, max_retries=5) as client:
        with pytest.raises(errors.WriteOutcomeUnknown) as caught:
            run_write(client, res, op)
    assert_outcome_unknown(caught.value, res, op)
    assert isinstance(caught.value.transport_error, exc_type)
    assert len(write_requests(op, wire)) == 1
    assert sleeps == []


# resource_id on entry write errors (decided gap): equal to entry_id.


ENTRY_ID = "e-1"


def plain_entry():
    return sdk.Entry(
        id=ENTRY_ID,
        amount=Decimal("-12.30"),
        currency=sdk.Currency(code="EUR"),
        date=datetime.date(2026, 1, 2),
        account="acc-1",
        category="cat-1",
        modified="m-1",
    )


def run_entry_write(client, op):
    if op == "create":
        return client.entries.create(
            sdk.EntryCreate(
                amount=Decimal("1"),
                currency="EUR",
                date=datetime.date(2026, 1, 2),
                account="acc-1",
                category="cat-1",
            )
        )
    if op == "update":
        return client.entries.update(sdk.EntryUpdate.from_entry(plain_entry()))
    return client.entries.delete(ENTRY_ID)


def entry_steps(op, *steps):
    if op == "delete":
        return [reply(json.dumps({"id": ENTRY_ID})), *steps]
    return list(steps)


@pytest.mark.parametrize("op", OPS)
@pytest.mark.parametrize("exc_type", [httpx.ReadTimeout])
def test_entry_outcome_unknown_resource_id_equals_entry_id(op, exc_type):
    wire = Wire(entry_steps(op, exc_type))
    with make(wire) as client:
        with pytest.raises(errors.WriteOutcomeUnknown) as caught:
            run_entry_write(client, op)
    expected = None if op == "create" else ENTRY_ID
    assert caught.value.entry_id == expected
    assert caught.value.resource_id == expected


@pytest.mark.parametrize("content", [b"not json", b'{"id": "e-2"}'])
def test_entry_update_unusable_resource_id_equals_entry_id(content):
    wire = Wire([reply(content, 200)])
    with make(wire) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            run_entry_write(client, "update")
    assert caught.value.entry_id == ENTRY_ID
    assert caught.value.resource_id == ENTRY_ID


@pytest.mark.parametrize(
    "step",
    [
        reply(b"", 201),
        reply(b"", 201, [("Location", "https://evil.example/entries/1")]),
        reply(b"not json", 201, [("Location", "/entries/1")]),
    ],
    ids=["no-location", "hostile", "bad-body"],
)
def test_entry_create_unusable_resource_id_is_none(step):
    wire = Wire([step])
    with make(wire) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            run_entry_write(client, "create")
    assert caught.value.entry_id is None
    assert caught.value.resource_id is None


# Privacy, logs and output


MARKERS = [
    "name-marker25",
    "id-marker25",
    "mod-marker25",
    "cat-marker25",
    "custom-key25",
    "custom-val25",
    "override-marker25",
    "loc-marker25",
    "body-marker25",
    "31415",
    TOKEN,
    SECRET,
]


def marked_create(res):
    fields = {
        "name": "name-marker25",
        "type": "expense",
        "custom": {"custom-key25": "custom-val25", "n": Decimal("31415.9")},
    }
    if res == "tags":
        fields["category"] = "cat-marker25"
    return create_model(res, **fields)


def marked_model(res, **overrides):
    fields = {
        "id": "id-marker25",
        "name": "name-marker25",
        "modified": "mod-marker25",
        "type": "expense",
        "extra": {
            "name_override": "override-marker25",
            "extra": {"custom-key25": "custom-val25"},
        },
    }
    if res == "tags":
        fields["category"] = "cat-marker25"
    fields.update(overrides)
    return model_type(res)(**fields)


MARKED_BODY = json.dumps(
    {
        "id": "id-marker25",
        "name": "name-marker25 body-marker25",
        "modified": "mod-marker25",
        "type": "expense",
        "category": "cat-marker25",
        "extra": {"custom-key25": "custom-val25", "n": 31415.9},
    }
).encode()
MARKED_REFUSAL = {
    "categories": b'{"id": "id-marker25", "name": "name-marker25", "type": "system"}',
    "tags": b'{"id": "id-marker25", "name": "name-marker25", "meta_tag": true}',
}


def assert_private(*values):
    rendered = texts(*values)
    for marker in MARKERS:
        assert marker not in rendered, marker


@pytest.mark.parametrize("res", RESOURCES)
def test_models_and_results_are_private(res, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    create = marked_create(res)
    update = build_update(res, marked_model(res))
    changes = {"name": "name-marker25 changed"}
    if res == "tags":
        changes["category"] = "cat-marker25 changed"
    changed = build_update(res, marked_model(res), **changes)
    wire = Wire(
        [
            reply(MARKED_BODY, 201, [("Location", f"/{res}/id-marker25")]),
            reply(MARKED_BODY, 200),
            reply(MARKED_BODY),
            reply(b"", 204),
        ]
    )
    with make(wire) as client:
        created = resource(client, res).create(create)
        updated = resource(client, res).update(update)
        resource(client, res).delete("id-marker25", confirm_linked_effects=True)
        assert_private(
            create,
            update,
            changed,
            created,
            updated,
            client,
            client.categories,
            client.tags,
        )
    assert created.id == "id-marker25" and updated.id == "id-marker25"
    assert_quiet(caplog, capsys, recwarn)


def write_errors(res):
    """One error of each kind raised by a write, built from marked data."""
    hostile = f"https://evil.example/{res}/loc-marker25?q=body-marker25"
    failures = []
    for op, steps in [
        ("create", [reply(MARKED_BODY, 400, [("Location", hostile)])]),
        ("update", [reply(b'{"id": "id-marker25", "name": 31415}', 200)]),
        ("update", [reply(MARKED_BODY.replace(b"id-marker25", b"loc-marker25"))]),
        ("create", [reply(b"body-marker25 31415", 201, [("Location", hostile)])]),
        ("create", [reply(MARKED_BODY, 201, [("Location", f"/{res}/loc-marker25")])]),
        ("create", [httpx.ReadTimeout]),
        ("update", [httpx.RemoteProtocolError]),
        ("update", [httpx.ConnectError]),
        ("delete", [reply(MARKED_BODY), httpx.WriteError]),
        ("delete", [reply(MARKED_REFUSAL[res])]),
        ("delete", [reply(MARKED_BODY.replace(b"id-marker25", b"loc-marker25"))]),
        ("delete", [reply(MARKED_BODY), reply(MARKED_BODY, 409)]),
        ("update", [reply(MARKED_BODY, 503)]),
    ]:
        wire = Wire(steps)
        with make(wire) as client:
            try:
                if op == "create":
                    resource(client, res).create(marked_create(res))
                elif op == "update":
                    resource(client, res).update(build_update(res, marked_model(res)))
                else:
                    resource(client, res).delete(
                        "id-marker25", confirm_linked_effects=True
                    )
            except errors.ToshlError as error:
                failures.append(error)
            else:  # pragma: no cover
                pytest.fail("expected a write failure")
    for overrides in [
        {"extra": {"future": "custom-val25"}},
        {"deleted": True},
        {"modified": " "},
        {"type": "system"},
    ]:
        with pytest.raises(errors.UnsupportedResourceError) as caught:
            build_update(res, marked_model(res, **overrides))
        failures.append(caught.value)
    return failures


@pytest.mark.parametrize("res", RESOURCES)
def test_write_errors_are_private(res, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    failures = write_errors(res)
    assert len(failures) == 17
    for error in failures:
        assert_private(error)
        assert_private(*error.args)
    assert_quiet(caplog, capsys, recwarn)


@pytest.mark.parametrize("res", RESOURCES)
def test_confirmation_errors_are_private(res):
    wire = Wire([])
    with make(wire) as client:
        for value in [False, 1, "yes"]:
            with pytest.raises(ValueError) as caught:
                resource(client, res).delete(
                    "id-marker25", confirm_linked_effects=value
                )
            assert_private(caught.value, *caught.value.args)
    assert wire.requests == []


@pytest.mark.parametrize("res, op", [("categories", "create")])
def test_writes_are_quiet_on_every_path(res, op, caplog, capsys, recwarn):
    caplog.set_level(logging.DEBUG)
    paths = [
        [reply(b"", 204, [("Location", f"/{res}/{RID[res]}")])],
        [reply(ERROR_BODY, 400)],
        [reply(ERROR_BODY, 503, [("Retry-After", "0")])],
        [httpx.ConnectError],
        [httpx.ReadTimeout],
    ]
    for steps in paths:
        wire = Wire(write_steps(res, op, *steps))
        with make(wire) as client:
            try:
                run_write(client, res, op)
            except errors.ToshlError:
                pass
    assert_quiet(caplog, capsys, recwarn)


# Lifecycle and closure


@pytest.mark.parametrize("res, op", RES_OPS, ids=RES_OP_IDS)
def test_closed_client_sends_nothing(res, op):
    wire = Wire([])
    client = make(wire)
    request = {"create": create_model(res), "update": update_model(res)}.get(op)
    client.close()
    with pytest.raises(RuntimeError):
        if op == "delete":
            resource(client, res).delete(RID[res], confirm_linked_effects=True)
        elif op == "create":
            resource(client, res).create(request)
        else:
            resource(client, res).update(request)
    assert wire.requests == []
    assert wire.closed


@pytest.mark.parametrize("res, op", [("categories", "create")])
def test_owned_context_closes_after_write_error(res, op):
    wire = Wire(write_steps(res, op, reply(ERROR_BODY, 500)))
    with pytest.raises(errors.ServerError):
        with make(wire) as client:
            run_write(client, res, op)
    assert wire.closed
    assert all(stream.closed for stream in wire.streams)


@pytest.mark.parametrize("res, op", [("categories", "create")])
def test_injected_client_cannot_change_origin_auth_query_or_redirects(res, op):
    location = f"https://evil.example/{res}/{RID[res]}"
    wire = Wire(write_steps(res, op, reply(b"", 307, [("Location", location)])))
    injected = httpx.Client(
        transport=wire,
        base_url="https://evil.example/base",
        auth=("other", "secret"),
        follow_redirects=True,
        params={"confirm_linked_effects": "true", "force": "1"},
    )
    client = sdk.ToshlClient(
        token=TOKEN,
        http_client=injected,
        retry=sdk.RetryPolicy(max_retries=0, sleep=[].append),
    )
    with pytest.raises(errors.HTTPError):
        run_write(client, res, op)
    client.close()
    assert not wire.closed and not injected.is_closed
    for request in wire.requests:
        assert_on_origin(request, request.method)
    assert len(write_requests(op, wire)) == 1
    injected.close()


@pytest.mark.parametrize("res, op", RES_OPS, ids=RES_OP_IDS)
def test_write_success_closes_every_stream_and_updates_rate_limit(res, op):
    headers = [
        ("Location", f"/{res}/{RID[res]}"),
        ("X-RateLimit-Limit", "50"),
        ("X-RateLimit-Remaining", "49"),
    ]
    wire = Wire(write_steps(res, op, reply(b"", 204, headers)))
    with make(wire) as client:
        run_write(client, res, op)
        assert client.rate_limit == sdk.RateLimit(limit=50, remaining=49)
    assert all(stream.closed for stream in wire.streams)
    assert len(write_requests(op, wire)) == 1


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize("wrong", [None, {}, "record"])
def test_from_rejects_wrong_source_type(res, wrong):
    with pytest.raises(TypeError):
        build_update(res, wrong)
    with pytest.raises(TypeError):
        build_update(res, base_model(OTHER[res]))


@pytest.mark.parametrize("value", [1, "false", [], {}])
def test_update_refuses_nonboolean_meta_tag(value):
    with pytest.raises(errors.UnsupportedResourceError):
        build_update("tags", base_model("tags", extra={"meta_tag": value}))


@pytest.mark.parametrize("value", [0, None])
def test_update_allows_false_meta_tag_values(value):
    assert updated_body(
        "tags", base_model("tags", extra={"meta_tag": value})
    ) == base_body("tags")


@pytest.mark.parametrize("res", RESOURCES)
@pytest.mark.parametrize(
    "field,value", [("name", 3), ("type", False), ("modified", [])]
)
def test_update_matching_id_with_invalid_fields_is_unusable(res, field, value):
    wire = Wire([reply(json.dumps({"id": RID[res], field: value}))])
    with make(wire) as client:
        with pytest.raises(errors.WriteResponseError) as caught:
            resource(client, res).update(update_model(res))
    assert_update_unusable(res, caught.value, 200)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("res", RESOURCES)
def test_delete_malformed_read_type_is_decode_error(res):
    wire = Wire([reply(json.dumps({"id": RID[res], "type": 1}))])
    with make(wire) as client:
        with pytest.raises(errors.ResponseDecodeError) as caught:
            resource(client, res).delete(RID[res], confirm_linked_effects=True)
    assert not isinstance(caught.value, errors.WriteResponseError)
    assert [r.method for r in wire.requests] == ["GET"]


@pytest.mark.parametrize("res", RESOURCES)
def test_delete_read_transport_exhaustion_is_read_error(res):
    wire = Wire([httpx.ReadTimeout] * 3)
    sleeps = []
    with make(wire, sleeps, max_retries=2) as client:
        with pytest.raises(errors.TimeoutError) as caught:
            resource(client, res).delete(RID[res], confirm_linked_effects=True)
    assert not isinstance(caught.value, errors.WriteOutcomeUnknown)
    assert [r.method for r in wire.requests] == ["GET"] * 3
    assert len(sleeps) == 2


@pytest.mark.parametrize("res, op", RES_OPS, ids=RES_OP_IDS)
def test_each_write_preserves_uncertain_outcome_and_never_sleeps(res, op):
    wire = Wire(write_steps(res, op, httpx.ReadTimeout))
    sleeps = []
    with patch("time.sleep", side_effect=AssertionError("write slept")) as sleep:
        with make(wire, sleeps, max_retries=5) as client:
            with pytest.raises(errors.WriteOutcomeUnknown) as caught:
                run_write(client, res, op)
    assert_outcome_unknown(caught.value, res, op)
    assert len(write_requests(op, wire)) == 1
    assert sleeps == []
    sleep.assert_not_called()


@pytest.mark.parametrize("res, op", RES_OPS, ids=RES_OP_IDS)
def test_each_write_http_failure_never_sleeps(res, op):
    wire = Wire(write_steps(res, op, reply(ERROR_BODY, 503, [("Retry-After", "1")])))
    sleeps = []
    with patch("time.sleep", side_effect=AssertionError("write slept")) as sleep:
        with make(wire, sleeps, max_retries=5) as client:
            with pytest.raises(errors.ServerError):
                run_write(client, res, op)
    assert len(write_requests(op, wire)) == 1
    assert sleeps == []
    sleep.assert_not_called()
