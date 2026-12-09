# Issue #28: repeating-entry and transfer writes

Lifts the #8 refusal of entries with `repeat` or `transaction`, on the #8 write machinery. Excluded: changing a repeat rule or companion on update, confirming detected repeats, bulk writes. M1a to #26 stay in force; #8 rules apply unless replaced here.

## Linked effects (from the docs)

- Update: "clients can set an additional GET parameter `update`": `all` updates all entries in the repeat, `one` only the sent entry, `tail` the sent entry and all following; "If `update` parameter is not specified the default value is _all_". "When using the `update` parameter, all changes made on the entries will be lost." Clients may also add `delete_after_date` or `delete_after_count`: entries in the repeat after that date or count are deleted ([update](https://developer.toshl.com/docs/entries/update/)).
- Delete: a `delete` parameter with the same three values, default `all` ([delete](https://developer.toshl.com/docs/entries/delete/)).
- Transfers: "If you try edit an entry that is part of a transaction, the server will automatically update the companion entry" ([fields](https://developer.toshl.com/docs/entries/)). The effect of deleting one half is undocumented.

The `update` and `delete` docstrings state these effects (checked by QA/PM).

## Methods

On `client.entries`, scope `entries:rw`:

- `create(request: EntryCreate) -> EntryCreated`: unchanged; no query string ([create](https://developer.toshl.com/docs/entries/create/) lists none).
- `update(request: EntryUpdate, *, scope: str | None = None, delete_after_date: datetime.date | None = None, delete_after_count: int | None = None) -> Entry | None`.
- `delete(id: str, *, scope: str | None = None, confirm_linked_effects: bool = False) -> None`.

## Request models

- `EntryCreate` gains `repeat: RepeatRule | None = None` and `transaction: TransferCompanion | None = None`, keyword-only.
- `RepeatRule(*, start: date, frequency: str, interval: int, end: date | None = None, count: int | None = None, byday: str | None = None, bymonthday: str | None = None, bysetpos: str | None = None)`: `start`, `frequency`, `interval` are the documented required fields ([create](https://developer.toshl.com/docs/entries/create/)).
- `TransferCompanion(*, account: str, currency: str, rate: Decimal | int | None = None, fixed: bool | None = None)`: `account` and `currency.code` are required ([create](https://developer.toshl.com/docs/entries/create/)).
- Both are exported at the package root, frozen, private in repr, validated at construction (#8).
- Validation: dates per #8 (`date`, not `datetime`); `frequency` one of `daily`, `weekly`, `monthly`, `yearly`; `interval` an int, not bool, 1 to 127; `count` an int, not bool, at least 1; `byday`, `bymonthday`, `bysetpos` nonblank strs, sent verbatim; `account` nonblank; `currency` matches `[A-Z0-9_]{2,10}`; `rate` a finite Decimal or int, not bool or float, greater than 0; `fixed` a bool.
- Invalid combinations raise ValueError: `end` and `count` together ("`count` can be specified instead of `end`"); `end` before `start`; an `EntryCreate` whose `transaction.account` equals its `account`. A wrong type for `repeat` or `transaction` raises TypeError.
- `EntryUpdate.from_entry` keeps its #8 signature.

## Wire body

- Create adds `repeat` as `{"start", "frequency", "interval"}` plus each set optional, dates `YYYY-MM-DD`; and `transaction` as `{"account", "currency": {"code"[, "rate"][, "fixed"]}}`. No `id`, `iteration` or `amount` is sent on create.
- Update sends the read `repeat` back with `id`, `start`, `end`, `frequency`, `interval`, `count`, `iteration` (the [update](https://developer.toshl.com/docs/entries/update/) page lists these) and the read/write `byday`, `bymonthday`, `bysetpos`, `entries`, `type`, `status` ([fields](https://developer.toshl.com/docs/entries/)). It never sends `template`, `template_start` or `template_end`.
- Update sends the read `transaction` back with `id`, `account`, `amount` and `currency` (code, rate, fixed, extra keys), never `currency.main_rate`.

## Scope rules

- `scope` must be exactly `"one"`, `"tail"` or `"all"`: a non-str raises TypeError, any other str ValueError, before any request (before the delete pre-read).
- A repeating write needs an explicit scope. The SDK never relies on the server default:
  - `update` of a request built from an entry with `repeat` and `scope=None` raises `UnsupportedEntryError`, sending nothing;
  - `delete` whose fresh pre-read has `repeat` and `scope=None` raises `UnsupportedEntryError`, sending no DELETE.
- A scope on a non-repeating entry raises `UnsupportedEntryError` the same way: plain entries keep the #8 empty query.
- The scope travels as `update=<scope>` on the PUT and `delete=<scope>` on the DELETE. The delete pre-read has no query.
- `delete_after_date` (sent `YYYY-MM-DD`) and `delete_after_count` (int, not bool, at least 1) are update-only, at most one of them (else ValueError), validated before any request, and need a repeating entry and a scope (else `UnsupportedEntryError`).

## Transfers

- Update of a transfer needs no confirmation: the companion effect is documented. The SDK does not read, return or change the companion.
- Delete of an entry whose pre-read has `transaction` needs `confirm_linked_effects=True`; otherwise `UnsupportedEntryError`, no DELETE. A non-bool flag raises TypeError before any request. The flag is ignored for other entries.

## Refusals

Lifted: `from_entry` and `delete` no longer refuse an entry for having `repeat` or `transaction`.

Kept or added (`from_entry` raises `UnsupportedEntryError`, sending nothing): all other #8 refusals; a read `repeat` lacking `start`, `frequency` or `interval`; a read `transaction` lacking `account` or `currency.code`; a `repeat.extra` key outside `byday`, `bymonthday`, `bysetpos`, `entries`, `template_start`, `template_end`; any `transaction.extra` key.

## Decided gaps

- The 127 interval limit comes from the create and update pages; the fields page says 255.
- `byday`, `bymonthday`, `bysetpos` syntax is not checked; the server may answer 400.
- `repeat.id` and `iteration` are readonly on the fields page but listed on the update page: sent back on update, never on create.
- `delete_after_*` appear only on the update page, so `delete` does not offer them.
- A scope is never sent on create.
- Delete of a transfer that also repeats needs both a scope and the confirmation.
- Errors, retries, outcomes and privacy follow #8; rule values, scopes and companion data never appear in any str or repr.

## Unspecified

- Whether `one` also discards per-entry changes; which entries `tail` and `delete_after_*` count from; whether they combine with each scope.
- Server effects on the companion when one half is deleted, and on repeat templates.
- Whether create accepts a repeat and a transfer together, or a `transaction.amount`.
- TypeError versus ValueError where not named; error precedence; query key order.

Verified primary references: [entry fields](https://developer.toshl.com/docs/entries/), [create entry](https://developer.toshl.com/docs/entries/create/), [update entry](https://developer.toshl.com/docs/entries/update/), [delete entry](https://developer.toshl.com/docs/entries/delete/), [API overview](https://developer.toshl.com/docs/).
