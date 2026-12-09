# Toshl Python SDK

An unofficial, typed Python client for the [Toshl Finance API](https://developer.toshl.com/docs/). It is not made or endorsed by Toshl.

The SDK covers API transport and resource models: reads, pagination, incremental sync, writes, OAuth tokens and an async client. Storage, reporting and financial analysis belong in your application. Money values are exact `Decimal`s and are never converted between currencies.

Status: 0.1.0, alpha. The public API may still change between 0.x minor versions; see the [release policy](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/release-policy.md) and the [changelog](https://github.com/LobeTia/toshl-python-sdk/blob/main/CHANGELOG.md).

## Requirements

- Python 3.11, 3.12, 3.13 or 3.14 (CPython). Every version is tested weekly.
- HTTPX `>=0.27,<1`, the only runtime dependency. The minimum, 0.27.0, is tested weekly too.
- asyncio for the async client. Trio is not supported.

## Installation

From source, the supported route today:

```sh
git clone https://github.com/LobeTia/toshl-python-sdk.git
cd toshl-python-sdk
python -m pip install .
```

From PyPI: not yet published. Once a release is published, it will be:

```sh
python -m pip install toshl-python-sdk
```

The distribution is `toshl-python-sdk`; the import is `toshl_sdk`. The package ships `py.typed`, so mypy and pyright use its annotations.

## Authentication

Pass exactly one of `token` or `oauth`.

A personal token, created in your Toshl account, is sent as Basic auth. It does not expire, but you can revoke it:

```python
import os
from toshl_sdk import ToshlClient

client = ToshlClient(token=os.environ["TOSHL_TOKEN"])
```

An OAuth token is sent as a Bearer token. The SDK runs no authorization flow and stores nothing: you obtain the token, and you persist the refreshed tokens it hands back.

```python
from toshl_sdk import OAuthCredentials, OAuthToken, ToshlClient

def save(token: OAuthToken) -> None:
    ...  # store token.access_token, token.refresh_token, token.expires_at

oauth = OAuthCredentials(
    token=OAuthToken(access_token=access, refresh_token=refresh, expires_at=expires_at),
    client_id=client_id,
    client_secret=client_secret,
    on_token_update=save,
)
client = ToshlClient(oauth=oauth)
```

`ToshlClient` needs a plain function for `on_token_update`: it rejects an `async def` callback with TypeError. `AsyncToshlClient` accepts both and awaits an async one.

With a refresh token and both client credentials, the client refreshes shortly before `expires_at` (`refresh_skew`, 60 seconds by default) and once after an API 401, then replays that request once. Only one refresh runs at a time per client. `errors.InvalidGrantError` means the grant is dead and the user must authorize again; other refresh failures raise `errors.TokenRefreshError`. A 401 carrying `X-Toshl-OTP` is a two-factor challenge and is never refreshed.

Each method's docstring names the Toshl scope it needs, for example `entries:r` or `entries:rw`. The SDK does not check scopes locally.

## Quick start

```python
import datetime
import os

from toshl_sdk import ToshlClient

with ToshlClient(token=os.environ["TOSHL_TOKEN"]) as client:
    print(client.me.get().id)
    for entry in client.entries.iter_all(
        from_date=datetime.date(2026, 1, 1),
        to_date=datetime.date(2026, 12, 31),
    ):
        print(entry.id, entry.amount, entry.currency.code if entry.currency else None)
```

The same with the async client:

```python
import asyncio
import datetime
import os

from toshl_sdk import AsyncToshlClient

async def main() -> None:
    async with AsyncToshlClient(token=os.environ["TOSHL_TOKEN"]) as client:
        profile, accounts = await asyncio.gather(
            client.me.get(), client.accounts.list()
        )
        async for entry in client.entries.iter_all(
            from_date=datetime.date(2026, 1, 1),
            to_date=datetime.date(2026, 12, 31),
        ):
            print(entry.id, entry.amount)

asyncio.run(main())
```

Runnable versions are in [examples/](https://github.com/LobeTia/toshl-python-sdk/tree/main/examples). They use `httpx.MockTransport` or synthetic models, so they run offline:

- `quickstart.py`: sync profile and paginated tag reads.
- `async_read.py`: concurrent async reads and an entry sync with a stored checkpoint.
- `safe_write.py`: a create, an update from a fresh read, an outcome-unknown write and a repeating-entry delete.
- `entries.py`, `budgets.py`, `sync.py`: per-currency totals, remaining budget limits and a checkpointed tag mirror.

## Resources

Every resource is an attribute of the client. Read methods:

| Attribute | Methods | Notes |
| --- | --- | --- |
| `me` | `get()` | The authenticated `Profile`. |
| `accounts`, `categories`, `tags` | `get(id)`, `list`, `list_page`, `iter_pages`, `iter_all`, `sync` | Filters such as `status`, `type`, `search`, `ids`, `since`. |
| `entries` | same as above | `from_date` and `to_date` are required. |
| `budgets` | same as above | `from_date` and `to_date` are required. |
| `budget_history` | `list`, `list_page`, `iter_pages`, `iter_all` | The budget ID comes first; `to_date` is required. |
| `currencies` | `list` | Not paginated. |
| `summary` | `get(from_date=..., to_date=...)` | GET /me/summary, filterable by account, category, tag and location. |

Response models are dataclasses (`Account`, `Category`, `Tag`, `Entry`, `Budget`, `Summary` and others, all exported from `toshl_sdk`). Known fields are typed; fields the SDK does not model stay in `.extra`, with fractional numbers kept as `Decimal`. Unknown enum values are accepted as plain strings, and tombstones (`{"id": ..., "deleted": true}`) parse.

Entry dates are `datetime.date`. Budget, budget history, summary and budget recurrence dates (`from_`, `to`, `start`, `end`) are the server's raw strings, not `datetime.date`: they can be calendar-invalid, as in Toshl's own examples (`2013-02-30`). Parse them yourself where you need dates, for example:

```python
try: start = date.fromisoformat(budget.from_ or "")
except ValueError: start = None
```

Write methods:

| Resource | Create | Update | Delete |
| --- | --- | --- | --- |
| `entries` | `create(EntryCreate(...))` | `update(EntryUpdate.from_entry(entry, ...), scope=...)` | `delete(id, scope=..., confirm_linked_effects=...)` |
| `categories` | `create(CategoryCreate(...))` | `update(CategoryUpdate.from_category(category, ...))` | `delete(id, confirm_linked_effects=True)` |
| `tags` | `create(TagCreate(...))` | `update(TagUpdate.from_tag(tag, ...))` | `delete(id, confirm_linked_effects=True)` |
| `accounts` | `create(AccountCreate(...))` | `update(AccountUpdate.from_account(account, ...))` | `delete(id, confirm_linked_effects=True)` |
| `budgets` | `create(BudgetCreate(...))` | `update(BudgetUpdate.from_budget(budget, ...), scope=...)` | `delete(id, confirm_linked_effects=True)` |

`EntryCreate` also takes `repeat=EntryRepeatSpec(...)` for repeating entries and `transaction=EntryTransactionSpec(...)` for transfers; `BudgetCreate` takes `recurrence=BudgetRecurrenceSpec(...)`. `create` returns an `...Created` object with the new `id` and, when the server sent one, the parsed record.

## Write safety rules

Toshl documents no idempotency keys, and a field omitted from a PUT is unset on the server. The SDK is strict about both:

- Updates are full replacements built from a fresh read. `EntryUpdate.from_entry(entry, desc="new")` copies every field you did not change, so nothing is cleared by accident. Every `from_*` keyword defaults to `KEEP` (type `Keep`, both exported), so a wrapper can take `desc: str | None | Keep = KEEP` and pass it through. Update requests cannot be constructed directly. Records the SDK cannot send back safely (tombstones, records without `modified`, unknown fields, system categories, meta tags) are refused locally with `errors.UnsupportedResourceError` (for entries its subclass `errors.UnsupportedEntryError`), before any request.
- Repeating writes need an explicit scope. Updating or deleting a repeating entry needs `scope="one"`, `"tail"` or `"all"` (the exported `Scope` type), and every budget update needs `scope`. The SDK never relies on the server default (`all`). Toshl warns that an entry update with a scope discards earlier changes made to the entries in the repeat.
- Deletes with undocumented side effects need `confirm_linked_effects=True`: categories, tags, accounts and budgets always (typed `Literal[True]`), entries when they are half of a transfer. Toshl applies those effects server-side, perhaps asynchronously. Deleting an account, for example, moves its entries to the default account.
- Every POST, PUT and DELETE is sent exactly once: never retried and never slept on, whatever the `RetryPolicy`. The only replay is after a 401 with OAuth refresh, because a 401 means the request was rejected before processing.
- `errors.WriteOutcomeUnknown` means the request may have reached the server, for example when the connection dropped while reading the response. It is deliberately not an `errors.TransportError`. Re-read the record before you act; never resend blindly. A `ServerError` (5xx) on a write is not proof that nothing was applied either. An `errors.TransportError` (`ConnectionError` or `TimeoutError`) on a write means the request was never sent.
- `errors.WriteResponseError` means the write was applied but the response was unusable. Both write errors carry the record ID in `resource_id` (None for a create).
- On `errors.ConflictError` (409), re-read the record and rebuild the update.
- Account and budget updates send back fields as read that Toshl may treat as read-only or reject on update: for accounts `limit`, `order`, `count`, `goal`, `connection`, `settle` and `billing`; for budgets `order` and `recurrence`, also with `scope="one"`. This has not been checked against the live API. If an update fails with a validation error on one of these fields, re-read the record and open an issue rather than retrying.

## Pagination and incremental sync

- `list(...)` returns one page as a plain list. `list_page(...)` returns a `Page` with the items, the `next_page`, `previous_page`, `first_page` and `last_page` numbers, `rate_limit` and `toshl_modified`.
- `iter_pages(...)` and `iter_all(...)` are lazy: one request per page, only when you reach it. They follow `Link: rel="next"` only to `https://api.toshl.com` on the same path, keep your filters on every page, and stop after `max_pages` (10,000 by default). A foreign, malformed or repeated link raises `errors.PaginationError` before any request is sent.
- `sync(checkpoint=None)` on accounts, categories, tags, entries and budgets yields every changed and deleted record since the checkpoint, duplicates included. Its `checkpoint` is available only after the run was consumed to the end. Store `checkpoint.to_json()` together with your data, and load it with `SyncCheckpoint.from_json`. An interrupted run gives no checkpoint, and replaying from the old one is safe if you upsert by `id`. Entry and budget checkpoints are tied to their date range; a different range needs a full read. Lossless sync is not promised: run a periodic full read to reconcile.

## Errors

Every SDK exception subclasses `toshl_sdk.errors.ToshlError`.

- `HTTPError` carries `status_code`, `error_id`, `description`, `fields` and `retry_after`. Subclasses: `AuthenticationError` (401), `PermissionDeniedError` (403), `NotFoundError` (404), `ValidationError` (400), `ConflictError` (409), `RateLimitError` (429), `ServerError` (5xx).
- `TransportError` and its subclasses `ConnectionError` and `TimeoutError` wrap HTTPX failures in `transport_error`.
- `ResponseDecodeError` covers unexpected response shapes, with `PaginationError`, `CheckpointError` and `WriteResponseError` as subclasses.
- `WriteOutcomeUnknown`, `UnsupportedResourceError` (and its subclass `UnsupportedEntryError`), `TokenRefreshError` and `InvalidGrantError` are described above.
- `toshl_sdk.errors.__all__` lists every public error class.

Exception messages and the reprs of clients, models and errors never show tokens, amounts, names, IDs or response bodies, and the SDK emits no logs. Read the attributes when you need the data.

## Retries, timeouts and rate limits

- Reads (GET) are retried at most twice after a connection or timeout failure, or a 429, 500, 502, 503 or 504 response. Backoff is exponential with jitter, honours `Retry-After` (delta-seconds, IMF-fixdate or asctime dates; the obsolete RFC 850 form is ignored), and stops when the 30-second wait budget would be exceeded. Configure it with `RetryPolicy(max_retries=..., initial_backoff=..., max_backoff=..., wait_budget=...)`; `RetryPolicy(max_retries=0)` disables retries.
- Default timeouts are 5 seconds to connect and 30 seconds to read or write. Pass `timeout=` to change them.
- Redirects are never followed. API credentials only go to `api.toshl.com`; OAuth refreshes go to `toshl.com/oauth2/token`.
- `client.rate_limit` holds the `X-RateLimit-Limit` and `X-RateLimit-Remaining` values of the latest response.
- You can inject an `http_client` (`httpx.Client`) or a `transport` (`httpx.BaseTransport`); `AsyncToshlClient` takes their async counterparts. An injected client stays open when the SDK client closes. `httpx.MockTransport` is the easiest way to test code that uses the SDK.

## Async client, concurrency and lifecycle

`AsyncToshlClient` takes the same arguments and has the same resources and methods as `ToshlClient`. Calls are coroutines; `iter_pages`, `iter_all` and `sync` return async iterators; you close the client with `async with` or `await client.aclose()`. Retry delays use `RetryPolicy.async_sleep`, which does not block the event loop. `on_token_update` may be a plain function or a coroutine function.

- One async client may serve many tasks on one event loop, and calls run concurrently. Do not share it across event loops or threads.
- An iterator or sync run should be consumed by one task at a time.
- Cancellation (`asyncio.CancelledError`, `asyncio.timeout`) always propagates. A write cancelled after it may have been sent has an unknown outcome and is never replayed: re-read before acting.
- Request models, `Page`, `SyncCheckpoint`, `RetryPolicy` and the OAuth classes are frozen and safe to share. Response models are mutable dataclasses: share one only if nobody changes it.
- Do not call the sync client from async code; it blocks the loop.
- After `close()` or `aclose()`, every call raises `RuntimeError` without a request.

## Scope limitations

Not supported in 0.1.0:

- Bulk writes; account move, reorder and merge; category and tag merge; budget move, reorder and history writes.
- Changing a repeat rule or transfer companion on update; changing account status, limit or bank connection; changing `custom` data on update.
- Entry locations, images, reminders and splits on create.
- Other Toshl endpoints, such as bank connections, exports and images.
- Running an OAuth authorization flow, revoking tokens or storing them.
- Currency conversion, ETags and conditional requests, Trio, and sharing an async client across event loops.

Several behaviours rest on project decisions where the Toshl docs are silent, such as taking the sync checkpoint from the first page. No test runs against the live API; every check uses synthetic data and mock transports.

## Specifications

Each behaviour above is specified in a per-issue contract that the acceptance tests check:

- Reads: [package and profile](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/m1a.md), [retries and rate limits](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-2.md), [accounts, categories and tags](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-3.md), [pagination](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-4.md), [entries](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-5.md), [incremental sync](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-6.md), [budgets, currencies and summary](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-7.md).
- Writes: [entries](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-8.md), [categories and tags](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-25.md), [accounts](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-26.md), [budgets](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-27.md), [repeating entries and transfers](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-28.md).
- Clients: [OAuth](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-10.md), [async](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/contracts/issue-9.md).

## Contributing

Work is tracked in [GitHub issues](https://github.com/LobeTia/toshl-python-sdk/issues). Read [AGENTS.md](https://github.com/LobeTia/toshl-python-sdk/blob/main/AGENTS.md) for the workflow and run `scripts/validate.sh` before opening a PR. The [research notes](https://github.com/LobeTia/toshl-python-sdk/blob/main/docs/research.md) and [contracts](https://github.com/LobeTia/toshl-python-sdk/tree/main/docs/contracts) record the design. Never commit credentials or real financial data.

## License

Copyright (C) 2026 Mattia Lobertini. Licensed under the GNU Affero General Public License v3.0 only (`AGPL-3.0-only`); see [LICENSE](https://github.com/LobeTia/toshl-python-sdk/blob/main/LICENSE).
