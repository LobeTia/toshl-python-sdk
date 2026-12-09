# Issue #25 acceptance handoff

Branch: `qa/25-category-tag-writes`. Contract baseline: `17ddc48`
([issue-25.md](../docs/contracts/issue-25.md)), with M1a and issues #2–#8.
The user authorized Codex in place of Claude for separate test-author,
reviewer and implementation roles. This revision is test-author work only;
it changes this report and `test_category_tag_writes_acceptance.py`. Historical
tests, SDK code, configuration and contracts are unchanged by this author.

## Scope and depth

590 collected cases in 112 test functions, within the 600/150 budget.
The original 1,427-case suite at `6d75bd6` has been reconciled with the
Decided gaps. Category create is the representative method for full HTTP
status, transport exception, Retry-After, hostile Location, JSON body,
custom-tree and lifecycle depth. Other methods retain smoke cases plus
resource-specific bodies, refusals and results. Delete read retries and
path encoding use representative category coverage; both resources have
read-exhaustion and endpoint-specific refusal checks. Repeated grids and
assertions already covered by full-body tests or exact signatures were removed.

The harness records HTTPX mock requests and stream closure. It compares exact
JSON structure and numeric tokens, uses synthetic data and injected retry
sleep/clock/jitter, and makes no live requests. Scoped `time.sleep` observers
raise on forbidden waits for HTTP and uncertain-outcome failures on all six
write methods; they do not replace SDK behavior. No stubs, hooks, conftest,
skips or xfails were added.

## Requirement-to-test map

All names below are in `test_category_tag_writes_acceptance.py`.

| Requirement | Coverage |
| --- | --- |
| Six root exports, error inheritance, frozen models and results | `test_new_names_are_exported`, `test_*_exposes_and_freezes_fields`, `test_update_model_is_frozen`, `test_created_result_is_frozen` |
| Exact constructor/factory signatures, forbidden fields, no direct update construction, wrong models | `test_create_model_signature_is_keyword_only`, `test_from_signature`, `test_*_has_no_such_field`, `test_from_takes_no_other_change`, `test_update_model_cannot_be_constructed_directly`, `test_write_methods_reject_wrong_request_types_without_request`, `test_from_rejects_wrong_source_type` |
| Create bodies, omissions, empty custom, exact Decimal, UTF-8, auth and timeouts | `test_create_minimal_body_is_exact`, `test_category_create_full_body_is_exact`, `test_tag_create_full_body_is_exact`, `test_create_omits_unset_optional_fields`, `test_create_empty_custom_is_sent_as_empty_extra`, `test_create_custom_tree_is_written_verbatim`, `test_create_body_is_utf8_json_with_headers`, `test_create_respects_explicit_timeout` |
| Name/type/category validation and custom tree rejection before sending, copies and fixed messages | `test_create_validation_failure_sends_nothing`, `test_create_accepts_boundary_values`, `test_create_custom_outside_the_tree_raises_type_error`, `test_create_custom_cycles_and_non_finite_raise_value_error`, `test_create_deep_copies_custom`, `test_validation_messages_are_fixed_text` |
| Full update, raw fields, read-only exclusion, null omission, copies and verbatim fields | `test_update_sends_every_writable_field_read`, `test_update_of_a_constructed_model`, `test_update_round_trips_raw_values`, `test_update_never_sends_read_only_fields`, `test_update_omits_fields_read_as_null`, `test_update_omits_fields_missing_from_the_read`, `test_update_copies_read_values_verbatim`, `test_update_sends_modified_verbatim`, `test_update_deep_copies_read_values` |
| Changes, missing-name replacement, tag category clearing, invalid changes | `test_update_change_replaces_only_that_field`, `test_update_several_changes`, `test_tag_update_none_clears_category`, `test_tag_update_change_supplies_missing_category`, `test_update_change_supplies_missing_name`, `test_update_none_on_name_or_type_raises_value_error`, `test_update_invalid_change_raises_without_request` |
| Every update refusal, missing/null/nonstring type, type change cannot lift refusal, meta-tag allowlist | `test_from_refuses_unsupported_records`, `test_from_refuses_unsupported_reads`, `test_from_refusal_is_not_lifted_by_changes`, `test_update_type_change_does_not_lift_refusal`, `test_from_tag_refuses_meta_tag_whatever_the_changes`, `test_update_refuses_nonboolean_meta_tag`, `test_update_allows_false_meta_tag_values`, `test_from_accepts_each_allowed_extra_key`, `test_from_accepts_writable_read_types` |
| Paths, IDs, no queries, invalid string ID ValueError | `test_update_id_is_verbatim_and_one_path_segment`, `test_delete_id_is_one_path_segment`, `test_update_has_no_query_and_one_request`, `test_delete_rejects_invalid_ids_without_request`, `test_update_rejects_invalid_ids_without_request` |
| Create Location decoding and presence, empty/hostile/cross-resource Location, body fallback and mismatch, never following | `test_create_id_comes_from_location`, `test_create_body_is_parsed_as_model`, `test_create_without_location_takes_id_from_body`, `test_create_location_and_body_ids_match_after_decoding`, `test_create_hostile_location_*`, `test_create_location_and_body_mismatch_is_unusable`, `test_create_location_mismatch_is_not_percent_insensitive`, `test_create_never_follows_location` |
| Any 2xx, empty/whitespace, invalid bodies, update mismatched ID and matching ID with invalid fields | `test_create_any_2xx_is_success`, `test_create_whitespace_body_counts_as_empty`, `test_create_without_location_or_body_is_unusable`, `test_create_unusable_body_*`, `test_update_returns_parsed_model`, `test_update_empty_body_returns_none`, `test_update_whitespace_body_returns_none`, `test_update_unusable_body`, `test_update_response_with_another_id_is_unusable`, `test_update_matching_id_with_invalid_fields_is_unusable` |
| Delete confirmation exactly True and keyword-only | `test_delete_signature_requires_keyword_confirmation`, `test_delete_without_confirmation_raises_type_error`, `test_delete_confirmation_other_than_true_raises_value_error` |
| Delete fresh read, both type refusals, deleted true/1 refusal, meta allowlist, mismatch, retry/exhaustion, malformed read precedence | `test_delete_pre_reads_then_deletes`, `test_delete_refuses_system_categories_and_meta_tags`, `test_delete_proceeds_for_writable_records`, `test_delete_pre_read_with_another_id_sends_no_delete`, `test_delete_pre_read_retries_under_policy`, `test_delete_pre_read_exhaustion_sends_no_delete`, `test_delete_pre_read_failure_sends_no_delete`, `test_delete_read_transport_exhaustion_is_read_error`, `test_delete_malformed_read_type_is_decode_error` |
| HTTP mapping and details, rate limits, no redirects or retries, not-sent and uncertain outcome classification, body read failures | `test_write_http_errors_are_never_retried`, `test_write_retry_after_is_parsed_without_sleep`, `test_write_redirect_is_not_followed`, `test_write_not_sent_failures_raise_m1a_errors_once`, `test_write_other_transport_failures_are_outcome_unknown`, `test_write_failure_while_reading_the_response_is_outcome_unknown`, `test_each_write_preserves_uncertain_outcome_and_never_sleeps`, `test_each_write_http_failure_never_sleeps` |
| resource_id, entry_id compatibility, unchained errors | `assert_outcome_unknown`, `assert_update_unusable`, `unusable_create`, `test_entry_outcome_unknown_resource_id_equals_entry_id`, `test_entry_update_unusable_resource_id_equals_entry_id`, `test_entry_create_unusable_resource_id_is_none`, `assert_unchained` |
| Privacy, no logs/output/warnings, closure and lifecycle | `test_models_and_results_are_private`, `test_write_errors_are_private`, `test_confirmation_errors_are_private`, `test_writes_are_quiet_on_every_path`, `test_closed_client_sends_nothing`, `test_owned_context_closes_after_write_error`, `test_injected_client_cannot_change_origin_auth_query_or_redirects`, `test_write_success_closes_every_stream_and_updates_rate_limit` |

## QA/PM gap rulings incorporated

- Non-string IDs retain #3 TypeError; invalid string IDs raise ValueError.
- Unsupported types are refused even with a requested type change, for both resources.
- Update and delete share the meta-tag false/0/null/absent allowlist.
- Empty/whitespace read names and empty tag category are copied verbatim.
- Malformed known fields fail #3 parsing before write eligibility checks.
- `time.sleep` instrumentation is explicitly allowed to detect forbidden waits.
- Category/tag errors use `resource_id`, with `entry_id` None; entries retain both.

No unresolved contract question remains from this author's review. The
contract's Unspecified section is not asserted. Scope, linked-effects and
ServerError/409 docstrings remain QA/PM manual checks. Server behavior is
not tested. Non-empty successful delete bodies and tombstones remain unspecified.
The relationship of UnsupportedResourceError to UnsupportedEntryError and
delete handling of unknown extra fields are also unpromised and not asserted.

## Independent review dispositions

QA/PM accepted the review findings and requested this revision atop `17ddc48`.

- Invalid create fields, custom trees, cycles/non-finite values and update
  changes now assert failure in the constructor/factory itself, without a
  resource send call inside `pytest.raises`; no-request assertions remain.
- Empty `custom={}` now has an exact-wire test for both resources requiring
  `extra: {}`. The unused `SET_OPTIONAL` table was removed.
- Valid Location depth remains on category create; tags retain absolute
  prefix and relative percent-decoding smoke cases (11 total instead of 18).
- The existing assertion that UnsupportedResourceError is neither HTTPError
  nor ResponseDecodeError remains, now explicitly frozen in `17ddc48`.
- Success closure checks for all six write methods and representative HTTP
  error closure checks now run immediately after the operation, while the
  client context is still open. They also require at least one response stream.

No new contract gap was found.

## Observed validation

- Collection: `.venv/bin/python -m pytest --collect-only -q tests/test_category_tag_writes_acceptance.py`: **590 collected**.
- Prior direct red smoke at `71ba821`: `.venv/bin/python -m pytest -q --tb=short tests/test_category_tag_writes_acceptance.py -x`: **1 failed**, `AttributeError: module 'toshl_sdk' has no attribute 'CategoryCreate'`.
- Test formatting and lint: `.venv/bin/ruff format --isolated tests/test_category_tag_writes_acceptance.py` and `.venv/bin/ruff check --isolated --select E4,E7,E9,F tests/test_category_tag_writes_acceptance.py` passed.
- Prior full installed-wheel validation of tests at `71ba821` on 2026-12-08: `scripts/validate.sh --python .venv/bin/python` (Python 3.12.16) failed at the acceptance step: **595 failed, 13178 passed in 42.69s**. Build, package checks, source lint and types completed before this failure. Coverage and examples were not reached.

Current revision red run: `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q --tb=no -p pytest_socket --disable-socket tests/test_category_tag_writes_acceptance.py`
reported **590 failed in 0.62s** against the installed SDK on Python 3.12.16.
No SDK files changed, so the historical full suite was not repeated for this
review revision. The prior 13,178-pass evidence applies to `71ba821`, not a
new full-suite run. Ruff checks above were repeated successfully.

The red result demonstrates the missing API, not correctness against a working
implementation. Independent review and post-implementation validation remain
required. No Python 3.14 run is claimed.
