# Issue #8 (slice 1) acceptance handoff

Contract: [docs/contracts/issue-8.md](../docs/contracts/issue-8.md) at `8627352`
(head of draft PR `qa/8-entry-writes`), with the M1a and #2 to #7 contracts
that stay in force. This handoff adds only
`tests/test_entry_writes_acceptance.py` and this report; the 12,343
historical tests are unchanged. Nothing in the contract's "Unspecified" section
is asserted.

## Conventions

"Writes" are `client.entries.create`, `update` and `delete`. A recording
`httpx.MockTransport` answers scripted steps in order and fails the test on any
unscripted request. It records each request (method, raw path, query, headers,
timeout extension and the exact raw body bytes). A step can also raise an HTTPX
exception, whose instance is kept, or return a response whose body read fails.
Response bodies are streams that record `close()`. Request bodies are parsed
from the raw bytes as strict UTF-8 JSON with unique keys, and every JSON number
is kept as its literal token (`Num("1.10")`), so a float round-trip, a string
amount or a lost digit fails. Bodies are compared in full, which ignores only
key order and whitespace (Unspecified). Every client gets a `RetryPolicy` with
`max_retries` of 3 or 5, a recording `sleep`, a fixed `clock` and a fixed
`jitter`, so a write that retries or sleeps fails. Entries for updates come
from the public #5 `get` of raw JSON texts, or from `sdk.Entry(...)`.

## Requirement-to-test map

| Requirement | Tests |
| --- | --- |
| Exports at the root and in `errors`; `WriteResponseError` is a `ResponseDecodeError`; the new errors are not HTTP errors | `test_new_names_are_exported`, `test_unsupported_entry_error_is_not_an_http_or_decode_error` |
| `WriteOutcomeUnknown` is not a `ConnectionError`/`TimeoutError` (SDK or builtin) subclass | `test_write_outcome_unknown_is_not_a_transport_failure_subclass`, `test_outcome_unknown_is_not_caught_by_read_retry_handlers` |
| `EntryCreate`: exactly the nine keyword-only fields, five required, four defaulting to None; no `repeat`, `transaction`, `id`, `modified` (nor wire name `extra`) | `test_entry_create_signature_is_keyword_only`, `test_entry_create_rejects_positional_and_missing_arguments`, `test_entry_create_has_no_such_field`, `test_entry_create_optional_fields_default_to_none` |
| Frozen models | `test_entry_create_exposes_and_freezes_fields`, `test_entry_update_is_frozen`, `test_entry_created_is_frozen` |
| `EntryUpdate` direct construction raises TypeError; `from_entry(entry, *, ...)` takes exactly the eight keyword-only changes, nothing else (`custom`, `extra`, `id`, `modified`, ...) | `test_entry_update_cannot_be_constructed_directly`, `test_from_entry_signature`, `test_from_entry_takes_no_other_change`, `test_from_entry_changes_are_keyword_only` |
| Methods: POST /entries, PUT /entries/<id>, GET then DELETE /entries/<id>; one path segment that percent-decodes to the literal id; no query string ever (`update`/`delete` never sent, also with an injected client carrying those params) | `test_update_has_no_query_and_one_request`, `test_update_id_is_verbatim_and_one_path_segment`, `test_delete_pre_reads_then_deletes`, `test_delete_id_is_one_path_segment`, `test_injected_client_cannot_change_origin_auth_query_or_redirects`, `assert_on_origin` in every request check |
| #3 id rules: TypeError/ValueError, no request | `test_delete_rejects_invalid_ids_without_request`, `test_update_rejects_invalid_entry_ids_without_request` |
| Create body: only set fields, exact, `currency` as `{"code": ...}`, ISO date, `custom` as `extra`, `completed=False` kept | `test_create_minimal_body_is_exact`, `test_create_full_body_is_exact`, `test_create_sends_each_set_optional_field_only`, `test_create_omits_unset_optional_fields`, `test_create_accepts_boundary_values` |
| Decimal tokens exact in the raw bytes (`1.10`, `-0.0`, `1E+2`, `-0`, 34 significant digits, ...), nested included | `test_create_amount_token_is_exact`, `test_create_custom_tree_is_written_verbatim`, `test_update_round_trips_falsy_and_exact_values`, `test_update_sends_every_writable_field_read` |
| UTF-8 JSON, `Content-Type: application/json`, Auth, Accept, default and explicit timeouts | `test_create_body_is_utf8_json_with_headers`, `test_create_respects_explicit_timeout`, `assert_json_request` |
| Validation at construction, nothing sent: amount (finite Decimal, not bool, strictly inside ±10^15), currency regex (case, length, trailing newline, Unicode digits, full-width), date not datetime, nonblank account/category, desc ≤ 255 characters (not bytes), #5 tag rules, strict `completed` | `test_create_validation_failure_sends_nothing`, `test_create_accepts_boundary_values`, `test_update_invalid_change_raises_without_request` |
| `custom` tree: anything else raises TypeError (float, tuple, set, bytes, date, non-str keys, nested) | `test_create_custom_outside_the_tree_raises_type_error` |
| Fixed-text validation messages | `test_validation_messages_are_fixed_text` |
| Update sends `id`, verbatim `modified` and every writable field read (raw `location`, `images`, `reminders`, `review`, `settle`, `extra`, plus `split`, `import`, currency `code`/`rate`/`fixed`) | `test_update_sends_every_writable_field_read`, `test_update_of_a_constructed_entry`, `test_update_preserves_each_writable_field`, `test_update_sends_modified_verbatim`, `test_from_entry_accepts_each_allowed_extra_key` |
| Falsy values survive (`0`, `-0.0`, `false`, `[]`, `{}`) | `test_update_round_trips_falsy_and_exact_values` |
| Read-only exclusion: `created`, `deleted`, `currency.main_rate`, image `path`/`filename`/`type`/`status` | `test_update_never_sends_read_only_fields`, `test_update_sends_every_writable_field_read` |
| Never JSON null for an entry field; nested `extra` nulls verbatim | `test_update_omits_fields_read_as_null`, `test_update_omits_fields_missing_from_the_read`, `assert_no_entry_nulls`, the `extra` fixtures with nested nulls |
| Changes: omitted keeps the read value, each change replaces only its field, None clears `desc`/`tags`/`completed` by omission, None on a required field raises ValueError, new currency drops `rate` and `fixed` | `test_update_with_no_changes_keeps_everything`, `test_update_change_replaces_only_that_field`, `test_update_several_changes`, `test_update_none_clears_and_omits`, `test_update_empty_change_is_sent_as_given`, `test_update_none_on_required_field_raises_value_error`, `test_update_currency_change_drops_rate_and_fixed` |
| `UnsupportedEntryError`, no request: repeat, transaction (including empty objects), deleted (also legacy 1), missing or blank `modified`, missing required field, unknown `extra` key; a change can supply a missing required field | `test_from_entry_refuses_unsupported_entries`, `test_from_entry_refuses_unsupported_reads`, `test_from_entry_refuses_missing_required_read_without_change`, `test_from_entry_change_supplies_missing_required_field`, `test_from_entry_accepts_not_deleted_flags` |
| Create responses: id from `Location` (absolute or `/entries/<segment>`, percent-decoded, `+` literal), any 2xx, body parsed as Entry, id from body without Location, matching after decoding | `test_create_id_comes_from_location`, `test_create_any_2xx_is_success`, `test_create_body_is_parsed_as_entry`, `test_create_without_location_takes_id_from_body`, `test_create_location_and_body_ids_match_after_decoding` |
| Hostile or missing Location and unusable bodies raise `WriteResponseError` with `status_code`/`entry_id`, one request, no sleep; Location never followed | `test_create_hostile_location_without_body_is_unusable` (29 forms), `test_create_without_location_or_body_is_unusable`, `test_create_location_and_body_mismatch_is_unusable`, `test_create_location_mismatch_is_not_percent_insensitive`, `test_create_unusable_body_with_location`, `test_create_unusable_body_without_location`, `test_create_never_follows_location` |
| Update responses: parsed Entry, None for an empty body (200, 202, 204, 299), unusable body with `entry_id` | `test_update_returns_parsed_entry`, `test_update_empty_body_returns_none`, `test_update_unusable_body`, `test_update_never_follows_location` |
| Delete: pre-read refusal for repeat or transaction (no DELETE), only those two block, 200/202/204, pre-read retries under the policy, pre-read failures send no DELETE, empty DELETE body | `test_delete_refuses_repeats_and_transfers`, `test_delete_checks_only_repeat_and_transaction`, `test_delete_pre_reads_then_deletes`, `test_delete_pre_read_retries_under_policy`, `test_delete_pre_read_exhaustion_sends_no_delete`, `test_delete_pre_read_failure_sends_no_delete` |
| Errors per write: 400 (with fields), 401, 403, 404, 409, 418, 429, 500 to 507, 3xx; error id from body `id`; one write request and no sleep with `max_retries=5` and `Retry-After: 0`; rate limit updated; redirects not followed | `test_write_http_errors_are_never_retried`, `test_write_errors_without_retry_after_never_sleep`, `test_write_redirect_is_not_followed` |
| Transport: `ConnectError`, `ConnectTimeout`, `PoolTimeout` raise the M1a errors once; every other failure (21 exception classes, plus body-read failures) raises `WriteOutcomeUnknown` with `method`, `entry_id` (None for create), `transport_error`, unchained, one request, no sleep | `test_write_not_sent_failures_raise_m1a_errors_once`, `test_write_other_transport_failures_are_outcome_unknown`, `test_write_failure_while_reading_the_response_is_outcome_unknown` |
| Privacy of models, results, resources and every write error (amounts, desc, tags, ids, dates, `modified`, custom data, bodies, Location values, transport messages); no logs other than `httpx`/`httpcore`, no stdout/stderr, no warnings | `test_models_and_results_are_private`, `test_write_errors_are_private`, `test_writes_are_quiet_on_every_path`, `test_from_entry_refuses_unsupported_entries`, `test_validation_messages_are_fixed_text` |
| Decided: only None is omitted; `[]`, `{}`, `""` sent as given on create and as changes | `test_create_sends_empty_values_as_given`, `test_update_empty_change_is_sent_as_given` |
| Decided: `int` amounts converted exactly, range still applies; floats rejected; `date` subclasses accepted, `datetime` subclasses rejected | `test_create_int_amount_is_converted_exactly`, `test_create_int_amount_outside_range_sends_nothing`, `test_create_float_amount_is_rejected`, `test_create_date_subclass_is_accepted`, `test_create_datetime_subclass_is_rejected`, `test_update_int_amount_change_is_exact`, `test_update_date_subclass_change_is_accepted` |
| Decided: copied read values sent verbatim, never re-validated (`desc` `""`, 300 characters, padded; `tags` `[]`, whitespace, blank, comma; padded account and category; lowercase code; rate `0`; out-of-range amount; `split.children` `[]`; empty import strings) | `test_update_copies_read_values_verbatim` |
| Decided: unknown keys of `currency`, `split` and `import` merged back | `test_update_keeps_unknown_nested_keys`, `test_update_sends_currency_extra_raw` |
| Decided: same currency code is no change; a new code sends exactly `{"code": new}`, even with read `extra` | `test_update_same_currency_code_is_no_change`, `test_update_new_currency_code_sends_only_the_code`, `test_update_currency_change_drops_rate_and_fixed` |
| Decided: `custom` cycles and non-finite Decimals (nested too) raise ValueError, nothing sent; deep copy of tags, `custom` and read free-form values | `test_create_custom_cycles_and_non_finite_raise_value_error`, `test_create_deep_copies_tags_and_custom`, `test_update_deep_copies_changes_and_read_values` |
| Decided: Location present but unusable (including `%2E%2E`, `.`, blank segments) raises even with a usable body; `entry_id` None when unverified; whitespace body counts as empty | `test_create_hostile_location_with_usable_body_is_unusable`, `test_create_hostile_location_without_body_is_unusable`, `test_create_location_and_body_mismatch_is_unusable`, `test_create_unusable_body_with_location`, `test_create_whitespace_body_counts_as_empty`, `test_create_whitespace_body_without_location_is_unusable` |
| Decided: update body with another `id` (also case or whitespace) raises WriteResponseError; whitespace body returns None | `test_update_response_with_another_id_is_unusable`, `test_update_whitespace_body_returns_none` |
| Decided: delete pre-read with another `id` raises ResponseDecodeError (not WriteResponseError), no DELETE | `test_delete_pre_read_with_another_id_sends_no_delete` |
| Decided: outcome unknown for every other failure: base `TransportError`, `NetworkError`, `TimeoutException`, `ProtocolError`, `RequestError`, `DecodingError`, `TooManyRedirects`, `OSError` and its builtin subclasses, and body-read failures on 2xx, 4xx and 5xx | `test_write_other_transport_failures_are_outcome_unknown`, `test_write_failure_while_reading_the_response_is_outcome_unknown` |
| Decided: Retry-After on a write (`0`, `2`, HTTP-date) parsed, no sleep or retry | `test_write_retry_after_is_parsed_without_sleep`, `test_write_http_errors_are_never_retried` |
| Decided: WriteResponseError, UnsupportedEntryError and WriteOutcomeUnknown have `__cause__` None and `__suppress_context__` True | `assert_unchained` in the unusable-response, unsupported and outcome-unknown tests |
| Lifecycle: closed client sends nothing, owned context closes after a write error, injected client stays open and cannot change origin, auth, query or redirects, every stream closed | `test_closed_client_sends_nothing`, `test_owned_context_closes_after_write_error`, `test_injected_client_cannot_change_origin_auth_query_or_redirects`, `test_write_success_closes_every_stream_and_updates_rate_limit` |

Case count: 834 new cases in 113 test functions.

No real network, credentials, sleeps or wall clock. No skips, xfails, hooks,
conftest, stubs or monkeypatching. New names are looked up at run time, so the
file collects against today's SDK. Leak checks strip memory addresses
(`0x...`) before matching. The parse helpers were checked once against today's
public #5 `get` (the full fixture parses, nulls land in `extra`) from a scratch
venv outside the repository.

## Observed red evidence

Run on 2026-12-07 at the revision commit with `scripts/validate.sh --python python3` (Python 3.11).
Build, `twine check`, Ruff and mypy on `src` passed; the acceptance step
reported:

```text
834 failed, 12343 passed
```

The 12,343 passes are exactly the historical tests. All 834 failures are in
the new file, and every one is an `AttributeError` for the missing API:
`client.entries.create`, `update` or `delete`, `sdk.EntryCreate`,
`sdk.EntryUpdate`, and `errors.WriteResponseError`, `WriteOutcomeUnknown`,
`UnsupportedEntryError`. This proves the API is missing, not that the
assertions are right against a working implementation. The examples step did
not run because the acceptance step stopped the script.

Static checks on tests, passing: `ruff format --check --isolated tests` and
`ruff check --isolated --select E4,E7,E9,F tests` (Ruff 0.17.6).

## Contract gaps for QA/PM

All earlier interpretations are now decided gaps (contract `8627352`) and
are tested as such: create currency and date shapes, merged nested `extra`,
`split`/`import`/image rebuilding, raw `[]`/`{}`, delete refusing only
repeat/transaction, the #5 pre-read, TypeError for a wrong request type, the
Location rules, the outcome-unknown classes, and rate limits on writes.

Not asserted because the contract leaves them open (Unspecified):

1. TypeError versus ValueError where the contract names neither. Tests accept
   either; they name TypeError only for wrong `custom` types and wrong request
   types, and ValueError only for None on a required change, `custom` cycles
   and non-finite values. A float NaN inside `custom` is a wrong type and a
   non-finite value, so it is not asserted.
2. delete of an entry whose pre-read is a tombstone.
3. Which error wins when several apply; JSON key order and whitespace.

Remaining small ambiguities, asserted loosely or not at all:

4. `WriteResponseError.entry_id` on update. The None rule sits in the
   Location bullet, so tests require the request id for an unusable update
   body and do not check `entry_id` when the update response has another id.
5. A non-empty, non-whitespace 2xx body on delete is not asserted.
6. Docstrings (scope, ServerError caveat, 409 guidance) are QA/PM checks.

## Test corrections

- `test_create_accepts_boundary_values`: the `Decimal("9.99999999999999E+14")`
  case now expects `999999999999999`, its exact `str(Decimal)` token (exponent
  0), as the contract requires; the old `9.99999999999999E+14` expectation
  contradicted it. An added `Decimal("1E+14")` case keeps exponent coverage
  (`str()` is `1E+14`; `1E+20` would be outside the amount range).

## Limits

Python 3.14 was not run locally. No assertion has run against a working
implementation; the red run only shows that each test reaches the missing API.
