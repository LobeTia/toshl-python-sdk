"""Issue #2 acceptance contract: bounded read retries and rate-limit metadata.

All records and credentials are synthetic. Sleep, clock and jitter are always
injected, so no test really waits, reads the wall clock or uses randomness.
"""

import base64
import dataclasses
import email.utils
import logging
import math
import random
import time

import httpx
import pytest
from toshl_sdk import Profile, RateLimit, RetryPolicy, ToshlClient, errors

from _support import DEFAULT_TIMEOUT

TOKEN = "synthetic-token-7af39"
EMAIL = "private-person@example.invalid"
BODY_SECRET = "opaque-response-secret-32c"
QUERY_SECRET = "private-query-marker-93a"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
ACCEPT = "application/vnd.toshl+json; version=1, application/json"
NOW = 1_700_000_000.0  # synthetic epoch seconds for the injected clock
PROFILE_BODY = b'{"id":"person-7"}'
ERROR_BODY = (
    b'{"id":"synthetic_error","description":"opaque-response-secret-32c",'
    b'"fields":[{"field":"email","error":"private-person@example.invalid"}]}'
)

RETRYABLE_STATUSES = [429, 500, 502, 503, 504]
RETRYABLE_STATUS_ERRORS = {
    429: errors.RateLimitError,
    500: errors.ServerError,
    502: errors.ServerError,
    503: errors.ServerError,
    504: errors.ServerError,
}
TRANSPORT_FAILURES = [
    (httpx.ConnectError, errors.ConnectionError),
    (httpx.ConnectTimeout, errors.TimeoutError),
    (httpx.ReadTimeout, errors.TimeoutError),
    (httpx.WriteTimeout, errors.TimeoutError),
    (httpx.PoolTimeout, errors.TimeoutError),
]
NON_RETRYABLE_STATUSES = [
    (400, errors.ValidationError),
    (401, errors.AuthenticationError),
    (403, errors.PermissionDeniedError),
    (404, errors.NotFoundError),
    (409, errors.ConflictError),
    (402, errors.HTTPError),
    (405, errors.HTTPError),
    (408, errors.HTTPError),
    (418, errors.HTTPError),
    (422, errors.HTTPError),
    (501, errors.ServerError),
    (505, errors.ServerError),
    (507, errors.ServerError),
    (599, errors.ServerError),
    (300, errors.HTTPError),
    (301, errors.HTTPError),
    (302, errors.HTTPError),
    (304, errors.HTTPError),
    (307, errors.HTTPError),
    (308, errors.HTTPError),
]


def http_date(epoch):
    """IMF-fixdate, the preferred HTTP-date format of RFC 9110."""
    return email.utils.formatdate(epoch, usegmt=True)


def response(status=200, body=PROFILE_BODY, headers=None):
    return {"status": status, "body": body, "headers": dict(headers or {})}


class TrackedStream(httpx.SyncByteStream):
    def __init__(self, body, log, index):
        self.body = body
        self.log = log
        self.index = index

    def __iter__(self):
        yield self.body

    def close(self):
        self.log.append(("close", self.index))


class ScriptedTransport(httpx.MockTransport):
    """Serves steps in order; the last step repeats once the script runs out.

    A step is either a ``response(...)`` dict or an HTTPX exception class.
    """

    def __init__(self, steps, log=None):
        self.steps = list(steps)
        self.requests = []
        self.close_calls = 0
        self.log = log if log is not None else []

        def handle(request):
            index = len(self.requests)
            self.requests.append(request)
            self.log.append(("request", index))
            step = self.steps[min(index, len(self.steps) - 1)]
            if isinstance(step, type) and issubclass(step, Exception):
                raise step(
                    f"{TOKEN} {AUTH} {EMAIL} {BODY_SECRET} ?q={QUERY_SECRET}",
                    request=request,
                )
            return httpx.Response(
                step["status"],
                headers=step["headers"],
                stream=TrackedStream(step["body"], self.log, index),
            )

        super().__init__(handle)

    def close(self):
        self.close_calls += 1
        super().close()


class FakeSleep:
    def __init__(self, log=None, on_sleep=None):
        self.calls = []
        self.log = log if log is not None else []
        self.on_sleep = on_sleep

    def __call__(self, delay):
        self.calls.append(delay)
        self.log.append(("sleep", delay))
        if self.on_sleep is not None:
            self.on_sleep(delay)


class SequenceJitter:
    def __init__(self, values):
        self.values = list(values)
        self.calls = 0

    def __call__(self):
        value = self.values[min(self.calls, len(self.values) - 1)]
        self.calls += 1
        return value


def policy(sleep, **overrides):
    settings = {
        "max_retries": 2,
        "initial_backoff": 0.5,
        "max_backoff": 8.0,
        "wait_budget": 30.0,
        "sleep": sleep,
        "clock": lambda: NOW,
        "jitter": lambda: 1.0,
    }
    settings.update(overrides)
    return RetryPolicy(**settings)


def make_client(transport, retry, injected=False, supplied=None):
    if injected:
        return ToshlClient(token=TOKEN, http_client=supplied, retry=retry)
    return ToshlClient(token=TOKEN, transport=transport, retry=retry)


def assert_private(value):
    rendered = str(value) + repr(value)
    for secret in (
        TOKEN,
        AUTH,
        AUTH.removeprefix("Basic "),
        EMAIL,
        BODY_SECRET,
        QUERY_SECRET,
    ):
        assert secret not in rendered


def assert_closed_before_next_request(log):
    requests = [i for i, (kind, _) in enumerate(log) if kind == "request"]
    for number, position in enumerate(requests[1:], start=1):
        assert ("close", number - 1) in log[:position]


# --- RetryPolicy shape, defaults and validation ---


def test_root_exports_and_client_accepts_retry_keyword():
    import toshl_sdk

    assert toshl_sdk.RetryPolicy is RetryPolicy
    assert toshl_sdk.RateLimit is RateLimit
    transport = ScriptedTransport([response()])
    with ToshlClient(token=TOKEN, transport=transport, retry=None) as client:
        assert isinstance(client.me.get(), Profile)
    assert len(transport.requests) == 1


def test_retry_policy_defaults():
    default = RetryPolicy()
    assert dataclasses.is_dataclass(default)
    assert default.max_retries == 2
    assert type(default.max_retries) is int
    assert default.initial_backoff == 0.5
    assert default.max_backoff == 8.0
    assert default.wait_budget == 30.0
    assert default.sleep is time.sleep
    assert default.clock is time.time
    assert default.jitter is random.random
    names = {field.name for field in dataclasses.fields(RetryPolicy)}
    assert {
        "max_retries",
        "initial_backoff",
        "max_backoff",
        "wait_budget",
        "sleep",
        "clock",
        "jitter",
    } <= names


def test_retry_policy_is_frozen_and_keyword_only():
    default = RetryPolicy()
    with pytest.raises(dataclasses.FrozenInstanceError):
        default.max_retries = 5
    with pytest.raises(TypeError):
        RetryPolicy(2)
    custom = RetryPolicy(max_retries=4, initial_backoff=1, max_backoff=2.5)
    assert (custom.max_retries, custom.initial_backoff, custom.max_backoff) == (
        4,
        1,
        2.5,
    )
    assert RetryPolicy(max_retries=0).max_retries == 0


@pytest.mark.parametrize("value", [True, False, 1.0, 2.5, "2", None, [2]])
def test_max_retries_wrong_type_is_type_error(value):
    with pytest.raises(TypeError):
        RetryPolicy(max_retries=value)


@pytest.mark.parametrize("value", [-1, -100])
def test_max_retries_negative_is_value_error(value):
    with pytest.raises(ValueError):
        RetryPolicy(max_retries=value)


DURATIONS = ["initial_backoff", "max_backoff", "wait_budget"]


@pytest.mark.parametrize("name", DURATIONS)
@pytest.mark.parametrize("value", [True, False, "1", None, [1], 1j])
def test_duration_wrong_type_is_type_error(name, value):
    with pytest.raises(TypeError):
        RetryPolicy(**{name: value})


@pytest.mark.parametrize("name", DURATIONS)
@pytest.mark.parametrize("value", [-1, -0.001, math.nan, math.inf, -math.inf], ids=repr)
def test_duration_negative_or_non_finite_is_value_error(name, value):
    with pytest.raises(ValueError):
        RetryPolicy(**{name: value})


@pytest.mark.parametrize("name", DURATIONS)
@pytest.mark.parametrize("value", [0, 0.0, 3, 2.75])
def test_duration_accepts_finite_non_negative_reals(name, value):
    assert getattr(RetryPolicy(**{name: value}), name) == value


def test_invalid_policy_fails_before_any_client_or_request():
    transport = ScriptedTransport([response()])
    with pytest.raises(ValueError):
        ToshlClient(token=TOKEN, transport=transport, retry=RetryPolicy(max_retries=-1))
    with pytest.raises(TypeError):
        ToshlClient(
            token=TOKEN, transport=transport, retry=RetryPolicy(wait_budget="30")
        )
    assert transport.requests == []


# --- Default policy via retry=None (Retry-After: 0, so real sleep(0) only) ---


@pytest.mark.parametrize("explicit_none", [False, True])
def test_none_retry_means_default_policy(explicit_none):
    transport = ScriptedTransport([response(503, b"{}", {"Retry-After": "0"})])
    kwargs = {"retry": None} if explicit_none else {}
    with ToshlClient(token=TOKEN, transport=transport, **kwargs) as client:
        with pytest.raises(errors.ServerError):
            client.me.get()
    assert len(transport.requests) == 3


# --- Which failures are retried ---


@pytest.mark.parametrize("injected", [False, True])
@pytest.mark.parametrize("status", RETRYABLE_STATUSES)
def test_retryable_status_exhausts_attempts_and_raises_last_error(status, injected):
    log = []
    transport = ScriptedTransport([response(status, ERROR_BODY)], log)
    sleep = FakeSleep(log)
    with httpx.Client(transport=transport) as supplied:
        client = make_client(transport, policy(sleep), injected, supplied)
        with client:
            with pytest.raises(RETRYABLE_STATUS_ERRORS[status]) as caught:
                client.me.get()
        assert len(transport.requests) == 3
        assert sleep.calls == [0.5, 1.0]
        assert [kind for kind, _ in log if kind != "close"] == [
            "request",
            "sleep",
            "request",
            "sleep",
            "request",
        ]
        error = caught.value
        assert type(error) is RETRYABLE_STATUS_ERRORS[status]
        assert error.status_code == status
        assert error.error_id == "synthetic_error"
        assert error.description == BODY_SECRET
        assert len(error.fields) == 1
        assert error.retry_after is None
        assert_private(error)
        assert transport.close_calls == (0 if injected else 1)
        assert not supplied.is_closed


@pytest.mark.parametrize("injected", [False, True])
@pytest.mark.parametrize("httpx_error,sdk_error", TRANSPORT_FAILURES)
def test_retryable_transport_failure_exhausts_attempts(
    httpx_error, sdk_error, injected
):
    transport = ScriptedTransport([httpx_error])
    sleep = FakeSleep()
    with httpx.Client(transport=transport) as supplied:
        client = make_client(transport, policy(sleep), injected, supplied)
        with client:
            with pytest.raises(sdk_error) as caught:
                client.me.get()
        assert len(transport.requests) == 3
        assert sleep.calls == [0.5, 1.0]
        error = caught.value
        assert type(error) is sdk_error
        assert isinstance(error.transport_error, httpx_error)
        assert error.__cause__ is None
        assert_private(error)
        assert transport.close_calls == (0 if injected else 1)
        assert not supplied.is_closed


@pytest.mark.parametrize("injected", [False, True])
@pytest.mark.parametrize(
    "first",
    [response(status, b"{}") for status in RETRYABLE_STATUSES]
    + [failure for failure, _ in TRANSPORT_FAILURES],
    ids=[str(status) for status in RETRYABLE_STATUSES]
    + [failure.__name__ for failure, _ in TRANSPORT_FAILURES],
)
def test_retry_then_success_returns_profile(first, injected):
    transport = ScriptedTransport([first, response()])
    sleep = FakeSleep()
    with httpx.Client(transport=transport) as supplied:
        client = make_client(transport, policy(sleep), injected, supplied)
        with client:
            profile = client.me.get()
        assert isinstance(profile, Profile)
        assert profile.id == "person-7"
        assert len(transport.requests) == 2
        assert sleep.calls == [0.5]


def test_every_attempt_repeats_the_m1a_request_contract():
    transport = ScriptedTransport(
        [response(503, b"{}"), response(502, b"{}"), response()]
    )
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(FakeSleep())
    ) as client:
        client.me.get()
    assert len(transport.requests) == 3
    for request in transport.requests:
        assert request.method == "GET"
        assert str(request.url) == "https://api.toshl.com/me"
        assert request.headers["authorization"] == AUTH
        assert request.headers["accept"] == ACCEPT
        assert request.content == b""
        assert request.extensions["timeout"] == DEFAULT_TIMEOUT


@pytest.mark.parametrize("status,error_type", NON_RETRYABLE_STATUSES)
def test_non_retryable_status_makes_one_request(status, error_type):
    headers = {"Retry-After": "0"}
    if 300 <= status < 400:
        headers["Location"] = "https://api.toshl.com/me"
    transport = ScriptedTransport([response(status, ERROR_BODY, headers)])
    sleep = FakeSleep()
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(sleep, max_retries=5)
    ) as client:
        with pytest.raises(error_type) as caught:
            client.me.get()
    assert type(caught.value) is error_type
    assert caught.value.status_code == status
    assert len(transport.requests) == 1
    assert sleep.calls == []


@pytest.mark.parametrize("status", [201, 202, 204, 206, 299])
def test_non_200_success_is_not_retried(status):
    transport = ScriptedTransport(
        [response(status, PROFILE_BODY, {"Retry-After": "0"})]
    )
    sleep = FakeSleep()
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(sleep, max_retries=5)
    ) as client:
        with pytest.raises(errors.ResponseDecodeError):
            client.me.get()
    assert len(transport.requests) == 1
    assert sleep.calls == []


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not JSON",
        b"{",
        b"null",
        b"[]",
        b"{}",
        b'{"id":1}',
        b'{"id":"x","future":NaN}',
    ],
)
def test_decode_failure_of_200_is_not_retried(body):
    transport = ScriptedTransport([response(200, body, {"Retry-After": "0"})])
    sleep = FakeSleep()
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(sleep, max_retries=5)
    ) as client:
        with pytest.raises(errors.ResponseDecodeError):
            client.me.get()
    assert len(transport.requests) == 1
    assert sleep.calls == []


@pytest.mark.parametrize(
    "second,error_type",
    [
        (response(404, b"{}"), errors.NotFoundError),
        (response(401, b"{}"), errors.AuthenticationError),
        (response(501, b"{}"), errors.ServerError),
        (response(200, b"not JSON"), errors.ResponseDecodeError),
        (response(204, b""), errors.ResponseDecodeError),
    ],
    ids=["404", "401", "501", "bad-json", "204"],
)
def test_non_retryable_failure_after_a_retry_stops_immediately(second, error_type):
    transport = ScriptedTransport([response(503, b"{}"), second, response()])
    sleep = FakeSleep()
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(sleep, max_retries=5)
    ) as client:
        with pytest.raises(error_type):
            client.me.get()
    assert len(transport.requests) == 2
    assert sleep.calls == [0.5]


# --- Attempt bound ---


@pytest.mark.parametrize("max_retries", [0, 1, 3, 6])
@pytest.mark.parametrize(
    "step", [response(500, b"{}"), httpx.ReadTimeout], ids=["500", "ReadTimeout"]
)
def test_at_most_one_plus_max_retries_requests(max_retries, step):
    transport = ScriptedTransport([step])
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=max_retries, wait_budget=1000.0)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.ToshlError):
            client.me.get()
    assert len(transport.requests) == 1 + max_retries
    assert len(sleep.calls) == max_retries


def test_zero_retries_ignores_retry_after_and_never_sleeps():
    transport = ScriptedTransport([response(429, b"{}", {"Retry-After": "0"})])
    sleep = FakeSleep()
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(sleep, max_retries=0)
    ) as client:
        with pytest.raises(errors.RateLimitError) as caught:
            client.me.get()
    assert len(transport.requests) == 1
    assert sleep.calls == []
    assert caught.value.retry_after == 0.0


# --- Backoff formula ---


@pytest.mark.parametrize(
    "initial,maximum,expected",
    [
        (0.5, 8.0, [0.5, 1.0, 2.0, 4.0, 8.0, 8.0, 8.0]),
        (1.5, 5.0, [1.5, 3.0, 5.0, 5.0, 5.0, 5.0, 5.0]),
        (1, 100, [1, 2, 4, 8, 16, 32, 64]),
        (0, 8.0, [0, 0, 0, 0, 0, 0, 0]),
        (2.0, 0, [0, 0, 0, 0, 0, 0, 0]),
    ],
)
def test_backoff_without_jitter_reduction(initial, maximum, expected):
    transport = ScriptedTransport([response(503, b"{}")])
    sleep = FakeSleep()
    retry = policy(
        sleep,
        max_retries=7,
        initial_backoff=initial,
        max_backoff=maximum,
        wait_budget=1000.0,
    )
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.ServerError):
            client.me.get()
    assert sleep.calls == pytest.approx(expected)
    assert len(transport.requests) == 8


def test_backoff_multiplies_by_injected_jitter_per_retry():
    jitter = SequenceJitter([0.25, 0.5, 0.75, 0.0, 0.125])
    transport = ScriptedTransport([httpx.ConnectError])
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=5, jitter=jitter, wait_budget=1000.0)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.ConnectionError):
            client.me.get()
    assert sleep.calls == pytest.approx(
        [0.25 * 0.5, 0.5 * 1.0, 0.75 * 2.0, 0.0 * 4.0, 0.125 * 8.0]
    )
    assert len(transport.requests) == 6


def test_zero_delay_still_sleeps_once_per_retry():
    transport = ScriptedTransport([response(500, b"{}")])
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=3, jitter=lambda: 0.0)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.ServerError):
            client.me.get()
    assert sleep.calls == [0, 0, 0]
    assert len(transport.requests) == 4


def test_backoff_restarts_for_each_call():
    transport = ScriptedTransport([response(503, b"{}")])
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=2)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        for _ in range(2):
            with pytest.raises(errors.ServerError):
                client.me.get()
    assert sleep.calls == [0.5, 1.0, 0.5, 1.0]
    assert len(transport.requests) == 6


def test_wait_budget_is_per_call():
    transport = ScriptedTransport([response(503, b"{}")])
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=2, wait_budget=1.5)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        for _ in range(2):
            with pytest.raises(errors.ServerError):
                client.me.get()
    assert sleep.calls == [0.5, 1.0, 0.5, 1.0]


# --- Retry-After ---


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize("value,delay", [("0", 0), ("3", 3), ("20", 20), ("007", 7)])
def test_retry_after_delta_seconds_overrides_backoff(status, value, delay):
    transport = ScriptedTransport(
        [response(status, b"{}", {"Retry-After": value}), response()]
    )
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=2, max_backoff=1.0, jitter=lambda: 0.5)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        client.me.get()
    assert sleep.calls == [delay]
    assert len(transport.requests) == 2


@pytest.mark.parametrize(
    "clock_value,offset,delay",
    [
        (NOW, 7, 7.0),
        (NOW + 0.25, 7, 6.75),
        (NOW, 0, 0.0),
        (NOW, -60, 0.0),
        (NOW, -86400 * 400, 0.0),
    ],
    ids=["future", "fractional-clock", "now", "past", "far-past"],
)
def test_retry_after_http_date_uses_injected_clock(clock_value, offset, delay):
    header = http_date(NOW + offset)
    transport = ScriptedTransport([response(503, b"{}", {"Retry-After": header})])
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=1, clock=lambda: clock_value)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.ServerError) as caught:
            client.me.get()
    assert sleep.calls == pytest.approx([delay])
    assert len(sleep.calls) == 1
    assert len(transport.requests) == 2
    assert caught.value.retry_after == pytest.approx(delay)
    assert caught.value.retry_after >= 0


INVALID_RETRY_AFTER = [
    "",
    "soon",
    "-1",
    "1.5",
    "0.0",
    "1e3",
    "0x10",
    "3 seconds",
    "inf",
    "NaN",
    "Tue, 99 Nov 2023 22:13:27 GMT",
    "2023-11-14T22:13:27Z",
    # Out-of-range times (TEST-5).
    "Tue, 14 Nov 2023 24:00:00 GMT",
    "Tue, 14 Nov 2023 23:60:00 GMT",
    "Tue, 14 Nov 2023 23:59:60 GMT",
    "Tue Nov 14 24:00:00 2023",
    # RFC 850 dates are unparseable (tech-debt-1 TEST-4).
    "Sunday, 06-Nov-94 08:49:37 GMT",
    "Tuesday, 14-Nov-23 22:13:27 GMT",
]


@pytest.mark.parametrize("value", INVALID_RETRY_AFTER)
def test_invalid_retry_after_falls_back_to_backoff(value):
    transport = ScriptedTransport([response(429, b"{}", {"Retry-After": value})])
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=2, jitter=lambda: 0.5)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.RateLimitError) as caught:
            client.me.get()
    assert sleep.calls == pytest.approx([0.25, 0.5])
    assert len(transport.requests) == 3
    assert caught.value.retry_after is None


def test_retry_number_counts_retries_that_used_retry_after():
    transport = ScriptedTransport(
        [
            response(503, b"{}", {"Retry-After": "0"}),
            response(503, b"{}"),
            response(503, b"{}", {"Retry-After": "5"}),
            response(503, b"{}"),
        ]
    )
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=3)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.ServerError) as caught:
            client.me.get()
    assert sleep.calls == [0, 1.0, 5]
    assert len(transport.requests) == 4
    assert caught.value.retry_after is None


def test_retry_after_exceeding_max_backoff_is_not_capped():
    transport = ScriptedTransport(
        [response(429, b"{}", {"Retry-After": "25"}), response()]
    )
    sleep = FakeSleep()
    retry = policy(sleep, max_backoff=1.0)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        client.me.get()
    assert sleep.calls == [25]


# --- HTTPError.retry_after ---


@pytest.mark.parametrize(
    "status,error_type",
    [
        (400, errors.ValidationError),
        (418, errors.HTTPError),
        (302, errors.HTTPError),
        (429, errors.RateLimitError),
        (503, errors.ServerError),
    ],
)
@pytest.mark.parametrize(
    "header,expected",
    [
        (None, None),
        ("12", 12.0),
        ("0", 0.0),
        (http_date(NOW + 90), 90.0),
        (http_date(NOW - 90), 0.0),
        ("later", None),
    ],
    ids=["absent", "delta", "zero", "date", "past-date", "invalid"],
)
def test_http_error_retry_after(status, error_type, header, expected):
    headers = {} if header is None else {"Retry-After": header}
    transport = ScriptedTransport([response(status, b"{}", headers)])
    sleep = FakeSleep()
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(sleep, max_retries=0)
    ) as client:
        with pytest.raises(error_type) as caught:
            client.me.get()
    value = caught.value.retry_after
    if expected is None:
        assert value is None
    else:
        assert isinstance(value, float)
        assert value == pytest.approx(expected)
    assert sleep.calls == []


def test_retry_after_defaults_to_none_when_constructed_directly():
    assert errors.HTTPError(418).retry_after is None
    assert errors.RateLimitError(429).retry_after is None


def test_final_error_carries_the_last_responses_retry_after_and_details():
    transport = ScriptedTransport(
        [
            response(500, b'{"id":"first_error"}', {"Retry-After": "1"}),
            response(503, b'{"id":"second_error"}', {"Retry-After": "2"}),
            response(429, ERROR_BODY, {"Retry-After": "4"}),
        ]
    )
    sleep = FakeSleep()
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(sleep, max_retries=2)
    ) as client:
        with pytest.raises(errors.RateLimitError) as caught:
            client.me.get()
    error = caught.value
    assert type(error) is errors.RateLimitError
    assert error.status_code == 429
    assert error.error_id == "synthetic_error"
    assert error.description == BODY_SECRET
    assert len(error.fields) == 1
    assert error.retry_after == 4.0
    assert sleep.calls == [1, 2]
    assert_private(error)


@pytest.mark.parametrize(
    "steps,error_type",
    [
        ([response(503, b"{}"), httpx.ConnectError], errors.ConnectionError),
        ([httpx.ConnectError, httpx.ReadTimeout], errors.TimeoutError),
        ([httpx.PoolTimeout, response(502, b"{}")], errors.ServerError),
    ],
    ids=["status-then-connect", "connect-then-timeout", "timeout-then-status"],
)
def test_final_error_matches_the_last_attempt_kind(steps, error_type):
    transport = ScriptedTransport(steps)
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(FakeSleep(), max_retries=1)
    ) as client:
        with pytest.raises(errors.ToshlError) as caught:
            client.me.get()
    assert type(caught.value) is error_type
    if issubclass(error_type, errors.HTTPError):
        assert caught.value.status_code == 502
    else:
        assert caught.value.transport_error is not None
        assert caught.value.__cause__ is None
    assert len(transport.requests) == 2


# --- Wait budget ---


def test_wait_budget_stops_before_a_delay_that_would_exceed_it():
    transport = ScriptedTransport([response(429, ERROR_BODY, {"Retry-After": "31"})])
    sleep = FakeSleep()
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(sleep, max_retries=5)
    ) as client:
        with pytest.raises(errors.RateLimitError) as caught:
            client.me.get()
    assert sleep.calls == []
    assert len(transport.requests) == 1
    assert caught.value.retry_after == 31.0
    assert caught.value.error_id == "synthetic_error"


def test_wait_budget_is_cumulative_and_inclusive():
    transport = ScriptedTransport([response(500, b"{}")])
    sleep = FakeSleep()
    retry = policy(
        sleep, max_retries=6, initial_backoff=1.0, max_backoff=100.0, wait_budget=3.0
    )
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.ServerError):
            client.me.get()
    assert sleep.calls == [1.0, 2.0]
    assert len(transport.requests) == 3


def test_wait_budget_stop_raises_current_transport_error():
    transport = ScriptedTransport([httpx.ConnectError, httpx.ReadTimeout])
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=5, initial_backoff=2.0, wait_budget=3.0)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.TimeoutError) as caught:
            client.me.get()
    assert sleep.calls == [2.0]
    assert len(transport.requests) == 2
    assert isinstance(caught.value.transport_error, httpx.ReadTimeout)


def test_wait_budget_counts_retry_after_delays():
    transport = ScriptedTransport(
        [
            response(503, b"{}", {"Retry-After": "10"}),
            response(503, b"{}", {"Retry-After": http_date(NOW + 15)}),
            response(503, b"{}", {"Retry-After": "6"}),
            response(),
        ]
    )
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=5, wait_budget=30.0)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.ServerError) as caught:
            client.me.get()
    assert sleep.calls == pytest.approx([10, 15])
    assert len(transport.requests) == 3
    assert caught.value.retry_after == 6.0


@pytest.mark.parametrize("jitter,retries", [(0.0, 3), (0.5, 0)])
def test_zero_wait_budget_allows_only_zero_delays(jitter, retries):
    transport = ScriptedTransport([response(503, b"{}")])
    sleep = FakeSleep()
    retry = policy(sleep, max_retries=3, wait_budget=0, jitter=lambda: jitter)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.ServerError):
            client.me.get()
    assert sleep.calls == [0] * retries
    assert len(transport.requests) == 1 + retries


def test_huge_retry_after_stops_without_sleeping():
    transport = ScriptedTransport(
        [response(503, b"{}", {"Retry-After": "100000000000000000000"})]
    )
    sleep = FakeSleep()
    with ToshlClient(token=TOKEN, transport=transport, retry=policy(sleep)) as client:
        with pytest.raises(errors.ServerError):
            client.me.get()
    assert sleep.calls == []
    assert len(transport.requests) == 1


# --- Response closing, closed client, ownership ---


def test_each_response_is_closed_before_the_next_attempt():
    log = []
    transport = ScriptedTransport(
        [response(503, b"{}"), response(429, b"{}"), response(500, b"{}")], log
    )
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(FakeSleep(log))
    ) as client:
        with pytest.raises(errors.ServerError):
            client.me.get()
    assert len(transport.requests) == 3
    assert_closed_before_next_request(log)
    assert {index for kind, index in log if kind == "close"} == {0, 1, 2}


def test_responses_closed_when_retry_succeeds():
    log = []
    transport = ScriptedTransport([response(502, b"{}"), response()], log)
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(FakeSleep(log))
    ) as client:
        client.me.get()
    assert_closed_before_next_request(log)
    assert {index for kind, index in log if kind == "close"} == {0, 1}


@pytest.mark.parametrize("injected", [False, True])
@pytest.mark.parametrize("used", [False, True])
def test_closed_client_raises_without_request_or_retry(injected, used):
    transport = ScriptedTransport([response(503, b"{}")])
    sleep = FakeSleep()
    with httpx.Client(transport=transport) as supplied:
        client = make_client(transport, policy(sleep), injected, supplied)
        if used:
            with pytest.raises(errors.ServerError):
                client.me.get()
        client.close()
        before_requests = len(transport.requests)
        before_sleeps = len(sleep.calls)
        with pytest.raises(RuntimeError):
            client.me.get()
        assert len(transport.requests) == before_requests
        assert len(sleep.calls) == before_sleeps
        assert transport.close_calls == (0 if injected else 1)
        assert not supplied.is_closed


# --- RateLimit ---


def test_rate_limit_is_frozen_dataclass():
    value = RateLimit(limit=100, remaining=7)
    assert dataclasses.is_dataclass(value)
    assert (value.limit, value.remaining) == (100, 7)
    assert value == RateLimit(limit=100, remaining=7)
    assert {field.name for field in dataclasses.fields(RateLimit)} >= {
        "limit",
        "remaining",
    }
    with pytest.raises(dataclasses.FrozenInstanceError):
        value.limit = 5
    assert RateLimit(limit=None, remaining=None).limit is None


def test_rate_limit_is_none_before_any_response():
    transport = ScriptedTransport([response()])
    client = ToshlClient(token=TOKEN, transport=transport)
    assert client.rate_limit is None
    client.close()
    assert client.rate_limit is None
    assert transport.requests == []


@pytest.mark.parametrize(
    "headers,expected",
    [
        (
            {"X-RateLimit-Limit": "7351", "X-RateLimit-Remaining": "12"},
            RateLimit(limit=7351, remaining=12),
        ),
        (
            {"x-ratelimit-limit": "0", "x-ratelimit-remaining": "0"},
            RateLimit(limit=0, remaining=0),
        ),
        ({"X-RateLimit-Limit": "42"}, RateLimit(limit=42, remaining=None)),
        ({"X-RateLimit-Remaining": "41"}, RateLimit(limit=None, remaining=41)),
        (
            {"X-RateLimit-Limit": "abc", "X-RateLimit-Remaining": "9"},
            RateLimit(limit=None, remaining=9),
        ),
        (
            {
                "X-RateLimit-Limit": "100000000000000000000",
                "X-RateLimit-Remaining": "-1",
            },
            RateLimit(limit=100000000000000000000, remaining=None),
        ),
        ({}, None),
        ({"X-RateLimit-Limit": "", "X-RateLimit-Remaining": ""}, None),
        ({"X-RateLimit-Limit": "-1", "X-RateLimit-Remaining": "-5"}, None),
        ({"X-RateLimit-Limit": "1.5", "X-RateLimit-Remaining": "2.0"}, None),
        ({"X-RateLimit-Limit": "1e3", "X-RateLimit-Remaining": "0x10"}, None),
        ({"X-RateLimit-Limit": "ten", "X-RateLimit-Remaining": "NaN"}, None),
        ({"X-RateLimit-Limit": "5 6", "X-RateLimit-Remaining": "1_000"}, None),
        ({"X-RateLimit-Reset": "60", "Retry-After": "3"}, None),
    ],
    ids=[
        "both",
        "zeros-lowercase",
        "limit-only",
        "remaining-only",
        "invalid-limit",
        "big-and-negative",
        "absent",
        "empty",
        "negative",
        "fractional",
        "exponent-hex",
        "words",
        "space-underscore",
        "unrelated-headers",
    ],
)
def test_rate_limit_parsing_from_success(headers, expected):
    transport = ScriptedTransport([response(200, PROFILE_BODY, headers)])
    with ToshlClient(token=TOKEN, transport=transport) as client:
        client.me.get()
        assert client.rate_limit == expected
        if expected is not None:
            assert isinstance(client.rate_limit, RateLimit)
            for value in (client.rate_limit.limit, client.rate_limit.remaining):
                assert value is None or type(value) is int


@pytest.mark.parametrize(
    "step",
    [
        response(401, b"{}"),
        response(404, b"<html></html>"),
        response(302, b"", {"Location": "https://api.toshl.com/me"}),
        response(200, b"not JSON"),
        response(204, b""),
        response(429, b"{}"),
    ],
    ids=["401", "404", "302", "bad-json", "204", "429"],
)
def test_rate_limit_updated_from_error_responses(step):
    step = dict(step)
    step["headers"] = {
        **step["headers"],
        "X-RateLimit-Limit": "300",
        "X-RateLimit-Remaining": "0",
    }
    transport = ScriptedTransport([step])
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(FakeSleep(), max_retries=0)
    ) as client:
        with pytest.raises(errors.ToshlError):
            client.me.get()
        assert client.rate_limit == RateLimit(limit=300, remaining=0)


def test_rate_limit_updated_on_every_retried_attempt():
    transport = ScriptedTransport(
        [
            response(
                429,
                b"{}",
                {"X-RateLimit-Limit": "50", "X-RateLimit-Remaining": "0"},
            ),
            response(503, b"{}", {"X-RateLimit-Remaining": "3"}),
            response(503, b"{}"),
            response(
                200,
                PROFILE_BODY,
                {"X-RateLimit-Limit": "50", "X-RateLimit-Remaining": "49"},
            ),
        ]
    )
    seen = []
    holder = {}
    sleep = FakeSleep(on_sleep=lambda delay: seen.append(holder["client"].rate_limit))
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(sleep, max_retries=3)
    ) as client:
        holder["client"] = client
        client.me.get()
        assert client.rate_limit == RateLimit(limit=50, remaining=49)
    assert seen == [
        RateLimit(limit=50, remaining=0),
        RateLimit(limit=None, remaining=3),
        None,
    ]


def test_rate_limit_reset_to_none_by_a_later_response_without_headers():
    transport = ScriptedTransport(
        [
            response(
                200,
                PROFILE_BODY,
                {"X-RateLimit-Limit": "10", "X-RateLimit-Remaining": "9"},
            ),
            response(200, PROFILE_BODY, {"X-RateLimit-Limit": "x"}),
        ]
    )
    with ToshlClient(token=TOKEN, transport=transport) as client:
        client.me.get()
        assert client.rate_limit == RateLimit(limit=10, remaining=9)
        client.me.get()
        assert client.rate_limit is None


def test_final_rate_limit_after_exhausted_retries_is_from_last_response():
    transport = ScriptedTransport(
        [
            response(
                503, b"{}", {"X-RateLimit-Limit": "8", "X-RateLimit-Remaining": "2"}
            ),
            response(
                503, b"{}", {"X-RateLimit-Limit": "8", "X-RateLimit-Remaining": "1"}
            ),
        ]
    )
    with ToshlClient(
        token=TOKEN, transport=transport, retry=policy(FakeSleep(), max_retries=1)
    ) as client:
        with pytest.raises(errors.ServerError):
            client.me.get()
        assert client.rate_limit == RateLimit(limit=8, remaining=1)


@pytest.mark.parametrize("injected", [False, True])
def test_rate_limit_with_injected_and_owned_clients(injected):
    transport = ScriptedTransport(
        [
            response(
                200,
                PROFILE_BODY,
                {"X-RateLimit-Limit": "5", "X-RateLimit-Remaining": "4"},
            )
        ]
    )
    with httpx.Client(transport=transport) as supplied:
        with make_client(transport, None, injected, supplied) as client:
            client.me.get()
            assert client.rate_limit == RateLimit(limit=5, remaining=4)


# --- Logging and privacy ---


def test_no_sdk_logs_during_retries(caplog):
    transport = ScriptedTransport(
        [
            response(429, ERROR_BODY, {"Retry-After": "1"}),
            httpx.ConnectError,
            response(),
            response(503, ERROR_BODY),
        ]
    )
    with caplog.at_level(logging.DEBUG):
        with ToshlClient(
            token=TOKEN, transport=transport, retry=policy(FakeSleep(), max_retries=3)
        ) as client:
            client.me.get()
            with pytest.raises(errors.ToshlError) as caught:
                client.me.get()
    assert not [
        record for record in caplog.records if record.name.startswith("toshl_sdk")
    ]
    assert_private(caplog.text)
    assert_private(caught.value)


def test_new_reprs_are_private():
    transport = ScriptedTransport(
        [
            response(
                429,
                ERROR_BODY,
                {
                    "Retry-After": "0",
                    "X-RateLimit-Limit": "5",
                    "X-RateLimit-Remaining": "0",
                },
            )
        ]
    )
    retry = policy(FakeSleep(), max_retries=1)
    with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
        with pytest.raises(errors.RateLimitError) as caught:
            client.me.get()
        assert_private(client)
        assert_private(client.rate_limit)
    assert_private(retry)
    assert_private(RetryPolicy())
    assert_private(caught.value)
    assert_private(RateLimit(limit=1, remaining=0))
