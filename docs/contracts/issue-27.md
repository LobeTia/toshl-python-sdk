# Issue #27: budget writes

Budget create, update and delete on the #8 write machinery. Excluded: move, reorder, history writes, `rate`/`fixed` on create, and changing `recurrence`, `order` or `custom` on update. M1a to #25 stay in force; #8 and #25 rules apply unless replaced here.

## Methods

On `client.budgets`, scope `budgets:rw` (documented, not checked):

- `create(request: BudgetCreate) -> BudgetCreated`: POST /budgets, no query ([create](https://developer.toshl.com/docs/budgets/create/)).
- `update(request: BudgetUpdate, *, scope: str) -> Budget | None`: PUT /budgets/<id>?update=<scope> ([update](https://developer.toshl.com/docs/budgets/update/)).
- `delete(id: str, *, confirm_linked_effects: bool) -> None`: one DELETE /budgets/<id>, no query, no pre-read ([delete](https://developer.toshl.com/docs/budgets/delete/)).

IDs follow #3 and #25.

## Request models

Exported at the root, frozen, private reprs, validated at construction (#8); `BudgetCreated(id: str, budget: Budget | None)` too.

- `BudgetCreate(*, name, type, limit, currency, percent=None, delta=None, rollover=None, rollover_override=None, rollover_amount=None, recurrence=None, tags=None, categories=None, accounts=None, exclude_tags=None, exclude_categories=None, exclude_accounts=None, custom=None)`.
- `BudgetRecurrenceSpec(*, frequency, interval=None, start=None, end=None, byday=None, bymonthday=None, bysetpos=None)`.
- `BudgetUpdate.from_budget(budget, *, name, limit, currency, type, percent, delta, rollover, rollover_override, rollover_amount, tags, categories, accounts, exclude_tags, exclude_categories, exclude_accounts)`. Direct construction raises TypeError. Omitted keeps the read value; `None` clears an optional field; `None` on `name`, `limit`, `currency` or `type` raises ValueError.

## Validation (ValueError or TypeError, nothing sent)

Limits and required fields come from the create and update pages.

- `name`: nonblank str, at most 255 characters. `type`: `regular`, `delta` or `percent`. `currency`: a code matching `[A-Z0-9_]{2,10}`.
- `limit`, `rollover_amount`: the #8 amount rule (finite Decimal or int, not bool, within ±10^15 exclusive). `percent`: finite, greater than 0. `delta`: finite, any sign, no range (none documented).
- `type="percent"` requires `percent`, `type="delta"` requires `delta` (the server errors otherwise).
- `rollover`, `rollover_override`: bool. Filters: #3 sequence rules; empty is valid and sent as `[]`. `custom`: #8.
- `recurrence`: a `BudgetRecurrenceSpec` or None; shapes from [budget fields](https://developer.toshl.com/docs/budgets/).
  - `frequency` (required): `one-time`, `daily`, `weekly`, `monthly`, `yearly`.
  - `interval`: int, not bool, 1 to 127. `start`, `end`: #5 dates; `end` before `start` raises ValueError.
  - `byday`: one weekday code `MO`..`SU`, optionally prefixed by a signed number of one or two digits, not starting with 0 (`1MO`, `-1MO`).
  - `bymonthday`: one day 1 to 31 without leading zero, optional `+` or `-`; or `28,29,30,31`, `28,29,30` or `28,29`, only with `bysetpos="-1"`.
  - `bysetpos`: only `"-1"`, and only with one of those sets.

## Wire body

- Create sends the set fields; `currency` as `{"code": X}`; filters as `tags`, `!tags`, `categories`, `!categories`, `accounts`, `!accounts`; `custom` as `extra`; `recurrence` with only its set fields, dates as `YYYY-MM-DD`.
- Update sends `id`, `modified` verbatim, and every writable field read or changed: `name`, `limit`, `currency` (`code`, `rate`, `fixed`, its `extra`), `type`, `percent`, `delta`, `rollover`, `rollover_override`, `rollover_amount`, the six filters, `order`, raw `recurrence` and raw `extra`.
- An omitted field is unset ([API overview](https://developer.toshl.com/docs/)). `order` and `recurrence` are read/write on the fields page but absent from the update page; they are sent back as read so the PUT does not unset them.
- Update never sends `problem`, `median` or the read-only fields (`parent`, `status`, `from`, `to`, `limit_planned`, `amount`, `planned`, `history_amount_median`, `rollover_amount_planned`, `recalculated`, `deleted`, `currency.main_rate`, `recurrence.iteration`).
- Decimals are exact tokens; no top-level JSON null.

## Update scope

- The docs define `update=all|one|tail`, defaulting to `all` ([update](https://developer.toshl.com/docs/budgets/update/)). The SDK never relies on it: `scope` is keyword-only with no default (omitted: TypeError); anything but exactly `"one"`, `"tail"` or `"all"` raises ValueError. It is always the only query key, recurring or not.
- A currency code is updatable only if all iterations are updated or the budget does not repeat ([budget fields](https://developer.toshl.com/docs/budgets/)). A `currency` change therefore requires `scope="all"`; otherwise ValueError, nothing sent. A new code sends exactly `{"code": new}`; the same code is no change.
- `limit` is read-only unless `type` is `regular`: a `limit` change on a budget whose type after the changes is not `regular` raises ValueError.
- The docstring repeats the docs' warning that some changes to past or future budgets can be lost.

## Update refusals

`from_budget` raises `errors.UnsupportedResourceError`, sending nothing, when the budget:

- has `deleted` true or lacks a nonblank `modified`;
- has a read `type` other than `regular`, `delta` or `percent`, even with a type change;
- lacks `name`, `limit`, `currency` or `type`, or the `percent`/`delta` its type needs, after the changes;
- has an `extra` key outside `extra`, `problem` and `median`, or a recurrence `extra` key outside `byday`, `bymonthday` and `bysetpos`.

## Responses and errors

- Responses follow #25 with Location prefixes `https://api.toshl.com/budgets/` and `/budgets/`; bodies parse as #7 `Budget`. `resource_id` carries the budget ID; `entry_id` is None.
- 403 maps to PermissionDeniedError: the docs return it for a second general monthly budget and a third budget on a free account ([budget fields](https://developer.toshl.com/docs/budgets/)).
- Retries, transport classification, chaining, rate limits and privacy follow #8 and #25; amounts, filters and recurrence values are private too.

## Delete

The docs say only that related data updates asynchronously; which iterations of a recurring budget go is undocumented. `confirm_linked_effects` follows #25 (exactly True, omitted TypeError, else ValueError). The SDK sends one DELETE.

## Decided gaps

- No delete pre-read: no documented budget property makes a delete locally refusable.
- `scope` is required even for non-recurring budgets, so callers never depend on a server default.
- `frequency` is required in a recurrence spec; the docs mark every subfield optional.
- Read values, including recurrence, are sent verbatim and not re-validated (#8).
- `percent` or `delta` set on a budget of another type are sent as given.
- A changed `type` that leaves `limit` unchanged is allowed.

## Unspecified

- Server effects of delete on iterations, history and child budgets; update effects on a budget with `parent` set.
- What the server does with `limit` on a non-regular create, or with `percent`/`delta` on other types.
- Whether the server accepts `order` and `recurrence` in a PUT, or whether echoing `rollover_amount` stops rollovers.
- `byday` and `bymonthday` together; the server name limit (255 or 300).
- TypeError versus ValueError where not named; error precedence; JSON key order.
