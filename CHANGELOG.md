# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html) with the 0.x rules in [docs/release-policy.md](docs/release-policy.md).

## [Unreleased]

Nothing is released yet; the first release will be 0.1.0. Every change since the start of the project is listed here.

### Added

- `ToshlClient`, a synchronous client on HTTPX with personal-token Basic auth, default timeouts (5 s connect and pool, 30 s read and write), no redirects, injectable `http_client` or `transport`, and owned-resource cleanup ([M1a](docs/contracts/m1a.md)).
- Typed reads: `me`, `accounts`, `categories`, `tags`, `entries`, `budgets`, `budget_history`, `currencies` and `summary`, with exact `Decimal` money, unknown fields kept in `extra`, and tolerant enums ([#3](docs/contracts/issue-3.md), [#5](docs/contracts/issue-5.md), [#7](docs/contracts/issue-7.md)).
- Bounded, jittered read retries that honour `Retry-After`, configured with `RetryPolicy`, and `client.rate_limit` ([#2](docs/contracts/issue-2.md)).
- `list_page`, `iter_pages` and `iter_all` with `Page` metadata and safe `Link` following restricted to `api.toshl.com` ([#4](docs/contracts/issue-4.md)).
- Incremental reads with `sync()`, `SyncRun` and serializable `SyncCheckpoint` on accounts, categories, tags, entries and budgets ([#6](docs/contracts/issue-6.md), [#7](docs/contracts/issue-7.md)).
- Writes: entries ([#8](docs/contracts/issue-8.md)), categories and tags ([#25](docs/contracts/issue-25.md)), accounts ([#26](docs/contracts/issue-26.md)), budgets ([#27](docs/contracts/issue-27.md)), and repeating entries and transfers ([#28](docs/contracts/issue-28.md)). Updates are built from a fresh read, repeating writes need an explicit scope, deletes with undocumented side effects need `confirm_linked_effects=True`, and writes are never retried. `WriteOutcomeUnknown` reports ambiguous outcomes.
- OAuth bearer tokens with proactive and reactive refresh, token rotation and an `on_token_update` callback through `OAuthCredentials` and `OAuthToken` ([#10](docs/contracts/issue-10.md)).
- `AsyncToshlClient` with the same API on asyncio, `AsyncSyncRun`, non-blocking retry sleeps and cancellation that always propagates ([#9](docs/contracts/issue-9.md)).
- Structured errors under `toshl_sdk.errors`, private reprs and no logging.
- `py.typed`, AGPL-3.0-only license metadata, and offline examples.
- `errors.TransportError`, the public base of `ConnectionError` and `TimeoutError`, and `toshl_sdk.errors.__all__` ([tech-debt-1](docs/contracts/tech-debt-1.md)).
- `Scope` (`Literal["one", "tail", "all"]`), and `KEEP` with its type `Keep`, the default of every `from_*` keyword ([tech-debt-1](docs/contracts/tech-debt-1.md)).

### Changed

Breaking changes to code written against main before the first release ([tech-debt-1](docs/contracts/tech-debt-1.md)):

- `RepeatRule` is renamed `EntryRepeatSpec` and `TransferCompanion` is renamed `EntryTransactionSpec`, with no aliases.
- `WriteResponseError` and `WriteOutcomeUnknown` no longer have `entry_id`; read `resource_id`, which has the same value for entries.
- `UnsupportedEntryError` now subclasses `UnsupportedResourceError`.
- Budget `update` takes `scope: Scope`, entry `update` and `delete` take `scope: Scope | None`, and the account, category, tag and budget deletes take `confirm_linked_effects: Literal[True]`. Runtime checks are unchanged; type checkers now reject a plain `str` scope or a `bool` flag.
- A `Retry-After` date in the obsolete RFC 850 form is treated as invalid: the retry uses backoff and `retry_after` is None.
- `ToshlClient` rejects an async `on_token_update` callback with TypeError, instead of dropping the refreshed token ([#10 amendment](docs/contracts/issue-10.md)).

### Migration notes

- Replace `RepeatRule(...)` with `EntryRepeatSpec(...)` and `TransferCompanion(...)` with `EntryTransactionSpec(...)`; the arguments are the same.
- Replace `error.entry_id` with `error.resource_id` on `WriteResponseError` and `WriteOutcomeUnknown`.
- An `except errors.UnsupportedResourceError` clause now also catches `UnsupportedEntryError`; put an `except errors.UnsupportedEntryError` clause first if you handle them differently.
- A scope held in a `str` variable needs the `Scope` type for type checkers:

  ```python
  # before
  scope: str = "one"
  client.entries.update(update, scope=scope)
  # after
  from toshl_sdk import Scope
  scope: Scope = "one"
  client.entries.update(update, scope=scope)
  ```
