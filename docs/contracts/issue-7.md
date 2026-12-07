# Issue #7: budgets, currencies and the user summary

Read-only budgets, budget history, currencies and `/me/summary` on the #3, #4 and #6 machinery. No writes, no conditional requests (currencies ETag unused), no exchange rates.

Toshl documents no account summary endpoint. The closest documented read is GET /me/summary, filterable by accounts; this issue delivers that instead. Account `daily_sum_median` and `avg` stay in `Account.extra`.

## Resources and methods

- `client.budgets`: `get(id)` (GET /budgets/<id>), keyword-only `list`, `list_page`, `iter_pages`, `iter_all` (GET /budgets) and `sync`. Scope `budgets:r`.
- `client.budget_history`: `list`, `list_page`, `iter_pages`, `iter_all`, each taking a positional `budget_id: str` then keywords (GET /budgets/<budget_id>/history). Scope `budgets:r`. `budget_id` follows #3 get ID rules and is one path segment; #4 path equality applies to the encoded path.
- `client.currencies`: keyword-only `list(...) -> list[SupportedCurrency]` (GET /currencies). Scope `entries:r`. Not paginated: no `page`/`per_page` sent, Link ignored, no page or iterator methods.
- `client.summary`: keyword-only `get(...) -> Summary` (GET /me/summary). Scopes `entries:r`, `budgets:r`, `accounts:r`.
- Scopes are documented in docstrings, never checked locally. Page methods follow #4; `list` reads one page (#3).

## Arguments

Validation happens at call time, before any request. #3 and #5 rules apply unless stated.

- Budgets list methods: `from_date`, `to_date` (required, #5 date rules, wire `from`/`to`); `page=0`, `per_page=200` (10..500), `since`, `include_deleted`; `tags`, `categories`, `accounts` (#5 sequences: empty raises ValueError); `search` (may be empty); `parent` (nonblank); `expand`, `has_problem`, `one_iteration_only` (bool or None, lowercase). No `ids`, no `!` keys.
- Budget history: `to_date` required, `from_date: date | None = None`; when both are set, `from_date > to_date` raises ValueError. `page`, `per_page` as above.
- Currencies: `currencies: Sequence[str] | None` (#5 sequences), `since` (opaque nonblank), `types: str | None` (one of `fiat`, `commodity`, `crypto`, `deprecated`; wire `types`).
- Summary: `from_date`, `to_date` (required, #5 rules); `currency: str | None` (nonblank, sent literally, no code regex); `accounts`, `categories`, `tags`, `locations`, `exclude_categories`, `exclude_tags`, `exclude_locations` (wire `!categories`, `!tags`, `!locations`; #5 sequences); `search` (may be empty).
- Omit None values; always send `page`/`per_page` (budgets, history) and required date bounds.

## Sync

- `client.budgets.sync(*, from_date, to_date, checkpoint=None, per_page=200, max_pages=10_000) -> SyncRun[Budget]`, exactly as #6 entries, scope `(("from", ...), ("to", ...))`.
- `SyncCheckpoint` resources gain `budgets`; other #6 rules unchanged.
- No sync for currencies (no `include_deleted`, no pagination), history or summary.

## Models

Export `Budget`, `BudgetRecurrence`, `BudgetHistory`, `SupportedCurrency`, `Summary`, `SummaryTotals`. Keyword-constructible dataclasses. Every field except `Budget.id` and `SupportedCurrency.code` defaults to None; `extra` defaults to a new dict. Missing key or null gives None.

- `Budget`: `id: str`; `parent`, `name`, `modified`, `type`, `status: str | None`; `from_`, `to: str | None` (wire `from`, `to`); `limit`, `limit_planned`, `amount`, `planned`, `history_amount_median`, `rollover_amount`, `rollover_amount_planned`, `percent`, `delta: Decimal | None`; `currency: Currency | None`; `rollover`, `rollover_override`, `recalculated: bool | None`; `deleted: bool | None` (#3 legacy 0/1); `order: int | None`; `recurrence: BudgetRecurrence | None`; `tags`, `categories`, `accounts`, `exclude_tags`, `exclude_categories`, `exclude_accounts: list[str] | None` (wire `!tags` and so on); `extra`. `problem`, the example's undocumented `median` and unknown keys stay in `extra`.
- `BudgetRecurrence`: `frequency`, `start`, `end: str | None`; `interval`, `iteration: int | None`; `extra` (holds `byday`, `bymonthday`, `bysetpos`).
- `BudgetHistory`: `budget_id`, `from_`, `to: str | None`; `limit`, `limit_planned`, `amount`, `planned`, `rollover_amount`, `rollover_amount_planned: Decimal | None`; `currency: Currency | None`; `extra`. No required key.
- `SupportedCurrency`: `code: str` (the response object key); `name`, `symbol`, `modified`, `type: str | None`; `precision: int | None`; `extra`. A `code` key inside the value stays in `extra`.
- `Summary`: `from_`, `to: str | None`; `expenses`, `incomes: SummaryTotals | None`; `budget: Budget | None` (Budget rules, string `id` required); `left`, `left_planned`, `balance: Decimal | None`; `extra`.
- `SummaryTotals`: `sum`, `sum_planned`, `daily_median`, `all_time_avg: Decimal | None`; `count: int | None`; `extra`.
- Money and rates: #3/#5 exact Decimal, sign kept, no conversion. Integers and strict booleans: #5. Enum-like strings accept unknown values. Minimal tombstones parse.
- Dates on these models are opaque strings, not `datetime.date`: the documented budget and history examples contain `2013-02-30`.

## Response shapes and failures

- Budgets and history: array of objects; Budget and Summary get: object; currencies: object whose values are all objects, yielded in response key order, `{}` gives `[]`. Anything else raises ResponseDecodeError for the whole response, without retry.
- 403 raises PermissionDeniedError with M1a details and no retry (#2), on every new method. Other HTTP errors, retries, rate limits, `Page` metadata, lifecycle and closure follow M1a and #2 to #6.
- No field value of the new models, query value, date bound or ID appears in model, resource, `Page` or exception str/repr. Fixed-text messages, no logs.

## Example

The implementation author adds `examples/budgets.py`: one month's budgets with remaining limit (`limit - amount`) in each budget's own currency, plus a summary, without conversion. `__main__` uses synthetic models only; #5 offline and import checks apply.

## Acceptance

- Coverage:
  - every method: wire path, query, defaults, validation, `!` keys, enums;
  - budgets and history multi-page with filters kept, history path encoding and hostile links;
  - budget sync per #6, `budgets` checkpoints and scope mismatch;
  - each model field, nulls, missing and unknown keys, tombstones, exact Decimal, opaque dates, currency key order;
  - malformed payloads, 403 on every endpoint, privacy, lifecycle.
- The existing 7,262 tests stay unchanged. The test author adds only `tests/test_additional_reads_acceptance.py` and `tests/ACCEPTANCE-7.md`.

## Decided gaps

- Account summaries: replaced by GET /me/summary.
- Budget `from`/`to` required although the overview says "whenever possible": the list page marks both required, matching #5. Project decision.
- `types` takes one value: the docs say "a specific type".
- The currency `rate`/`main_rate` on budgets are stored values, not a feed. The summary `currency` argument asks the server to compute; the SDK converts nothing.

- Wire names follow the docs: budget history sends `from` and `to`; `has_problem`, `one_iteration_only` and the summary `currency` use the same names on the wire as in Python.
- `budget_id` on `budget_history` methods is the first parameter, positional or keyword.
- Only the listed methods are part of this contract; whether a resource also has other methods (for example `budget_history.get`) is unspecified.
- New models may define dataclass fields beyond those listed, but never a field this contract leaves in `extra` (`problem`, `median`, `byday`, `bymonthday`, `bysetpos`).
- The #5 rulings apply to every new model: empty strings in ID lists are kept; money accepts any finite JSON number and keeps its exact digits, exponent and sign (including `-0.0`); integer fields accept JSON integer tokens only; one malformed element rejects the whole response and iterators yield nothing from that page; the legacy 0/1 form applies only to `deleted`.
- `Summary.budget` follows the full Budget rules, including legacy `deleted`.
- An empty currency key (`{"": {...}}`) raises ResponseDecodeError.
- Link path equality is exact on the raw encoded path, as in #4: `%e9` versus `%E9` and `%61` versus `a` are different paths and unsafe.
- 403 raises PermissionDeniedError without retry on every request, including a later page of an iteration. A `Retry-After` on a 403 is still parsed into `retry_after` per #2, and still causes no retry.
- Amounts are never converted: the summary `currency` argument only goes on the wire, and budget `rate`/`main_rate` never change `limit`, `amount` or any other value.
- A budget sync checkpoint whose scope pairs are in another order is a scope mismatch (ValueError), per #6.
- "No logs" also means no stdout or stderr output and no Python warnings from SDK calls.

## Unspecified

- The currency of summary amounts when `currency` is omitted.
- Duplicate keys in a currencies object.
- Server behavior of `expand` and `one_iteration_only`.
- Everything left unspecified by #4 to #6, including which error wins among several invalid arguments.

Verified primary references: [API overview: pagination, exchange rates](https://developer.toshl.com/docs/), [budget fields](https://developer.toshl.com/docs/budgets/), [list budgets](https://developer.toshl.com/docs/budgets/list/), [get budget](https://developer.toshl.com/docs/budgets/get/), [budget history fields](https://developer.toshl.com/docs/budgets/history/), [list budget history](https://developer.toshl.com/docs/budgets/history/list/), [currency fields](https://developer.toshl.com/docs/currencies/), [list currencies](https://developer.toshl.com/docs/currencies/list/), [summary fields](https://developer.toshl.com/docs/me/summary/), [get summary](https://developer.toshl.com/docs/me/summary/get/), [account fields](https://developer.toshl.com/docs/accounts/), [sync](https://developer.toshl.com/docs/sync/). Python shapes are project decisions.
