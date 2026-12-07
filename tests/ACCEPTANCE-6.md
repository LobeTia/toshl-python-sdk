# Issue #6 acceptance handoff

Contract: [docs/contracts/issue-6.md](../docs/contracts/issue-6.md) at `c66a0bd`
(head of draft PR `qa/6-sync`), including its "Decided gaps" section, with the
M1a and #2 to #5 contracts that stay in force. This handoff adds only
`tests/test_sync_acceptance.py` and this report; the 6,597 historical tests are
unchanged. Nothing in the contract's "Unspecified" section is asserted.

## Requirement-to-test map

"All resources" means accounts, categories, tags and entries; every test marked
so is parametrized over the four. A recording `httpx.MockTransport` answers
scripted steps in order and fails the test on any unscripted request. Response
bodies are streams that record whether the client closed them. Request checks
cover method, `https://api.toshl.com` origin, path, auth, Accept, timeout and
the absence of conditional headers (`If-None-Match`, `If-Modified-Since`,
`If-Match`, `If-Range`).

| Requirement | Tests |
| --- | --- |
| Exports: `SyncCheckpoint`, `SyncRun` (generic, an `Iterator`), `errors.CheckpointError` subclassing `ResponseDecodeError` | `test_exports` |
| `sync` signature: keyword-only `checkpoint=None`, list-default `per_page` (200, 200, 50, 200), `max_pages=10_000`, entries `from_date`/`to_date` required | `test_sync_signature`, `test_sync_is_keyword_only`, `test_entry_dates_required` |
| No other filters (`page`, `since`, `include_deleted`, `ids`, resource filters, entry filters, raw `from`/`to`): TypeError, no request | `test_no_other_filters` |
| `SyncCheckpoint` frozen keyword-only dataclass with exactly `resource`, `scope`, `value`; equality | `test_checkpoint_is_frozen_keyword_dataclass`, `test_checkpoint_accepts_known_resources` |
| Construction validation: TypeError for wrong types (resource, value, scope, pair elements), ValueError for unknown resource and blank value; malformed pairs rejected | `test_checkpoint_construction_validates`, `test_checkpoint_rejects_non_pairs` |
| `to_json` exact shape (parsed), integer `version` 1; `from_json` round-trip to tuples, empty scope | `test_json_round_trip`, `test_json_empty_scope`, `test_from_json_accepts_hand_written_shape` |
| `from_json` ValueError for invalid JSON, non-objects, missing or extra keys, unknown or non-integer versions, bad resource, scope, pairs and value; TypeError for non-str | `test_from_json_rejects_anything_else`, `test_from_json_requires_str` |
| Wire query without checkpoint: `page`, `per_page`, `include_deleted=true`, entries `from`/`to`, no `since`; yields a checkpoint | `test_full_read_wire_query`, `test_empty_full_read_still_yields_checkpoint` |
| `since` = `checkpoint.value` verbatim (spaces, `+&=?#%/`, non-ASCII) | `test_checkpoint_sends_since_verbatim` |
| Every followed page keeps the full effective query, `since` included; link values ignored for effective keys; relative and absolute links | `test_every_page_keeps_the_full_query`, `test_page_retries_resend_the_same_query`, `test_mid_run_failure_gives_no_checkpoint` |
| Checkpoint = page 0's header, verbatim; later headers ignored when larger, smaller, missing, empty or equal; never derived from `modified` fields or `Date`; empty page 0 with successor; case-insensitive header name | `test_checkpoint_is_page_zero_header`, `test_checkpoint_from_empty_page_zero`, `test_header_name_is_case_insensitive` |
| Page 0 header absent, empty, repeated equal or different: CheckpointError before any item, with and without a next link, no further request, no retry, no checkpoint; fixed text | `test_page_zero_header_defect_raises_before_yield`, `test_empty_page_zero_without_header_raises`, `test_checkpoint_errors_are_fixed_text` |
| `checkpoint` RuntimeError before first item, mid-page, mid-run, before StopIteration; available and stable after exhaustion | `test_checkpoint_unavailable_until_exhausted` |
| No checkpoint after `break`, `close()` (before, during, between pages; no further request), HTTP (404, 500, 304), transport, timeout, decode, model, unsafe or repeated link, `max_pages` limit, client closure (owned and injected) | `test_break_gives_no_checkpoint`, `test_close_stops_the_run`, `test_mid_run_failure_gives_no_checkpoint`, `test_304_on_page_zero_is_http_error`, `test_max_pages_limit_gives_no_checkpoint`, `test_client_close_mid_run_gives_no_checkpoint`, `test_closed_client_sends_nothing` |
| `max_pages` equal to page count completes | `test_max_pages_equal_to_page_count_completes` |
| Interruption (error, break, close) then replay: identical URL and query, checkpoint unchanged, duplicates yielded, new checkpoint from replay's page 0; chaining via `to_json`/`from_json` | `test_interruption_then_replay`, `test_next_run_chains_the_returned_checkpoint` |
| Per-page retries reuse the same query; decode failures not retried | `test_page_retries_resend_the_same_query`, `test_decode_failure_is_not_retried` |
| Scope and resource mismatch: ValueError at call time, no request, every cross-resource pair, changed or partial entry bounds, extra pairs; fixed text | `test_scope_mismatch_raises_before_any_request`, `test_scope_mismatch_messages_are_fixed_text`, `test_changed_bounds_need_a_full_read` |
| Entries scope `(("from", ...), ("to", ...))` from `isoformat()`, equal bounds, extremes, `date` subclass | `test_entries_scope_follows_date_bounds` |
| Entry date validation (#5): datetime, str, None, int TypeError; order ValueError; no request | `test_entry_dates_validated_at_call_time`, `test_entry_dates_required` |
| `per_page` (#3 range 10..500) and `max_pages` (#4) validated at call time | `test_options_validated_at_call_time`, `test_per_page_bounds_are_valid` |
| Tombstones yielded unchanged (minimal, legacy `1`), server order, duplicates kept; entries outside bounds not filtered | `test_tombstones_are_yielded_unchanged`, `test_duplicates_kept_in_server_order`, `test_entries_outside_bounds_are_not_filtered` |
| Laziness: no request at call, one page at a time | `test_run_is_lazy`, `test_full_read_wire_query` |
| Privacy: no checkpoint value, scope value, date bound or item data in `SyncRun`, `SyncCheckpoint` (repr shows `resource`) or exception str/repr; fixed-text messages; no SDK logs | `test_checkpoint_repr_shows_only_resource`, `test_runs_and_errors_are_private`, `test_completed_run_is_private`, `test_runtime_error_is_fixed_text`, `test_from_json_errors_are_fixed_text`, `test_construction_errors_are_fixed_text` |

Case count: 475 new cases in 54 test functions.

No real network, credentials, sleeps or wall clock: the retry test injects
`sleep`, `clock` and `jitter`, and the default test policy fails on any sleep.
No skips, xfails, hooks, conftest, stubs or monkeypatching. New names are looked
up at run time, so the file collects against today's SDK. The helpers (recording
stream, query decoding, header scripting) were exercised once against the
existing `accounts.iter_pages` and `list_page`, outside the repository.

## Observed red evidence

Run on 2026-12-07 with `scripts/validate.sh --python python3` (Python 3.11.14).
Build, `twine check`, Ruff and mypy on `src` passed; the acceptance step
reported:

```text
475 failed, 6597 passed
```

All 475 failures are in the new file and all are the missing API:

```text
292 AttributeError: module 'toshl_sdk' has no attribute 'SyncCheckpoint'
 63 AttributeError: '_Entries' object has no attribute 'sync'
 42 AttributeError: '_Tags' object has no attribute 'sync'
 39 AttributeError: '_Accounts' object has no attribute 'sync'
 39 AttributeError: '_Categories' object has no attribute 'sync'
```

The 6,597 passes are exactly the historical tests. The examples step did not
run because the acceptance step stopped the script. These results prove the API
is missing, not that the assertions are right against a working implementation.

Static checks on tests, all passing: `ruff format --check --isolated tests`,
`ruff check --isolated --select E4,E7,E9,F tests` (Ruff 0.17.6),
`python -m compileall -q tests`.

## Gaps found (not asserted unless noted)

1. Retried page 0: "page 0's Toshl-Modified" (the `Page.toshl_modified` of the
   final attempt) versus "the value from the first response of the run" (a
   failed 503 attempt). Not tested; retries are tested only on page 1.
2. A `next` link carrying `since` on a full read: #4 appends link-only keys, so
   a server link would add `since` even though "without one, omit `since`".
   Not tested.
3. `sync(checkpoint=<not a SyncCheckpoint>)`: TypeError or ValueError is not
   stated. Not tested.
4. `checkpoint` after `close()` on an already exhausted run ("after any ...
   `close()`" read literally). Not tested.
5. Iterating again after `break` until exhaustion: does it then yield a
   checkpoint? Not tested.
6. `next()` after `close()`: StopIteration or another error. Tests only assert
   that no request is sent and no checkpoint exists.
7. Construction with an unsorted scope, or `from_json` with unsorted pairs: is
   it rejected, normalized, or a scope mismatch later? Not tested.
8. Scope as a list, or pairs as lists, at construction: rejected or coerced.
   Not tested (wrong-length and `str` pairs accept TypeError or ValueError).
9. `from_json` with `version` `1.0`, duplicate JSON keys, or surrounding
   whitespace. Not tested.
10. Whether construction requires `scope == ()` for non-entry resources or the
    `from`/`to` shape for entries. Tests construct such checkpoints and expect
    only a later scope mismatch.
11. Whitespace-only or padded `Toshl-Modified` values (HTTP header parsing may
    trim). Header values in tests have no leading or trailing whitespace; the
    `since` side is tested with padded values built directly.
12. `per_page` validation is not restated in #6; tests apply #3's rules
    (non-bool int, 10..500) as "follow #3 to #5".
13. Precedence when several arguments are invalid, or a closed client with a
    mismatched checkpoint. Not tested.
14. Whether the closed-client RuntimeError comes from `sync()` or the first
    `next()`; tests accept either.
15. Whether a PaginationError is raised before or after its page is yielded
    (carried from #4); tests accept both.
16. The `Unspecified` items: `to_json` whitespace and key order, stale `since`
    handling, page metadata on `SyncRun`.

## Limits

Python 3.14 was not run locally. CI stays on the previous pin until QA/PM
updates it, so a green draft run does not prove issue #6 acceptance.
