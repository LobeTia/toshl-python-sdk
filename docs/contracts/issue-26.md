# Issue #26: account writes

Create, update and delete of accounts on the #8 write machinery. Excluded: move, reorder and merge ([endpoints](https://developer.toshl.com/docs/accounts/)), status changes, savings goals on create, currency rate on create, changing `limit`, `order`, `connection`, `settle`, `billing` or `custom` on update, bulk writes. M1a to #25 stay in force; #8 and #25 rules apply unless replaced here.

## Methods

Scope `accounts:rw`, documented, not checked ([create](https://developer.toshl.com/docs/accounts/create/)).

- `client.accounts.create(request: AccountCreate) -> AccountCreated`: POST /accounts.
- `client.accounts.update(request: AccountUpdate) -> Account | None`: PUT /accounts/<id>.
- `client.accounts.delete(id: str, *, confirm_linked_effects: bool) -> None`: GET, then DELETE /accounts/<id>.

IDs follow #3. No query string is sent.

## Request models

`AccountCreate`, `AccountUpdate` and `AccountCreated` are exported at the package root, frozen, with private reprs, and validate at construction like #8.

- `AccountCreate(*, name: str, currency: str, type: str | None = None, initial_balance: Decimal | None = None, parent: str | None = None, custom: Mapping[str, object] | None = None)`. `name` and `currency.code` are the documented required fields ([create](https://developer.toshl.com/docs/accounts/create/)).
- `AccountUpdate.from_account(account, *, name, currency, type, initial_balance, parent)`. Direct construction raises TypeError; a non-Account source raises TypeError. An omitted keyword keeps the read value. `None` on `name`, `currency` or `initial_balance` raises ValueError; `None` on `type` or `parent` clears it.
- `AccountCreated(id: str, account: Account | None)`.
- Validation: `name` a nonblank str of at most 255 characters; `currency` a str matching `[A-Z0-9_]{2,10}`; `type` one of `custom`, `depository`, `credit_card`, `loan`, `mortgage`, `brokerage`, `other` ([create](https://developer.toshl.com/docs/accounts/create/), [update](https://developer.toshl.com/docs/accounts/update/)); `initial_balance` a finite Decimal or int, not bool or float, strictly between -10^15 and 10^15; `parent` a nonblank str; `custom` per #8.
- `from_account` raises `errors.UnsupportedResourceError` (#25), sending nothing, when the account has `deleted` true, lacks a nonblank `modified`, lacks `name` or `currency` after the changes, or has an extra key outside `parent`, `name_override`, `order`, `count`, `review`, `recalculated`, `goal`, `connection`, `settle`, `billing`, `avg`, `daily_sum_median`, `median` and `extra` ([fields](https://developer.toshl.com/docs/accounts/)).

## Wire body

- Create sends `name`, `currency` as `{"code": X}`, and, when set, `type`, `initial_balance` (exact Decimal token), `parent` and `extra` (from `custom`).
- Update sends `id`, `modified` verbatim, `name`, `currency` (code, `rate`, `fixed` and its extra keys), and, when read or set, `type`, `initial_balance`, `limit`, `parent`, and raw `name_override`, `order`, `count`, `goal`, `connection`, `settle`, `billing` and `extra`. These are every field the [fields page](https://developer.toshl.com/docs/accounts/) marks writable: the [overview](https://developer.toshl.com/docs/) says an omitted field is unset, so omitting `connection` or `limit` could unlink a bank or drop a limit.
- Update never sends the read-only `balance`, `status`, `deleted`, `review`, `recalculated`, `daily_sum_median`, `median`, `avg` (every subfield read-only), `currency.main_rate` or `connection.logo` ([fields](https://developer.toshl.com/docs/accounts/)).
- Currency follows #8: the same code is no change; a different code sends exactly `{"code": new}`.
- A cleared field is omitted; JSON null is never sent for a top-level field.

## Responses

- Any 2xx is success. Docs: create 201 with `Location: https://api.toshl.com/accounts/42`, update 200 with the account, delete 204 ([create](https://developer.toshl.com/docs/accounts/create/), [update](https://developer.toshl.com/docs/accounts/update/), [delete](https://developer.toshl.com/docs/accounts/delete/)).
- Location rules are those of #8 with prefixes `https://api.toshl.com/accounts/` and `/accounts/`. A Location naming another resource is unusable.
- Bodies parse as the #3 Account. `WriteResponseError` and `WriteOutcomeUnknown` carry the account ID in `resource_id` (#25); `entry_id` is None.
- `balance` is server-computed. The SDK never sends or recomputes it; a returned balance is passed through exactly and may lag, since "some related data is updated asynchronously" and `recalculated` false means "try pulling again" ([update](https://developer.toshl.com/docs/accounts/update/), [fields](https://developer.toshl.com/docs/accounts/)). `recalculated` stays in `Account.extra`.
- A free user over the account limit gets 403 and the account is discarded ([fields](https://developer.toshl.com/docs/accounts/)): create raises PermissionDeniedError, as M1a maps it.

## Delete and linked effects

The [delete page](https://developer.toshl.com/docs/accounts/delete/) says: the only account cannot be deleted; its entries move to the default account; deleting the default account makes the account with the highest balance the default; some related data updates asynchronously. Transfers, budgets and child accounts are not mentioned. Delete therefore follows #25:

- `confirm_linked_effects` must be exactly `True`. Omitted raises TypeError; any other value raises ValueError. No request is sent.
- The docstring states the documented effects above and that the rest is undocumented and server-side.
- Delete pre-reads under RetryPolicy (#3 get). A pre-read with `deleted` true or 1 raises `UnsupportedResourceError`, sending no DELETE. A pre-read whose `id` differs raises ResponseDecodeError. A failed pre-read raises the M1a read error.
- The SDK does not check for the last or default account. The server's refusal of a last account (status undocumented) surfaces through the M1a mapping, once, never retried.

## Errors, retries, privacy

#8 applies unchanged. Names, IDs, `modified`, balances, limits, parents, currency codes, connection data, custom data, bodies and Location values never appear in any str or repr. No logs, output or warnings.

## Decided gaps

- Status: the [fields page](https://developer.toshl.com/docs/accounts/) marks `status` read-only and documents no endpoint that changes it, so the SDK offers no status change and never sends `status`. Inactive and archived accounts are not refused.
- Read values are copied verbatim (#8), including a `type` outside the writable seven (`investment`, `savings` on the fields page, or unknown). Only an explicit change is validated. As in #25, a read `name` of `""` is sent as read; missing or null means "lacks name".
- `initial_balance=None` raises ValueError rather than omitting it, because the docs default an omitted value to 0; callers pass `Decimal(0)` to mean zero.
- `limit` appears read/write on the fields page but on neither request page: it is copied back, never changed.
- The 255 name limit comes from the create and update pages; the fields page says 100 and the server may answer 400.
- Currency changes are passed through without confirmation: `currency` is a documented required update field. Their effect on balances and entries is unspecified.
- `connection` is sent back verbatim apart from `logo`; a non-object `connection` is sent as read.
- Update applies no pre-read; delete's pre-read refuses only tombstones.

## Unspecified

- Server effects of delete on transfers, budgets, child accounts and bank connections, and the status code for the last-account refusal.
- Effects of a currency or `initial_balance` change on balances and entries, and when `recalculated` turns true.
- Whether the server accepts a read `type` outside the writable seven, `limit`, `order` or `count` on update, or updates to inactive or archived accounts.
- TypeError versus ValueError where not named; error precedence; JSON key order.
- How delete treats a non-empty 2xx body.

Verified primary references: [account fields](https://developer.toshl.com/docs/accounts/), [create account](https://developer.toshl.com/docs/accounts/create/), [update account](https://developer.toshl.com/docs/accounts/update/), [delete account](https://developer.toshl.com/docs/accounts/delete/), [get account](https://developer.toshl.com/docs/accounts/get/), [API overview](https://developer.toshl.com/docs/).
