# Issue #8 (slice 1) acceptance handoff

Contract: [docs/contracts/issue-8.md](../docs/contracts/issue-8.md) at `085fb68`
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
| Changes: omitted keeps the read value, each change replaces only its field, None clears `desc`/`tags`/`completed` by omission, None on a required field raises ValueError, new currency drops `rate` and `fixed` | `test_update_with_no_changes_keeps_everything`, `test_update_change_replaces_only_that_field`, `test_update_several_changes`, `test_update_none_clears_and_omits`, `test_update_empty_tags_clears_without_null`, `test_update_none_on_required_field_raises_value_error`, `test_update_currency_change_drops_rate_and_fixed` |
| `UnsupportedEntryError`, no request: repeat, transaction (including empty objects), deleted (also legacy 1), missing or blank `modified`, missing required field, unknown `extra` key; a change can supply a missing required field | `test_from_entry_refuses_unsupported_entries`, `test_from_entry_refuses_unsupported_reads`, `test_from_entry_refuses_missing_required_read_without_change`, `test_from_entry_change_supplies_missing_required_field`, `test_from_entry_accepts_not_deleted_flags` |
| Create responses: id from `Location` (absolute or `/entries/<segment>`, percent-decoded, `+` literal), any 2xx, body parsed as Entry, id from body without Location, matching after decoding | `test_create_id_comes_from_location`, `test_create_any_2xx_is_success`, `test_create_body_is_parsed_as_entry`, `test_create_without_location_takes_id_from_body`, `test_create_location_and_body_ids_match_after_decoding` |
| Hostile or missing Location and unusable bodies raise `WriteResponseError` with `status_code`/`entry_id`, one request, no sleep; Location never followed | `test_create_hostile_location_without_body_is_unusable` (24 forms), `test_create_without_location_or_body_is_unusable`, `test_create_location_and_body_mismatch_is_unusable`, `test_create_location_mismatch_is_not_percent_insensitive`, `test_create_unusable_body_with_location`, `test_create_unusable_body_without_location`, `test_create_never_follows_location` |
| Update responses: parsed Entry, None for an empty body (200, 202, 204, 299), unusable body with `entry_id` | `test_update_returns_parsed_entry`, `test_update_empty_body_returns_none`, `test_update_unusable_body`, `test_update_never_follows_location` |
| Delete: pre-read refusal for repeat or transaction (no DELETE), only those two block, 200/202/204, pre-read retries under the policy, pre-read failures send no DELETE, empty DELETE body | `test_delete_refuses_repeats_and_transfers`, `test_delete_checks_only_repeat_and_transaction`, `test_delete_pre_reads_then_deletes`, `test_delete_pre_read_retries_under_policy`, `test_delete_pre_read_exhaustion_sends_no_delete`, `test_delete_pre_read_failure_sends_no_delete` |
| Errors per write: 400 (with fields), 401, 403, 404, 409, 418, 429, 500 to 507, 3xx; error id from body `id`; one write request and no sleep with `max_retries=5` and `Retry-After: 0`; rate limit updated; redirects not followed | `test_write_http_errors_are_never_retried`, `test_write_errors_without_retry_after_never_sleep`, `test_write_redirect_is_not_followed` |
| Transport: `ConnectError`, `ConnectTimeout`, `PoolTimeout` raise the M1a errors once; every other HTTPX transport failure (nine classes, plus a failure while reading the response body) raises `WriteOutcomeUnknown` with `method`, `entry_id` (None for create), the unchained `transport_error`, one request, no sleep | `test_write_not_sent_failures_raise_m1a_errors_once`, `test_write_other_transport_failures_are_outcome_unknown`, `test_write_failure_while_reading_the_response_is_outcome_unknown` |
| Privacy of models, results, resources and every write error (amounts, desc, tags, ids, dates, `modified`, custom data, bodies, Location values, transport messages); no logs other than `httpx`/`httpcore`, no stdout/stderr, no warnings | `test_models_and_results_are_private`, `test_write_errors_are_private`, `test_writes_are_quiet_on_every_path`, `test_from_entry_refuses_unsupported_entries`, `test_validation_messages_are_fixed_text` |
| Lifecycle: closed client sends nothing, owned context closes after a write error, injected client stays open and cannot change origin, auth, query or redirects, every stream closed | `test_closed_client_sends_nothing`, `test_owned_context_closes_after_write_error`, `test_injected_client_cannot_change_origin_auth_query_or_redirects`, `test_write_success_closes_every_stream_and_updates_rate_limit` |

Case count: 565 new cases in 92 test functions.

No real network, credentials, sleeps or wall clock. No skips, xfails, hooks,
conftest, stubs or monkeypatching. New names are looked up at run time, so the
file collects against today's SDK. Leak checks strip memory addresses
(`0x...`) before matching. The parse helpers were checked once against today's
public #5 `get` (the full fixture parses, nulls land in `extra`) from a scratch
venv outside the repository.

## Observed red evidence

Run on 2026-12-07 with `scripts/validate.sh --python python3` (Python 3.11).
Build, `twine check`, Ruff and mypy on `src` passed; the acceptance step
reported:

```text
565 failed, 12343 passed
```

The 12,343 passes are exactly the historical tests. All 565 failures are in
the new file, and every one is an `AttributeError` for the missing API:
`client.entries.create`, `update` or `delete`, `sdk.EntryCreate`,
`sdk.EntryUpdate`, and `errors.WriteResponseError`, `WriteOutcomeUnknown`,
`UnsupportedEntryError`. This proves the API is missing, not that the
assertions are right against a working implementation. The examples step did
not run because the acceptance step stopped the script.

Static checks on tests, passing: `ruff format --check --isolated tests` and
`ruff check --isolated --select E4,E7,E9,F tests` (Ruff 0.17.6).

## Contract gaps for QA/PM

Interpretations asserted (please confirm or rule otherwise):

1. Create sends `currency` as `{"code": "<code>"}`, and dates as
   `YYYY-MM-DD`. The contract names the field but not its wire shape.
2. "currency (`code`, `rate`, `fixed`, its `extra`)" is read as: the keys of
   `Currency.extra` are sent back raw inside the currency object
   (`test_update_sends_currency_extra_raw`), not under a nested `extra` key.
3. `split` and `import` are rebuilt from the models' known fields with None
   subfields omitted; image elements keep every key except the four read-only
   ones, including elements without an `id`.
4. A raw value read as `[]` or `{}` (`images`, `reminders`, `extra`) is sent as
   is; only None is omitted.
5. `delete` refuses only `repeat`/`transaction`: a pre-read with unknown keys or
   a blank `modified` still deletes.
6. The pre-read follows #5 `get`: a non-200 2xx or an unusable body raises
   `ResponseDecodeError` (exact type) and sends no DELETE.
7. `create`/`update` given the wrong request type (a dict, an `Entry`, the
   other request model) raise TypeError without a request.
8. A `Location` with any port (including `:443`), a trailing dot, an empty
   segment, several segments or a path other than `/entries` is unusable.
9. A failure while reading a write's response body is "any other transport
   failure" (`WriteOutcomeUnknown`). `UnsupportedProtocol` and `ProxyError`
   are too, by the literal rule.
10. Writes update `client.rate_limit` (#2) and `HTTPError.retry_after` is
    parsed, though never used for a retry.

Left open, so asserted loosely or not at all:

11. Exception type per validation rule: only `custom` (TypeError) and None on
    a required change (ValueError) are stated. Tests accept TypeError or
    ValueError elsewhere, and ValueError or `UnsupportedEntryError` for an
    invalid entry id on update.
12. Whether `amount` accepts an `int` (the "not a bool" clause hints so), and
    whether a `date` subclass that is not a `datetime` is accepted.
13. Create with `tags=[]` and update with `tags=[]` or a read `tags: []`: tests
    accept an omitted key or `[]`, never null.
14. Create with `desc=""` or `custom={}`: sent or omitted.
15. Whether `account`/`category` are sent verbatim with surrounding
    whitespace; tests use inner spaces only.
16. Non-finite Decimals inside `custom`, top-level `Mapping` types other than
    `dict`, and whether later mutation of the caller's `tags`/`custom`
    changes the request (copy at construction).
17. `entry_id` on `WriteResponseError` for create when the Location is valid
    but the body is unusable, or the two ids mismatch. Tests accept None or
    either id; they require None when no id is known and the entry id on
    update.
18. Create with an invalid Location and a usable body: "without a valid
    Location, id comes from that body" versus "unusable ... Location raises".
    Not asserted, except that Location is never followed.
19. A decoded Location segment that is blank or `.`/`..` (for example
    `/entries/%2E%2E`).
20. Changing to the same currency code: is it "a new currency" that drops
    `rate`/`fixed`? A new currency when the read currency has `extra` keys:
    are those dropped too?
21. Unknown keys inside `split` or `import` (`EntrySplit.extra`,
    `EntryImport.extra`): sent, dropped or blocking.
22. Whether `from_entry` validates read values it copies (for example a read
    `desc` over 255 characters or a lowercase currency code), and its
    behavior for a non-`Entry` argument.
23. Update with a 2xx body whose `id` differs from the entry's; delete with a
    2xx body that is not empty; delete when the pre-read is a tombstone.
24. Which error wins when several apply (Unspecified).
25. QA/PM checks, not tests: the `entries:rw` scope docstring, the
    `ServerError` docstring about 5xx on writes, and the 409 guidance to
    re-read and rebuild.

## Limits

Python 3.14 was not run locally. No assertion has run against a working
implementation; the red run only shows that each test reaches the missing API.
