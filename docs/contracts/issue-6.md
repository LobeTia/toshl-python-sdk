# Issue #6: incremental reads and checkpoints

Adds checkpointed incremental reads on the #4 paginator. The application owns storage, deduplication and commit timing. Existing read methods are unchanged. No conditional requests (ETag, If-Modified-Since); 304 stays an HTTPError.

## Public API

- Export `SyncCheckpoint` and `SyncRun` at package root and `CheckpointError` (subclass of `ResponseDecodeError`) from `toshl_sdk.errors`.
- `client.accounts`, `client.categories`, `client.tags` gain keyword-only `sync(*, checkpoint: SyncCheckpoint | None = None, per_page: int = <list default>, max_pages: int = 10_000) -> SyncRun[T]`.
- `client.entries` gains `sync(*, from_date: datetime.date, to_date: datetime.date, checkpoint: SyncCheckpoint | None = None, per_page: int = 200, max_pages: int = 10_000) -> SyncRun[Entry]`. Dates follow #5 validation.
- No other filters are offered: a record that leaves a filter would never come back as a change or tombstone.
- `SyncRun[T]` is an `Iterator[T]` yielding every changed and deleted record in server order, duplicates kept, through the #4 iterator. Its `checkpoint` property returns the next `SyncCheckpoint` only after the run is exhausted normally. Before then, or after any error or `close()`, it raises RuntimeError. `close()` stops the run and sends no further requests.

## Wire query

- Always send `page`, `per_page` and `include_deleted=true`. Entries also send `from` and `to`.
- With a checkpoint, send `since` set to `checkpoint.value` verbatim (HTTPX percent-encodes it). Without one, omit `since`: a full read that still yields a checkpoint.
- Every followed page keeps the full effective query, `since` included (#4).
- Validation happens at call time. Laziness, per-page retries, link safety, `max_pages` and closure follow #4.

## Checkpoints

- `SyncCheckpoint` is a frozen, keyword-only dataclass: `resource: str` (`accounts`, `categories`, `tags`, `entries`), `scope: tuple[tuple[str, str], ...]`, `value: str`.
- `scope` is the effective query minus `page`, `per_page`, `since` and `include_deleted`, as `(key, value)` pairs sorted by key. For entries it is `(("from", ...), ("to", ...))`; for the other resources it is `()`.
- `value` comes only from a response's `Toshl-Modified` header, verbatim. The SDK never derives it from local time, `modified` fields or `Date`.
- Construction validates types (TypeError) and values (ValueError): a known resource, a nonblank `value`, and string pairs.
- `to_json() -> str` emits a JSON object `{"version": 1, "resource": ..., "scope": [[key, value], ...], "value": ...}`. `SyncCheckpoint.from_json(text: str)` accepts exactly that shape. Anything else, including an unknown version or extra keys, raises ValueError; a non-str argument raises TypeError.
- Scope check: `sync()` raises ValueError before any request when the checkpoint's `resource` or `scope` differs from the call's. Changing entry date bounds therefore needs a full read (`checkpoint=None`).

## Multi-page semantics

- The next checkpoint is page 0's `Toshl-Modified`, the value from the first response of the run.
- Later pages' headers are ignored, even when missing or different.
- If page 0's header is absent, empty or repeated (`Page.toshl_modified is None`), `CheckpointError` is raised before any item is yielded.
- Rationale (project decision): the docs say lists return the most recently changed resources first. A change during iteration then has a later `modified` than page 0's value and returns next run. Records shifted across page boundaries show up as duplicates, not losses. Duplicates are expected and the application deduplicates by `id`.

## Interruption and replay

- Any failure mid-run, whether HTTP, transport, decode, pagination, `CheckpointError`, closure or caller `break`, produces no checkpoint.
- Replaying with the old checkpoint sends the identical query and is safe: the application overwrites by `id`.

## Tombstones

Tombstones are ordinary #3/#5 models with `deleted is True`, minimal ones included. The SDK yields them unchanged; the application removes those ids.

## Entries and date bounds

The SDK sends `since` together with `from`/`to` and yields what the server returns. It filters nothing client-side, including entries dated outside the bounds. Whether the server applies both filters, and whether an entry moved outside the window comes back as a change, is undocumented. Reconciliation: use a fixed, wide window and run a periodic full read.

## Example

The implementation author adds `examples/sync.py`. It shows tags (or entries) synced into an in-memory dict keyed by id: apply upserts and tombstone removals to a staging copy, then commit the store and `checkpoint.to_json()` only after the run is exhausted. It replays a run to show deduplication and simulates an interruption that leaves the store and checkpoint unchanged. Its `__main__` uses only synthetic models and a stored checkpoint: no token, network or database. The #5 import and offline checks apply.

## Shared rules

- Errors, retries, lifecycle and privacy follow M1a and #2 to #5. Fixed-text messages.
- No checkpoint value, scope value or date bound appears in `SyncCheckpoint`, `SyncRun` or exception str/repr. `SyncCheckpoint` repr shows only `resource`.
- No logs.

## Acceptance

- Coverage:
  - all four resources: wire query with and without checkpoint, `since` verbatim on every page, `include_deleted=true`;
  - checkpoint from page 0 across multiple pages with differing or missing later headers;
  - missing, empty or repeated page 0 header;
  - `checkpoint` unavailable before exhaustion, after errors, `break` and `close()`;
  - interruption then replay with an identical query;
  - scope and resource mismatch with no request; JSON round-trip and malformed JSON;
  - tombstones yielded; entry date validation and scope;
  - privacy and laziness.
- The existing 6,597 tests stay unchanged and passing. The test author adds only `tests/test_sync_acceptance.py` and `tests/ACCEPTANCE-6.md`.

## Decided gaps

- Page 0's header is the checkpoint; later headers are ignored. This is a project decision, not a server guarantee. Rationale: lists are ordered most recently changed first, so a record changed during a run moves to the front and can only push later records down a page (a duplicate, deduplicated by id), never skip one; the change itself is newer than page 0's value and returns on the next run.
- `include_deleted=true` is always sent, including on full reads.
- `since` combined with entry date bounds: sent together, nothing filtered locally, reconciliation by periodic full read.
- Lossless sync is not promised. The promise is no checkpoint without full consumption, safe replay and expected duplicates.

- Page 0 retries: the checkpoint is the `Toshl-Modified` of the page-0 response that succeeded; failed attempts are ignored. A `Date` or any other header is never used.
- A `Toshl-Modified` value that is empty or whitespace-only counts as missing (CheckpointError). Any other value is kept verbatim, including surrounding whitespace.
- Sync requests never take `since`, `include_deleted`, `from` or `to` from a Link target; other link-only keys follow #4. A full read therefore never sends `since`.
- `sync(checkpoint=...)` with anything other than a `SyncCheckpoint` or None raises TypeError before any request. `per_page` follows #3 (non-bool int, 10..500).
- `SyncCheckpoint` construction: `value` is required; `scope` must be a tuple of 2-tuples of strings (TypeError for other types, including lists), sorted by key in Python string (code point) order with unique keys (ValueError otherwise). Because construction rejects unsorted scopes, a swapped-order mismatch may be reported by construction or by `sync()`. The same rules apply in `from_json`. Construction does not tie scope to resource; a mismatch is detected by `sync()` as ValueError, including the same pairs in another order.
- `from_json`: `version` must be the JSON integer 1 (`1.0`, `true`, `"1"` are ValueError); duplicate keys raise ValueError; surrounding JSON whitespace is allowed.
- Run lifecycle: a run that raised an error or was closed is finished. Further `next()` raises StopIteration without a request, and `checkpoint` raises RuntimeError forever. A run that was merely paused (the caller stopped calling `next()`) and is later consumed to exhaustion releases its checkpoint. An exhausted run keeps its checkpoint, including after `close()`.
- Every response stream is closed after success, error and `close()`.
- No log records on any logger other than `httpx` and `httpcore`, on every path including CheckpointError, scope mismatch and close.
- Where the contract says only "raises RuntimeError" or "raises ValueError", subclasses are acceptable; tests use isinstance.

## Unspecified

- Exact `to_json` whitespace and key order (tests parse the JSON).
- Server behavior for stale or rejected `since` values; it surfaces as the M1a HTTPError.
- Whether `SyncRun` exposes page metadata.
- Which error wins when several arguments are invalid at once.
- Behavior of calling `SyncRun.close()` more than once.
- Whether a closed client raises RuntimeError from `sync()` or from the first `next()`.
- Carried over from #4: whether a PaginationError (including `limit`) is raised before or after its page is yielded.

Verified primary references: [sync: Toshl-Modified, since, include_deleted](https://developer.toshl.com/docs/sync/), [API overview: pagination, modified](https://developer.toshl.com/docs/), [caching](https://developer.toshl.com/docs/caching/), [list entries](https://developer.toshl.com/docs/entries/list/), [accounts list](https://developer.toshl.com/docs/accounts/list/), [categories list](https://developer.toshl.com/docs/categories/list/), [tags list](https://developer.toshl.com/docs/tags/list/). The docs say nothing about pagination, date bounds or header consistency during sync.
