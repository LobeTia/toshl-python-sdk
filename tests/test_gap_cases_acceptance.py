"""Cases the tech-debt review found missing (TEST-2, TEST-3, TEST-5 to TEST-8).

Synthetic data only: mock transports, injected clocks and policies, no
network or sleeps. Each group names the finding it closes; rows added to
existing grids (hostile links, HTTP-date times, the 300 status) live in
those files.
"""

import datetime
import json
from decimal import Decimal

import httpx
import pytest
from _support import Wire as SupportWire
from _support import cycle_dict, cycle_list, query, reply
from _support import make as support_make

import toshl_sdk as sdk
from toshl_sdk import errors

TOKEN = "synthetic-private-token-gaps"
SECRET = "synthetic-private-record-gaps"
NOW = 1_700_000_000.0


class Wire(SupportWire):
    secret = SECRET


def make(wire, **kwargs):
    return support_make(wire, TOKEN, recording=False, **kwargs)


# TEST-2: a next link with a C1 control byte (0x9F), sent as a raw header
# byte (a str header cannot carry it). The 0x7F and empty-path cases are rows
# of the test_pagination_acceptance.py grids.


@pytest.mark.parametrize("method", ["list_page", "iter_pages", "iter_all"])
def test_next_link_with_a_c1_control_byte_is_never_requested(method):
    link = '</tags?page=1&q=\x9f>; rel="next"'.encode("latin-1")
    wire = Wire([(200, b'[{"id":"a"}]', [(b"Link", link)])])
    with make(wire) as client:
        result = client.tags.list_page() if method == "list_page" else None
        if method == "list_page":
            assert result.next_page is None
        else:
            with pytest.raises(errors.PaginationError) as caught:
                list(getattr(client.tags, method)())
            assert caught.value.reason in ("malformed", "unsafe")
    assert len(wire.requests) == 1


# TEST-3: default and filter queries on the non-list read methods.

DEFAULTS = [("accounts", 200), ("categories", 200), ("tags", 50)]
FILTERS = {
    "accounts": ({"status": "archived"}, {"status": "archived"}),
    "categories": (
        {"type": "income", "search": "x"},
        {"type": "income", "search": "x"},
    ),
    "tags": ({"categories": ["c1", "c2"]}, {"categories": "c1,c2"}),
}


def first_query(resource, method, **kwargs):
    wire = Wire([reply(b"[]")])
    with make(wire) as client:
        result = getattr(getattr(client, resource), method)(**kwargs)
        if method in ("iter_pages", "iter_all"):
            list(result)
    return query(wire.requests[0])


@pytest.mark.parametrize("method", ["list_page", "iter_pages", "iter_all"])
@pytest.mark.parametrize("resource,per_page", DEFAULTS)
def test_non_list_reads_send_the_default_query(resource, per_page, method):
    assert first_query(resource, method) == {"page": "0", "per_page": str(per_page)}


@pytest.mark.parametrize("method", ["list_page", "iter_pages", "iter_all"])
@pytest.mark.parametrize("resource", list(FILTERS))
def test_non_list_reads_send_their_filters(resource, method):
    kwargs, expected = FILTERS[resource]
    sent = first_query(resource, method, **kwargs)
    assert {key: sent[key] for key in expected} == expected


# TEST-5: the zero-backoff branch of a very long retry sequence.


def test_zero_initial_backoff_never_sleeps_even_past_float_range():
    retries = 1100  # 2.0 ** 1099 overflows a float
    sleeps = []
    wire = Wire([reply(b"{}", 503)] * (retries + 1))
    policy = sdk.RetryPolicy(
        max_retries=retries,
        initial_backoff=0,
        sleep=sleeps.append,
        clock=lambda: NOW,
        jitter=lambda: 1.0,
    )
    with make(wire, retry=policy) as client, pytest.raises(errors.ServerError):
        client.me.get()
    assert len(wire.requests) == retries + 1
    assert sleeps == [0.0] * retries


# TEST-6: a checkpoint with a single bad member is rejected whole.

GOOD = {
    "version": 1,
    "resource": "entries",
    "scope": [["from", "2026-01-01"], ["to", "2026-01-31"]],
    "value": "2026-02-01 00:00:00",
}


@pytest.mark.parametrize(
    "scope",
    [
        [["from", "2026-01-01"], ["to", 31]],
        [["from", "2026-01-01"], ["to"]],
        [["from", "2026-01-01"], ["to", "2026-01-31", "x"]],
        [["from", "2026-01-01"], "to"],
        [["from", "2026-01-01"], [None, "2026-01-31"]],
    ],
    ids=["int-value", "short", "long", "not-a-pair", "null-key"],
)
def test_checkpoint_with_one_bad_scope_member_is_rejected(scope):
    assert sdk.SyncCheckpoint.from_json(json.dumps(GOOD)).resource == "entries"
    with pytest.raises(ValueError):
        sdk.SyncCheckpoint.from_json(json.dumps({**GOOD, "scope": scope}))


@pytest.mark.parametrize("key", ["resource", "value"])
def test_checkpoint_with_one_bad_scalar_member_is_rejected(key):
    with pytest.raises(ValueError):
        sdk.SyncCheckpoint.from_json(json.dumps({**GOOD, key: 1}))


# TEST-7: InvalidGrantError details, and a grant that dies after refreshes.

CLIENT_ID = "synthetic-client-id-gaps"
CLIENT_SECRET = "synthetic-client-secret-gaps"


class OAuthWire(httpx.MockTransport):
    """Token endpoint and API answered from separate scripts."""

    def __init__(self, token, api):
        self.token_script = list(token)
        self.api_script = list(api)
        self.token = []
        self.api = []
        super().__init__(self.handle)

    def handle(self, request):
        request.read()
        if request.url.host == "toshl.com":
            self.token.append(request)
            status, body = self.token_script[len(self.token) - 1]
        else:
            self.api.append(request)
            status, body = self.api_script[len(self.api) - 1]
        return httpx.Response(status, content=body)


def grant(number):
    return 200, json.dumps(
        {
            "access_token": f"synthetic-access-{number}",
            "token_type": "bearer",
            "expires_in": 3600,
            "refresh_token": f"synthetic-refresh-{number}",
        }
    ).encode()


def dead(status=400):
    return status, json.dumps({"error": "invalid_grant"}).encode()


UNAUTHORIZED = (401, b'{"id":"error.unauthorized"}')
PROFILE = (200, b'{"id":"person-1"}')


def oauth_client(wire, updates):
    token = sdk.OAuthToken(
        access_token="synthetic-access-0",
        refresh_token="synthetic-refresh-0",
        expires_at=NOW - 1,
    )
    credentials = sdk.OAuthCredentials(
        token=token,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        on_token_update=updates.append,
    )
    policy = sdk.RetryPolicy(max_retries=0, sleep=lambda _: None, clock=lambda: NOW)
    return sdk.ToshlClient(oauth=credentials, transport=wire, retry=policy)


@pytest.mark.parametrize("status", [400, 401])
def test_invalid_grant_carries_status_and_error_code(status):
    wire = OAuthWire([dead(status)], [])
    with oauth_client(wire, []) as client:
        with pytest.raises(errors.InvalidGrantError) as caught:
            client.me.get()
    assert caught.value.status_code == status
    assert caught.value.error_code == "invalid_grant"
    assert caught.value.transport_error is None
    assert wire.api == []


def test_grant_that_dies_after_two_refreshes_is_never_refreshed_again():
    wire = OAuthWire(
        [grant(1), grant(2), dead()],
        [PROFILE, UNAUTHORIZED, PROFILE, UNAUTHORIZED, UNAUTHORIZED],
    )
    updates = []
    with oauth_client(wire, updates) as client:
        client.me.get()  # proactive refresh 1
        client.me.get()  # 401, reactive refresh 2, replay
        with pytest.raises(errors.InvalidGrantError) as first:
            client.me.get()  # 401, refresh 3 answers invalid_grant
        with pytest.raises(errors.InvalidGrantError) as second:
            client.me.get()  # sent once more; its 401 needs no token request
    assert [token.refresh_token for token in updates] == [
        "synthetic-refresh-1",
        "synthetic-refresh-2",
    ]
    assert len(wire.token) == 3
    assert (first.value.status_code, first.value.error_code) == (400, "invalid_grant")
    assert (second.value.status_code, second.value.error_code) == (400, "invalid_grant")
    assert len(wire.api) == 5
    assert wire.api[-1].headers["authorization"] == "Bearer synthetic-access-2"


# TEST-8: bools are not ints, custom-data cycles, early from_* failures and
# Decimal normalization on request models.


@pytest.mark.parametrize(
    "build",
    [
        lambda: sdk.RetryPolicy(max_retries=True),
        lambda: sdk.EntryRepeatSpec(
            start=datetime.date(2026, 1, 1),
            frequency="monthly",
            interval=True,
        ),
        lambda: sdk.EntryCreate(
            amount=True,
            currency="EUR",
            date=datetime.date(2026, 1, 1),
            account="a",
            category="c",
        ),
        lambda: sdk.AccountCreate(name="n", currency="EUR", initial_balance=False),
        lambda: sdk.BudgetCreate(name="n", type="regular", limit=True, currency="EUR"),
    ],
    ids=[
        "max-retries",
        "repeat-interval",
        "entry-amount",
        "account-balance",
        "budget-limit",
    ],
)
def test_bools_are_rejected_where_ints_are_accepted(build):
    with pytest.raises(TypeError):
        build()


def entry_create(**changes):
    fields = {
        "amount": Decimal("1"),
        "currency": "EUR",
        "date": datetime.date(2026, 1, 1),
        "account": "a",
        "category": "c",
    }
    fields.update(changes)
    return sdk.EntryCreate(**fields)


@pytest.mark.parametrize(
    "build",
    [
        lambda custom: entry_create(custom=custom),
        lambda custom: sdk.AccountCreate(name="n", currency="EUR", custom=custom),
        lambda custom: sdk.BudgetCreate(
            name="n", type="regular", limit=1, currency="EUR", custom=custom
        ),
    ],
    ids=["entry", "account", "budget"],
)
@pytest.mark.parametrize("cycle", [cycle_dict, cycle_list], ids=["dict", "list"])
def test_custom_data_cycles_are_rejected(build, cycle):
    with pytest.raises(ValueError):
        build({"data": cycle()})


ENTRY = {
    "id": "e-1",
    "amount": -1.5,
    "currency": {"code": "EUR"},
    "date": "2026-01-01",
    "account": "a",
    "category": "c",
    "modified": "2026-01-01 00:00:00",
}
ACCOUNT = {
    "id": "a-1",
    "name": "Cash",
    "currency": {"code": "EUR"},
    "modified": "2026-01-01 00:00:00",
}
BUDGET = {
    "id": "b-1",
    "name": "Food",
    "type": "regular",
    "limit": 10,
    "currency": {"code": "EUR"},
    "modified": "2026-01-01 00:00:00",
}


@pytest.mark.parametrize(
    "path,body,update",
    [
        (
            "entries",
            ENTRY,
            lambda record: sdk.EntryUpdate.from_entry(record, amount=1.5),
        ),
        ("accounts", ACCOUNT, lambda r: sdk.AccountUpdate.from_account(r, name=1)),
        ("budgets", BUDGET, lambda r: sdk.BudgetUpdate.from_budget(r, limit=1.5)),
    ],
    ids=["entry", "account", "budget"],
)
def test_from_failure_happens_before_any_write(path, body, update):
    wire = Wire([reply(json.dumps(body))])
    with make(wire) as client:
        record = getattr(client, path).get(body["id"])
        with pytest.raises(TypeError):
            getattr(client, path).update(
                update(record), **({"scope": "all"} if path == "budgets" else {})
            )
    assert [request.method for request in wire.requests] == ["GET"]


@pytest.mark.parametrize(
    "build,attribute,expected",
    [
        (lambda: entry_create(amount=5), "amount", Decimal(5)),
        (lambda: entry_create(amount=Decimal("1.50")), "amount", Decimal("1.50")),
        (
            lambda: sdk.EntryTransactionSpec(account="b", currency="USD", rate=2),
            "rate",
            Decimal(2),
        ),
        (
            lambda: sdk.AccountCreate(name="n", currency="EUR", initial_balance=3),
            "initial_balance",
            Decimal(3),
        ),
        (
            lambda: sdk.BudgetCreate(name="n", type="regular", limit=7, currency="EUR"),
            "limit",
            Decimal(7),
        ),
    ],
    ids=[
        "entry-int",
        "entry-digits",
        "transfer-rate",
        "account-balance",
        "budget-limit",
    ],
)
def test_request_amounts_are_normalized_to_decimal(build, attribute, expected):
    value = getattr(build(), attribute)
    assert type(value) is Decimal
    assert value == expected
    assert str(value) == str(expected)


def test_entry_create_sends_the_exact_decimal_digits():
    wire = Wire([reply(b"", 201, [("Location", "/entries/e-9")])])
    with make(wire) as client:
        client.entries.create(entry_create(amount=Decimal("1.50")))
    assert b'"amount":1.50' in wire.requests[0].content
