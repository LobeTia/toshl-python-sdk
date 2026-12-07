# Issue #7 acceptance handoff

Contract: [docs/contracts/issue-7.md](../docs/contracts/issue-7.md) at `d1e7dbd`
(head of draft PR `qa/7-additional-reads`), with the M1a and #2 to #6 contracts
that stay in force. This handoff adds only
`tests/test_additional_reads_acceptance.py` and this report; the 7,262
historical tests are unchanged. Nothing in the contract's "Unspecified" section
is asserted.

## Conventions

"Endpoints" are the 13 reads `budgets.get`, `budgets.{list, list_page,
iter_pages, iter_all}`, `budget_history.{list, list_page, iter_pages,
iter_all}`, `currencies.list` and `summary.get`; "calls" adds `budgets.sync`. A
recording `httpx.MockTransport` answers scripted steps in order (a step may be a
callable that builds the reply from the request, used to echo the encoded
history path) and fails the test on any unscripted request. Bodies are streams
that record `close()`. Request checks cover method, `https://api.toshl.com`
origin, raw path, auth, Accept, timeout and the absence of conditional headers.
Queries are compared as exact decoded dicts, with no repeated keys.

## Requirement-to-test map

| Requirement | Tests |
| --- | --- |
| Exports and keyword dataclasses for the six models; listed fields present; every field None except `Budget.id` and `SupportedCurrency.code` (required, TypeError when missing); `extra` a fresh dict; `problem`, `median`, `byday`, `bymonthday`, `bysetpos` are not fields | `test_model_exports_are_keyword_dataclasses`, `test_required_model_keys`, `test_models_construct_by_keyword` |
| Resources and exact signatures: budgets (dates required, `page=0`, `per_page=200`, ten optional filters), history (positional `budget_id`, keyword `to_date` required, `from_date=None`), currencies (three keywords), summary (dates plus nine filters), budget sync; iterators add `max_pages=10_000`; `get(id)` | `test_signatures_and_defaults`, `test_arguments_are_keyword_only`, `test_required_dates_have_no_default` |
| Currencies has no page, iterator or sync methods; no sync on history or summary | `test_resources_offer_only_the_contract_methods` |
| No `ids`, no `!` keys on budgets; no extra filters on history, currencies, summary; `max_pages` only on iterators: TypeError, no request | `test_unknown_keywords_rejected` |
| Wire path and default query per call: budgets/history always `page`/`per_page`, dates always sent, currencies and summary send no `page`/`per_page`, `get` sends no query; sync adds `include_deleted=true` | `test_defaults_wire`, `test_get_paths_send_no_query`, `test_none_values_are_omitted` |
| Budgets full query, lowercase booleans (`include_deleted`, `expand`, `has_problem`, `one_iteration_only`), empty `search`, literal `parent`, sequences in order with duplicates | `test_budget_full_query`, `test_budget_single_filters` |
| History `to` always, `from` only when set, page fields | `test_history_query` |
| Currencies `currencies`, opaque `since`, `types` (each of the four values) | `test_currencies_query` |
| Summary `currency` sent literally (no code regex), `!categories`/`!tags`/`!locations`, empty `search` | `test_summary_full_query`, `test_summary_single_filters` |
| `YYYY-MM-DD` bounds, equal bounds, extremes, `date` subclasses | `test_date_bounds_wire` |
| Call-time validation, no request: #5 dates (datetime, str, None, order), page fields, opaque nonblank `since`, bool-only flags, nonblank `parent`, #5 sequences (empty ValueError), history `from_date > to_date`, `types` enum, nonblank `currency`, `max_pages` | `test_invalid_arguments_rejected_at_call_time`, `test_max_pages_validated_at_call_time` |
| Budget and history IDs: #3 rules, one literal path segment | `test_invalid_ids`, `test_id_is_one_literal_path_segment` |
| Fixed-text validation messages, no logs | `test_validation_messages_are_fixed_text` |
| `list`/`list_page` never follow links; `Page` metadata | `test_single_page_reads_never_follow_links`, `test_malformed_link_header_does_not_raise_in_single_page_reads` |
| Multi-page budgets and history keep every filter; link values for effective keys ignored; link-only keys appended | `test_every_followed_page_keeps_the_full_query` |
| Safe relative and absolute link forms followed (including `history?page=1`, `../b1/history`, host case, port 443) | `test_safe_link_forms_are_followed` |
| Full #4 hostile set on both paths, plus other budget, parent path, root, encoded ID, ID case, double slash; no request reaches them | `test_hostile_next_is_never_requested`, `test_hostile_next_is_none_in_list_page` |
| History path equality on the encoded path: echoed raw path followed; decoded, re-cased, `+` or suffixed encodings unsafe | `test_history_links_match_the_encoded_path`, `test_history_links_to_another_encoding_are_unsafe` |
| Repeated pages (including the start page), `max_pages`, laziness, early termination, per-page retries, mid-iteration failures | `test_repeat_detection_uses_every_requested_page`, `test_link_back_to_start_page_is_repeated`, `test_max_pages_bound`, `test_iter_all_is_lazy_and_stops_early`, `test_early_termination_sends_nothing_more`, `test_each_page_retries_independently_with_same_query`, `test_mid_iteration_failures_propagate_without_decode_retry` |
| Currencies and summary ignore Link (next, hostile, repeated, malformed, several) | `test_unpaginated_reads_ignore_links` |
| Budget sync per #6: wire query, `since` verbatim, every page keeps the query and never takes `since`/`include_deleted`/`from`/`to` from links, page 0 header is the checkpoint, header defects raise CheckpointError before any item, page 0 retry, interruption and replay, tombstones and duplicates, client closure | `test_sync_full_read`, `test_sync_scope_follows_date_bounds`, `test_sync_sends_since_verbatim`, `test_sync_every_page_keeps_the_full_query`, `test_sync_checkpoint_is_page_zero_header`, `test_sync_page_zero_header_defect`, `test_sync_page_zero_retry_uses_the_successful_attempt`, `test_sync_interruption_then_replay`, `test_sync_yields_tombstones_and_duplicates_unchanged`, `test_sync_lifecycle_after_client_close` |
| Sync arguments: no other filters, dates, `per_page`, `max_pages`, `checkpoint` type | `test_sync_offers_no_other_filters`, `test_sync_arguments_validated_at_call_time`, `test_sync_missing_dates` |
| `SyncCheckpoint` accepts `budgets` (construction and JSON); look-alikes rejected | `test_checkpoint_accepts_budgets`, `test_checkpoint_rejects_lookalike_resources` |
| Scope and resource mismatch with no request, both directions | `test_sync_scope_mismatch_raises_before_any_request`, `test_budget_checkpoint_is_rejected_by_other_resources` |
| Budget fields from get, lists, sync and `Summary.budget`: exact Decimal, Currency, strict bools, legacy `deleted`, strict `order`, recurrence with `byday`/`bymonthday`/`bysetpos` in extra, `!` lists, `problem`/`median`/unknown/`extra` keys in extra | `test_full_budget_fields`, `test_budget_nulls_and_missing_keys`, `test_partial_recurrence_parses`, `test_budget_tombstones_and_legacy_deleted`, `test_budget_empty_id_and_unknown_enums` |
| Opaque date strings (`2013-02-30` and others) on budget, recurrence, history and summary | `test_budget_dates_are_opaque_strings`, `test_history_dates_are_opaque_strings`, `test_summary_dates_are_opaque_strings` |
| Exact signed Decimal (exponents, trailing zeros, `-0.0`) on every money field | `test_exact_budget_amounts`, `test_exact_history_amounts`, `test_exact_summary_amounts` |
| JSON integer tokens only, no range checks (`order`, `interval`, `iteration`, `precision`, `count`) | `test_budget_integers_*`, `test_currency_precision_*`, `test_summary_counts_*` |
| History: every field optional, order kept | `test_full_history_fields`, `test_history_has_no_required_key_and_keeps_order` |
| Currencies: code from key, response key order, `code` inside value kept in extra, `{}` gives `[]` | `test_full_currency_fields_in_key_order`, `test_currency_key_order_is_response_order`, `test_empty_currencies_object_is_empty_list` |
| Summary and totals fields, nulls, partial totals, budget requires a string id | `test_full_summary_fields`, `test_summary_nulls_and_missing_keys`, `test_partial_summary_totals_parse`, `test_malformed_summary_rejected_without_retry` |
| Malformed fields and shapes reject the whole response, no retry, iterators yield nothing | `test_malformed_budget_rejects_whole_response_without_retry`, `test_malformed_history_rejects_whole_response`, `test_malformed_currency_rejects_whole_response`, `test_*_non_finite_numbers_rejected`, `test_invalid_response_shapes`, `test_empty_list_order_and_duplicates` |
| 403 on every call: PermissionDeniedError with M1a details, one request | `test_403_raises_permission_denied_without_retry` |
| Other statuses (304 included), retries, exhaustion, wait budget, rate limits | `test_status_errors_without_retry`, `test_retries_resend_the_same_request`, `test_retry_exhaustion_and_wait_budget` |
| Privacy of models, resources, `Page`, iterators, runs, checkpoints and errors (values, query, dates, IDs); no logs other than `httpx`/`httpcore` | `test_models_resources_and_pages_are_private`, `test_constructed_models_are_private`, `test_errors_do_not_disclose_query_ids_or_payload`, `test_pagination_errors_do_not_disclose_ids_or_dates`, `test_sync_is_private`, `test_budget_checkpoint_repr_shows_only_resource` |
| Lifecycle: closed client, owned context after error, injected client origin/auth/redirect/timeout, close mid-iteration | `test_closed_client_sends_nothing`, `test_owned_context_closes_after_error`, `test_injected_client_cannot_change_origin_auth_or_redirects`, `test_close_mid_iteration_yields_received_items_only` |

Case count: 5,081 new cases in 117 test functions.

No real network, credentials, sleeps or wall clock: retry tests inject `sleep`,
`clock` and `jitter`; the default test policy fails on any sleep. No skips,
xfails, hooks, conftest, stubs or monkeypatching. New names are looked up at
run time, so the file collects against today's SDK. The helpers (callable
steps, the hostile and safe link sets, ID path encoding) were exercised once
against the existing `accounts` paginator, outside the repository.

## Observed red evidence

Run on 2026-12-07 with `scripts/validate.sh --python python3` (Python 3.11).
Build, `twine check`, Ruff and mypy on `src` passed; the acceptance step
reported:

```text
5077 failed, 7266 passed
```

The 7,266 passes are the 7,262 historical tests plus the four cases of
`test_checkpoint_rejects_lookalike_resources`, which guard against accepting
names such as `Budgets` or `history` and pass today by design. All 5,077
failures are in the new file. Every failure is the missing API:
AttributeError for `client.budgets`, `client.budget_history`,
`client.currencies`, `client.summary` and the six model names, and
`ValueError: Unknown checkpoint resource.` for `budgets` checkpoints. These
results prove the API is missing, not that the assertions are right against a
working implementation. The examples step did not run because the
acceptance step stopped the script.

Static checks on tests, passing: `ruff format --check --isolated tests` and
`ruff check --isolated --select E4,E7,E9,F tests` (Ruff 0.17.6).

## Decided gaps to tests

| Decided gap | Tests |
| --- | --- |
| Wire names: history `from`/`to`; `has_problem`, `one_iteration_only`, summary `currency` unchanged | `test_history_wire_names_are_from_and_to`, `test_history_query`, `test_budget_full_query`, `test_budget_single_filters`, `test_summary_full_query`, `test_summary_single_filters` |
| `budget_id` first parameter, positional or keyword (`POSITIONAL_OR_KEYWORD`); same path and validation by keyword | `test_signatures_and_defaults`, `test_history_budget_id_by_keyword`, `test_history_budget_id_keyword_is_validated` |
| Only listed methods are contracted: absence is asserted only where the contract states it (no page, iterator or sync methods on currencies; no sync on history or summary) | `test_resources_offer_only_the_contract_methods` |
| Extra dataclass fields allowed, never `problem`, `median`, `byday`, `bymonthday`, `bysetpos` | `test_model_exports_are_keyword_dataclasses` (subset check plus exclusions) |
| #5 rulings on every new model: empty ID-list strings kept; exact finite money (exponents, `-0.0`, trailing zeros); integer tokens only; one bad element rejects the page and iterators yield nothing; legacy 0/1 only on `deleted` | `test_budget_id_lists_keep_empty_strings_order_and_duplicates`, `test_exact_*_amounts`, `test_*_integers_*`, `test_currency_precision_*`, `test_summary_counts_*`, `test_one_malformed_element_rejects_the_page`, `test_malformed_later_page_yields_only_earlier_pages`, the malformed matrices (strict `rollover`, `rollover_override`, `recalculated`, `fixed`) |
| `Summary.budget` follows all Budget rules, including legacy `deleted` | every `BUDGET_SITES` test includes `summary.get`, including `test_budget_tombstones_and_legacy_deleted` |
| Empty currency key raises ResponseDecodeError | `test_empty_currency_key_is_rejected` |
| Exact raw path equality (`%e9` vs `%E9`, `%61` vs `a`): reason `unsafe`, no request | `test_history_links_to_another_encoding_are_unsafe`, `test_hostile_next_is_never_requested` (`percent-encoded-path`, `encoded-id`) |
| 403 on a later page: PermissionDeniedError, exactly one request for that page, earlier items yielded | `test_403_on_a_later_page_is_not_retried` |
| 403 `Retry-After` parsed (seconds, HTTP-date with the policy clock, invalid gives None), no retry or sleep | `test_403_retry_after_is_parsed_without_retry` |
| Amounts never converted: summary `currency` only on the wire; budget and history `rate`/`main_rate` never change amounts | `test_summary_currency_argument_leaves_amounts_as_sent`, `test_budget_rates_never_convert_amounts`, `test_history_rates_never_convert_amounts` |
| Swapped budget scope order is a mismatch (ValueError from construction, `from_json` or `sync`), no request | `test_swapped_budget_scope_is_a_mismatch` |
| No logs, no stdout or stderr, no warnings | `assert_quiet` in `test_calls_are_quiet` (success, 403, decode, transport and validation paths on every call), the privacy tests, `test_validation_messages_are_fixed_text`, `test_sync_scope_mismatch_raises_before_any_request` |

`test_closed_client_sends_nothing` asserts RuntimeError, an empty request
list and a closed owned transport on every call.

## Remaining gaps (not asserted)

1. `examples/budgets.py` and the scope docstrings are QA/PM checks.
2. The contract's "Unspecified" items: summary amount currency without
   `currency` (the conversion test only compares values), duplicate currency
   keys, server behavior of `expand` and `one_iteration_only`, error
   precedence, whether a PaginationError comes before or after its page is
   yielded, and where a closed client raises in sync.
3. Other methods on resources (for example `budget_history.get`) are neither
   required nor forbidden.

## Test corrections

- `test_each_page_retries_independently_with_same_query`: the next link now
  points to the start page + 1 (3 + 1 for budgets, 2 + 1 for history), since
  #4 takes the next page from the link; the old `?page=1` contradicted the
  start + 1 assertion.
- `test_sync_interruption_then_replay[break]`: a `break` only pauses a run
  (#6), so the test checks for no checkpoint instead of a finished run. The
  close and error cases are unchanged.

## Limits

Python 3.14 was not run locally. The malformed-field matrix for budgets runs on
five representative sites (`get`, `list`, `iter_all`, `sync`, summary budget);
`list_page` and `iter_pages` share the list parser through the #4 machinery and
are covered by the shape, null and full-field tests.
