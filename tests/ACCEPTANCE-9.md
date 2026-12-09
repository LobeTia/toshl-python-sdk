# Issue #9 acceptance handoff

Branch: `qa/9-async`, from `origin/main` at `54b817c`. Pre-release mode: the test author drafted
[issue-9.md](../docs/contracts/issue-9.md) and its AGENTS.md index entry (delegated by QA/PM)
together with `tests/test_async_acceptance.py`, this report and the anyio pin in
`.github/ci-requirements.txt`. No SDK code, stubs, conftest, skips or xfails. Historical tests are
unchanged.

## Runner

anyio's pytest plugin (ships with anyio, which httpx already requires), asyncio backend only.
Pinned as `anyio==4.16.0` in `.github/ci-requirements.txt`. validate.sh disables plugin autoloading,
so the module loads it with `pytest_plugins = ("anyio",)`; with autoloading on, pytest skips the
duplicate. A module-level `anyio_backend` fixture returns `"asyncio"`.

Socket note: `--disable-socket` also blocks the AF_UNIX `socketpair` that every asyncio event loop
creates for its self-pipe, so no loop can start under validate.sh. An autouse fixture in this module
re-applies pytest-socket with `allow_unix_socket=True` for these tests only and restores the
previous state afterwards; network sockets stay blocked (and are blocked even when the suite runs
without `--disable-socket`). QA/PM may prefer adding `--allow-unix-socket` to validate.sh and the
mutmut arguments instead; the fixture is then redundant but harmless.

## Scope and depth

29 test functions, 122 collected cases, within the 150/600 budget. Shared grids are not re-run.
Most cases are differential: `assert_parity` runs one call on `ToshlClient` and `AsyncToshlClient`
against the same script with one shared `RetryPolicy`, and requires equal results or errors (type,
message, status, error details, `retry_after`, `method`, ids, `reason`, `error_code`, type of
`transport_error`), equal `rate_limit`, equal sleep delays, no call to the blocking `sleep`, and equal
wire requests (method, URL, Authorization, Accept, Content-Type, body, timeout extension). The sync
halves were checked against today's SDK in a scratch script outside the repo: every op, script and
OAuth case behaves as the assertions expect. `time.sleep` is patched to fail in every test.

## Requirement-to-test map

| Requirement | Tests |
| --- | --- |
| Parity rule: nine resources, same public method names, same parameters and defaults, coroutine vs plain iterator methods, constructor, `aclose`/`__aenter__`/`__aexit__`, `rate_limit`, `AsyncSyncRun`, `RetryPolicy.async_sleep`, exports | `test_async_client_mirrors_every_public_sync_method` |
| Smoke per resource: every async public method (52) returns the sync result and sends the sync wire requests | `test_every_async_method_matches_sync` |
| Iterators and runs are async iterators, lazy, return shared models | `test_iterators_and_runs_are_async_iterators` |
| Construction checks before any request: sync client or transport TypeError, both ValueError, credential rules | `test_construction_is_validated_before_any_request` |
| Owned lifecycle: `async with`, idempotent `aclose`, RuntimeError afterwards (reads, writes, iterators, re-entry), no request | `test_owned_client_lifecycle` |
| Injected client stays open; redirects, base_url and auth cannot override M1a; explicit timeout | `test_injected_client_stays_open_and_cannot_override_the_contract` |
| Transport errors on reads, with retries | `test_read_transport_failures_match_sync` |
| Retries, Retry-After (delta and HTTP-date), backoff, wait budget, non-retried errors, decode errors, error details | `test_retries_and_errors_match_sync`, `test_retry_delays_use_only_the_async_sleep` |
| Retry-sleep cancellation: CancelledError, no further request, response closed, client usable | `test_cancelling_a_retry_sleep_propagates_and_sends_nothing_more` |
| Leaving `async with` through cancellation closes owned resources | `test_cancellation_leaving_async_with_closes_the_owned_client` |
| Cancelling an in-flight read | `test_cancelling_an_in_flight_read_sends_nothing_more` |
| Concurrent calls on one client run concurrently; `rate_limit` from a response | `test_concurrent_calls_on_one_client_run_concurrently` |
| Pagination parity: relative and absolute links, filters kept, link-only keys, per-page retries | `test_multi_page_iteration_matches_sync` |
| Laziness, call-time validation, `aclose`, break, client closed mid-iteration | `test_iteration_is_lazy_and_validated_at_call_time`, `test_breaking_out_and_closing_the_client_stop_iteration` |
| Origin safety and pagination errors | `test_unsafe_next_links_are_never_followed`, `test_repeated_pages_and_the_page_limit` |
| Sync runs: page-0 checkpoint, `since` verbatim on every page, tombstones, call-time scope and type checks, run lifecycle with `aclose`, CheckpointError, failure gives no checkpoint | `test_sync_run_matches_sync`, `test_sync_run_lifecycle`, `test_failed_sync_run_has_no_checkpoint` |
| Writes: #8 classification, one request, no sleep, 429/503 not retried | `test_write_failures_match_sync_with_one_request_and_no_sleep` |
| Cancelled write: CancelledError, never replayed, client usable | `test_cancelled_write_propagates_and_is_never_replayed` |
| OAuth single-flight across tasks, sync and async callback, callback before waiters | `test_concurrent_tasks_share_one_refresh` |
| OAuth reactive refresh and token request parity | `test_reactive_refresh_and_token_request_match_sync` |
| OAuth outcomes parity: OTP, 403, second 401, invalid grant, token 500, token transport failures, write replay after 401, no replay after an unknown outcome, no refresh capability | `test_oauth_outcomes_match_sync` |
| Cancelled refresh keeps the token and releases the lock | `test_cancelled_refresh_keeps_the_token_and_releases_the_lock` |
| Failing async callback propagates, request not sent, new token kept | `test_failing_async_callback_propagates_and_keeps_the_new_token` |
| Privacy and quiet for client, resources, iterators, pages, runs and errors | `test_async_objects_are_private_and_quiet` |

## Gaps found and how the contract decides them

1. Async sleep injection: `RetryPolicy` gains `async_sleep` instead of a new policy class, so one policy configures both clients.
2. `on_token_update` may be sync or async; an awaitable result is awaited before the request and before waiters continue.
3. Cancellation always propagates as `CancelledError`, never converted to `WriteOutcomeUnknown`: converting it would break `asyncio.timeout` and task groups. A cancelled write is still never replayed. The brief suggested `WriteOutcomeUnknown` on cancellation; QA/PM may overrule.
4. Iterator methods and `sync()` are plain methods returning async iterators, so validation and the checkpoint scope check raise at call time, as in #4 and #6.
5. `AsyncSyncRun` is a new export; `close()` maps to `aclose()`.
6. `http_client` and `transport` types are checked (TypeError) on the async client only.
7. Backend: asyncio only; trio unspecified. anyio may be used internally if declared.
8. Concurrency: one client per event loop, many tasks allowed, no request lock; iterators and runs belong to one task.

Untested rules: one client per event loop and no cross-thread use (no deterministic black-box
test), the default `async_sleep` (no real sleeps allowed), and "no blocking I/O" beyond
`time.sleep`, `RetryPolicy.sleep` and the sync-transport rejection.

## Red run

Environment: Python 3.14 venv outside the repo with `.github/ci-requirements.txt` (anyio 4.16.0,
httpx 0.29.0), SDK imported from `src/` at `54b817c`, the validate.sh pytest flags on a copy of
tests/:

`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q --tb=line -p pytest_socket -c /dev/null --rootdir=<copy> --disable-socket <copy>`

Observed: **122 failed, 8,222 passed** (all historical tests pass alongside). Every new case fails on
the missing API:

- 88 `RetryPolicy.__init__() got an unexpected keyword argument 'async_sleep'`
- 33 `module 'toshl_sdk' has no attribute 'AsyncToshlClient'`
- 1 export assertion (`AsyncToshlClient`, `AsyncSyncRun` not in `__all__`)

No case hangs: task tests fail fast when the task errors before its gate. `ruff format --isolated`
and `ruff check --isolated --select E4,E7,E9,F` pass on the new file. scripts/validate.sh was not
run; the red result shows the API is missing, not that the tests pass against a working
implementation.
