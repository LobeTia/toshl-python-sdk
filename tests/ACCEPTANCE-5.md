# Issue #5 acceptance handoff

Contract: [docs/contracts/issue-5.md](../docs/contracts/issue-5.md) at `66c78ff`
(head of draft PR #18), including its "Decided gaps" section, with the M1a, #2,
#3 and #4 contracts that stay in force. Branch: `qa/5-entries`. This handoff
adds only `tests/test_entries_acceptance.py` and this report; the 2,593
historical tests are unchanged. Nothing in the contract's "Unspecified"
section is asserted.

## Requirement-to-test map

"List methods" means `list`, `list_page`, `iter_pages` and `iter_all`; "reads"
adds `get`. A recording `httpx.MockTransport` answers scripted steps in order and
fails the test on any unscripted request. Each response body is a stream that
records whether the client closed it. Tests that send requests check method,
`https://api.toshl.com` origin, path, auth, Accept and timeout.

| Requirement | Tests |
| --- | --- |
| Exports `Entry`, `EntryTransaction`, `EntryRepeat`, `EntrySplit`, `EntryImport`; dataclasses; keyword construction; listed fields; fields except `Entry.id` default to None; no `name`; extra-only fields are not attributes; `Currency` reused | `test_model_exports_are_keyword_dataclasses`, `test_models_construct_by_keyword_and_reuse_currency`, `test_full_entry_fields` |
| `client.entries` methods, keyword-only, same keywords and defaults on the four list methods, `from_date`/`to_date` required, `max_pages=10_000` on iterators, `get(id)`; no `ids`, `from`, `to` or other keywords | `test_signatures_and_defaults`, `test_missing_dates_and_unknown_keywords_rejected` |
| GET /entries, always `page`, `per_page`, `from`, `to`; defaults 0/200; return types; `list` single page | `test_defaults_wire_and_types`, `test_single_page_reads_never_follow_links` |
| Wire names, `!` keys (compared decoded), sequences joined in order with duplicates, literal strings, lowercase booleans, every type value, empty `search`, None omitted | `test_full_query_encoding`, `test_single_filters`, `test_none_values_are_omitted` |
| Dates: `isoformat()` encoding, equal bounds valid, years 1 and 9999, leap day | `test_date_bounds_wire` |
| Call-time validation, no request: datetime (naive, aware), str, bytes, int, None, bool, time, tuple dates raise TypeError; `from_date > to_date` ValueError; page, per_page, since, include_deleted, expand, type, repeat, parent, search, the seven sequences (empty sequence ValueError), max_pages | `test_invalid_arguments_rejected_at_call_time`, `test_max_pages_validated_at_call_time` |
| Fixed-text validation messages without dates or values: date order, datetime, string date, enum, since (type and blank), repeat and parent (type and blank), page (type and range), per_page (type and range), expand, include_deleted, sequence (comma, type, blank element) | `test_validation_messages_are_fixed_text` |
| `list`/`list_page` never follow; `list_page` metadata; a malformed Link header never raises there and gives no relations | `test_single_page_reads_never_follow_links`, `test_malformed_link_header_does_not_raise_in_single_page_reads`, `test_hostile_next_is_none_in_list_page` |
| Every followed page keeps the full effective query, including `from`, `to` and `!` keys, link values ignored, link-only keys appended; relative and absolute links; empty pages continue | `test_every_followed_page_keeps_the_full_query`, `test_default_query_survives_pagination` |
| #4 rules through the same paginator: laziness, early termination, per-page retries with the same query and their own wait budget, per-page metadata, page bound, mid-iteration failures | `test_iter_all_is_lazy_and_stops_early`, `test_early_termination_sends_nothing_more`, `test_each_page_retries_independently_with_same_query`, `test_iter_pages_metadata_is_per_page`, `test_max_pages_equal_to_page_count_succeeds`, `test_max_pages_below_page_count_raises_limit`, `test_mid_iteration_failures_propagate_without_decode_retry`, `test_mid_iteration_http_error_propagates` |
| `get` wire, #3 ID rules, one path segment that decodes to the literal ID | `test_get_wire`, `test_invalid_id`, `test_id_is_one_literal_path_segment` |
| Every model field, exact types, nested models, raw extras (location, images, reminders, review, settle, repeat byday/bymonthday/bysetpos/entries/template_start/template_end, unknown keys), custom `extra` at `extra["extra"]`, int/Decimal extras; response `name`, `type` and `ids` keys land in `extra` | `test_full_entry_fields`, `test_name_and_type_keys_go_to_extra` |
| Nulls and missing keys; partial and null nested objects | `test_entry_nulls_and_missing_keys`, `test_nested_partial_objects_parse` |
| Tombstones, legacy 0/1 for `deleted`/`completed`, empty ID | `test_tombstones_and_legacy_integer_flags`, `test_minimal_tombstone_and_empty_id` |
| Unknown enum strings kept | `test_unknown_enum_strings_are_kept`, `test_full_entry_fields` |
| Transfers, pending imports, splits, ID lists (order, duplicates, `[]`) | `test_transfer_shape`, `test_pending_import_and_split_shapes`, `test_id_lists_keep_order_duplicates_and_empty` |
| Strict dates on `date`, repeat `start`/`end`: valid forms; invalid calendar dates, compact, unpadded, signed, 5-digit year, other separators, datetime, whitespace, week and ordinal forms, non-ASCII digits, non-strings | `test_strict_dates_valid`, `test_strict_dates_invalid` |
| Integers without range checks; malformed integers, booleans, strings (including falsy `0`, `0.0`, `False`), money, ID lists, nested non-objects (including `0`, `0.0`), currency without string code, on every field, reject the whole response with one request | `test_integers_without_range_checks`, `test_malformed_fields_reject_whole_response_without_retry`, `test_non_finite_numbers_rejected` |
| Response shape, wrong container, empty list and order | `test_invalid_response_shapes`, `test_wrong_container`, `test_empty_list_and_order` |
| Errors, retries, rate limits, wait budget; every response stream closed | `test_status_errors_without_retry`, `test_retries_resend_the_same_request`, `test_retry_exhaustion_raises_last_error`, `test_wait_budget_stops_retry` |
| Privacy: no amounts, descriptions, memos, payees, dates, IDs, query values (incl. date bounds) or extras in model, resource, `Page`, iterator or exception str/repr | `test_models_resources_and_pages_are_private`, `test_constructed_models_are_private`, `test_errors_do_not_disclose_query_or_payload`, `test_pagination_errors_do_not_disclose_dates` |
| Lifecycle: closed client, owned close after error, injected client origin/auth/redirect/timeout, close mid-iteration for both iterators | `test_closed_client_sends_nothing`, `test_owned_context_closes_after_error`, `test_injected_client_cannot_change_origin_auth_or_redirects`, `test_close_mid_iteration_yields_received_items_only`, `test_close_mid_iter_pages_blocks_next_fetch` |

## Decided gaps to tests

| Decided gap | Tests |
| --- | --- |
| `get` takes only `id`; shared keywords on the four list methods | `test_signatures_and_defaults` |
| `extra` defaults to a new empty dict per instance, never None or shared; `Entry` without `id` raises TypeError | `test_model_exports_are_keyword_dataclasses`, `test_entry_requires_id` |
| `date` subclasses accepted as bounds; `datetime` and its subclasses raise TypeError | `test_date_bounds_wire` (`LocalDate`), `test_invalid_arguments_rejected_at_call_time` (`LocalDateTime`) |
| Integer fields: integer tokens only; `1.0`, `1e2`, `1E+2`, `-0.0`, bools and strings rejected | `test_integer_fields_accept_only_integer_tokens`, `test_malformed_fields_reject_whole_response_without_retry` |
| Exact Decimal digits, exponent and sign (`1.10`, `0.00`, `-0.0`, `1E+2`, `1e2`, `-2.5e-3`), compared with `as_tuple()` and `str()` | `test_exact_signed_amounts_and_rates` |
| Whole list rejected; iterators yield no item of the bad page (missing `id`, wrong type, invalid date) | `test_malformed_fields_reject_whole_response_without_retry`, `test_invalid_response_shapes`, `test_strict_dates_invalid`, `test_non_finite_numbers_rejected`, `test_integer_fields_accept_only_integer_tokens`, `test_wrong_container` (all drain iterators explicitly) |
| Link keys compared after percent-decoding (`%21tags`, `%66rom`, `%74o`) | `test_percent_encoded_link_keys_are_effective_keys` |
| Repeat detection over every requested page (0, 1, 2, 1) | `test_repeat_detection_uses_every_requested_page` |
| Full #4 hostile set on /entries: host, scheme, port, userinfo, protocol-relative, other path, trailing slash, percent-encoded path, path case, fragment, whitespace, control, backslash, missing/empty/non-digit/duplicate `page`, duplicate link keys, several distinct `next` targets; on the first and a later page | `test_hostile_next_is_never_requested`, `test_hostile_next_is_none_in_list_page` |
| Error details parsed for every non-2xx, including 3xx (302, 304) | `test_status_errors_without_retry` |
| Sets, frozensets, dicts, dict views, iterators and generators raise TypeError | `test_invalid_arguments_rejected_at_call_time` |
| Get IDs: one path segment that percent-decodes to the literal ID; escaping not demanded | `test_id_is_one_literal_path_segment` |
| No log records except on `httpx`/`httpcore` | `test_validation_messages_are_fixed_text`, `test_models_resources_and_pages_are_private`, `test_errors_do_not_disclose_query_or_payload` |
| `entries:r` docstring | Not tested; QA/PM checks it |

Case count: 4,004 new cases in 65 test functions.

No real network, credentials, sleeps or wall clock: retries inject `sleep`,
`clock` and `jitter`, and the default test policy fails on any sleep. No skips,
xfails, hooks, conftest, stubs or monkeypatching. New names are looked up on the
real `toshl_sdk` module at run time, so the file collects against today's SDK.

## Observed red evidence

Run on 2026-12-07 with `scripts/validate.sh --python python3` (Python 3.11.14,
HTTPX 0.29.0 from the wheel's range). Build, `twine check`, Ruff and mypy on
`src` passed; the acceptance step reported:

```text
4004 failed, 2593 passed in 94.97s (0:01:34)
```

All 4,004 failures are in the new file and all are the missing API:

```text
3996 AttributeError: 'ToshlClient' object has no attribute 'entries'
   3 AttributeError: module 'toshl_sdk' has no attribute 'Entry'
   2 AttributeError: module 'toshl_sdk' has no attribute 'EntryTransaction'
   1 AttributeError: module 'toshl_sdk' has no attribute 'EntryRepeat'
   1 AttributeError: module 'toshl_sdk' has no attribute 'EntrySplit'
   1 AttributeError: module 'toshl_sdk' has no attribute 'EntryImport'
```

The 2,593 passes are exactly the historical tests. Because of the red step the
script stopped before its "done" step, so the examples step did not run (there
are no examples yet). These results prove the API is missing, not that the
downstream assertions are right against a working implementation.

The new helpers (recording stream, `sdk_logs`, segment decoding, percent-decoded
link keys) were exercised once against the existing accounts resource, outside
the repository, to check that they observe what they claim.

Static checks on tests, all passing: `ruff format --check --isolated tests`,
`ruff check --isolated --select E4,E7,E9,F tests`, `python -m compileall -q tests`.

## Remaining gaps (not asserted)

1. Inherited from #4 and still open there: whether a PaginationError comes
   before or after the offending page is yielded (tests accept either), the
   reason for whitespace, control, backslash, bad-page and several-next defects
   (`malformed` or `unsafe` accepted), and `next_page` in `list_page` for
   duplicate link keys or several distinct `next` targets (not tested).
2. The sign of an integer `-0` token is not tested; only `-0.0` is decided.
3. `Entry` may have dataclass fields beyond the listed ones. Tests forbid
   `name`, the fields left in `extra`, and `import`, `type` and `ids` (the
   last two because response keys `type` and `ids` are unknown and must land in
   `extra`).
4. Empty or whitespace strings inside response ID lists are tested as valid,
   under "arrays of strings".
5. The contract's "Unspecified" items (validation precedence, input mutation).

## Limits

Python 3.14 was not run locally. CI stays on the previous pin until QA/PM
updates it, so a green draft run does not prove issue #5 acceptance.
