# Issue #27 acceptance handoff

Branch: `qa/27-budget-writes`, from `origin/main` at `2690be7`. Pre-release
mode: the test author drafted [issue-27.md](../docs/contracts/issue-27.md)
with these tests; QA/PM owns and may overrule it before freezing. This
commit adds the contract, its AGENTS.md index entry (delegated), this report
and `tests/test_budget_writes_acceptance.py`. No SDK code, stubs, conftest,
skips or xfails.

## Scope and depth

75 test functions, 438 collected cases, within the 150/600 budget.

Shared #8/#25 behavior gets one representative test each: HTTP status
mapping with error details, rate limits and no retry (create, 8 statuses);
503 once without sleep, not-sent classification, outcome-unknown
classification, closed client and success closure (each of the three
methods, smoke depth); redirect, injected client, privacy and quiet output
(one test each). Hostile Location gets 14 cases, not the #25 grid.

Depth goes to budget rules: recurrence spec shapes (25 valid, 46 invalid),
the `update` scope query, the currency-needs-`all` and limit-on-non-regular
rules, exact amount tokens, the six filters and their `!` wire names, the
full PUT body, including `order` and `recurrence` sent back as read, and the
budget-specific refusals.

## Requirement-to-test map

| Requirement | Tests |
| --- | --- |
| Exports, signatures, keyword-only, no direct update construction, frozen | `test_new_names_are_exported`, `test_request_model_signature_is_keyword_only`, `test_from_budget_signature`, `test_from_budget_takes_no_other_change`, `test_write_method_signatures`, `test_update_model_cannot_be_constructed_directly`, `test_request_models_are_frozen`, `test_create_optional_fields_default_to_none`, `test_write_methods_reject_wrong_request_types_without_request`, `test_from_budget_rejects_wrong_source_type` |
| Create body, Decimal tokens, filters and `!` names, omissions, copies | `test_create_minimal_body_is_exact`, `test_create_full_body_is_exact`, `test_create_amounts_are_exact_tokens`, `test_create_filter_wire_names_and_empty_filters`, `test_create_omits_unset_optional_fields`, `test_create_respects_explicit_timeout_and_sends_no_query`, `test_create_copies_filters_and_custom` |
| Create validation, type needs percent/delta, percent/delta sent as given | `test_create_validation_failure_sends_nothing`, `test_create_accepts_boundary_values`, `test_create_type_requires_its_amount`, `test_create_percent_and_delta_are_sent_as_given` |
| Recurrence spec | `test_recurrence_spec_is_sent_with_only_set_fields`, `test_recurrence_spec_validation_failure`, `test_recurrence_spec_requires_keyword_frequency`, `test_recurrence_end_before_start_is_value_error` |
| Update body: every writable field, read-only and diagnostic exclusion, nulls, `order`/`recurrence` as read, verbatim reads, copies | `test_update_sends_every_writable_field_read`, `test_update_never_sends_read_only_or_diagnostic_fields`, `test_update_omits_fields_read_as_null_or_missing`, `test_update_sends_order_and_recurrence_as_read`, `test_update_copies_read_values_verbatim`, `test_update_id_and_modified_are_verbatim`, `test_update_copies_read_values_when_built` |
| Scope: required, exact values, only query key, recurring or not | `test_update_sends_scope_as_the_only_query_key`, `test_update_without_scope_raises_type_error`, `test_update_invalid_scope_raises_value_error`, `test_injected_client_cannot_change_origin_auth_scope_or_redirects` |
| Currency change needs `all`; same code no change; limit only on regular | `test_currency_change_requires_scope_all`, `test_currency_change_with_scope_all_sends_only_the_new_code`, `test_same_currency_code_is_no_change`, `test_invalid_currency_change_raises`, `test_limit_change_on_non_regular_budget_raises`, `test_limit_change_on_regular_budget_is_sent`, `test_type_change_keeps_the_read_limit` |
| Changes, clearing, None on required, invalid changes | `test_update_change_replaces_only_that_field`, `test_update_none_clears_optional_field`, `test_update_none_on_required_field_raises_value_error`, `test_update_invalid_change_raises`, `test_update_change_supplies_missing_fields` |
| Refusals and allowed keys | `test_from_budget_refuses_unsupported_records`, `test_refusals_are_not_lifted_by_changes`, `test_from_budget_accepts_allowed_extra_keys`, `test_from_budget_accepts_allowed_recurrence_keys`, `test_from_budget_accepts_each_writable_type` |
| Responses: update parsed/empty/unusable; create Location, body, hostile, unusable | `test_update_returns_parsed_budget`, `test_update_empty_body_returns_none`, `test_update_unusable_body`, `test_create_id_comes_from_location`, `test_create_body_is_parsed_as_budget`, `test_create_hostile_location_is_unusable`, `test_create_unusable_responses` |
| Delete: one DELETE, no pre-read, path, confirmation, IDs | `test_delete_sends_one_delete_and_nothing_else`, `test_delete_id_is_one_path_segment`, `test_delete_without_confirmation_raises_type_error`, `test_delete_confirmation_other_than_true_raises_value_error`, `test_invalid_ids_send_nothing` |
| Shared errors, 403, transport, redirect | `test_create_http_errors_are_never_retried`, `test_each_write_http_failure_is_sent_once_without_sleep`, `test_not_sent_failures_raise_m1a_errors_once`, `test_other_transport_failures_are_outcome_unknown`, `test_write_redirect_is_not_followed` |
| Privacy, quiet, lifecycle | `test_models_and_results_are_private`, `test_write_errors_are_private`, `test_validation_messages_are_fixed_text`, `test_closed_client_sends_nothing`, `test_write_success_closes_every_stream_and_updates_rate_limit` |

## Gaps found and how they were decided

All are written into the contract's "Decided gaps" or "Unspecified" sections.

- Server default `update=all`: not relied on; `scope` is required and always sent, even for non-recurring budgets.
- Delete has no documented scope or iteration semantics: one DELETE with the #25 `confirm_linked_effects` flag. There is no pre-read, because no documented property makes a budget delete locally refusable.
- `order` and `recurrence` are read/write on the fields page but absent from the update page. Because an omitted field is unset, update sends both back as read. Callers cannot change them (no keyword).
- Currency code change: the fields page allows it only for all iterations or a non-repeating budget. The SDK requires `scope="all"` for any code change, recurring or not, rather than guessing what counts as repeating.
- `limit` is read-only unless the type is `regular`: a `limit` change on a non-regular result raises ValueError. On create, `limit` stays required for every type, as the docs say.
- `percent`/`delta` required by type: enforced locally on create (ValueError); on update a missing one after changes is an UnsupportedResourceError, following #8's "lacks a required field after the changes".
- Recurrence: `frequency` required; `byday`, `bymonthday` and `bysetpos` are restricted to the documented single-value shapes and the three last-day sets with `bysetpos="-1"`.
- Name limit: 255 (create/update pages) rather than 300 (fields page); read names are sent verbatim.
- `problem` and `median` stay in `Budget.extra`, are allowed on update and are never sent; other unknown keys refuse.

## Red run

Against `origin/main` (`2690be7`) installed into a scratch Python 3.14 venv
with pytest 9.2.0: `438 failed`. Every failure is an AttributeError on a
missing name: `BudgetCreate` 101, `BudgetRecurrenceSpec` 75, `BudgetUpdate`
71, `client.budgets.update` 104, `create` 57, `delete` 30. No other error
type. The existing suite in the same venv: 13,767 passed, 1 failed
(`test_fresh_isolated_import_has_no_network_or_output`, because pytest-socket
was not installed in the scratch venv; unrelated). validate.sh was not run.
