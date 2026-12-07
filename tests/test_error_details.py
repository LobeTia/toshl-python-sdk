"""Explicit error-detail inspection (issue: review fixes). Synthetic data only."""

import traceback

import httpx
import pytest
from toshl_sdk import RetryPolicy, ToshlClient, errors

TOKEN = "synthetic-token-7af39"
BODY_SECRET = "opaque-response-secret-32c"


def client_for(handler, retry=None):
    return ToshlClient(token=TOKEN, transport=httpx.MockTransport(handler), retry=retry)


# Issue #2: 5xx and transport failures are retried with real backoff sleeps by
# default, so tests of those failures use the no-retry policy.
NO_RETRY = RetryPolicy(max_retries=0)


def test_api_description_is_kept_for_inspection_but_not_rendered():
    body = b'{"id":"synthetic_error","description":"opaque-response-secret-32c"}'
    with client_for(lambda request: httpx.Response(400, content=body)) as client:
        with pytest.raises(errors.ValidationError) as caught:
            client.me.get()
    error = caught.value
    assert error.description == BODY_SECRET
    assert BODY_SECRET not in str(error) + repr(error)


@pytest.mark.parametrize(
    "body",
    [b"{}", b'{"description":17}', b'{"description":null}', b"<html></html>"],
)
def test_missing_or_invalid_description_is_none(body):
    with client_for(
        lambda request: httpx.Response(500, content=body), NO_RETRY
    ) as client:
        with pytest.raises(errors.ServerError) as caught:
            client.me.get()
    assert caught.value.description is None


def test_description_defaults_to_none_when_constructed_directly():
    assert errors.HTTPError(418).description is None


@pytest.mark.parametrize(
    "raised,expected",
    [
        (httpx.ConnectError("synthetic connect failure"), errors.ConnectionError),
        (httpx.ReadTimeout("synthetic read timeout"), errors.TimeoutError),
        (httpx.ConnectTimeout("synthetic connect timeout"), errors.TimeoutError),
    ],
)
def test_transport_error_is_kept_without_chaining_it(raised, expected):
    def handler(request):
        raise raised

    with client_for(handler, NO_RETRY) as client:
        with pytest.raises(expected) as caught:
            client.me.get()
    error = caught.value
    assert error.transport_error is raised
    assert error.__cause__ is None
    assert error.__suppress_context__ is True
    rendered = "".join(traceback.format_exception(error))
    assert TOKEN not in rendered
    assert "Authorization" not in rendered


@pytest.mark.parametrize("error_type", [errors.ConnectionError, errors.TimeoutError])
def test_transport_error_defaults_to_none_when_constructed_directly(error_type):
    assert error_type("synthetic").transport_error is None
