# Tech debt 1: public API cleanup before the first release

Breaking changes to the public API, made while nothing is published. Each rule below names the earlier contract rule it replaces; everything not named here stays in force. Finding IDs (API-n, DOC-n, TEST-n) refer to the 2026-12-09 tech-debt review.

## Errors

- API-2. `errors.UnsupportedEntryError` subclasses `errors.UnsupportedResourceError` (which subclasses `ToshlError`). Replaces the #25 Unspecified entry "any inheritance relationship between UnsupportedResourceError and UnsupportedEntryError". An `except UnsupportedResourceError` handler now also catches entry refusals.
- API-3. `WriteResponseError` and `WriteOutcomeUnknown` lose `entry_id`; `resource_id: str | None` is the only ID attribute, for entries too, with the values #8 gave `entry_id`. Replaces #8 "`WriteResponseError` ... with `status_code` and `entry_id`", #8 "`WriteOutcomeUnknown` attributes: `method`, `entry_id`", the #8 entry_id rules for unverified and update IDs (they now apply to `resource_id`), the #25 rule that `entry_id` stays for compatibility, the "`entry_id` is None" lines of #25, #26 and #27, and the #32 rule that both write errors expose `entry_id`. Constructors: `WriteResponseError(status_code, *, resource_id=None)` and `WriteOutcomeUnknown(method, *, transport_error, resource_id=None)`.
- API-4. `errors.TransportError(ToshlError)` is the public base of `ConnectionError` and `TimeoutError` (names kept) and carries `transport_error: Exception | None`. Extends the M1a error rule. `WriteOutcomeUnknown` stays outside it (#8: it is not a ConnectionError or TimeoutError, and now not a TransportError either).
- `toshl_sdk.errors` defines `__all__`, listing every public error class.

## Types and names

- API-5. The root exports `Scope = Literal["one", "tail", "all"]`. Budget `update(..., *, scope: Scope)` replaces #27 `scope: str`; entry `update` and `delete` take `scope: Scope | None = None`, replacing #28 `scope: str | None = None`. The four strict deletes (accounts, categories, tags, budgets) take `confirm_linked_effects: Literal[True]`, replacing `confirm_linked_effects: bool` in #25, #26 and #27. Runtime validation is unchanged: wrong values still raise the same TypeError or ValueError. The entry delete keeps `confirm_linked_effects: bool = False`.
- API-7. `RepeatRule` is renamed `EntryRepeatSpec` and `TransferCompanion` is renamed `EntryTransactionSpec`, with no aliases. Replaces the #28 names; fields and validation are unchanged.
- API-8. The root exports `KEEP` and its type `Keep`, the default of every `from_*` keyword ("keep the read value"), so wrappers can pass it through. `Keep` is a one-member enum; `KEEP` is its member.

## Dates

- API-1 (typed budget dates) was considered and rejected. #7 keeps `Budget.from_`/`to`, `BudgetHistory.from_`/`to`, `Summary.from_`/`to` and `BudgetRecurrence.start`/`end` as the server's opaque strings on purpose: Toshl's documented examples contain calendar-invalid dates such as `2013-02-30`. Typed dates would either break those reads or turn invalid values into None, which is ambiguous with a missing field and complicates the #27 BudgetUpdate round-trip. No rule changes.

## Retry-After

- TEST-4. A `Retry-After` HTTP-date in the obsolete RFC 850 form (`Sunday, 06-Nov-94 08:49:37 GMT`) is treated as unparseable, like any other invalid value: `retry_after` is None and the retry uses backoff. Narrows #2 "an HTTP-date" to IMF-fixdate and asctime. No contract defined a two-digit-year century rule, and servers send IMF-fixdate.

## Wording fixes

- DOC-3. #9 "Frozen values (models, request models, ...)" is corrected: response models (`Account`, `Entry`, `Budget`, ...) are mutable dataclasses and are not frozen; request models, `Page`, `SyncCheckpoint`, `RetryPolicy`, `OAuthToken` and `OAuthCredentials` are frozen. Share a response model between tasks only if nobody mutates it. Response models stay mutable on purpose: freezing would be shallow (their lists and `extra` dicts stay mutable) and callers adjust them in place.
- Request-model equality is unchanged. Entry request models (`EntryCreate`, `EntryRepeatSpec`, `EntryTransactionSpec`) use identity equality (`eq=False`) because field equality on `Decimal` would make `Decimal("1.0")` and `Decimal("1.00")` requests equal although they send different JSON.
- DOC-4. The contracts' "no logs, output or warnings" rule covers normal operation. A `DeprecationWarning` for a deprecated public name or parameter, as described in docs/release-policy.md, is the one exception.

## Unspecified

- Whether later releases add a `Scope`-like alias for other string choices (account status, entry type).
