"""Issue #34: Hypothesis property tests for core invariants.

Additive to the frozen grids: each property states one contract invariant over
generated inputs, and keeps the most important grid cases as @example so the
boundaries stay pinned. Public API only, injected mock transports, injected
sleep and clock, no sockets. Runs derandomized, so every run is identical.
"""

import base64
import datetime
import email.utils
import json
import re
import time
from decimal import Decimal

import httpx
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

import toshl_sdk as sdk
from toshl_sdk import errors

from _support import Num, no_sleep, texts, wire_json

settings.register_profile(
    "toshl-properties",
    derandomize=True,
    max_examples=500,
    deadline=None,
    database=None,
    print_blob=False,
)
PROPERTY = settings.get_profile("toshl-properties")

TOKEN = "synthetic-private-token-issue34"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
NOW = 1_700_000_000.0
LIMIT = Decimal(10) ** 15
LOCATION = ("Location", "/entries/n-1")


class Wire(httpx.MockTransport):
    """Answers scripted ``(status, content, headers)`` steps, recording requests."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.requests = []
        super().__init__(self.handle)

    def handle(self, request):
        self.requests.append(request)
        assert len(self.requests) <= len(self.steps), "unexpected request"
        status, content, headers = self.steps[len(self.requests) - 1]
        if isinstance(content, str):
            content = content.encode()
        return httpx.Response(status, content=content, headers=list(headers))


def make(wire, retry=None):
    retry = retry or sdk.RetryPolicy(max_retries=0, sleep=no_sleep)
    return sdk.ToshlClient(token=TOKEN, transport=wire, retry=retry)


def create_request(**overrides):
    fields = {
        "amount": Decimal("1"),
        "currency": "EUR",
        "date": datetime.date(2026, 1, 2),
        "account": "acc-1",
        "category": "cat-1",
    }
    return sdk.EntryCreate(**(fields | overrides))


# --- Decimal decode and encode (#3, #5, #8) ---

# Any finite JSON number token (RFC 8259 grammar), with bounded lengths.
JSON_NUMBERS = st.from_regex(
    r"-?(0|[1-9][0-9]{0,40})(\.[0-9]{1,40})?([eE][+-]?[0-9]{1,3})?", fullmatch=True
).filter(
    # issue-5.md Unspecified: "The sign of an integer `-0` token."
    lambda token: token != "-0"
)


def same_decimal(value, token):
    """Exact digits, exponent and sign of the token, not just numeric equality."""
    assert type(value) is Decimal
    assert value.as_tuple() == Decimal(token).as_tuple()


@PROPERTY
@given(token=JSON_NUMBERS)
@example(token="-0.0")
@example(token="1.10")
@example(token="0.00")
@example(token="1E+2")
@example(token="1e2")
@example(token="-2.5e-3")
@example(token="100000000000000000000000000000")
@example(token="-0.123456789012345678901234567890")
def test_json_number_decodes_to_the_exact_decimal(token):
    obj = '{"id":"e-1","amount":%s,"currency":{"code":"EUR","rate":%s}}' % (
        token,
        token,
    )
    with make(Wire([(200, obj, [])])) as client:
        entry = client.entries.get("e-1")
    same_decimal(entry.amount, token)
    same_decimal(entry.currency.rate, token)


# #8 accepts finite amounts strictly inside (-10^15, 10^15).
AMOUNTS = st.decimals(allow_nan=False, allow_infinity=False).filter(
    # issue-5.md Unspecified: "The sign of an integer `-0` token." Its echo is
    # that token, so Decimal("-0") (exponent 0) is left out; -0.0 stays.
    lambda value: abs(value) < LIMIT and str(value) != "-0"
)


@PROPERTY
@given(amount=AMOUNTS)
@example(amount=Decimal("1.10"))
@example(amount=Decimal("-0.0"))
@example(amount=Decimal("1E+2"))
@example(amount=Decimal("-1E-30"))
@example(amount=Decimal("999999999999999.99"))
@example(amount=Decimal("-999999999999999.999999"))
@example(amount=Decimal("0.1000000000000000055511151231257827"))
def test_amount_encode_decode_round_trip(amount):
    # The server echoes the number tokens it received back as the created entry.
    sent = []

    def echo(request):
        sent.append(request.content)
        tokens = json.loads(request.content, parse_float=str, parse_int=str)
        body = '{"id":"n-1","amount":%s,"extra":{"k":%s}}' % (
            tokens["amount"],
            tokens["extra"]["k"],
        )
        return httpx.Response(201, content=body.encode(), headers=[LOCATION])

    request = create_request(amount=amount, custom={"k": amount})
    with make(httpx.MockTransport(echo)) as client:
        created = client.entries.create(request)
    assert len(sent) == 1
    body = wire_json(sent[0])
    assert body["amount"] == Num(str(amount))
    assert body["extra"] == {"k": Num(str(amount))}
    same_decimal(created.entry.amount, str(amount))
    # The wire "extra" object is read back as extra["extra"]. Free-form values
    # keep fractional tokens as Decimal but integer tokens as int (#3), so only
    # a fractional token round-trips as a Decimal there.
    echoed = created.entry.extra["extra"]["k"]
    if re.fullmatch(r"-?[0-9]+", str(amount)):
        assert type(echoed) is int and echoed == int(amount)
    else:
        same_decimal(echoed, str(amount))


@PROPERTY
@given(
    amount=st.decimals(min_value=LIMIT, allow_nan=False, allow_infinity=False),
    negative=st.booleans(),
)
@example(amount=LIMIT, negative=False)
@example(amount=LIMIT, negative=True)
@example(amount=Decimal(10) ** 20, negative=False)
def test_amount_outside_range_sends_nothing(amount, negative):
    wire = Wire([])
    with make(wire) as client:
        with pytest.raises((TypeError, ValueError)):
            client.entries.create(
                create_request(amount=-amount if negative else amount)
            )
    assert wire.requests == []


# --- Link parsing and origin safety (#4) ---

RELATIONS = {"next": 0, "previous": 1, "prev": 1, "first": 2, "last": 3}
PAGE_DIGITS = st.from_regex(r"[0-9]{1,6}", fullmatch=True)


def random_case(draw, word):
    flips = draw(st.lists(st.booleans(), min_size=len(word), max_size=len(word)))
    return "".join(c.upper() if f else c for c, f in zip(word, flips, strict=True))


@st.composite
def link_headers(draw):
    """Link fields giving each of the four relations at most one target.

    Returns (header field values, expected relation pages).
    """
    slots = draw(st.permutations([0, 1, 2, 3]))
    groups = draw(
        st.lists(st.integers(1, 4), min_size=0, max_size=4).filter(
            lambda sizes: sum(sizes) <= 4
        )
    )
    expected = [None, None, None, None]
    fields = []
    position = 0
    for size in groups:
        page = draw(PAGE_DIGITS)
        names = []
        for slot in slots[position : position + size]:
            expected[slot] = int(page)
            word = [
                "next",
                draw(st.sampled_from(["prev", "previous"])),
                "first",
                "last",
            ]
            names.append(random_case(draw, word[slot]))
        position += size
        if draw(st.booleans()):
            names.insert(draw(st.integers(0, len(names))), "alternate")
        target = draw(
            st.sampled_from(
                [
                    f"/tags?page={page}",
                    f"https://api.toshl.com/tags?page={page}",
                    f"tags?per_page=10&page={page}",
                ]
            )
        )
        quoted = len(names) > 1 or draw(st.booleans())
        relation = " ".join(names)
        relation = f'"{relation}"' if quoted else relation
        space = draw(st.sampled_from(["", " "]))
        fields.append(f"<{target}>{space};{space}rel={relation}")
    if draw(st.booleans()) and fields:
        fields = [", ".join(fields)]
    return fields, tuple(expected)


@PROPERTY
@given(case=link_headers())
@example(case=(['</tags?page=005>; rel="next"'], (5, None, None, None)))
@example(case=(['</tags?page=9>; rel="next last"'], (9, None, None, 9)))
@example(case=(['</tags?page=1>; rel="First  LAST"'], (None, None, 1, 1)))
@example(
    case=(["</tags?page=5>; rel=next", "</tags?page=3>;rel=prev"], (5, 3, None, None))
)
@example(case=([], (None, None, None, None)))
def test_link_relations_give_page_numbers(case):
    fields, expected = case
    wire = Wire([(200, "[]", [("Link", field) for field in fields])])
    with make(wire) as client:
        page = client.tags.list_page(page=4)
    assert (page.next_page, page.previous_page, page.first_page, page.last_page) == (
        expected
    )
    assert len(wire.requests) == 1


def assert_on_origin(request):
    assert request.method == "GET"
    assert request.url.scheme == "https"
    assert request.url.host == "api.toshl.com"
    assert request.url.port is None
    assert request.url.userinfo == b""
    assert request.url.raw_path.split(b"?")[0] == b"/tags"
    assert request.headers["authorization"] == AUTH


SCHEMES = {"https": True, "http": False, "ftp": False}
HOSTS = {
    "api.toshl.com": True,
    "API.Toshl.COM": True,
    "evil.invalid": False,
    "api.toshl.com.": False,
    "api.toshl.com.evil.invalid": False,
    "x.api.toshl.com": False,
    "127.0.0.1": False,
}
PORTS = {"": True, ":443": True, ":80": False, ":444": False, ":8443": False}
USERINFO = {"": True, "user@": False, "user:pass@": False, "api.toshl.com@": False}
PATHS = {
    "/tags": True,
    "/tags/": False,
    "/TAGS": False,
    "/%74ags": False,
    "/tags%2F": False,
    "/tags/x": False,
    "/me": False,
}
FRAGMENTS = {"": True, "#frag": False}
FORMS = ["absolute", "relative", "protocol-relative"]


@PROPERTY
@given(
    form=st.sampled_from(FORMS),
    scheme=st.sampled_from(sorted(SCHEMES)),
    userinfo=st.sampled_from(sorted(USERINFO)),
    host=st.sampled_from(sorted(HOSTS)),
    port=st.sampled_from(sorted(PORTS)),
    path=st.sampled_from(sorted(PATHS)),
    digits=PAGE_DIGITS,
    fragment=st.sampled_from(sorted(FRAGMENTS)),
)
@example("absolute", "https", "", "evil.invalid", "", "/tags", "1", "")
@example("absolute", "https", "", "api.toshl.com.", "", "/tags", "1", "")
@example("absolute", "http", "", "api.toshl.com", "", "/tags", "1", "")
@example("absolute", "https", "", "api.toshl.com", ":8443", "/tags", "1", "")
@example("absolute", "https", "user:pass@", "api.toshl.com", "", "/tags", "1", "")
@example("absolute", "https", "api.toshl.com@", "evil.invalid", "", "/tags", "1", "")
@example("protocol-relative", "https", "", "evil.invalid", "", "/tags", "1", "")
@example("relative", "https", "", "api.toshl.com", "", "/tags/", "1", "")
@example("relative", "https", "", "api.toshl.com", "", "/%74ags", "1", "")
@example("relative", "https", "", "api.toshl.com", "", "/tags", "1", "#frag")
@example("absolute", "https", "", "API.Toshl.COM", ":443", "/tags", "7", "")
@example("relative", "https", "", "api.toshl.com", "", "/tags", "0", "")
def test_next_link_is_followed_only_when_safe(
    form, scheme, userinfo, host, port, path, digits, fragment
):
    authority = f"{userinfo}{host}{port}"
    if form == "absolute":
        target = f"{scheme}://{authority}{path}?page={digits}{fragment}"
        safe = SCHEMES[scheme] and USERINFO[userinfo] and HOSTS[host] and PORTS[port]
    elif form == "protocol-relative":
        target = f"//{authority}{path}?page={digits}{fragment}"
        safe = USERINFO[userinfo] and HOSTS[host] and PORTS[port]
    else:
        target = f"{path}?page={digits}{fragment}"
        safe = True
    safe = safe and PATHS[path] and FRAGMENTS[fragment]
    wire = Wire(
        [
            (200, '[{"id":"a"}]', [("Link", f'<{target}>; rel="next"')]),
            (200, '[{"id":"b"}]', []),
        ]
    )
    with make(wire) as client:
        iterator = client.tags.iter_all()
        if safe and int(digits) != 0:
            assert [tag.id for tag in iterator] == ["a", "b"]
            assert wire.requests[1].url.params["page"] == str(int(digits))
        else:
            with pytest.raises(errors.PaginationError) as caught:
                list(iterator)
            # Page 0 is the start page, so a safe link to it repeats a page.
            reasons = {"repeated"} if safe else {"unsafe", "malformed"}
            assert caught.value.reason in reasons
            assert len(wire.requests) == 1
    for request in wire.requests:
        assert_on_origin(request)


@PROPERTY
@given(
    target=st.text(st.characters(min_codepoint=0x20, max_codepoint=0x7E), max_size=60)
)
@example(target="//evil.invalid/tags?page=1")
@example(target="https://evil.invalid\\@api.toshl.com/tags?page=1")
@example(target="https:\\\\evil.invalid\\tags?page=1")
@example(target="https://api.toshl.com.evil.invalid/tags?page=1")
@example(target="/tags?page=1&q=a b")
def test_no_link_target_moves_a_request_off_origin(target):
    wire = Wire(
        [
            (200, '[{"id":"a"}]', [("Link", f'<{target}>; rel="next"')]),
            (200, "[]", []),
        ]
    )
    with make(wire) as client:
        try:
            list(client.tags.iter_all())
        except errors.PaginationError:
            assert len(wire.requests) == 1
    for request in wire.requests:
        assert_on_origin(request)
    if len(wire.requests) == 2:
        assert re.fullmatch(r"[0-9]+", wire.requests[1].url.params["page"])


# --- Retry-After parsing (#2) ---


def retry_policy(sleeps, **overrides):
    return sdk.RetryPolicy(
        sleep=sleeps.append, clock=lambda: NOW, jitter=lambda: 0.5, **overrides
    )


@PROPERTY
@given(
    digits=st.from_regex(r"[0-9]{1,25}", fullmatch=True),
    budget=st.integers(0, 10**6),
)
@example(digits="0", budget=0)
@example(digits="3", budget=30)
@example(digits="007", budget=30)
@example(digits="20", budget=20)
@example(digits="25", budget=24)
@example(digits="99999999999999999999", budget=30)
def test_retry_after_delta_seconds(digits, budget):
    delay = int(digits)
    sleeps = []
    wire = Wire(
        [(503, "{}", [("Retry-After", digits)]), (200, '{"id":"person-1"}', [])]
    )
    retry = retry_policy(sleeps, max_retries=1, wait_budget=budget)
    with make(wire, retry) as client:
        if delay <= budget:
            assert client.me.get().id == "person-1"
            assert sleeps == [delay]
            assert len(wire.requests) == 2
        else:
            with pytest.raises(errors.ServerError) as caught:
                client.me.get()
            assert caught.value.retry_after == float(delay)
            assert sleeps == []
            assert len(wire.requests) == 1


# IMF-fixdate and the obsolete asctime form. The obsolete RFC 850 form is left
# out: its two-digit year needs a century rule that the contract does not set.
DATE_FORMATS = {
    "imf-fixdate": lambda when: email.utils.formatdate(when, usegmt=True),
    "asctime": lambda when: time.asctime(time.gmtime(when)),
}


@PROPERTY
@given(
    when=st.integers(0, 253402300799),  # 1970-01-01 to 9999-12-31, whole seconds
    now=st.floats(0, 253402300799, allow_nan=False),
    form=st.sampled_from(sorted(DATE_FORMATS)),
)
@example(when=int(NOW) + 7, now=NOW, form="imf-fixdate")
@example(when=int(NOW) + 7, now=NOW + 0.25, form="imf-fixdate")
@example(when=int(NOW), now=NOW, form="imf-fixdate")
@example(when=int(NOW) - 60, now=NOW, form="imf-fixdate")
@example(when=int(NOW) - 86400 * 400, now=NOW, form="imf-fixdate")
@example(when=int(NOW) + 7, now=NOW, form="asctime")
def test_retry_after_http_date_is_never_negative(when, now, form):
    header = DATE_FORMATS[form](when)
    wire = Wire([(429, "{}", [("Retry-After", header)])])
    retry = sdk.RetryPolicy(max_retries=0, sleep=no_sleep, clock=lambda: now)
    with make(wire, retry) as client:
        with pytest.raises(errors.RateLimitError) as caught:
            client.me.get()
    assert isinstance(caught.value.retry_after, float)
    assert caught.value.retry_after == pytest.approx(max(0.0, when - now))


NOT_DELTA_OR_DATE = st.one_of(
    # No digit at all: neither delta-seconds nor an HTTP-date.
    st.text(
        st.characters(
            min_codepoint=0x21, max_codepoint=0x7E, exclude_categories=("Nd",)
        ),
        max_size=12,
    ),
    # Digits with a sign, fraction, exponent or unit around them.
    st.builds(
        lambda head, digits, tail: head + digits + tail,
        st.sampled_from(["", "-", "+", "0x", "."]),
        st.from_regex(r"[0-9]{1,4}", fullmatch=True),
        st.sampled_from([".5", ".0", "e3", "s", "%", ",", "-"]),
    ).filter(lambda value: not value.isdigit()),
)


@PROPERTY
@given(value=NOT_DELTA_OR_DATE)
@example(value="")
@example(value="soon")
@example(value="-1")
@example(value="1.5")
@example(value="0.0")
@example(value="1e3")
@example(value="0x10")
@example(value="inf")
@example(value="NaN")
@example(value="Tue, 99 Nov 2023 22:13:27 GMT")
@example(value="2023-11-14T22:13:27Z")
def test_invalid_retry_after_is_none_and_backoff_applies(value):
    sleeps = []
    wire = Wire([(429, "{}", [("Retry-After", value)])] * 2)
    retry = retry_policy(sleeps, max_retries=1, initial_backoff=0.5)
    with make(wire, retry) as client:
        with pytest.raises(errors.RateLimitError) as caught:
            client.me.get()
    assert caught.value.retry_after is None
    assert sleeps == [0.25]


# --- Checkpoint to_json and from_json (#6) ---

RESOURCES = ["accounts", "categories", "tags", "entries"]
SCOPES = st.dictionaries(st.text(max_size=8), st.text(max_size=12), max_size=4).map(
    lambda pairs: tuple(sorted(pairs.items()))
)
VALUES = st.text(min_size=1, max_size=30).filter(lambda value: value.strip())
ODD_VALUE = " 2012-09-04 13:55:27.123 +&=?#%/雪 "
ENTRY_SCOPE = (("from", "2026-01-01"), ("to", "2026-01-31"))


@PROPERTY
@given(resource=st.sampled_from(RESOURCES), scope=SCOPES, value=VALUES)
@example(resource="entries", scope=ENTRY_SCOPE, value=ODD_VALUE)
@example(resource="tags", scope=(), value="v")
@example(resource="tags", scope=(("A", "2"), ("b", "1")), value="\tx\n")
@example(resource="accounts", scope=(("a", ""), ("b", " ")), value="0")
def test_checkpoint_json_round_trip(resource, scope, value):
    made = sdk.SyncCheckpoint(resource=resource, scope=scope, value=value)
    text = made.to_json()
    assert json.loads(text) == {
        "version": 1,
        "resource": resource,
        "scope": [list(pair) for pair in scope],
        "value": value,
    }
    back = sdk.SyncCheckpoint.from_json(text)
    assert back == made
    assert type(back.scope) is tuple
    assert all(type(pair) is tuple for pair in back.scope)
    assert back.to_json() == text


ALTERATIONS = st.one_of(
    st.tuples(
        st.just("add"),
        st.text(max_size=8).filter(
            lambda key: key not in {"version", "resource", "scope", "value"}
        ),
    ),
    st.tuples(
        st.just("drop"), st.sampled_from(["version", "resource", "scope", "value"])
    ),
    st.tuples(
        st.just("version"),
        st.one_of(
            st.integers().filter(lambda number: number != 1),
            st.just(1.0),
            st.just(True),
            st.just("1"),
            st.none(),
        ),
    ),
)


@PROPERTY
@given(
    resource=st.sampled_from(RESOURCES), scope=SCOPES, value=VALUES, change=ALTERATIONS
)
@example(resource="entries", scope=ENTRY_SCOPE, value="v", change=("add", "extra"))
@example(resource="entries", scope=ENTRY_SCOPE, value="v", change=("add", "since"))
@example(resource="entries", scope=ENTRY_SCOPE, value="v", change=("version", 2))
@example(resource="entries", scope=ENTRY_SCOPE, value="v", change=("version", 1.0))
@example(resource="entries", scope=ENTRY_SCOPE, value="v", change=("drop", "version"))
def test_checkpoint_from_json_rejects_any_other_shape(resource, scope, value, change):
    document = json.loads(
        sdk.SyncCheckpoint(resource=resource, scope=scope, value=value).to_json()
    )
    kind, argument = change
    if kind == "add":
        document[argument] = None
    elif kind == "drop":
        del document[argument]
    else:
        document["version"] = argument
    with pytest.raises(ValueError):
        sdk.SyncCheckpoint.from_json(json.dumps(document))


# --- Privacy of reprs (M1a, #2, #4, #5, #6, #8) ---

# The fixed prefix never occurs in an SDK repr, so a hit is always a leak.
MARKER = "zqx"
SECRETS = st.text(min_size=1, max_size=16).map(lambda tail: MARKER + tail)
HEADER_SECRETS = st.text(
    st.characters(min_codepoint=0x21, max_codepoint=0x7E), min_size=1, max_size=16
).map(lambda tail: MARKER + tail)
PRIVATE_AMOUNTS = st.builds(
    lambda digits, exponent: Decimal(digits).scaleb(-exponent),
    st.integers(10**7, 10**13),
    st.integers(0, 6),
)


def assert_private(rendered, *secrets):
    for secret in secrets:
        assert secret not in rendered
        assert repr(secret)[1:-1] not in rendered
        assert json.dumps(secret)[1:-1] not in rendered
    assert MARKER not in rendered


@PROPERTY
@given(secret=SECRETS, header_secret=HEADER_SECRETS, amount=PRIVATE_AMOUNTS)
@example(
    secret=MARKER + "-é☕", header_secret=MARKER + "-v", amount=Decimal("12345678.90")
)
def test_reprs_never_show_private_values(secret, header_secret, amount):
    obj = {
        "id": secret,
        "amount": str(amount),
        "desc": secret,
        "account": secret,
        "category": secret,
        "tags": [secret],
        "date": "2026-01-02",
        "modified": secret,
        "currency": {"code": "EUR"},
        "extra": {"note": secret},
    }
    entry_body = json.dumps(obj).replace(f'"{amount}"', str(amount))
    error_body = json.dumps(
        {
            "id": secret,
            "description": secret,
            "fields": [{"field": secret, "error": secret}],
        }
    )
    profile_body = json.dumps({"id": secret, "email": secret, "first_name": secret})
    wire = Wire(
        [
            (200, entry_body, []),
            (200, profile_body, [("X-RateLimit-Limit", "9")]),
            (400, error_body, [("Retry-After", "3")]),
            (
                200,
                json.dumps([{"id": secret, "name": secret}]),
                [
                    ("Toshl-Modified", header_secret),
                    ("Link", f'</tags?page=1&q={header_secret}>; rel="next"'),
                ],
            ),
        ]
    )
    rendered = []
    with make(wire) as client:
        entry = client.entries.get(secret)
        profile = client.me.get()
        with pytest.raises(errors.ValidationError) as caught:
            client.me.get()
        page = client.tags.list_page()
        rendered += [entry, profile, caught.value, page, client, client.rate_limit]
    create = create_request(
        amount=amount,
        desc=secret,
        account=secret,
        category=secret,
        tags=[secret.replace(",", "")],
        custom={secret: [secret, amount]},
    )
    update = sdk.EntryUpdate.from_entry(entry, desc=secret + "-new", amount=-amount)
    checkpoint = sdk.SyncCheckpoint(
        resource="entries", scope=(("from", secret), ("to", secret)), value=secret
    )
    rendered += [create, update, checkpoint]
    text = texts(*rendered)
    assert_private(text, secret, header_secret)
    assert str(amount) not in text
    assert str(-amount) not in text
