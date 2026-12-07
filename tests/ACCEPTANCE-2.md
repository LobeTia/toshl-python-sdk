# Issue #2 acceptance handoff: bounded read retries and rate-limit metadata

Author role: independent test author. Branch: `test/2-retries`, created from
`origin/qa/2-retry-contract` (a690b7d, the commit that adds the issue #2
contract to `AGENT.md`). Only `tests/**` is changed. The commit containing this
report is the proposed frozen baseline; QA/PM supplies the accepted SHA to CI.

## Contract and scope

The contract is the "Selected issue #2" section of `AGENT.md`. Everything else
in M1a stays in force. These are black-box tests of public behavior with
synthetic records, `httpx.MockTransport`, and injected `sleep`, `clock` and
`jitter`. No test really waits, reads the wall clock, draws random numbers or
opens a socket. The only real `time.sleep` call is `time.sleep(0)` in
`test_none_retry_means_default_policy`, which needs the default policy and so
uses `Retry-After: 0` to keep the wait at zero.

No SDK stubs, import fallbacks, skips, xfails, plugins, conftest or pytest
configuration are supplied.

Observation techniques, all through public mocks:

- Request count and request contents through a scripted `MockTransport`.
- Sleep calls through a recording `sleep` callable. A shared event log orders
  `request`, `sleep` and `close` events.
- Response closing through a custom `httpx.SyncByteStream` whose `close()` is
  logged. The tests assert that each response stream is closed before the next
  request is sent.
- `client.rate_limit` between attempts by reading it from inside the injected
  `sleep` callable.

## Requirement mapping

`test_retries_acceptance.py` has **53 test functions and 260 collected cases**.
The whole suite collects **384 cases** (113 in `test_profile_acceptance.py`,
11 in `test_error_details.py`, 260 new). The counts come from
`pytest --collect-only` against a throwaway reference implementation, described
under "Commands". Against the current SDK, collection fails (see red run).

| Contract bullet | Test function(s), without `test_` prefix | Cases |
| --- | --- | ---: |
| `RetryPolicy`/`RateLimit` exported at root; `retry` keyword; `None` means defaults | root_exports_and_client_accepts_retry_keyword; none_retry_means_default_policy | 3 |
| Frozen keyword-only dataclass, field defaults including `time.sleep`, `time.time`, `random.random` | retry_policy_defaults; retry_policy_is_frozen_and_keyword_only | 2 |
| `max_retries` int, not bool (TypeError), non-negative (ValueError) | max_retries_wrong_type_is_type_error; max_retries_negative_is_value_error | 9 |
| Durations finite non-negative reals, not bools; TypeError vs ValueError; 0 and int accepted | duration_wrong_type_is_type_error; duration_negative_or_non_finite_is_value_error; duration_accepts_finite_non_negative_reals | 45 |
| Validation at construction, before network | invalid_policy_fails_before_any_client_or_request | 1 |
| Retry on 429/500/502/503/504, final error type and attributes, owned and injected clients | retryable_status_exhausts_attempts_and_raises_last_error | 10 |
| Retry on ConnectError and the four HTTPX timeouts, `transport_error` kept, no `__cause__` | retryable_transport_failure_exhausts_attempts | 10 |
| Retry then success, owned and injected | retry_then_success_returns_profile | 20 |
| Retried requests keep the M1a request contract | every_attempt_repeats_the_m1a_request_contract | 1 |
| Not retried: 400/401/403/404/409, other 4xx, 501 and other 5xx, 3xx (each with `Retry-After: 0`) | non_retryable_status_makes_one_request | 19 |
| Not retried: non-200 2xx, decode failures of a 200 | non_200_success_is_not_retried; decode_failure_of_200_is_not_retried | 13 |
| A non-retryable failure after a retry stops immediately | non_retryable_failure_after_a_retry_stops_immediately | 5 |
| At most `1 + max_retries` requests; `max_retries=0` never sleeps | at_most_one_plus_max_retries_requests; zero_retries_ignores_retry_after_and_never_sleeps | 9 |
| Backoff `jitter() * min(max_backoff, initial_backoff * 2 ** (k - 1))`, cap, zero values | backoff_without_jitter_reduction; backoff_multiplies_by_injected_jitter_per_retry | 6 |
| `sleep` once per retry even for 0; never after the final attempt; per-call k | zero_delay_still_sleeps_once_per_retry; backoff_restarts_for_each_call; event-order check in retryable_status_exhausts_attempts_and_raises_last_error | 2 |
| Retry-After delta-seconds overrides backoff and is not capped by `max_backoff` | retry_after_delta_seconds_overrides_backoff; retry_after_exceeding_max_backoff_is_not_capped | 9 |
| Retry-After HTTP-date with injected clock, fractional clock, now, past → 0 | retry_after_http_date_uses_injected_clock | 5 |
| Invalid Retry-After falls back to backoff and gives `retry_after is None` | invalid_retry_after_falls_back_to_backoff | 12 |
| Retry number k counts retries that used Retry-After | retry_number_counts_retries_that_used_retry_after | 1 |
| `HTTPError.retry_after` (absent, delta, zero, date, past date, invalid) on retryable and non-retryable statuses; float type | http_error_retry_after; retry_after_defaults_to_none_when_constructed_directly | 31 |
| Final error is the last attempt's error, with its details and Retry-After | final_error_carries_the_last_responses_retry_after_and_details; final_error_matches_the_last_attempt_kind | 4 |
| Wait budget: stop without sleeping, cumulative, inclusive, counts Retry-After, zero budget, per call, transport errors | wait_budget_stops_before_a_delay_that_would_exceed_it; wait_budget_is_cumulative_and_inclusive; wait_budget_stop_raises_current_transport_error; wait_budget_counts_retry_after_delays; zero_wait_budget_allows_only_zero_delays; huge_retry_after_stops_without_sleeping; wait_budget_is_per_call | 8 |
| Each response closed before the next attempt | each_response_is_closed_before_the_next_attempt; responses_closed_when_retry_succeeds | 2 |
| Closed client: RuntimeError, no request, no sleep; owned and injected | closed_client_raises_without_request_or_retry | 4 |
| `RateLimit` frozen dataclass with `limit`, `remaining` | rate_limit_is_frozen_dataclass | 1 |
| `client.rate_limit` None before any response | rate_limit_is_none_before_any_response | 1 |
| Header parsing: valid, partial, invalid (empty, negative, fractional, exponent, hex, words, spaces, underscores), unrelated headers, non-hardcoded values, int type | rate_limit_parsing_from_success | 14 |
| Updated from error responses (401, 404, 302, bad JSON, 204, 429) | rate_limit_updated_from_error_responses | 6 |
| Updated on every retried attempt, reset to None when no header is valid | rate_limit_updated_on_every_retried_attempt; rate_limit_reset_to_none_by_a_later_response_without_headers; final_rate_limit_after_exhausted_retries_is_from_last_response | 3 |
| Rate limit with owned and injected clients | rate_limit_with_injected_and_owned_clients | 2 |
| No SDK logs by default during retries; private log text | no_sdk_logs_during_retries | 1 |
| Private reprs of `RetryPolicy`, `RateLimit`, client and errors after retries | new_reprs_are_private | 1 |

## Edits to M1a tests

The contract says M1a tests that assert a single request for a retryable
failure must use `RetryPolicy(max_retries=0)`. Only those tests changed. Every
other assertion is kept as it was; no test was deleted or weakened.

| File and test | Change | Contract reason |
| --- | --- | --- |
| `test_profile_acceptance.py` import | Adds `RetryPolicy` | Needed for the edits below |
| `test_profile_acceptance.py::test_status_mapping_no_retry_and_safe_errors` | `retry=RetryPolicy(max_retries=0)` for statuses 429, 500, 502, 503 only (8 of 28 cases); all other statuses keep the default policy | These statuses are now retryable, so the `len(transport.requests) == 1` check needs the no-retry mode. Non-retryable statuses still check one request under the default policy |
| `test_profile_acceptance.py::test_transport_failures_are_wrapped_without_retries_or_leaks` | `retry=RetryPolicy(max_retries=0)` (5 cases) | Connection and timeout failures are now retryable, and the default policy would also really sleep |
| `test_error_details.py::client_for` | Optional `retry=None` argument passed to `ToshlClient`; module-level `NO_RETRY = RetryPolicy(max_retries=0)` | Lets the two tests below opt into the no-retry policy |
| `test_error_details.py::test_missing_or_invalid_description_is_none` | Uses `NO_RETRY` (4 cases) | HTTP 500 is now retried; with the default policy the test would really sleep up to 1.5 s |
| `test_error_details.py::test_transport_error_is_kept_without_chaining_it` | Uses `NO_RETRY` (3 cases) | Same reason for connection and timeout failures |

## Commands and observed red evidence

Environment: macOS, Python 3.11.14, pytest 9.2.0, pytest-socket 0.8.1,
packaging 26.4, HTTPX 0.29.0, build 1.6.1, ruff 0.17.6.

The current SDK wheel is built from this checkout and installed into a fresh
temporary venv. A copy of `tests/` is run from outside the checkout:

```sh
R=$(mktemp -d /tmp/toshl-red.XXXX)
.venv/bin/python -m build --wheel --outdir "$R/dist" .
python3.11 -m venv "$R/venv"
"$R/venv/bin/pip" install pytest==9.2.0 pytest-socket==0.8.1 packaging==26.4 "$R"/dist/*.whl
mkdir -p "$R/suite" && cp -R tests "$R/suite/"
cd "$R" && PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$R/venv/bin/python" -m pytest \
  -p pytest_socket -c /dev/null --confcutdir="$R/suite/tests" \
  --disable-socket "$R/suite/tests"
```

Observed exit **2**:

```text
collected 0 items / 3 errors
ERROR collecting test_error_details.py
E   ImportError: cannot import name 'RetryPolicy' from 'toshl_sdk' (.../site-packages/toshl_sdk/__init__.py)
ERROR collecting test_profile_acceptance.py
E   ImportError: cannot import name 'RetryPolicy' from 'toshl_sdk' (.../site-packages/toshl_sdk/__init__.py)
ERROR collecting test_retries_acceptance.py
E   ImportError: cannot import name 'RateLimit' from 'toshl_sdk' (.../site-packages/toshl_sdk/__init__.py)
Interrupted: 3 errors during collection
3 errors in 0.08s
```

This is the intended missing-implementation failure: the installed wheel has
no `RetryPolicy` or `RateLimit`. All three modules fail at import because the
M1a modules now import `RetryPolicy`. No test body ran against the current SDK.

Static checks, all run and passing:

```sh
.venv/bin/ruff format --check --isolated tests     # 4 files already formatted
.venv/bin/ruff check --isolated --select E4,E7,E9,F tests   # All checks passed!
.venv/bin/python -m compileall -q tests            # no output, exit 0
```

Test self-check (disclosed for QA/PM review). To catch defects in the tests
themselves, the author wrote a throwaway reference implementation in
`/tmp/toshl-scratch-ref/`, outside the repository, installed over the wheel in
a separate temp venv. It is not committed, not pushed and not handed to anyone.
With the same pytest invocation, all 384 cases passed in 0.31 s. That run found
one test defect, now fixed (a scripted transport whose repeated last step made
a second call succeed). Six deliberate mutants of the reference each made
tests fail: inclusive budget compared with `>=` (3 failures), Retry-After
capped by `max_backoff` (10), 501 retried (2), rate limit updated only on 200
(7), one extra retry (86), backoff exponent `k` instead of `k - 1` (66). This
shows the tests are consistent with one reading of the contract. It does not
show that any implementation is correct. QA/PM may discard this evidence if a
scratch implementation is outside the test author's role.

## Contract gaps and ambiguities

Where the contract is silent, the tests make no assertion. Each item below is
untested unless stated.

1. Which HTTPX failures are "connection" failures. Tested: `ConnectError` and
   the four timeouts. Not tested either way: `ReadError`, `WriteError`,
   `RemoteProtocolError`, `ProxyError`, `UnsupportedProtocol` and other
   `RequestError` subclasses, which M1a wraps as `ConnectionError` today.
2. HTTP-date formats. Only IMF-fixdate is tested. RFC 9110 says recipients
   must also accept the obsolete RFC 850 and asctime formats; the contract
   does not say so. Lenient forms (`UTC` instead of `GMT`, no weekday) are
   not tested either way.
3. Edge spellings of integers in `Retry-After` and rate-limit headers:
   surrounding whitespace, `+3`, `-0`, non-ASCII digits, and leading zeros for
   rate-limit headers. `Retry-After: 007` is tested as valid 7 seconds, since
   RFC 9110 delta-seconds is `1*DIGIT`. `1_000` and `5 6` are tested as
   invalid rate-limit values.
4. "Real numbers" for durations. Tested: int and float accepted; bool, str,
   None, list and complex rejected with TypeError. `Decimal`, `Fraction` and
   other `numbers.Real` types are not tested.
5. No validation is specified for `sleep`, `clock` and `jitter` (callable,
   jitter in [0, 1]), nor for `ToshlClient(retry=...)` given a value that is
   not a `RetryPolicy`.
6. `client.rate_limit` after a transport failure, where no response exists.
   "Updated from every HTTP response received" suggests it stays unchanged,
   but this is not stated.
7. Closing the client while a retry is pending (from the `sleep` callable or
   another thread). The contract covers only a client already closed when the
   call starts.
8. Exceptions raised by the injected callables, including KeyboardInterrupt
   during `sleep`.
9. `HTTPError` constructor signature for `retry_after`. The tests only assert
   `errors.HTTPError(418).retry_after is None` and the same for
   `RateLimitError(429)`, read from "None when the header is absent" and the
   M1a precedent for `description`.
10. `Retry-After` values too large for a float (hundreds of digits). A
    `10**20` value is tested and must stop on the budget without sleeping.
11. Jitter call count. The pure-backoff sequence test assumes one `jitter()`
    call per backoff-computed delay and no extra calls. Tests that mix
    Retry-After with backoff use a constant jitter, so they do not constrain
    whether `jitter()` is called when Retry-After is used.
12. Clock call count. Tests use a constant clock, so they do not constrain how
    often or when `clock()` is read.
13. Wait-budget arithmetic is tested only with values exact in binary floating
    point. Rounding behavior at the boundary is not specified.
14. The tests allow extra `RateLimit` fields and check only that
    `limit` and `remaining` exist. Construction-time validation of `RateLimit`
    values is not specified.
15. `RetryPolicy` and `RateLimit` hold no private data, so the repr privacy
    checks can only catch leaks through the client or errors. A user-supplied
    callable's repr is not considered SDK output.

## Limits

- Python 3.11 only locally; CI runs 3.11 and 3.14.
- Tests establish examples and invariants. They cannot prove the absence of
  extra requests, sleeps or logs in paths they do not exercise.

After commit and push this author freezes the branch and does not interact with
the implementation author. No PR or merge is performed by this role.
