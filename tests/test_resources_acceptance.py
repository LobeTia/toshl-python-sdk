"""Issue #3: public resource behavior; synthetic data, no network or sleeps."""

import base64
import dataclasses
import json
import logging
from decimal import Decimal
from urllib.parse import quote

import httpx
import pytest

import toshl_sdk as sdk
from toshl_sdk import errors

from _support import one_per_key

RESOURCES = [
    ("accounts", "Account", 200),
    ("categories", "Category", 200),
    ("tags", "Tag", 50),
]
READS = [(r, m) for r, _, _ in RESOURCES for m in ("list", "get")]


def read_rows(cases, smoke, depth=(("tags", "list"),)):
    """Shared grids (AGENTS.md "Test budget and depth"): every case on the reads
    in ``depth``, only ``smoke`` on the others. Rows are (resource, method, *case).
    """
    return [
        (resource, method, *(case if isinstance(case, tuple) else (case,)))
        for resource, method in READS
        for case in (cases if (resource, method) in depth else smoke)
    ]


TOKEN = "synthetic-private-token-issue3"
SECRET = "synthetic-private-record-issue3"


class Wire(httpx.MockTransport):
    def __init__(self, steps):
        self.steps = list(steps)
        self.requests = []
        self.responses = []
        self.closed = False
        super().__init__(self.handle)

    def handle(self, request):
        self.requests.append(request)
        assert len(self.requests) <= len(self.steps), (
            "unexpected request/pagination/retry"
        )
        step = self.steps[len(self.requests) - 1]
        if isinstance(step, type) and issubclass(step, Exception):
            raise step(SECRET, request=request)
        status, body, headers = step
        response = httpx.Response(status, content=body, headers=headers)
        self.responses.append(response)
        return response

    def close(self):
        self.closed = True
        super().close()


def reply(body=b'{"id":"x"}', status=200, headers=None):
    return status, body, headers or {}


def body_for(method, obj=None):
    obj = {"id": "x"} if obj is None else obj
    return json.dumps([obj] if method == "list" else obj).encode()


def make(wire, **kwargs):
    kwargs.setdefault(
        "retry", sdk.RetryPolicy(sleep=lambda _: pytest.fail("unexpected sleep"))
    )
    return sdk.ToshlClient(token=TOKEN, transport=wire, **kwargs)


def read(client, resource, method, **kwargs):
    operation = getattr(getattr(client, resource), method)
    return operation(**kwargs) if method == "list" else operation("x", **kwargs)


@pytest.mark.parametrize("resource,model,default", RESOURCES)
@pytest.mark.parametrize("method", ["list", "get"])
def test_typed_defaults_wire_single_page(resource, model, default, method):
    wire = Wire(
        [
            reply(
                body_for(method),
                headers={"Link": '<https://api.toshl.com/tags?page=9>; rel="next"'},
            )
        ]
    )
    with make(wire) as client:
        result = read(client, resource, method)
        if method == "list":
            assert type(result) is list
            assert len(result) == 1
            result = result[0]
        assert isinstance(result, getattr(sdk, model))
        assert dataclasses.is_dataclass(result)
        assert result.id == "x"
        for field in ("name", "modified", "deleted"):
            assert getattr(result, field) is None
        assert result.extra == {}
        request = wire.requests[0]
        assert request.method == "GET"
        assert str(request.url).startswith("https://api.toshl.com/" + resource)
        assert request.url.path == "/" + resource + ("/x" if method == "get" else "")
        assert dict(request.url.params) == (
            {"page": "0", "per_page": str(default)} if method == "list" else {}
        )
        assert (
            request.headers["authorization"]
            == "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
        )
        assert (
            request.headers["accept"]
            == "application/vnd.toshl+json; version=1, application/json"
        )
        assert request.extensions["timeout"] == {
            "connect": 5,
            "pool": 5,
            "read": 30,
            "write": 30,
        }
    assert wire.closed


@pytest.mark.parametrize("resource,model,default", RESOURCES)
@pytest.mark.parametrize("deleted", [True, False])
def test_all_query_encoding(resource, model, default, deleted):
    kwargs = {
        "page": 7,
        "per_page": 500,
        "since": " opaque +&?雪 ",
        "include_deleted": deleted,
        "ids": (" second ", "first", "first"),
    }
    expected = {
        "page": "7",
        "per_page": "500",
        "since": kwargs["since"],
        "include_deleted": str(deleted).lower(),
        "ids": " second ,first,first",
    }
    if resource == "accounts":
        kwargs["status"] = "archived"
    else:
        kwargs.update(type="income", search=" +&?雪 ")
    if resource == "tags":
        kwargs.update(
            categories=[],
            used_with_tags=("t2", "t1", "t1"),
            used_with_tags_min=2,
            used_with_categories=[" c ", "d"],
        )
    expected.update({k: str(v) for k, v in kwargs.items() if k not in expected})
    if resource == "tags":
        expected.update(
            categories="", used_with_tags="t2,t1,t1", used_with_categories=" c ,d"
        )
    wire = Wire([reply(b"[]")])
    with make(wire) as client:
        assert read(client, resource, "list", **kwargs) == []
    assert dict(wire.requests[0].url.params) == expected


@pytest.mark.parametrize("resource,model,default", RESOURCES)
def test_none_empty_and_keyword_only(resource, model, default):
    kwargs = {"since": None, "include_deleted": None, "ids": []}
    if resource == "accounts":
        kwargs["status"] = None
    else:
        kwargs.update(type=None, search="")
    if resource == "tags":
        kwargs.update(
            categories=None,
            used_with_tags=[],
            used_with_tags_min=None,
            used_with_categories=[],
        )
    wire = Wire([reply(b"[]")])
    with make(wire) as client:
        read(client, resource, "list", **kwargs)
        with pytest.raises(TypeError):
            getattr(client, resource).list(1)
    expected = {"page": "0", "per_page": str(default), "ids": ""}
    if resource != "accounts":
        expected["search"] = ""
    if resource == "tags":
        expected.update(used_with_tags="", used_with_categories="")
    assert dict(wire.requests[0].url.params) == expected


BAD_COMMON = [
    (key, value, exc)
    for key in ("page", "per_page")
    for value, exc in [
        (True, TypeError),
        (1.0, TypeError),
        ("10", TypeError),
        (None, TypeError),
        (-1, ValueError),
    ]
]
BAD_COMMON += [("per_page", 9, ValueError), ("per_page", 501, ValueError)]
BAD_COMMON += [
    ("since", v, e)
    for v, e in [
        (1, TypeError),
        (False, TypeError),
        ("", ValueError),
        (" \t\n", ValueError),
    ]
]
BAD_COMMON += [("include_deleted", v, TypeError) for v in (0, 1, "true", [], {})]


def sequence_bad():
    """Bad sequence arguments; a fresh list, so each row gets its own iterator."""
    return [
        ("x", TypeError),
        (b"x", TypeError),
        (42, TypeError),
        ({"a"}, TypeError),
        ({"a": 1}, TypeError),
        ([1], TypeError),
        ([True], TypeError),
        ([None], TypeError),
        ([""], ValueError),
        ([" \t"], ValueError),
        (["a,b"], ValueError),
    ]


BAD_COMMON += [("ids", v, e) for v, e in sequence_bad()]
BAD_RESOURCE = [
    ("accounts", "status", v, e)
    for v, e in [
        (True, TypeError),
        (1, TypeError),
        ("ACTIVE", ValueError),
        ("", ValueError),
        ("future", ValueError),
    ]
]
BAD_RESOURCE += [
    (r, "type", v, e)
    for r in ("categories", "tags")
    for v, e in [
        (1, TypeError),
        (True, TypeError),
        ("Expense", ValueError),
        ("", ValueError),
        ("future", ValueError),
    ]
]
BAD_RESOURCE += [
    (r, "search", v, TypeError) for r in ("categories", "tags") for v in (1, False, [])
]
BAD_RESOURCE += [
    ("tags", k, v, e)
    for k in ("categories", "used_with_tags", "used_with_categories")
    for v, e in (sequence_bad() if k == "categories" else sequence_bad()[::4])
]
BAD_RESOURCE += [
    ("tags", "used_with_tags_min", v, e)
    for v, e in [
        (True, TypeError),
        (1.0, TypeError),
        ("1", TypeError),
        (0, ValueError),
        (-1, ValueError),
    ]
]


# Shared arguments: every case on tags, one per key on accounts and categories.
@pytest.mark.parametrize(
    "resource,key,value,exc",
    [
        (r, k, v, e)
        for r, _, _ in RESOURCES
        for k, v, e in (BAD_COMMON if r == "tags" else one_per_key(BAD_COMMON))
    ]
    + BAD_RESOURCE,
)
def test_invalid_query_rejected_before_io(resource, key, value, exc):
    wire = Wire([])
    kwargs = {key: value}
    if key == "used_with_tags_min":
        kwargs["used_with_tags"] = ["x"]
    with make(wire) as client, pytest.raises(exc):
        read(client, resource, "list", **kwargs)
    assert wire.requests == []


@pytest.mark.parametrize("tags", [None, []])
def test_min_requires_nonempty_tags(tags):
    wire = Wire([])
    with make(wire) as client, pytest.raises(ValueError):
        client.tags.list(used_with_tags=tags, used_with_tags_min=1)
    assert not wire.requests


@pytest.mark.parametrize("resource,model,default", RESOURCES)
@pytest.mark.parametrize(
    "identifier,exc",
    [
        (None, TypeError),
        (1, TypeError),
        (True, TypeError),
        (b"x", TypeError),
        ("", ValueError),
        (" \t", ValueError),
        (".", ValueError),
        ("..", ValueError),
    ],
)
def test_invalid_id(resource, model, default, identifier, exc):
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        getattr(client, resource).get(identifier)
    assert not wire.requests


@pytest.mark.parametrize("resource,model,default", RESOURCES)
@pytest.mark.parametrize(
    "identifier",
    [
        "a/b",
        "%2F",
        "a?secret=1",
        "a#fragment",
        "雪",
        " x ",
        "//evil.invalid/x",
        "../x",
        "a\\b",
    ],
)
def test_id_is_one_literal_path_segment(resource, model, default, identifier):
    wire = Wire([reply()])
    with make(wire) as client:
        getattr(client, resource).get(identifier)
    url = wire.requests[0].url
    assert url.host == "api.toshl.com"
    assert url.query == b""
    assert url.fragment == ""
    assert url.raw_path == ("/" + resource + "/" + quote(identifier, safe="")).encode()


@pytest.mark.parametrize("resource,method", READS)
@pytest.mark.parametrize("deleted", [None, True, False, 0, 1])
def test_null_tombstones_and_unknown_enums(resource, method, deleted):
    payload = {
        "id": "",
        "name": None,
        "modified": None,
        "deleted": deleted,
        "type": "future-type",
    }
    if resource == "accounts":
        payload.update(
            status="future-status",
            balance=None,
            initial_balance=None,
            limit=None,
            currency=None,
        )
    if resource == "tags":
        payload["category"] = None
    wire = Wire([reply(body_for(method, payload))])
    with make(wire) as client:
        result = read(client, resource, method)
        obj = result[0] if method == "list" else result
        assert obj.id == ""
        assert obj.type == "future-type"
        assert obj.deleted is (None if deleted is None else bool(deleted))
        for field, value in payload.items():
            if value is None:
                assert getattr(obj, field) is None
        if resource == "accounts":
            assert obj.status == "future-status"


@pytest.mark.parametrize("resource,method", READS)
def test_extras_recursive_precision_and_privacy(resource, method, caplog):
    caplog.set_level(logging.DEBUG)
    raw = (
        '{"id":"'
        + SECRET
        + '","name":"'
        + SECRET
        + '","modified":" opaque ","extra":{"secret":"'
        + SECRET
        + '"},"counts":{"total":3},"count":2,"unknown":[1,0.12345678901234567890123456789,{"n":-0.000000000000000000001}]}'
    ).encode()
    wire = Wire([reply(b"[" + raw + b"]" if method == "list" else raw)])
    with make(wire) as client:
        result = read(client, resource, method)
        obj = result[0] if method == "list" else result
        assert obj.name == SECRET
        assert obj.modified == " opaque "
        assert obj.extra == {
            "extra": {"secret": SECRET},
            "counts": {"total": 3},
            "count": 2,
            "unknown": [
                1,
                Decimal("0.12345678901234567890123456789"),
                {"n": Decimal("-0.000000000000000000001")},
            ],
        }
        assert type(obj.extra["unknown"][0]) is int
        for value in (obj, getattr(client, resource), client):
            assert SECRET not in repr(value) + str(value)
            assert TOKEN not in repr(value) + str(value)
    assert not [r for r in caplog.records if r.name.startswith("toshl")]


@pytest.mark.parametrize("method", ["get", "list"])
def test_money_currency_exact_and_safe(method):
    raw = b'{"id":"x","balance":12345678901234567890.1234567890123456789,"initial_balance":-42,"limit":0,"currency":{"code":"FUTURE","rate":0.123456789012345678901,"main_rate":2,"fixed":false,"extra":{"x":1.25}}}'
    wire = Wire([reply(b"[" + raw + b"]" if method == "list" else raw)])
    with make(wire) as client:
        result = read(client, "accounts", method)
    obj = result[0] if method == "list" else result
    assert obj.balance == Decimal("12345678901234567890.1234567890123456789")
    assert obj.initial_balance == Decimal(-42)
    assert obj.limit == Decimal(0)
    assert all(
        type(getattr(obj, key)) is Decimal
        for key in ("balance", "initial_balance", "limit")
    )
    currency = obj.currency
    assert isinstance(currency, sdk.Currency) and dataclasses.is_dataclass(currency)
    assert currency.code == "FUTURE" and currency.fixed is False
    assert currency.rate == Decimal("0.123456789012345678901")
    assert type(currency.main_rate) is Decimal and currency.main_rate == 2
    assert currency.extra == {"extra": {"x": Decimal("1.25")}}
    assert "12345678901234567890" not in repr(obj) + str(obj)
    assert "0.123456789012345678901" not in repr(currency) + str(currency)


@pytest.mark.parametrize("resource,model,default", RESOURCES)
def test_list_order_duplicates_and_tombstones(resource, model, default):
    payload = [{"id": "b", "deleted": True}, {"id": "a"}, {"id": "b"}]
    wire = Wire([reply(json.dumps(payload).encode()), reply(b"[]")])
    with make(wire) as client:
        result = read(client, resource, "list")
        assert [x.id for x in result] == ["b", "a", "b"]
        assert result[0].deleted is True
        assert read(client, resource, "list") == []


BAD_FIELDS = [("id", v) for v in (None, 1, False, [], {})]
BAD_FIELDS += [(k, v) for k in ("name", "modified", "type") for v in (1, False, [], {})]
BAD_FIELDS += [("deleted", v) for v in (0.0, 1.0, 2, -1, "false", [], {})]
# Common fields: every case on tags, one per field on accounts and categories.
MODEL_BAD = [
    (r, k, v)
    for r, _, _ in RESOURCES
    for k, v in (BAD_FIELDS if r == "tags" else one_per_key(BAD_FIELDS))
]
MODEL_BAD += [("accounts", "status", v) for v in (1, True, [], {})]
MODEL_BAD += [("tags", "category", v) for v in (1, True, [], {})]
MODEL_BAD += [
    ("accounts", k, v)
    for k in ("balance", "initial_balance", "limit")
    for v in (True, False, "1.23", [], {}, float("nan"), float("inf"), -float("inf"))
]
MODEL_BAD += [
    ("accounts", "currency", v)
    for v in ("EUR", [], 1, True, {}, {"code": None}, {"code": 1}, {"code": True})
]
MODEL_BAD += [
    ("accounts", "currency", {"code": "EUR", k: v})
    for k in ("rate", "main_rate")
    for v in (True, "1.2", [], {}, float("nan"), float("inf"))
]
MODEL_BAD += [
    ("accounts", "currency", {"code": "EUR", "fixed": v})
    for v in (0, 1, "true", [], {})
]


# Every case through list (a malformed element after a valid one); get shares
# the parser and runs one case per resource and field.
MODEL_BAD_ROWS = [(*case, "list") for case in MODEL_BAD]
MODEL_BAD_ROWS += [
    (*case, "get")
    for case in {(r, k): (r, k, v) for r, k, v in reversed(MODEL_BAD)}.values()
]


@pytest.mark.parametrize("resource,key,value,method", MODEL_BAD_ROWS)
def test_malformed_known_fields_fail_whole_response_without_retry(
    resource, key, value, method
):
    obj = {"id": "x", key: value}
    payload = [{"id": "valid"}, obj] if method == "list" else obj
    wire = Wire([reply(json.dumps(payload).encode())])
    with make(wire) as client, pytest.raises(errors.ResponseDecodeError) as caught:
        read(client, resource, method)
    assert len(wire.requests) == 1
    assert SECRET not in repr(caught.value) + str(caught.value)


SHAPES_BAD = [
    b"null",
    b"42",
    b'"secret"',
    b"truncated{",
    b'{"name":"missing-id"}',
    b"[{},null]",
    b"[1]",
    b"",
]


@pytest.mark.parametrize(
    "resource,method,body",
    read_rows(SHAPES_BAD, [b"null", b"[1]"], depth=(("tags", "list"), ("tags", "get"))),
)
def test_invalid_shapes_json(resource, method, body):
    wire = Wire([reply(body)])
    with make(wire) as client, pytest.raises(errors.ResponseDecodeError):
        read(client, resource, method)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("resource,method", READS)
def test_wrong_container(resource, method):
    wire = Wire([reply(b'{"id":"x"}' if method == "list" else b'[{"id":"x"}]')])
    with make(wire) as client, pytest.raises(errors.ResponseDecodeError):
        read(client, resource, method)


STATUS_CASES = [
    (200, None),
    (201, errors.ResponseDecodeError),
    (204, errors.ResponseDecodeError),
    (206, errors.ResponseDecodeError),
    (301, errors.HTTPError),
    (307, errors.HTTPError),
    (400, errors.ValidationError),
    (401, errors.AuthenticationError),
    (403, errors.PermissionDeniedError),
    (404, errors.NotFoundError),
    (409, errors.ConflictError),
    (418, errors.HTTPError),
    (501, errors.ServerError),
]


# Issue #2's status grid: in full on tags.list, a smoke pair on the other reads.
@pytest.mark.parametrize(
    "resource,method,status,exception",
    read_rows(STATUS_CASES, [STATUS_CASES[0], STATUS_CASES[9]]),
)
def test_status_errors_no_retry_and_rate_limit(resource, method, status, exception):
    payload = (
        body_for(method)
        if status == 200
        else json.dumps(
            {"id": SECRET, "description": SECRET, "fields": [{"field": SECRET}]}
        ).encode()
    )
    wire = Wire(
        [
            reply(
                payload,
                status,
                {
                    "X-RateLimit-Limit": "99",
                    "X-RateLimit-Remaining": "8",
                    "Location": "https://evil.invalid/",
                },
            )
        ]
    )
    with make(wire) as client:
        assert client.rate_limit is None
        if exception is None:
            read(client, resource, method)
        else:
            with pytest.raises(exception) as caught:
                read(client, resource, method)
            assert SECRET not in str(caught.value) + repr(caught.value)
            if isinstance(caught.value, errors.HTTPError):
                assert caught.value.status_code == status
                assert caught.value.error_id == SECRET
                assert caught.value.description == SECRET
                assert caught.value.fields == [{"field": SECRET}]
        assert client.rate_limit.limit == 99 and client.rate_limit.remaining == 8
    assert len(wire.requests) == 1


RETRY_CASES = [
    (failure, injected)
    for failure in [429, 500, 502, 503, 504, httpx.ConnectError, httpx.ReadTimeout]
    for injected in [False, True]
]


@pytest.mark.parametrize(
    "resource,method,failure,injected",
    read_rows(RETRY_CASES, [(503, False), (httpx.ConnectError, True)]),
)
def test_retry_shared_transport(resource, method, failure, injected):
    first = (
        reply(b"{}", failure, {"Retry-After": "2", "X-RateLimit-Remaining": "0"})
        if isinstance(failure, int)
        else failure
    )
    wire = Wire(
        [first, reply(body_for(method), headers={"X-RateLimit-Remaining": "7"})]
    )
    delays = []
    policy = sdk.RetryPolicy(
        max_retries=1, initial_backoff=4, jitter=lambda: 0.5, sleep=delays.append
    )
    outer = httpx.Client(transport=wire) if injected else None
    client = (
        sdk.ToshlClient(token=TOKEN, http_client=outer, retry=policy)
        if injected
        else make(wire, retry=policy)
    )
    try:
        read(client, resource, method)
        assert delays == [2]
        assert len(wire.requests) == 2
        assert all(r.is_closed for r in wire.responses)
        assert client.rate_limit.remaining == 7
        assert wire.requests[0].url == wire.requests[1].url
    finally:
        client.close()
        if outer:
            assert not outer.is_closed
            outer.close()


@pytest.mark.parametrize("resource,method", READS)
@pytest.mark.parametrize("budget", [0, 3])
def test_retry_exhaustion_and_budget(resource, method, budget):
    wire = Wire([reply(b"{}", 429, {"Retry-After": "2"})] * 2)
    delays = []
    with (
        make(
            wire,
            retry=sdk.RetryPolicy(
                max_retries=1, wait_budget=budget, sleep=delays.append
            ),
        ) as client,
        pytest.raises(errors.RateLimitError) as caught,
    ):
        read(client, resource, method)
    assert delays == ([] if budget == 0 else [2])
    assert len(wire.requests) == (1 if budget == 0 else 2)
    assert caught.value.retry_after == 2


@pytest.mark.parametrize("resource,method", READS)
@pytest.mark.parametrize("timeout", [None, 9.0, httpx.Timeout(8, connect=2)])
def test_injected_auth_timeout_redirect_and_lifecycle(resource, method, timeout):
    wire = Wire(
        [
            reply(body_for(method)),
            reply(b"{}", 302, {"Location": "https://evil.invalid/"}),
        ]
    )
    with httpx.Client(
        transport=wire,
        base_url="https://evil.invalid/",
        auth=("wrong", "wrong"),
        follow_redirects=True,
        timeout=77,
    ) as outer:
        client = sdk.ToshlClient(
            token=TOKEN,
            http_client=outer,
            timeout=timeout,
            retry=sdk.RetryPolicy(max_retries=0),
        )
        read(client, resource, method)
        with pytest.raises(errors.HTTPError):
            read(client, resource, method)
        client.close()
        client.close()
        assert not outer.is_closed
        with pytest.raises(RuntimeError):
            read(client, resource, method)
        assert len(wire.requests) == 2
        for request in wire.requests:
            assert request.url.host == "api.toshl.com"
            assert (
                request.headers["authorization"]
                == "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
            )
            expected = (
                {"connect": 5, "pool": 5, "read": 30, "write": 30}
                if timeout is None
                else (
                    timeout.as_dict()
                    if isinstance(timeout, httpx.Timeout)
                    else dict.fromkeys(("connect", "pool", "read", "write"), 9)
                )
            )
            assert request.extensions["timeout"] == expected


@pytest.mark.parametrize("resource,method", READS)
def test_owned_context_closes_after_error(resource, method):
    wire = Wire([reply(b"bad-json")])
    with pytest.raises(errors.ResponseDecodeError), make(wire) as client:
        read(client, resource, method)
    assert wire.closed
    with pytest.raises(RuntimeError):
        read(client, resource, method)
    assert len(wire.requests) == 1


@pytest.mark.parametrize(
    "resource,key,value",
    [("accounts", "status", s) for s in ("active", "inactive", "archived")]
    + [(r, "type", t) for r in ("tags", "categories") for t in ("income", "expense")],
)
def test_allowed_filter_values(resource, key, value):
    wire = Wire([reply(b"[]")])
    with make(wire) as client:
        read(client, resource, "list", page=0, per_page=10, **{key: value})
    assert wire.requests[0].url.params[key] == value
    assert wire.requests[0].url.params["per_page"] == "10"


@pytest.mark.parametrize("method", ["get", "list"])
@pytest.mark.parametrize(
    "currency",
    [{"code": "UNKNOWN"}, {"code": "", "rate": None, "main_rate": None, "fixed": None}],
)
def test_currency_missing_and_null_optional_fields(method, currency):
    wire = Wire([reply(body_for(method, {"id": "x", "currency": currency}))])
    with make(wire) as client:
        result = read(client, "accounts", method)
    obj = result[0] if method == "list" else result
    assert obj.currency.code == currency["code"]
    assert obj.currency.rate is None
    assert obj.currency.main_rate is None
    assert obj.currency.fixed is None
    assert obj.currency.extra == {}
    assert obj.balance is None and obj.initial_balance is None and obj.limit is None


@pytest.mark.parametrize("resource,method", READS)
@pytest.mark.parametrize(
    "failure,exception",
    [
        (httpx.ConnectError, errors.ConnectionError),
        (httpx.ConnectTimeout, errors.TimeoutError),
        (httpx.ReadTimeout, errors.TimeoutError),
        (httpx.WriteTimeout, errors.TimeoutError),
        (httpx.PoolTimeout, errors.TimeoutError),
    ],
)
def test_transport_error_exhaustion_privacy(resource, method, failure, exception):
    wire = Wire([failure, failure, failure])
    delays = []
    with make(
        wire, retry=sdk.RetryPolicy(sleep=delays.append, jitter=lambda: 0)
    ) as client:
        with pytest.raises(exception) as caught:
            read(client, resource, method)
        assert client.rate_limit is None
    assert len(wire.requests) == 3 and delays == [0, 0]
    assert isinstance(caught.value.transport_error, failure)
    assert caught.value.__cause__ is None
    assert SECRET not in str(caught.value) + repr(caught.value)
    assert TOKEN not in str(caught.value) + repr(caught.value)


@pytest.mark.parametrize("resource,method", READS)
def test_rate_limit_updates_at_retry_and_resets(resource, method):
    wire = Wire(
        [
            reply(
                b"{}", 503, {"X-RateLimit-Limit": "120", "X-RateLimit-Remaining": "0"}
            ),
            reply(
                body_for(method),
                headers={"X-RateLimit-Limit": "bad", "X-RateLimit-Remaining": "5"},
            ),
            reply(body_for(method)),
        ]
    )
    snapshots = []
    client = make(
        wire,
        retry=sdk.RetryPolicy(
            sleep=lambda _: snapshots.append(client.rate_limit), jitter=lambda: 0
        ),
    )
    with client:
        read(client, resource, method)
        assert [(x.limit, x.remaining) for x in snapshots] == [(120, 0)]
        assert client.rate_limit.limit is None and client.rate_limit.remaining == 5
        read(client, resource, method)
        assert client.rate_limit is None


@pytest.mark.parametrize("resource,method", READS)
def test_error_raw_body_and_query_privacy(resource, method, caplog):
    caplog.set_level(logging.DEBUG)
    wire = Wire([reply(SECRET.encode(), 400)])
    with make(wire) as client:
        with pytest.raises(errors.ValidationError) as caught:
            operation = getattr(getattr(client, resource), method)
            if method == "list":
                operation(since=SECRET, ids=[SECRET])
            else:
                operation(SECRET)
        assert caught.value.error_id is None and caught.value.description is None
        assert caught.value.fields == []
        assert SECRET not in str(caught.value) + repr(caught.value)
        assert TOKEN not in str(caught.value) + repr(caught.value)
    assert not [r for r in caplog.records if r.name.startswith("toshl")]


@pytest.mark.parametrize("name", ["Account", "Category", "Tag", "Currency"])
def test_public_model_exports(name):
    model = getattr(sdk, name)
    assert isinstance(model, type)
    assert dataclasses.is_dataclass(model)


@pytest.mark.parametrize("resource,method", READS)
def test_decode_error_redacts_payload(resource, method, caplog):
    caplog.set_level(logging.DEBUG)
    wire = Wire(
        [reply(body_for(method, {"id": SECRET, "name": [SECRET], "extra": SECRET}))]
    )
    with make(wire) as client, pytest.raises(errors.ResponseDecodeError) as caught:
        read(client, resource, method)
    assert SECRET not in str(caught.value) + repr(caught.value)
    assert TOKEN not in str(caught.value) + repr(caught.value)
    assert not [r for r in caplog.records if r.name.startswith("toshl")]
