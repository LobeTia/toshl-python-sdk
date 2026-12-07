# Issue #5: typed entry reads and date filters

Read-only entries on the #3 conventions and the #4 paginator. No writes, no sync checkpoint promises.

## Resource and methods

- `client.entries` exposes `get(id: str) -> Entry` (GET /entries/<id>) and keyword-only `list(...) -> list[Entry]`, `list_page(...) -> Page[Entry]`, `iter_pages(..., max_pages: int = 10_000)` and `iter_all(..., max_pages: int = 10_000)` on GET /entries. Required scope `entries:r`; document it, do not check grants locally.
- `list` reads one page, plain list, no Link following, as in #3. The other three behave exactly as the #4 methods, through the same internal paginator: same safety rules, laziness, per-page retries, metadata, errors. Every followed page keeps the full effective query, including `from`, `to` and the `!` keys.
- `get` ID rules are #3's.

## Arguments

All five methods take the same keywords, defaults and validation (iterators add `max_pages`). Validation happens at call time, before any request.

- `from_date: datetime.date` and `to_date: datetime.date`: required, no default. Wire `from` and `to`, encoded `YYYY-MM-DD` via `isoformat()`. A `datetime.datetime` (a `date` subclass), str or other type raises TypeError. `from_date > to_date` raises ValueError; equal bounds are valid.
- `page: int = 0`, `per_page: int = 200` (10..500), `since: str | None`, `include_deleted: bool | None`: #3 rules. `since` stays an opaque nonblank string, not parsed.
- `type: str | None`: one of `expense`, `income`, `transaction`.
- `accounts`, `categories`, `tags`, `locations`: `Sequence[str] | None`, wire names unchanged. `exclude_categories`, `exclude_tags`, `exclude_locations`: wire `!categories`, `!tags`, `!locations`. Tests compare decoded query keys; percent-encoding `!` is allowed.
- Sequences follow #3 (nonblank, comma-free strings, order and duplicates kept), except an empty sequence raises ValueError.
- `repeat: str | None`, `parent: str | None`: nonblank strings, sent literally.
- `search: str | None`: may be empty. `expand: bool | None`: lowercase true/false, bool or None only.
- Omit None values; always send `page`, `per_page`, `from`, `to`.
- Not offered: `ids` (not documented for entries) and any datetime or unbounded form of the date filter.

## Models

Export `Entry`, `EntryTransaction`, `EntryRepeat`, `EntrySplit`, `EntryImport` at package root and reuse `Currency`. All are dataclasses constructible by keyword. Every field except `Entry.id` defaults to None. A response object missing a known key, or with null, gives None.

- `Entry`: `id: str`; `amount: Decimal | None`; `currency: Currency | None`; `date: datetime.date | None`; `desc`, `account`, `category`, `created`, `modified: str | None` (timestamps opaque); `tags: list[str] | None`; `repeat: EntryRepeat | None`; `transaction: EntryTransaction | None`; `split: EntrySplit | None`; `import_: EntryImport | None` (wire `import`); `completed`, `deleted: bool | None`; `extra: dict[str, object]`. No `name` attribute.
- `EntryTransaction`: `id`, `account: str | None`; `amount: Decimal | None`; `currency: Currency | None`; `extra`.
- `EntryRepeat`: `id`, `frequency`, `type`, `status: str | None`; `start`, `end: datetime.date | None`; `interval`, `count`, `iteration: int | None`; `template: bool | None`; `extra`.
- `EntrySplit`: `parent: str | None`; `children: list[str] | None`; `extra`.
- `EntryImport`: `id`, `connection`, `memo`, `payee: str | None`; `pending: bool | None`; `extra`.
- Left in `extra` with their raw decoded values: `location`, `images`, `reminders`, `review`, `settle`, repeat `byday`/`bymonthday`/`bysetpos`/`entries`/`template_start`/`template_end`, and anything unknown. The documented custom `extra` object lands at `Entry.extra["extra"]`, per #3.
- Amounts and rates: #3 money rules (exact Decimal from JSON int or fraction; reject bool, string, non-finite). Keep the sign as sent: no sign checks, no derived entry type, no currency conversion, no range checks.
- Dates: exactly `YYYY-MM-DD` ASCII digits forming a valid calendar date. Anything else (including forms `date.fromisoformat` accepts, such as `20260101`) raises ResponseDecodeError.
- Integers: JSON integers only, not bool or fractional; no range checks.
- Booleans: JSON true/false. `deleted` and `completed` also accept legacy integer 0/1, normalized to bool, exactly as #3's `deleted` (Toshl examples elsewhere send integer flags, and one malformed entry rejects the whole response). Other booleans (`template`, `pending`) accept only true/false.
- Lists of IDs: arrays of strings; order and duplicates preserved; `[]` stays `[]`.
- Nested values: when non-null, `currency`, `transaction`, `repeat`, `split` and `import` must be objects (currency with a string `code`), else ResponseDecodeError. Docs mark some nested fields required. The SDK does not, so tombstones and partial objects parse.
- Enum-like strings (`frequency`, repeat `type`/`status`) accept unknown values. `{"id":"x","deleted":true}` is valid.
- Response shape, whole-response rejection, no decode retries, input immutability and `extra` number handling follow #3.

## Shared behavior

Errors, retries, rate limits, `Page` metadata, lifecycle and closure follow M1a, #2, #3 and #4 unchanged. No logs. Amounts, descriptions, memos, payees, dates, IDs, query values (including date bounds) and extras never appear in model, resource, `Page` or exception str/repr. Validation messages are fixed text.

## Example

The implementation author adds `examples/entries.py` (test branches may change only `tests/`, and pinned CI tests cannot reliably locate `examples/`). It shows `iter_all` with both date bounds and an application-owned function that skips transfers (`transaction` set) and pending imports, then totals per currency code without conversion. Its `__main__` block runs only on synthetic `Entry` objects built in the file: no token, no network. It is not packaged. QA/PM checks that it compiles, that its imports are only `toshl_sdk` and stdlib modules (`sys.stdlib_module_names`), and that it runs offline.

## Ambiguity and smoke test

The docs mark `from`/`to` required, say both must be set to filter by date, and omit both in the example. Requiring paired `date` bounds is a project decision, not a server guarantee. It stays one until a user-authorized smoke test exists; no live calls in this issue.

## Acceptance

- Coverage:
  - all five methods: wire query, defaults, validation (dates, ordering, datetime rejection, empty sequences, `!` keys, enums);
  - multi-page iteration that keeps every filter;
  - each model field, nulls, missing keys, unknown fields and enums, tombstones, exact signed amounts and rates, transfers, repeats, splits, pending imports, strict dates;
  - malformed payloads without retry, ID path safety, privacy, lifecycle.
- The existing 2,593 tests stay unchanged and passing. The test author adds only `tests/test_entries_acceptance.py` and `tests/ACCEPTANCE-5.md`.

Verified primary references: [entry fields](https://developer.toshl.com/docs/entries/), [list entries](https://developer.toshl.com/docs/entries/list/), [get entry](https://developer.toshl.com/docs/entries/get/), [entry locations](https://developer.toshl.com/docs/entries/locations/), [bank imports](https://developer.toshl.com/docs/bank/imports/), [API overview: pagination](https://developer.toshl.com/docs/). Transfer, repeat and pending shapes come from the entry fields page. Python names, strictness, empty-sequence rejection and the fields left in `extra` are project decisions.
