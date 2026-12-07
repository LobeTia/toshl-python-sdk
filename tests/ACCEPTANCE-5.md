# Issue #5 acceptance handoff

Contract: the "Issue #5: typed entry reads and date filters" section of
AGENTS.md at `0da0778` (head of draft PR #18), with the M1a, #2, #3 and #4
contracts that stay in force. Branch: `qa/5-entries`. This handoff adds only
`tests/test_entries_acceptance.py` and this report; the 2,593 historical tests
are unchanged.

## Requirement-to-test map

"List methods" means `list`, `list_page`, `iter_pages` and `iter_all`; "reads"
adds `get`. A recording `httpx.MockTransport` answers scripted steps in order and
fails the test on any unscripted request. Tests that send requests check method,
`https://api.toshl.com` origin, path, auth, Accept and timeout.

| Requirement | Tests |
| --- | --- |
| Exports `Entry`, `EntryTransaction`, `EntryRepeat`, `EntrySplit`, `EntryImport`; dataclasses; keyword construction; listed fields; fields except `Entry.id` default to None; no `name`; extra-only fields are not attributes; `Currency` reused | `test_model_exports_are_keyword_dataclasses`, `test_models_construct_by_keyword_and_reuse_currency`, `test_full_entry_fields` |
| `client.entries` methods, keyword-only, same keywords and defaults on the four list methods, `from_date`/`to_date` required, `max_pages=10_000` on iterators, `get(id)`; no `ids`, `from`, `to` or other keywords | `test_signatures_and_defaults`, `test_missing_dates_and_unknown_keywords_rejected` |
| GET /entries, always `page`, `per_page`, `from`, `to`; defaults 0/200; return types; `list` single page | `test_defaults_wire_and_types`, `test_single_page_reads_never_follow_links` |
| Wire names, `!` keys (compared decoded), sequences joined in order with duplicates, literal strings, lowercase booleans, every type value, empty `search`, None omitted | `test_full_query_encoding`, `test_single_filters`, `test_none_values_are_omitted` |
| Dates: `isoformat()` encoding, equal bounds valid, years 1 and 9999, leap day | `test_date_bounds_wire` |
| Call-time validation, no request: datetime (naive, aware), str, bytes, int, None, bool, time, tuple dates raise TypeError; `from_date > to_date` ValueError; page, per_page, since, include_deleted, expand, type, repeat, parent, search, the seven sequences (empty sequence ValueError), max_pages | `test_invalid_arguments_rejected_at_call_time`, `test_max_pages_validated_at_call_time` |
| Fixed-text validation messages without dates or values; no logs | `test_validation_messages_are_fixed_text` |
| `list`/`list_page` never follow; `list_page` metadata and no raise on unsafe next | `test_single_page_reads_never_follow_links`, `test_list_page_does_not_raise_on_unsafe_next` |
| Every followed page keeps the full effective query, including `from`, `to` and `!` keys, link values ignored, link-only keys appended; relative and absolute links; empty pages continue | `test_every_followed_page_keeps_the_full_query`, `test_default_query_survives_pagination` |
| #4 rules through the same paginator: laziness, early termination, unsafe/malformed/repeated/limit, per-page retries with the same query, mid-iteration failures | `test_iter_all_is_lazy_and_stops_early`, `test_early_termination_sends_nothing_more`, `test_pagination_safety_applies_to_entries`, `test_each_page_retries_independently_with_same_query`, `test_mid_iteration_failures_propagate_without_decode_retry`, `test_mid_iteration_http_error_propagates` |
| `get` wire, #3 ID rules and path safety | `test_get_wire`, `test_invalid_id`, `test_id_is_one_literal_path_segment` |
| Every model field, exact types, nested models, raw extras (location, images, reminders, review, settle, repeat byday/bymonthday/bysetpos/entries/template_start/template_end, unknown keys), custom `extra` at `extra["extra"]`, int/Decimal extras | `test_full_entry_fields` |
| Nulls and missing keys; partial and null nested objects | `test_entry_nulls_and_missing_keys`, `test_nested_partial_objects_parse` |
| Tombstones, legacy 0/1 for `deleted`/`completed`, empty ID | `test_tombstones_and_legacy_integer_flags`, `test_minimal_tombstone_and_empty_id` |
| Unknown enum strings kept | `test_unknown_enum_strings_are_kept`, `test_full_entry_fields` |
| Exact signed amounts and rates (int, fraction, exponent, 30 digits), no sign checks | `test_exact_signed_amounts_and_rates`, `test_full_entry_fields` |
| Transfers, pending imports, splits, ID lists (order, duplicates, `[]`) | `test_transfer_shape`, `test_pending_import_and_split_shapes`, `test_id_lists_keep_order_duplicates_and_empty` |
| Strict dates on `date`, repeat `start`/`end`: valid forms; invalid calendar dates, compact, unpadded, signed, 5-digit year, other separators, datetime, whitespace, week and ordinal forms, non-ASCII digits, non-strings | `test_strict_dates_valid`, `test_strict_dates_invalid` |
| Integers without range checks; malformed integers, booleans, strings, money, ID lists, nested non-objects, currency without string code, on every field, reject the whole response with one request | `test_integers_without_range_checks`, `test_malformed_fields_reject_whole_response_without_retry`, `test_non_finite_numbers_rejected` |
| Response shape, wrong container, empty list and order | `test_invalid_response_shapes`, `test_wrong_container`, `test_empty_list_and_order` |
| Errors, retries, rate limits, wait budget | `test_status_errors_without_retry`, `test_retries_resend_the_same_request`, `test_retry_exhaustion_raises_last_error`, `test_wait_budget_stops_retry` |
| Privacy: no amounts, descriptions, memos, payees, dates, IDs, query values (incl. date bounds) or extras in model, resource, `Page`, iterator or exception str/repr; no logs | `test_models_resources_and_pages_are_private`, `test_constructed_models_are_private`, `test_errors_do_not_disclose_query_or_payload`, `test_pagination_errors_do_not_disclose_dates` |
| Lifecycle: closed client, owned close after error, injected client origin/auth/redirect/timeout, close mid-iteration | `test_closed_client_sends_nothing`, `test_owned_context_closes_after_error`, `test_injected_client_cannot_change_origin_auth_or_redirects`, `test_close_mid_iteration_yields_received_items_only` |

Case count: 3,137 new cases in 55 test functions.

No real network, credentials, sleeps or wall clock: retries inject `sleep`,
`clock` and `jitter`, and the default test policy fails on any sleep. No skips,
xfails, hooks, conftest, stubs or monkeypatching. New names are looked up on the
real `toshl_sdk` module at run time, so the file collects against today's SDK.

## Observed red evidence

Run on 2026-12-07 with Python 3.11.14 in a fresh temp venv built from
`.github/ci-requirements.txt` (build 1.6.1, mypy 2.4.1, packaging 26.4,
pytest 9.2.0, pytest-socket 0.8.1, ruff 0.17.6, twine 7.0.0); HTTPX 0.29.0 came
from the wheel's range. The wheel was built from the checkout at the contract
commit and installed into that venv; import resolved to the venv's
site-packages. Tests ran from a copy of `tests/` in the temp dir:

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -p pytest_socket -c /dev/null \
  --confcutdir=<tmp>/tests --disable-socket <tmp>/tests
```

```text
3137 failed, 2593 passed in 56.07s
```

Most of that time is rendering 3,137 full tracebacks; with `--tb=line` the
same run takes 3.12s, and the historical tests alone take 1.25s.

All 3,137 failures are in the new file and all are the missing API:

```text
3130 AttributeError: 'ToshlClient' object has no attribute 'entries'
   2 AttributeError: module 'toshl_sdk' has no attribute 'Entry'
   2 AttributeError: module 'toshl_sdk' has no attribute 'EntryTransaction'
   1 AttributeError: module 'toshl_sdk' has no attribute 'EntryRepeat'
   1 AttributeError: module 'toshl_sdk' has no attribute 'EntrySplit'
   1 AttributeError: module 'toshl_sdk' has no attribute 'EntryImport'
```

With the new file removed, the same command gives `2593 passed`. All 5,730
tests collected; no collection errors. These red results prove the API is
missing, not that the downstream assertions are right against a working
implementation.

Static checks, all passing: `ruff format --check --isolated tests`,
`ruff check --isolated --select E4,E7,E9,F tests`, `python -m compileall -q tests`.

## Contract gaps (not tested, or tested loosely)

1. `extra` default. "Every field except `Entry.id` defaults to None" read
   literally includes `extra`, but `extra` is typed `dict[str, object]` and
   #3 models default it to `{}`. Tests do not check the constructed default of
   `extra`; parsed models must have `extra == {}` when nothing is unknown.
2. "All five methods take the same keywords": `get` takes only `id`. Tests
   apply the shared keywords to the four list methods and check `get(id)`.
3. Exact `Entry` field set. Tests require the listed fields, no `name`, and
   no attribute for the extra-only keys, `import`, `type` or `ids`; other
   extra dataclass fields are not forbidden.
4. Validation precedence when several arguments are invalid at once (for
   example a datetime `from_date` and an earlier `to_date`). Not tested.
5. A user-defined `date` subclass that is not `datetime` (accept or reject).
   Not tested.
6. Empty strings inside response ID lists (`tags`, `split.children`): tested
   as valid under "arrays of strings". Whitespace-only strings likewise.
7. Integral fractions such as `1.0` for `interval`/`count`/`iteration` are
   tested as invalid ("not fractional"); `1e2` exponent integers are not tested.
8. `-0` amounts: sign preservation of negative zero is not tested (JSON `-0`
   parses as an integer).
9. Order of query keys on the first request is not fixed; later pages must
   keep the first request's order with only `page` replaced, as in #4.
10. Percent-encoded keys in Link targets (`%21tags=` versus `!tags=`) and
    whether they count as the effective key. Not tested; links use literal `!`.
11. Passing `ids` is tested as an unknown keyword (TypeError); the contract
    says it is "not offered" without naming the error.
12. Input immutability is not black-box observable (responses arrive as
    bytes). Not tested.
13. Scope documentation (`entries:r`) and `examples/entries.py` are left to
    QA/PM review, as the contract says pinned tests cannot locate `examples/`.
14. The internal reuse of the #4 paginator is checked only through behavior.

## Limits

Python 3.14 was not run locally. CI stays on the previous pin until QA/PM
updates it, so a green draft run does not prove issue #5 acceptance. QA/PM
reviews and freezes the pushed test commit before the implementation author
starts.
