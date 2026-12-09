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
