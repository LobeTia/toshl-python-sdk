# Issue #9: asynchronous client

`AsyncToshlClient` mirrors `ToshlClient` on `httpx.AsyncClient` (#31). M1a to #28 and #10 apply to it unchanged unless this page says otherwise.

## Parity rule

Every public sync method has an async twin with the same name, parameters (names, kinds, defaults), validation, return models, errors and wire requests. Both clients share the same model, request, `Page`, `SyncCheckpoint`, `RetryPolicy`, OAuth and `toshl_sdk.errors` classes. Mapping:

| Sync | Async |
| --- | --- |
| `ToshlClient(**kw)` | `AsyncToshlClient(**kw)`, same keywords |
| `client.<resource>` | same nine attributes: `me`, `accounts`, `categories`, `tags`, `entries`, `budgets`, `budget_history`, `currencies`, `summary` |
| `get`, `list`, `list_page`, `create`, `update`, `delete` | coroutine methods, same names: `await client.tags.list_page(...)` |
| `iter_pages(...) -> Iterator[Page[T]]`, `iter_all(...) -> Iterator[T]` | plain methods returning an async iterator with `aclose()`: `async for page in client.tags.iter_pages(...)` |
| `sync(...) -> SyncRun[T]` | plain method returning `AsyncSyncRun[T]`: `async for`, `checkpoint`, `await run.aclose()` |
| `with client`, `client.close()` | `async with client`, `await client.aclose()` |
| `client.rate_limit` | same property |

`iter_pages`, `iter_all` and `sync` are plain methods so that validation, including the #6 checkpoint scope check, raises at call time; no request is sent until the first `__anext__`. #4 laziness, link safety, `max_pages` and per-page retries apply unchanged; `aclose()` and leaving `async for` early send no further request. `AsyncSyncRun` is exported at the root and follows the #6 run lifecycle with `aclose()` in place of `close()`; after the run is finished, `__anext__` raises `StopAsyncIteration` without a request.

## Differences

- `http_client` must be an `httpx.AsyncClient` and `transport` an `httpx.AsyncBaseTransport`; anything else, including their sync counterparts, raises TypeError before any request. Ownership follows M1a: `aclose()` and `async with` close only an SDK-owned client; an injected client stays open. `aclose()` is idempotent; afterwards every call raises RuntimeError without a request, and `async with` on a closed client raises RuntimeError.
- `RetryPolicy` gains `async_sleep: Callable[[float], Awaitable[None]]`, defaulting to a non-blocking event-loop sleep. The async client awaits `async_sleep(delay)` exactly where #2 calls `sleep(delay)`, with the same delays and wait budget. It never calls `RetryPolicy.sleep`, `time.sleep` or any other blocking sleep, and never performs blocking I/O. `clock` and `jitter` stay plain callables.
- OAuth (#10): one refresh in flight per client, across tasks, guarded by an event-loop lock, not a thread lock. Tasks that need a refresh while one runs wait and use its result. `on_token_update` may be a plain callable or return an awaitable; the async client awaits an awaitable result before the request is sent and before any waiting task continues. The sync client's callback rules are unchanged.

## Cancellation

- Cancelling a task during a retry sleep, a request, a token refresh or the callback propagates `asyncio.CancelledError` unchanged. The SDK never converts, suppresses or retries it, so `asyncio.timeout` and task groups work.
- After cancellation the SDK sends nothing further for that call: no retry, no replay. An in-flight response is closed. The client stays usable.
- A cancelled refresh keeps the old token, calls no callback and releases the lock.
- A write cancelled after it may have been sent has an unknown outcome. It follows the #8 never-replay rule: exactly one request, no sleep, no retry; `CancelledError` propagates and the caller re-reads before acting. Non-cancellation transport failures still raise `WriteOutcomeUnknown` or the not-sent errors as in #8.
- Leaving `async with` through any exception, `CancelledError` included, closes owned resources.

## Concurrency and lifecycle limits

- One client may serve many tasks on one event loop. Concurrent calls run concurrently; the SDK adds no lock around requests (only around refresh). `rate_limit` reflects the latest response received by any task.
- One client per event loop. A client, its iterators and its runs must not be used from another event loop or thread.
- An iterator or `AsyncSyncRun` is consumed by one task at a time.
- Frozen values (models, request models, `Page`, `SyncCheckpoint`, `RetryPolicy`, `OAuthToken`, `OAuthCredentials`) can be shared freely.
- Do not call the sync client from async code; it blocks the loop.

## Event loops

asyncio only, Python 3.11 to 3.14. Trio is unspecified: CI installs no trio, so it would be an untested promise. The SDK may use anyio internally (#31) if it declares `anyio` as a direct dependency with a compatible range. Tests use anyio's pytest plugin on asyncio.

## Decided gaps

- `on_token_update` may be sync or async, detected by whether its result is awaitable.
- Cancellation always propagates as `CancelledError`; it is never turned into `WriteOutcomeUnknown`, because converting it would break asyncio cancellation scopes. The write is still never replayed.
- The sync `RetryPolicy` is reused rather than an async policy class, so one policy can configure both clients.
- Constructor type checks on `http_client` and `transport` are async-only; the sync client keeps M1a behavior.
- Equivalent wire requests: same method, URL, headers, body and timeout as the sync call.
- Privacy and quiet rules (no logs, output or warnings; no secrets or data in any str or repr) cover `AsyncToshlClient`, its resources, iterators and `AsyncSyncRun`.

## Unspecified

- Whether `AsyncToshlClient` also offers a sync `close()` or the sync context manager.
- Validation of `async_sleep` at `RetryPolicy` construction, and the identity of its default.
- What a task that waited for a cancelled or failed refresh does next (raise or refresh again).
- Behavior when `aclose()` runs while other tasks have calls in flight, or `aclose()` is itself cancelled.
- Use from several event loops or threads, and trio.
- Whether a sync `on_token_update` given to the sync client may return an awaitable.
- Everything left unspecified by M1a to #28 and #10.
