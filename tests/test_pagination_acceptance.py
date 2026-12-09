"""Issue #4: lazy pagination and page metadata; synthetic data, no network or sleeps."""

import base64
import collections.abc
import dataclasses
import inspect
import json
import logging
import re
import typing

import httpx
import pytest

import toshl_sdk as sdk
from toshl_sdk import errors

from _support import (
    drain,
    flat,
    in_depth,
    no_sleep,
    shape,
)

RESOURCES = [
    ("accounts", "Account", 200),
    ("categories", "Category", 200),
    ("tags", "Tag", 50),
]
NAMES = [r for r, _, _ in RESOURCES]
ITERATORS = ["iter_pages", "iter_all"]
METHODS = ["list_page", *ITERATORS]
TOKEN = "synthetic-private-token-issue4"
SECRET = "synthetic-private-marker-issue4"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ACCEPT = "application/vnd.toshl+json; version=1, application/json"
DEFAULT_TIMEOUT = {"connect": 5, "pool": 5, "read": 30, "write": 30}
REASONS = {"malformed", "unsafe", "repeated", "limit"}
# The contract names these conditions but does not map them to one reason;
# a stateful reason ("repeated", "limit") would be wrong for them.
LINK_DEFECT = {"malformed", "unsafe"}
PAGE_FIELDS = {
    "items",
    "page",
    "next_page",
    "previous_page",
    "first_page",
    "last_page",
    "rate_limit",
    "toshl_modified",
}


class Wire(httpx.MockTransport):
    """Answers scripted steps in order and records every request it receives."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.requests = []
        self.closed = False
        super().__init__(self.handle)

    def handle(self, request):
        self.requests.append(request)
        assert len(self.requests) <= len(self.steps), "unexpected request"
        step = self.steps[len(self.requests) - 1]
        if isinstance(step, type) and issubclass(step, Exception):
            raise step(SECRET, request=request)
        status, body, headers = step
        return httpx.Response(status, content=body, headers=headers)

    def close(self):
        self.closed = True
        super().close()


def body(*ids):
    return json.dumps([{"id": i} for i in ids]).encode()


def ok(*ids, links=(), headers=()):
    return 200, body(*ids), [("Link", value) for value in links] + list(headers)


def fail(status, headers=()):
    return status, b"{}", list(headers)


def rel(target, relation="next"):
    return f'<{target}>; rel="{relation}"'


def sub(text, resource):
    """Expand resource placeholders inside a scripted Link target."""
    return (
        text.replace("{R}", "%" + format(ord(resource[0]), "02X") + resource[1:])
        .replace("{U}", resource.upper())
        .replace("{r}", resource)
    )


NO_SLEEP = sdk.RetryPolicy(sleep=no_sleep)


def make(wire, **kwargs):
    kwargs.setdefault("retry", NO_SLEEP)
    return sdk.ToshlClient(token=TOKEN, transport=wire, **kwargs)


def call(client, resource, method, **kwargs):
    return getattr(getattr(client, resource), method)(**kwargs)


def pages_requested(wire):
    return [request.url.params["page"] for request in wire.requests]


def assert_on_origin(wire, resource, timeout=None):
    for request in wire.requests:
        assert request.method == "GET"
        assert request.url.scheme == "https"
        assert request.url.host == "api.toshl.com"
        assert request.url.port is None
        assert request.url.userinfo == b""
        assert request.url.fragment == ""
        assert request.url.raw_path.split(b"?")[0] == b"/" + resource.encode()
        assert request.headers["authorization"] == AUTH
        assert request.headers["accept"] == ACCEPT
        assert "if-none-match" not in request.headers
        assert "if-modified-since" not in request.headers
        assert request.extensions["timeout"] == (timeout or DEFAULT_TIMEOUT)


def relations(page):
    return (page.next_page, page.previous_page, page.first_page, page.last_page)


def first_page(client, resource, method, **kwargs):
    if method == "list_page":
        return call(client, resource, method, **kwargs)
    iterator = call(client, resource, method, **kwargs)
    page = next(iterator)
    iterator.close()
    return page


# Public API shape


def test_page_and_pagination_error_exports():
    page_type = sdk.Page
    assert isinstance(page_type, type)
    assert dataclasses.is_dataclass(page_type)
    assert page_type.__dataclass_params__.frozen
    assert PAGE_FIELDS <= {field.name for field in dataclasses.fields(page_type)}
    assert len(page_type.__parameters__) == 1
    for model in ("Account", "Category", "Tag"):
        assert typing.get_origin(page_type[getattr(sdk, model)]) is page_type
    assert isinstance(errors.PaginationError, type)
    assert issubclass(errors.PaginationError, errors.ResponseDecodeError)
    assert issubclass(errors.PaginationError, errors.ToshlError)


@pytest.mark.parametrize("resource", NAMES)
def test_signatures_mirror_list(resource):
    with make(Wire([])) as client:
        api = getattr(client, resource)
        base = shape(api.list)
        assert base and all(
            kind is inspect.Parameter.KEYWORD_ONLY for kind, _ in base.values()
        )
        assert shape(api.list_page) == base
        for method in ITERATORS:
            expected = dict(base, max_pages=(inspect.Parameter.KEYWORD_ONLY, 10_000))
            assert shape(getattr(api, method)) == expected
            default = inspect.signature(getattr(api, method)).parameters["max_pages"]
            assert type(default.default) is int


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", METHODS)
def test_keyword_only_and_exact_arguments(resource, method):
    wire = Wire([])
    with make(wire) as client:
        operation = getattr(getattr(client, resource), method)
        with pytest.raises(TypeError):
            operation(0)
        with pytest.raises(TypeError):
            operation(bogus=1)
        if method == "list_page":
            with pytest.raises(TypeError):
                operation(max_pages=1)
    assert wire.requests == []


# Single page reads


@pytest.mark.parametrize("resource,model,default", RESOURCES)
def test_list_page_one_request_with_metadata(resource, model, default):
    links = [
        rel(f"/{resource}?page=42"),
        rel(f"/{resource}?page=40", "prev"),
        rel(f"https://api.toshl.com/{resource}?page=0", "first"),
        rel("?page=99", "last"),
    ]
    headers = [
        ("X-RateLimit-Limit", "1000"),
        ("X-RateLimit-Remaining", "998"),
        ("Toshl-Modified", "2012-09-04 13:55:27.123"),
    ]
    wire = Wire([ok("b", "a", "b", links=links, headers=headers), ok()])
    with make(wire) as client:
        page = call(client, resource, "list_page", page=41, per_page=10)
        assert type(page) is sdk.Page
        assert type(page.items) is list
        assert all(type(item) is getattr(sdk, model) for item in page.items)
        assert [item.id for item in page.items] == ["b", "a", "b"]
        assert page.page == 41
        assert relations(page) == (42, 40, 0, 99)
        assert page.rate_limit == sdk.RateLimit(limit=1000, remaining=998)
        assert client.rate_limit == page.rate_limit
        assert page.toshl_modified == "2012-09-04 13:55:27.123"
        with pytest.raises(dataclasses.FrozenInstanceError):
            page.page = 0
        assert len(wire.requests) == 1
        empty = call(client, resource, "list_page")
        assert empty.items == [] and empty.page == 0
        assert relations(empty) == (None, None, None, None)
        assert empty.rate_limit is None and empty.toshl_modified is None
    assert [dict(r.url.params) for r in wire.requests] == [
        {"page": "41", "per_page": "10"},
        {"page": "0", "per_page": str(default)},
    ]
    assert_on_origin(wire, resource)


@pytest.mark.parametrize("resource", NAMES)
def test_list_is_unchanged_plain_single_page(resource):
    wire = Wire([ok("a", links=[rel(f"/{resource}?page=1")])])
    with make(wire) as client:
        result = call(client, resource, "list")
    assert type(result) is list
    assert [item.id for item in result] == ["a"]
    assert len(wire.requests) == 1


@pytest.mark.parametrize("resource", NAMES)
def test_list_page_retries_and_uses_final_response_metadata(resource):
    sleeps = []
    policy = sdk.RetryPolicy(max_retries=1, sleep=sleeps.append)
    wire = Wire(
        [
            fail(
                503,
                [
                    ("Retry-After", "0"),
                    ("X-RateLimit-Remaining", "5"),
                    ("Toshl-Modified", "stale"),
                    ("Link", rel(f"/{resource}?page=8")),
                ],
            ),
            ok(
                "a",
                links=[rel(f"/{resource}?page=1")],
                headers=[("Toshl-Modified", "m")],
            ),
        ]
    )
    with make(wire, retry=policy) as client:
        page = call(client, resource, "list_page")
        assert page.next_page == 1
        assert page.rate_limit is None
        assert client.rate_limit is None
        assert page.toshl_modified == "m"
    assert sleeps == [0]
    assert len(wire.requests) == 2


# Following next links


LINK_STYLES = {
    "query-only": "?page={n}",
    "absolute-path": "/{r}?page={n}",
    "relative-path": "{r}?page={n}",
    "absolute": "https://api.toshl.com/{r}?page={n}",
    "absolute-port-443": "https://api.toshl.com:443/{r}?page={n}",
    "absolute-host-case": "https://API.Toshl.COM/{r}?page={n}",
}


@pytest.mark.parametrize("resource,model,default", RESOURCES)
@pytest.mark.parametrize("style", sorted(LINK_STYLES))
@pytest.mark.parametrize("method", ITERATORS)
def test_iterates_multiple_pages(resource, model, default, style, method):
    def target(n):
        return sub(LINK_STYLES[style].replace("{n}", str(n)), resource)

    wire = Wire(
        [
            ok("a", "b", links=[rel(target(1))]),
            ok("b", links=[rel(target(2)), rel(target(0), "first")]),
            ok("c", links=[rel(target(1), "prev")]),
        ]
    )
    with make(wire) as client:
        yielded = list(call(client, resource, method))
    assert flat(method, yielded) == ["a", "b", "b", "c"]
    if method == "iter_pages":
        assert all(type(page) is sdk.Page for page in yielded)
        assert [page.page for page in yielded] == [0, 1, 2]
        assert [relations(page) for page in yielded] == [
            (1, None, None, None),
            (2, None, 0, None),
            (None, 1, None, None),
        ]
    else:
        assert all(type(item) is getattr(sdk, model) for item in yielded)
    assert pages_requested(wire) == ["0", "1", "2"]
    assert all(r.url.params["per_page"] == str(default) for r in wire.requests)
    assert_on_origin(wire, resource)


FILTERS = {
    "accounts": {
        "per_page": 10,
        "since": "opaque since",
        "ids": ["b", "a", "a"],
        "include_deleted": False,
        "status": "active",
    },
    "categories": {
        "per_page": 10,
        "since": "opaque since",
        "ids": [],
        "type": "expense",
        "search": "",
    },
    "tags": {
        "per_page": 10,
        "since": "opaque since",
        "ids": ["x"],
        "include_deleted": True,
        "categories": [],
        "used_with_tags": ["t1"],
        "used_with_tags_min": 1,
    },
}


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ITERATORS)
def test_effective_filters_win_and_link_keys_append(resource, method):
    kwargs = dict(FILTERS[resource], page=2)
    reference = Wire([ok()])
    with make(reference) as client:
        call(client, resource, "list", **kwargs)
    effective = reference.requests[0].url.params.multi_items()
    keys = [key for key, _ in effective]
    overrides = "&".join(f"{key}=999" for key in keys if key != "page")
    wire = Wire(
        [
            ok("a", links=[rel(f"/{resource}?cursor=c1&{overrides}&page=3&after=a2")]),
            ok("b", links=[rel("?after=a3&page=4")]),
            ok("c"),
        ]
    )
    with make(wire) as client:
        yielded = list(call(client, resource, method, **kwargs))
    assert flat(method, yielded) == ["a", "b", "c"]

    def replaced(page):
        return [(k, str(page) if k == "page" else v) for k, v in effective]

    queries = [request.url.params.multi_items() for request in wire.requests]
    assert queries == [
        effective,
        replaced(3) + [("cursor", "c1"), ("after", "a2")],
        replaced(4) + [("after", "a3")],
    ]
    assert_on_origin(wire, resource)


@pytest.mark.parametrize("resource", NAMES)
def test_empty_categories_and_comma_target_survive(resource):
    wire = Wire(
        [
            ok(
                "a", links=[f'</{resource}?page=1&categories=x&cursor=a,b>; rel="next"']
            ),
            ok("b"),
        ]
    )
    kwargs = {"categories": []} if resource == "tags" else {"ids": []}
    with make(wire) as client:
        assert flat("iter_all", call(client, resource, "iter_all", **kwargs)) == [
            "a",
            "b",
        ]
    second = wire.requests[1].url.params
    key = "categories" if resource == "tags" else "ids"
    assert second[key] == ""
    assert second["cursor"] == "a,b"
    if resource != "tags":
        assert second["categories"] == "x"


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ITERATORS)
def test_short_and_empty_pages_continue_until_no_next(resource, method):
    wire = Wire(
        [
            ok(links=[rel(f"/{resource}?page=1")]),
            ok("a", links=[rel(f"/{resource}?page=2")]),
            ok(links=[rel(f"/{resource}?page=7"), rel("?page=9", "last")]),
            ok(
                links=[
                    rel(f"/{resource}?page=0", "first"),
                    rel(f"/{resource}?page=8", "last"),
                ]
            ),
        ]
    )
    with make(wire) as client:
        yielded = list(call(client, resource, method, per_page=10))
    assert flat(method, yielded) == ["a"]
    if method == "iter_pages":
        assert [page.page for page in yielded] == [0, 1, 2, 7]
        assert [len(page.items) for page in yielded] == [0, 1, 0, 0]
    assert pages_requested(wire) == ["0", "1", "2", "7"]


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("start", [0, 5])
def test_start_page_and_server_order_with_duplicates(resource, start):
    wire = Wire(
        [
            ok("x", "y", "x", links=[rel(f"?page={start + 1}")]),
            ok("y", "x"),
        ]
    )
    with make(wire) as client:
        items = [item.id for item in call(client, resource, "iter_all", page=start)]
    assert items == ["x", "y", "x", "y", "x"]
    assert pages_requested(wire) == [str(start), str(start + 1)]


# Link parsing


PARSE_CASES = {
    "absent": ([], (None, None, None, None)),
    "separate-fields": (
        [
            rel("/{r}?page=5"),
            rel("/{r}?page=3", "prev"),
            rel("/{r}?page=0", "first"),
            rel("/{r}?page=9", "last"),
        ],
        (5, 3, 0, 9),
    ),
    "one-field-list": (
        [
            '</{r}?page=5>; rel="next", </{r}?page=3>; rel="previous", '
            '</{r}?page=9>; rel="last"'
        ],
        (5, 3, None, 9),
    ),
    "multi-valued-rel": (
        ['</{r}?page=9>; rel="next last"', '</{r}?page=0>; rel="first prev"'],
        (9, 0, 0, 9),
    ),
    "case-insensitive-rel": (
        [
            '</{r}?page=5>; rel="NEXT"',
            '</{r}?page=3>; rel="Prev"',
            '</{r}?page=1>; rel="First  LAST"',
        ],
        (5, 3, 1, 1),
    ),
    "previous-alias": (['</{r}?page=3>; rel="previous"'], (None, 3, None, None)),
    "unknown-ignored": (
        [
            '</{r}?page=7>; rel="nextpage"',
            '</{r}?page=8>; rel="alternate"',
            '</{r}?page=6>; rel="https://example.invalid/rel/next"',
            '</{r}?page=2>; rel="prefetch first"',
        ],
        (None, None, 2, None),
    ),
    "unquoted-token": (
        ["</{r}?page=5>; rel=next", "</{r}?page=3>;rel=prev"],
        (5, 3, None, None),
    ),
    "optional-whitespace": (
        ['</{r}?page=5> ; rel = "next" ,</{r}?page=9>;rel=last'],
        (5, None, None, 9),
    ),
    "quoted-delimiters": (
        ['</{r}?page=5>; title="a, </{r}?page=7>; rel=next"; rel="next"'],
        (5, None, None, None),
    ),
    "quoted-pair": (
        ['</{r}?page=5>; title="say \\"hi\\", ok; rel=last"; rel="next"'],
        (5, None, None, None),
    ),
    "comma-in-target": (
        ['</{r}?page=5&cursor=a,b>; rel="next", </{r}?page=9>; rel="last"'],
        (5, None, None, 9),
    ),
    "parameter-name-case": (['</{r}?page=5>; REL="next"'], (5, None, None, None)),
    "first-rel-param-wins": (
        ['</{r}?page=5>; rel="next"; rel="last"'],
        (5, None, None, None),
    ),
    "other-parameters": (
        ['</{r}?page=5>; type="application/json"; hreflang=en; rel="next"'],
        (5, None, None, None),
    ),
    "no-rel": (['</{r}?page=5>; title="next"'], (None, None, None, None)),
    "leading-zeros": (['</{r}?page=005>; rel="next"'], (5, None, None, None)),
    "invalid-non-next-relations": (
        [
            rel("/{r}?page=5"),
            rel("https://evil.invalid/{r}?page=1", "first"),
            rel("/{r}?page=x", "prev"),
            rel("/{r}?page=8&page=9", "last"),
        ],
        (5, None, None, None),
    ),
    "unsafe-non-next-relations": (
        [
            rel("http://api.toshl.com/{r}?page=0", "first"),
            rel("/other?page=3", "prev"),
            rel("/{r}/?page=9", "last"),
        ],
        (None, None, None, None),
    ),
}


# Every case on tags (also the subject of test_properties.py's link property);
# accounts and categories keep the cases that substitute their own path.
@pytest.mark.parametrize(
    "resource,case",
    in_depth(
        NAMES,
        sorted(PARSE_CASES),
        {"tags"},
        ["separate-fields", "unsafe-non-next-relations"],
    ),
)
@pytest.mark.parametrize("method", ["list_page", "iter_pages"])
def test_link_relations(resource, case, method):
    fields, expected = PARSE_CASES[case]
    wire = Wire([ok("a", links=[sub(field, resource) for field in fields])])
    with make(wire) as client:
        page = first_page(client, resource, method, page=4)
    assert page.page == 4
    assert relations(page) == expected
    assert [item.id for item in page.items] == ["a"]
    assert len(wire.requests) == 1


MALFORMED = {
    "no-angle-brackets": ['/{r}?page=5; rel="next"'],
    "unterminated-target": ['</{r}?page=5; rel="next"'],
    "unterminated-quote": ['</{r}?page=5>; rel="next'],
    "missing-semicolon": ['</{r}?page=5> rel="next"'],
    "empty-parameter-name": ['</{r}?page=5>; ="next"'],
    "missing-comma": ['</{r}?page=5>; rel="next" </{r}?page=9>; rel="last"'],
    "valid-then-invalid-field": [
        '</{r}?page=5>; rel="next", </{r}?page=0>; rel="first"',
        '</{r}?page=9>; rel="last',
    ],
}


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_malformed_link_header_gives_no_relations_in_list_page(resource, case):
    links = [sub(field, resource) for field in MALFORMED[case]]
    wire = Wire([ok("a", links=links)])
    with make(wire) as client:
        page = call(client, resource, "list_page")
    assert relations(page) == (None, None, None, None)
    assert [item.id for item in page.items] == ["a"]
    assert len(wire.requests) == 1


@pytest.mark.parametrize(
    "resource,case",
    in_depth(NAMES, sorted(MALFORMED), {"tags"}, ["unterminated-quote"]),
)
@pytest.mark.parametrize("method", ITERATORS)
def test_malformed_link_header_stops_iteration(resource, case, method):
    links = [sub(field, resource) for field in MALFORMED[case]]
    wire = Wire([ok("a", links=links)])
    with make(wire) as client:
        yielded, exc = drain(call(client, resource, method))
    assert type(exc) is errors.PaginationError
    assert exc.reason == "malformed"
    assert flat(method, yielded) in ([], ["a"])
    assert len(wire.requests) == 1


# Hostile and invalid next targets


UNSAFE = {
    "foreign-host": "https://evil.invalid/{r}?page=1",
    "host-suffix": "https://api.toshl.com.evil.invalid/{r}?page=1",
    "host-trailing-dot": "https://api.toshl.com./{r}?page=1",
    "subdomain": "https://x.api.toshl.com/{r}?page=1",
    "ip-host": "https://127.0.0.1/{r}?page=1",
    "http": "http://api.toshl.com/{r}?page=1",
    "other-scheme": "ftp://api.toshl.com/{r}?page=1",
    "port": "https://api.toshl.com:8443/{r}?page=1",
    "port-80": "https://api.toshl.com:80/{r}?page=1",
    "userinfo": "https://user:pass@api.toshl.com/{r}?page=1",
    "user-only": "https://user@api.toshl.com/{r}?page=1",
    "userinfo-foreign": "https://api.toshl.com@evil.invalid/{r}?page=1",
    "protocol-relative": "//evil.invalid/{r}?page=1",
    "other-resource": "/me?page=1",
    "sibling-relative": "me?page=1",
    "sub-path": "/{r}/x?page=1",
    "trailing-slash": "/{r}/?page=1",
    "percent-encoded-path": "/{R}?page=1",
    "encoded-slash": "/{r}%2F?page=1",
    "path-case": "/{U}?page=1",
    "fragment": "/{r}?page=1#frag",
}
SUSPICIOUS = {
    "space": "/{r}?page=1&q=a b",
    "leading-space": " /{r}?page=1",
    "tab": "/{r}?page=1&q=\t",
    "control": "/{r}?page=1&q=\x01",
    "backslash-path": "/{r}\\?page=1",
    "backslash-host": "https:\\\\evil.invalid\\{r}?page=1",
    "backslash-userinfo": "https://evil.invalid\\@api.toshl.com/{r}?page=1",
}
BAD_PAGE = {
    "missing": "/{r}?per_page=10",
    "no-query": "/{r}",
    "empty": "/{r}?page=",
    "letters": "/{r}?page=one",
    "negative": "/{r}?page=-1",
    "plus": "/{r}?page=+1",
    "decimal": "/{r}?page=1.0",
    "hex": "/{r}?page=0x1",
    "non-ascii-digit": "/{r}?page=%D9%A1",
    "two-equal": "/{r}?page=1&page=1",
    "two-different": "/{r}?page=1&page=2",
}
INVALID_NEXT = (
    [(name, target, {"unsafe"}) for name, target in UNSAFE.items()]
    + [(name, target, LINK_DEFECT) for name, target in SUSPICIOUS.items()]
    + [(name, target, LINK_DEFECT) for name, target in BAD_PAGE.items()]
)


# Every target on tags (with test_properties.py's origin properties); one per
# defect group plus path cases on accounts and categories.
INVALID_NEXT_SMOKE = [
    case
    for case in INVALID_NEXT
    if case[0]
    in {
        "foreign-host",
        "protocol-relative",
        "sub-path",
        "path-case",
        "backslash-userinfo",
        "letters",
    }
]
INVALID_NEXT_ROWS = in_depth(NAMES, INVALID_NEXT, {"tags"}, INVALID_NEXT_SMOKE)
INVALID_NEXT_IDS = [f"{resource}-{name}" for resource, name, _, _ in INVALID_NEXT_ROWS]


@pytest.mark.parametrize(
    "resource,name,target,reasons", INVALID_NEXT_ROWS, ids=INVALID_NEXT_IDS
)
def test_invalid_next_is_none_in_list_page(resource, name, target, reasons):
    wire = Wire([ok("a", links=[rel(sub(target, resource))])])
    with make(wire) as client:
        page = call(client, resource, "list_page")
    assert page.next_page is None
    assert len(wire.requests) == 1
    assert_on_origin(wire, resource)


@pytest.mark.parametrize(
    "resource,name,target,reasons", INVALID_NEXT_ROWS, ids=INVALID_NEXT_IDS
)
@pytest.mark.parametrize("method", ITERATORS)
@pytest.mark.parametrize("depth", [0, 1])
def test_invalid_next_is_never_requested(
    resource, name, target, reasons, method, depth
):
    steps = [ok("a", links=[rel(f"/{resource}?page=1")])] if depth else []
    steps.append(ok("b", links=[rel(sub(target, resource))]))
    wire = Wire(steps)
    with make(wire) as client:
        yielded, exc = drain(call(client, resource, method))
    assert type(exc) is errors.PaginationError
    assert exc.reason in reasons
    before = ["a"] if depth else []
    assert flat(method, yielded) in (before, before + ["b"])
    assert len(wire.requests) == depth + 1
    assert_on_origin(wire, resource)


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize(
    "query", ["page=1&cursor=a&cursor=b", "page=1&per_page=10&per_page=20"]
)
@pytest.mark.parametrize("method", ITERATORS)
def test_duplicate_link_query_keys_are_malformed(resource, query, method):
    wire = Wire([ok("a", links=[rel(f"/{resource}?{query}")])])
    with make(wire) as client:
        yielded, exc = drain(call(client, resource, method))
    assert type(exc) is errors.PaginationError
    assert exc.reason == "malformed"
    assert len(wire.requests) == 1


DISTINCT_NEXT = {
    "different-pages": ['</{r}?page=1>; rel="next"', '</{r}?page=2>; rel="next"'],
    "same-page-other-query": [
        '</{r}?page=1>; rel="next"',
        '</{r}?page=1&cursor=x>; rel="next"',
    ],
    "one-field": ['</{r}?page=1>; rel="next", </{r}?page=2>; rel="next last"'],
}


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("case", sorted(DISTINCT_NEXT))
@pytest.mark.parametrize("method", ITERATORS)
def test_several_distinct_next_targets_stop(resource, case, method):
    links = [sub(field, resource) for field in DISTINCT_NEXT[case]]
    wire = Wire([ok("a", links=links)])
    with make(wire) as client:
        yielded, exc = drain(call(client, resource, method))
    assert type(exc) is errors.PaginationError
    assert exc.reason in LINK_DEFECT
    assert len(wire.requests) == 1


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ITERATORS)
def test_identical_next_targets_are_one_next(resource, method):
    target = f"/{resource}?page=1"
    wire = Wire([ok("a", links=[rel(target), f'<{target}>; rel="next last"']), ok("b")])
    with make(wire) as client:
        assert flat(method, list(call(client, resource, method))) == ["a", "b"]
    assert pages_requested(wire) == ["0", "1"]


REPEATED = {
    "start-page": (3, ["?page=3"]),
    "cycle-to-start": (0, ["?page=1", "?page=0"]),
    "same-number-other-target": (0, ["?page=1", "?page=1&cursor=x"]),
    "leading-zero": (0, ["?page=1", "?page=2", "?page=01"]),
}


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("case", sorted(REPEATED))
@pytest.mark.parametrize("method", ITERATORS)
def test_repeated_page_is_never_requested(resource, case, method):
    start, nexts = REPEATED[case]
    wire = Wire([ok(f"i{n}", links=[rel(t)]) for n, t in enumerate(nexts)])
    with make(wire) as client:
        yielded, exc = drain(call(client, resource, method, page=start))
    assert type(exc) is errors.PaginationError
    assert exc.reason == "repeated"
    ids = [f"i{n}" for n in range(len(nexts))]
    assert flat(method, yielded) in (ids[:-1], ids)
    assert len(wire.requests) == len(nexts)
    assert pages_requested(wire)[0] == str(start)


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ITERATORS)
@pytest.mark.parametrize("max_pages", [1, 3])
def test_page_bound_stops_before_extra_request(resource, method, max_pages):
    wire = Wire([ok(f"i{n}", links=[rel(f"?page={n + 1}")]) for n in range(max_pages)])
    with make(wire) as client:
        yielded, exc = drain(call(client, resource, method, max_pages=max_pages))
    assert type(exc) is errors.PaginationError
    assert exc.reason == "limit"
    ids = [f"i{n}" for n in range(max_pages)]
    assert flat(method, yielded) in (ids[:-1], ids)
    assert len(wire.requests) == max_pages


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ITERATORS)
@pytest.mark.parametrize("max_pages", [1, 3])
def test_page_bound_allows_exactly_max_pages(resource, method, max_pages):
    steps = [ok(f"i{n}", links=[rel(f"?page={n + 1}")]) for n in range(max_pages - 1)]
    wire = Wire([*steps, ok("last", links=[rel("?page=0", "first")])])
    with make(wire) as client:
        yielded = list(call(client, resource, method, max_pages=max_pages, page=0))
    assert flat(method, yielded)[-1] == "last"
    assert len(wire.requests) == max_pages


# Validation at call time


BAD_ARGS = [
    ("page", True, TypeError),
    ("page", "1", TypeError),
    ("page", None, TypeError),
    ("page", -1, ValueError),
    ("per_page", 1.5, TypeError),
    ("per_page", 9, ValueError),
    ("per_page", 501, ValueError),
    ("since", 5, TypeError),
    ("since", " ", ValueError),
    ("include_deleted", 1, TypeError),
    ("ids", "a", TypeError),
    ("ids", [1], TypeError),
    ("ids", [""], ValueError),
    ("ids", ["a,b"], ValueError),
]
BAD_ARGS_BY_RESOURCE = [(r, {k: v}, e) for r in NAMES for k, v, e in BAD_ARGS]
BAD_ARGS_BY_RESOURCE += [
    ("accounts", {"status": "ACTIVE"}, ValueError),
    ("accounts", {"status": 1}, TypeError),
    ("categories", {"type": "future"}, ValueError),
    ("categories", {"search": 1}, TypeError),
    ("tags", {"type": "Expense"}, ValueError),
    ("tags", {"categories": "x"}, TypeError),
    ("tags", {"used_with_categories": ["a,b"]}, ValueError),
    ("tags", {"used_with_tags_min": 1}, ValueError),
    ("tags", {"used_with_tags_min": 0, "used_with_tags": ["t"]}, ValueError),
    ("tags", {"used_with_tags_min": True, "used_with_tags": ["t"]}, TypeError),
]


# Shared arguments: every method on tags, list_page on accounts and categories.
# Resource-specific arguments run on every method.
BAD_ARG_ROWS = [
    (resource, kwargs, exc, method)
    for resource, kwargs, exc in BAD_ARGS_BY_RESOURCE
    for method in METHODS
    if resource == "tags"
    or method == "list_page"
    or (resource, kwargs, exc)
    not in [(r, {k: v}, e) for r in NAMES for k, v, e in BAD_ARGS]
]


@pytest.mark.parametrize("resource,kwargs,exc,method", BAD_ARG_ROWS)
def test_invalid_arguments_rejected_at_call_time(resource, kwargs, exc, method):
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        call(client, resource, method, **kwargs)
    assert wire.requests == []


MAX_PAGES_BAD = [
    (True, TypeError),
    (False, TypeError),
    (1.0, TypeError),
    ("2", TypeError),
    (None, TypeError),
    (0, ValueError),
    (-1, ValueError),
]


@pytest.mark.parametrize(
    "resource,value,exc",
    in_depth(NAMES, MAX_PAGES_BAD, {"tags"}, [MAX_PAGES_BAD[0], MAX_PAGES_BAD[5]]),
)
@pytest.mark.parametrize("method", ITERATORS)
def test_max_pages_validated_at_call_time(resource, method, value, exc):
    wire = Wire([])
    with make(wire) as client, pytest.raises(exc):
        call(client, resource, method, max_pages=value)
    assert wire.requests == []


# Laziness, early termination, retries


@pytest.mark.parametrize("resource", NAMES)
def test_iter_all_is_lazy_per_page(resource):
    wire = Wire([ok("a", "b", links=[rel("?page=1")]), ok("c")])
    with make(wire) as client:
        iterator = call(client, resource, "iter_all")
        assert isinstance(iterator, collections.abc.Iterator)
        assert iter(iterator) is iterator
        assert wire.requests == []
        assert next(iterator).id == "a"
        assert len(wire.requests) == 1
        assert next(iterator).id == "b"
        assert len(wire.requests) == 1
        assert next(iterator).id == "c"
        assert len(wire.requests) == 2
        with pytest.raises(StopIteration):
            next(iterator)
    assert len(wire.requests) == 2


@pytest.mark.parametrize("resource", NAMES)
def test_iter_pages_is_lazy_per_page(resource):
    wire = Wire([ok("a", links=[rel("?page=1")]), ok("b")])
    with make(wire) as client:
        iterator = call(client, resource, "iter_pages")
        assert isinstance(iterator, collections.abc.Iterator)
        assert wire.requests == []
        assert next(iterator).page == 0
        assert len(wire.requests) == 1
        assert next(iterator).page == 1
        assert len(wire.requests) == 2
        with pytest.raises(StopIteration):
            next(iterator)


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ITERATORS)
@pytest.mark.parametrize("stop", ["break", "close"])
def test_early_termination_sends_nothing_more(resource, method, stop):
    wire = Wire([ok("a", "b", links=[rel("?page=1")])])
    with make(wire) as client:
        iterator = call(client, resource, method)
        if stop == "break":
            for _ in iterator:
                break
        else:
            next(iterator)
            iterator.close()
        del iterator
    assert len(wire.requests) == 1


@pytest.mark.parametrize("resource", NAMES)
def test_each_page_has_own_attempts_budget_and_rate_limit(resource):
    sleeps = []
    policy = sdk.RetryPolicy(
        max_retries=1,
        wait_budget=1.0,
        sleep=sleeps.append,
        clock=lambda: 0.0,
        jitter=lambda: 1.0,
    )
    wire = Wire(
        [
            fail(
                503,
                [
                    ("Retry-After", "1"),
                    ("X-RateLimit-Limit", "100"),
                    ("X-RateLimit-Remaining", "10"),
                ],
            ),
            ok(
                "a",
                links=[rel("?page=1")],
                headers=[("X-RateLimit-Limit", "100"), ("X-RateLimit-Remaining", "9")],
            ),
            fail(429, [("Retry-After", "1"), ("X-RateLimit-Remaining", "8")]),
            ok("b", headers=[("X-RateLimit-Remaining", "7")]),
        ]
    )
    with make(wire, retry=policy) as client:
        iterator = call(client, resource, "iter_pages")
        first = next(iterator)
        assert first.rate_limit == sdk.RateLimit(limit=100, remaining=9)
        assert client.rate_limit == first.rate_limit
        assert len(wire.requests) == 2 and sleeps == [1]
        second = next(iterator)
        assert second.rate_limit == sdk.RateLimit(limit=None, remaining=7)
        assert client.rate_limit == second.rate_limit
        assert [item.id for item in second.items] == ["b"]
        assert len(wire.requests) == 4 and sleeps == [1, 1]
        with pytest.raises(StopIteration):
            next(iterator)
    assert pages_requested(wire) == ["0", "0", "1", "1"]
    assert_on_origin(wire, resource)


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ITERATORS)
def test_backoff_restarts_for_each_page(resource, method):
    sleeps = []
    policy = sdk.RetryPolicy(
        max_retries=2, initial_backoff=0.5, jitter=lambda: 0.5, sleep=sleeps.append
    )
    wire = Wire(
        [
            httpx.ConnectError,
            ok("a", links=[rel("?page=1")]),
            httpx.ReadTimeout,
            ok("b"),
        ]
    )
    with make(wire, retry=policy) as client:
        assert flat(method, list(call(client, resource, method))) == ["a", "b"]
    assert sleeps == [0.25, 0.25]
    assert len(wire.requests) == 4


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ITERATORS)
@pytest.mark.parametrize("retry_after", ["0", "5"])
def test_retry_exhaustion_mid_iteration_propagates(resource, method, retry_after):
    sleeps = []
    policy = sdk.RetryPolicy(max_retries=1, wait_budget=1.0, sleep=sleeps.append)
    failure = fail(503, [("Retry-After", retry_after)])
    wire = Wire([ok("a", links=[rel("?page=1")]), failure, failure])
    with make(wire, retry=policy) as client:
        yielded, exc = drain(call(client, resource, method))
    assert type(exc) is errors.ServerError
    assert exc.status_code == 503
    assert flat(method, yielded) == ["a"]
    if retry_after == "0":
        assert sleeps == [0] and len(wire.requests) == 3
    else:
        assert sleeps == [] and len(wire.requests) == 2


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ITERATORS)
@pytest.mark.parametrize(
    "failure",
    [
        (200, b"not json", []),
        (200, b'{"id":"x"}', []),
        (200, b'[{"id":1}]', []),
        (200, b'[{"id":"ok"}, null]', []),
        (203, b"[]", []),
    ],
)
def test_decode_failures_mid_iteration_never_retry(resource, method, failure):
    wire = Wire([ok("a", links=[rel("?page=1")]), failure])
    with make(wire) as client:
        yielded, exc = drain(call(client, resource, method))
    assert isinstance(exc, errors.ResponseDecodeError)
    assert flat(method, yielded) == ["a"]
    assert len(wire.requests) == 2


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", METHODS)
def test_first_page_decode_failure_never_retries(resource, method):
    wire = Wire([(200, b'{"id":"x"}', [("Link", rel("?page=1"))])])
    with make(wire) as client, pytest.raises(errors.ResponseDecodeError):
        result = call(client, resource, method)
        if method != "list_page":
            next(result)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ITERATORS)
@pytest.mark.parametrize(
    "status,headers,exception",
    [
        (404, [], errors.NotFoundError),
        (401, [], errors.AuthenticationError),
        (304, [("ETag", '"e"')], errors.HTTPError),
        (302, [("Location", "https://evil.invalid/")], errors.HTTPError),
    ],
)
def test_http_errors_mid_iteration_propagate(
    resource, method, status, headers, exception
):
    wire = Wire([ok("a", links=[rel("?page=1")]), fail(status, headers)])
    with make(wire) as client:
        yielded, exc = drain(call(client, resource, method))
    assert type(exc) is exception
    assert exc.status_code == status
    assert flat(method, yielded) == ["a"]
    assert len(wire.requests) == 2
    assert_on_origin(wire, resource)


@pytest.mark.parametrize("resource", NAMES)
def test_no_conditional_requests_on_later_pages(resource):
    validators = [
        ("ETag", '"abc"'),
        ("Last-Modified", "Tue, 04 Sep 2012 13:55:27 GMT"),
        ("Toshl-Modified", "2012-09-04 13:55:27.123"),
    ]
    wire = Wire([ok("a", links=[rel("?page=1")], headers=validators), ok("b")])
    with make(wire) as client:
        assert len(list(call(client, resource, "iter_pages"))) == 2
    assert_on_origin(wire, resource)


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("timeout", [None, 2.5])
def test_injected_client_cannot_redirect_later_pages(resource, timeout):
    wire = Wire(
        [ok("a", links=[rel(f"https://api.toshl.com/{resource}?page=1")]), ok("b")]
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
            token=TOKEN, http_client=outer, timeout=timeout, retry=NO_SLEEP
        )
        assert flat("iter_all", call(client, resource, "iter_all")) == ["a", "b"]
        client.close()
        assert not outer.is_closed
    expected = None if timeout is None else dict.fromkeys(DEFAULT_TIMEOUT, 2.5)
    assert_on_origin(wire, resource, timeout=expected)
    assert all("leak" not in request.url.params for request in wire.requests)


# Metadata


MODIFIED = {
    "absent": ([], None),
    "verbatim": ([("Toshl-Modified", "2012-09-04 13:55:27.123")], None),
    "opaque": ([("Toshl-Modified", "not-a-date; , =x")], None),
    "zero": ([("Toshl-Modified", "0")], None),
    "iso": ([("Toshl-Modified", "2012-09-04T13:55:27+02:00")], None),
    "lowercase-name": ([("toshl-modified", "v")], "v"),
    "empty": ([("Toshl-Modified", "")], None),
    "two-equal-fields": ([("Toshl-Modified", "a"), ("Toshl-Modified", "a")], None),
    "two-different-fields": (
        [("Toshl-Modified", "a"), ("Toshl-Modified", "b")],
        None,
    ),
}
VERBATIM = {"verbatim", "opaque", "zero", "iso"}


@pytest.mark.parametrize(
    "resource,case",
    in_depth(NAMES, sorted(MODIFIED), {"tags"}, ["verbatim", "two-different-fields"]),
)
@pytest.mark.parametrize("method", ["list_page", "iter_pages"])
def test_toshl_modified(resource, case, method):
    headers, expected = MODIFIED[case]
    if case in VERBATIM:
        expected = headers[0][1]
    wire = Wire([ok("a", headers=headers)])
    with make(wire) as client:
        page = first_page(client, resource, method)
    assert page.toshl_modified == expected
    assert len(wire.requests) == 1


@pytest.mark.parametrize("resource", NAMES)
def test_toshl_modified_is_per_page(resource):
    wire = Wire(
        [
            ok("a", links=[rel("?page=1")], headers=[("Toshl-Modified", "one")]),
            ok("b", links=[rel("?page=2")]),
            ok("c", headers=[("Toshl-Modified", "three")]),
        ]
    )
    with make(wire) as client:
        pages = list(call(client, resource, "iter_pages"))
    assert [page.toshl_modified for page in pages] == ["one", None, "three"]


RATE_LIMITS = [
    ([("X-RateLimit-Limit", "10"), ("X-RateLimit-Remaining", "0")], (10, 0)),
    ([("X-RateLimit-Limit", "1.5"), ("X-RateLimit-Remaining", "3")], (None, 3)),
    ([("X-RateLimit-Limit", "4"), ("X-RateLimit-Remaining", "-1")], (4, None)),
    ([("X-RateLimit-Limit", "x"), ("X-RateLimit-Remaining", "")], None),
    ([], None),
]


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("headers,expected", RATE_LIMITS)
@pytest.mark.parametrize("method", ["list_page", "iter_pages"])
def test_page_rate_limit_parsing(resource, headers, expected, method):
    wire = Wire([ok("a", headers=headers)])
    with make(wire) as client:
        page = first_page(client, resource, method)
        want = None if expected is None else sdk.RateLimit(*expected)
        assert page.rate_limit == want
        assert client.rate_limit == want


# Lifecycle


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("injected", [False, True])
def test_close_mid_iteration_yields_received_items_only(resource, injected):
    wire = Wire([ok("a", "b", links=[rel("?page=1")])])
    outer = httpx.Client(transport=wire) if injected else None
    client = (
        sdk.ToshlClient(token=TOKEN, http_client=outer, retry=NO_SLEEP)
        if injected
        else make(wire)
    )
    iterator = call(client, resource, "iter_all")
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


@pytest.mark.parametrize("resource", NAMES)
def test_context_exit_mid_iter_pages_blocks_next_fetch(resource):
    wire = Wire([ok("a", links=[rel("?page=1")])])
    with make(wire) as client:
        iterator = call(client, resource, "iter_pages")
        assert [item.id for item in next(iterator).items] == ["a"]
    with pytest.raises(RuntimeError):
        next(iterator)
    assert len(wire.requests) == 1


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", METHODS)
def test_closed_client_sends_nothing(resource, method):
    wire = Wire([])
    client = make(wire)
    client.close()
    with pytest.raises(RuntimeError):
        result = call(client, resource, method)
        if method != "list_page":
            next(result)
    assert wire.requests == []


# Privacy


def scenario(resource, reason, marker):
    """Steps and kwargs that end in PaginationError(reason), carrying marker."""
    item = f'[{{"id":"{marker}","name":"{marker}"}}]'.encode()
    headers = [("Toshl-Modified", marker)]
    if reason == "unsafe":
        link = rel(f"https://{marker}.invalid/{resource}?page=1&q={marker}")
        return [(200, item, [("Link", link), *headers])], {}
    if reason == "malformed":
        link = f'</{resource}?page=1&q={marker}>; rel="next'
        return [(200, item, [("Link", link), *headers])], {}
    if reason == "repeated":
        link = rel(f"/{resource}?page=0&q={marker}")
        return [(200, item, [("Link", link), *headers])], {}
    link = rel(f"/{resource}?page=1&q={marker}")
    return [(200, item, [("Link", link), *headers])], {"max_pages": 1}


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("reason", sorted(REASONS))
@pytest.mark.parametrize("method", ITERATORS)
def test_pagination_error_is_fixed_and_private(resource, reason, method, caplog):
    caplog.set_level(logging.DEBUG)
    rendered = []
    for marker in (SECRET + "a", SECRET + "b"):
        steps, kwargs = scenario(resource, reason, marker)
        wire = Wire(steps)
        with make(wire) as client:
            iterator = call(client, resource, method, **kwargs)
            yielded, exc = drain(iterator)
            assert SECRET not in repr(iterator) + str(iterator)
        assert type(exc) is errors.PaginationError
        assert exc.reason == reason
        text = str(exc) + repr(exc)
        for leak in (SECRET, TOKEN, "evil", "q=", ".invalid"):
            assert leak not in text
        rendered.append((str(exc), repr(exc)))
        assert len(wire.requests) == 1
    assert rendered[0] == rendered[1]
    assert not [r for r in caplog.records if r.name.startswith("toshl")]


@pytest.mark.parametrize("resource", NAMES)
@pytest.mark.parametrize("method", ["list_page", "iter_pages"])
def test_page_repr_shows_only_count_and_page_numbers(resource, method, caplog):
    caplog.set_level(logging.DEBUG)
    items = json.dumps(
        [{"id": SECRET + str(n), "name": SECRET, "balance": 31415} for n in range(3)]
    ).encode()
    headers = [
        ("Link", rel(f"/{resource}?page=42&q={SECRET}")),
        ("Link", rel(f"/{resource}?page=40&q={SECRET}", "prev")),
        ("Link", rel(f"/{resource}?page=11", "first")),
        ("Link", rel(f"/{resource}?page=99", "last")),
        ("Toshl-Modified", SECRET + "-modified"),
        ("X-RateLimit-Limit", "987654"),
        ("X-RateLimit-Remaining", "876543"),
    ]
    wire = Wire([(200, items, headers)])
    with make(wire) as client:
        page = first_page(client, resource, method, page=41)
        assert relations(page) == (42, 40, 11, 99)
        assert page.toshl_modified == SECRET + "-modified"
        for text in (repr(page), str(page)):
            for leak in (SECRET, TOKEN, "q=", "api.toshl.com", "987654", "876543"):
                assert leak not in text
            assert "31415" not in text
        numbers = set(re.findall(r"\d+", repr(page)))
        assert {"3", "41", "42", "40", "11", "99"} <= numbers
        for value in (getattr(client, resource), client):
            assert SECRET not in repr(value) + str(value)
    assert not [r for r in caplog.records if r.name.startswith("toshl")]


@pytest.mark.parametrize("resource", NAMES)
def test_iteration_emits_no_sdk_logs(resource, caplog):
    caplog.set_level(logging.DEBUG)
    wire = Wire(
        [
            ok(SECRET, links=[rel(f"?page=1&q={SECRET}")]),
            ok(SECRET, links=[rel(f"https://{SECRET}.invalid/x?page=2")]),
        ]
    )
    with make(wire) as client:
        drain(call(client, resource, "iter_all"))
    assert not [r for r in caplog.records if r.name.startswith("toshl")]
