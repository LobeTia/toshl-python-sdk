# Issue #25 acceptance handoff

Contract: [docs/contracts/issue-25.md](../docs/contracts/issue-25.md) at `19e3bea`
(head of draft PR `qa/25-category-tag-writes`), with the M1a and #2 to #8
contracts that stay in force. This handoff adds only
`tests/test_category_tag_writes_acceptance.py` and this report; the 13,178
historical tests are unchanged. Nothing in the contract's "Unspecified" section
is asserted.

## Conventions

The file reuses the #8 harness. A recording `httpx.MockTransport` answers
scripted steps in order and fails on any unscripted request. It records each
request (method, raw path, query, headers, timeout extension and raw body
bytes). A step can raise an HTTPX or OS exception, whose instance is kept, or
return a response whose body read fails. Response bodies are streams that
record `close()`. Request bodies are parsed from the raw bytes as strict UTF-8
JSON with unique keys and literal number tokens (`Num("1.50")`), and compared
in full, which ignores only key order and whitespace (Unspecified). Every
client has a `RetryPolicy` with `max_retries` 3 or 5, a recording `sleep`, a
fixed `clock` and a fixed `jitter`. Read records come from the public #3 `get`
of raw JSON texts, or from `sdk.Category(...)` / `sdk.Tag(...)`. Most tests run
for both resources (`categories`, `tags`); write-path tests run for every
resource and operation pair.

## Requirement-to-test map

| Requirement | Tests |
| --- | --- |
| Six models exported; `UnsupportedResourceError(ToshlError)`, not an HTTP or decode error | `test_new_names_are_exported` |
| `CategoryCreate(*, name, type, custom=None)`, `TagCreate(*, name, type, category=None, custom=None)`: keyword-only, required, no other field (`id`, `modified`, `extra`, `counts`, `name_override`, `meta_tag`, ...) | `test_create_model_signature_is_keyword_only`, `test_create_model_rejects_positional_and_missing_arguments`, `test_create_model_has_no_such_field`, `test_create_model_optional_fields_default_to_none` |
| Frozen models | `test_category_create_exposes_and_freezes_fields`, `test_tag_create_exposes_and_freezes_fields`, `test_update_model_is_frozen`, `test_created_result_is_frozen` |
| Update models: direct construction TypeError; `from_category(c, *, name, type)`, `from_tag(t, *, name, type, category)`, nothing else | `test_update_model_cannot_be_constructed_directly`, `test_from_signature`, `test_from_takes_no_other_change`, `test_from_changes_are_keyword_only` |
| Wrong request type (including the other resource's model) raises TypeError, nothing sent | `test_write_methods_reject_wrong_request_types_without_request` |
| Methods and paths: POST /categories, PUT and GET-then-DELETE /categories/<id>, same for /tags; #3 id rules; one path segment; no query string, also with an injected client carrying params | `test_create_minimal_body_is_exact`, `test_update_has_no_query_and_one_request`, `test_update_id_is_verbatim_and_one_path_segment`, `test_delete_pre_reads_then_deletes`, `test_delete_id_is_one_path_segment`, `test_delete_rejects_invalid_ids_without_request`, `test_update_rejects_invalid_ids_without_request`, `test_injected_client_cannot_change_origin_auth_query_or_redirects` |
| Create body: `name`, `type`, `category` when set, `extra` from `custom`; None omitted, `{}` sent; tokens exact; UTF-8 JSON headers; timeouts; deep copy | `test_category_create_full_body_is_exact`, `test_tag_create_full_body_is_exact`, `test_create_sends_each_set_optional_field_only`, `test_create_omits_unset_optional_fields`, `test_create_accepts_boundary_values`, `test_create_custom_tree_is_written_verbatim`, `test_create_body_is_utf8_json_with_headers`, `test_create_respects_explicit_timeout`, `test_create_deep_copies_custom` |
| Validation, nothing sent: name nonblank str ≤ 255 characters; type exactly `expense`/`income`; category nonblank str; `custom` per #8 (TypeError outside the tree, ValueError for cycles and non-finite); fixed messages | `test_create_validation_failure_sends_nothing`, `test_create_custom_outside_the_tree_raises_type_error`, `test_create_custom_cycles_and_non_finite_raise_value_error`, `test_update_invalid_change_raises_without_request`, `test_validation_messages_are_fixed_text` |
| Update body: `id`, verbatim `modified`, `name`, `type`, plus `category`, raw `name_override` and raw `extra` when read or set | `test_update_sends_every_writable_field_read`, `test_update_of_a_constructed_model`, `test_update_preserves_each_writable_field`, `test_update_round_trips_raw_values`, `test_update_sends_modified_verbatim`, `test_from_accepts_each_allowed_extra_key` |
| Read-only `deleted`, `counts`, `count`, `meta_tag` never sent | `test_update_never_sends_each_read_only_field`, `test_update_never_sends_deleted`, `test_update_never_sends_read_only_fields` |
| No top-level JSON null; nested nulls verbatim | `test_update_omits_fields_read_as_null`, `test_update_omits_fields_missing_from_the_read`, `assert_no_top_level_nulls` |
| Changes: omitted keeps the read value; None on name/type ValueError; None on a tag's category clears it; a change can supply a missing name or category; a type change lifts the read-type refusal | `test_update_change_replaces_only_that_field`, `test_update_with_no_changes_keeps_everything`, `test_update_several_changes`, `test_update_none_on_name_or_type_raises_value_error`, `test_tag_update_none_clears_category`, `test_tag_update_change_supplies_missing_category`, `test_update_change_supplies_missing_name`, `test_update_type_change_lifts_unsupported_type` |
| #8: copied read values verbatim, never re-validated (300-character or padded names, padded or comma categories); read free-form values deep-copied | `test_update_copies_read_values_verbatim`, `test_update_deep_copies_read_values` |
| `UnsupportedResourceError`, nothing sent: deleted (also legacy 1), missing or blank `modified`, unchanged read type other than `expense`/`income`, no name, meta tag (whatever the changes), extra key outside the allowed set (per resource); unchained, quiet | `test_from_refuses_unsupported_records`, `test_from_refuses_unsupported_reads`, `test_from_refusal_is_not_lifted_by_changes`, `test_from_tag_refuses_meta_tag_whatever_the_changes`, `test_from_accepts_not_deleted_flags`, `test_from_accepts_writable_read_types` |
| Create responses: any 2xx; id from Location with the resource prefix, percent-decoded; body parsed as the #3 model; id from body without Location; matching ids | `test_create_id_comes_from_location`, `test_create_any_2xx_is_success`, `test_create_body_is_parsed_as_model`, `test_create_without_location_takes_id_from_body`, `test_create_location_and_body_ids_match_after_decoding`, `test_create_whitespace_body_counts_as_empty` |
| Hostile, mismatched or cross-resource Location (other resource, `/entries/`, `/accounts/`, singular), missing Location and body, unusable bodies: `WriteResponseError`, `resource_id` and `entry_id` None, one request, no sleep, never followed | `test_create_hostile_location_without_body_is_unusable`, `test_create_hostile_location_with_usable_body_is_unusable`, `test_create_whitespace_body_without_location_is_unusable`, `test_create_without_location_or_body_is_unusable`, `test_create_location_and_body_mismatch_is_unusable`, `test_create_location_mismatch_is_not_percent_insensitive`, `test_create_unusable_body_with_location`, `test_create_unusable_body_without_location`, `test_create_never_follows_location` |
| Update responses: parsed model, None for empty or whitespace body; unusable body or another id: `WriteResponseError` with `resource_id` the request id and `entry_id` None | `test_update_returns_parsed_model`, `test_update_empty_body_returns_none`, `test_update_whitespace_body_returns_none`, `test_update_unusable_body`, `test_update_response_with_another_id_is_unusable`, `test_update_never_follows_location` |
| Delete confirmation: keyword-only, no default; omitted or positional TypeError; anything but `True` (`False`, `None`, `1`, `0`, `1.0`, `"True"`, ...) ValueError; nothing sent | `test_delete_signature_requires_keyword_confirmation`, `test_delete_without_confirmation_raises_type_error`, `test_delete_confirmation_other_than_true_raises_value_error` |
| Delete pre-read: system or other non-writable category type and meta tags refused with only the GET; writable records proceed; id mismatch ResponseDecodeError (not WriteResponseError); retries under the policy; failures send no DELETE; 200/202/204/299 | `test_delete_refuses_system_categories_and_meta_tags`, `test_delete_proceeds_for_writable_records`, `test_delete_pre_read_with_another_id_sends_no_delete`, `test_delete_pre_read_retries_under_policy`, `test_delete_pre_read_exhaustion_sends_no_delete`, `test_delete_pre_read_failure_sends_no_delete`, `test_delete_pre_reads_then_deletes` |
| #8 errors per resource and operation: 400 to 507 and 3xx mapped, details, Retry-After parsed, rate limit updated, one write request, no sleep with `max_retries=5` | `test_write_http_errors_are_never_retried`, `test_write_retry_after_is_parsed_without_sleep`, `test_write_errors_without_retry_after_never_sleep`, `test_write_redirect_is_not_followed` |
| #8 transport classification: not-sent errors once; every other failure (21 classes, plus body-read failures) `WriteOutcomeUnknown` with `method`, `resource_id` (None for create), `entry_id` None, `transport_error`, unchained | `test_write_not_sent_failures_raise_m1a_errors_once`, `test_write_other_transport_failures_are_outcome_unknown`, `test_write_failure_while_reading_the_response_is_outcome_unknown`, `test_outcome_unknown_is_not_caught_by_read_retry_handlers` |
| Decided: `resource_id` on entry write errors equals `entry_id` | `test_entry_outcome_unknown_resource_id_equals_entry_id`, `test_entry_update_unusable_resource_id_equals_entry_id`, `test_entry_create_unusable_resource_id_is_none` |
| Privacy (names, IDs, `modified`, category links, `name_override`, custom data, bodies, Location values) of models, results, resources and every error; no logs other than `httpx`/`httpcore`, no output, no warnings | `test_models_and_results_are_private`, `test_write_errors_are_private`, `test_confirmation_errors_are_private`, `test_writes_are_quiet_on_every_path`, `test_validation_messages_are_fixed_text` |
| Lifecycle and closure | `test_closed_client_sends_nothing`, `test_owned_context_closes_after_write_error`, `test_injected_client_cannot_change_origin_auth_query_or_redirects`, `test_write_success_closes_every_stream_and_updates_rate_limit` |

Case count: 1,427 new cases in 111 test functions.

No real network, credentials, sleeps or wall clock. No skips, xfails, hooks,
conftest, stubs or monkeypatching. Leak checks strip memory addresses (`0x...`)
before matching. The read fixtures, the null-field reads, the delete pre-read
texts and the created bodies were checked once against today's public #3 `get`
from a scratch venv outside the repository, and every "unusable" body was
confirmed to fail #3 parsing there.

## Observed red evidence

Run on 2026-12-07 with `scripts/validate.sh --python python3` (Python 3.11).
Build, `twine check`, Ruff and mypy on `src` passed; the acceptance step
reported:

```text
1427 failed, 13178 passed
```

The 13,178 passes are exactly the historical tests. The examples step did not
run because the acceptance step stopped the script. A direct
pytest run of the new file in the scratch venv gave `1427 failed`, every one an
`AttributeError` for the missing API: `client.categories` / `client.tags`
`create`, `update` and `delete`, `sdk.CategoryCreate`, `TagCreate`,
`CategoryUpdate`, `TagUpdate`, `errors.UnsupportedResourceError`, and
`resource_id` on the entry write errors. This proves the API is missing, not
that the assertions are right against a working implementation.

Static checks on tests: `ruff format --check --isolated tests` and
`ruff check --isolated --select E4,E7,E9,F tests` (Ruff from
`.github/ci-requirements.txt`).

## Interpretations asserted (QA/PM to confirm)

1. `UnsupportedResourceError` is raised unchained like the #8 errors
   (`__cause__` None, `__suppress_context__` True), from "no exception chaining".
2. The read-type refusal applies to tags as well as categories, and is lifted
   by a `type` change (a `system` read with `type="income"` is accepted).
3. A tag's read `category` and a read `name` are copied verbatim (#8), even
   when padded, containing commas or longer than 255 characters.
4. Raw `name_override` and `extra` go back whatever their JSON type
   (`false`, `0`, `""`, `[]`, a string), but a read `null` is omitted.
5. `deleted` false, 0 or null, and `meta_tag` false or null, allow an update.
6. Delete does not require `modified` or `name` in the pre-read, and a tag's
   type is not checked on delete.

## Contract gaps for QA/PM

Not asserted:

1. Read `type` missing or null, unchanged: refused, or sent without `type`?
   The same question for a category delete pre-read with no `type`.
2. Read `name` that is `""` or whitespace only: "lacks name" or copied verbatim?
3. Read tag `category` that is `""`.
4. `meta_tag` read as legacy `1`, or as a non-bool value.
5. Whether `UnsupportedResourceError` relates to `UnsupportedEntryError`.
6. Delete refusals beyond the two named ones (unknown keys, tombstone or
   deleted pre-read; the tombstone is Unspecified).
7. The delete docstring on linked effects: a QA/PM check, not tested.
8. TypeError versus ValueError where unnamed; error precedence (for example an
   invalid id together with an invalid confirmation).

## Limits

Python 3.14 was not run locally. No assertion has run against a working
implementation.
