# Issue #26 acceptance handoff

Branch: `qa/26-account-writes`, from `origin/main` at `2690be7`. Pre-release mode: the test author drafted
[issue-26.md](../docs/contracts/issue-26.md) and its AGENTS.md index entry (delegated by QA/PM)
together with `tests/test_account_writes_acceptance.py` and this report. No SDK code, stubs,
conftest, skips or xfails. Historical tests are unchanged.

## Scope and depth

257 collected cases in 72 test functions, within the 600/150 budget. Shared #8 behavior has one
representative test per concern: HTTP error mapping with Retry-After, rate limit, no retry and no
sleep (`time.sleep` patched to fail) on each of the three methods; WriteOutcomeUnknown on each
method (it carries the new account `resource_id`); one not-sent ConnectError; closed client; one
combined privacy and quiet test. Everything else targets account rules. Helpers come from
`tests/_support.py`; the `Wire` recorder and builders are local because they read this file's
token and secret.

## Requirement-to-test map

| Requirement | Tests |
| --- | --- |
| Exports, signatures, frozen models, no extra fields, no direct update construction, wrong types | `test_new_names_are_exported`, `test_create_model_signature_is_keyword_only`, `test_create_model_rejects_positional_and_missing_arguments`, `test_create_model_has_no_such_field`, `test_create_model_exposes_and_freezes_fields`, `test_update_model_cannot_be_constructed_directly`, `test_from_account_signature`, `test_from_account_takes_no_other_change`, `test_from_account_rejects_wrong_source_type`, `test_update_model_is_frozen`, `test_write_methods_reject_wrong_request_types_without_request`, `test_created_result_is_frozen` |
| Create body: required name and currency code, optionals only when set, exact initial_balance tokens, the seven writable types, custom deep copy | `test_create_minimal_body_is_exact`, `test_create_full_body_is_exact`, `test_create_initial_balance_is_an_exact_token`, `test_create_accepts_each_writable_type`, `test_create_omits_unset_optional_fields`, `test_create_accepts_boundary_values`, `test_create_deep_copies_custom` |
| Create validation (name, currency regex, type list, balance bounds, bool, float, non-finite, parent, custom) | `test_create_validation_failure_raises_at_construction`, `test_create_currency_object_is_rejected` |
| Create responses: Location on /accounts, any 2xx, body parsed as Account with exact balance, body fallback, hostile and cross-resource Location, mismatch, unusable body | `test_create_id_comes_from_location`, `test_create_any_2xx_is_success`, `test_create_body_is_parsed_as_account`, `test_create_without_location_takes_id_from_body`, `test_create_hostile_location_is_unusable`, `test_create_location_and_body_mismatch_is_unusable`, `test_create_unusable_body_is_unusable`, `test_create_without_location_or_body_is_unusable` |
| Free-plan limit: 403 is PermissionDeniedError, one request | `test_create_over_the_free_account_limit_is_permission_denied` |
| Update sends every writable field read (limit, order, count, goal, connection, settle, billing, extra, currency rate, fixed and extra keys) | `test_update_sends_every_writable_field_read`, `test_update_of_a_minimal_read`, `test_update_omits_fields_read_as_null`, `test_update_omits_fields_missing_from_the_read`, `test_update_copies_read_values_verbatim`, `test_update_deep_copies_read_values` |
| Read-only exclusion: balance, status, deleted, review, recalculated, medians, avg, main_rate, connection logo | `test_update_never_sends_read_only_fields`, `test_update_never_sends_status_and_does_not_refuse_it` |
| Verbatim id and modified, one path segment, no query | `test_update_sends_modified_verbatim`, `test_update_id_is_verbatim_and_one_path_segment`, `test_update_has_no_query_and_one_request`, `test_update_rejects_invalid_ids_without_request` |
| Changes: replace one field, currency rule, clearing type or parent, None on required or initial_balance, invalid changes, supplying a missing field | `test_update_change_replaces_only_that_field`, `test_update_currency_change_sends_only_the_code`, `test_update_same_currency_keeps_rate_fixed_and_extra`, `test_update_none_clears_type_or_parent`, `test_update_none_on_required_or_initial_balance_raises_value_error`, `test_update_invalid_change_raises_at_construction`, `test_update_change_supplies_a_missing_required_field` |
| Refusals: deleted (true, legacy 1), modified, name, currency, unknown extra keys; not lifted by changes; allowlist accepted | `test_from_account_refuses_unsupported_accounts`, `test_from_account_refuses_a_legacy_deleted_read`, `test_from_account_refusal_is_not_lifted_by_changes`, `test_from_account_accepts_each_allowed_extra_key` |
| Update responses: parsed Account, empty body, unusable body with `resource_id` | `test_update_returns_the_parsed_account`, `test_update_empty_body_returns_none`, `test_update_unusable_body_carries_the_account_id` |
| Delete confirmation exactly True, keyword-only; invalid IDs | `test_delete_signature_requires_keyword_confirmation`, `test_delete_confirmation_other_than_true_raises_value_error`, `test_delete_rejects_invalid_ids_without_request` |
| Delete pre-read: proceeds for inactive, archived, unrecalculated accounts; refuses tombstones; id mismatch; retries; read failures; path safety | `test_delete_pre_reads_then_deletes`, `test_delete_proceeds_for_live_accounts`, `test_delete_refuses_a_deleted_pre_read`, `test_delete_pre_read_with_another_id_sends_no_delete`, `test_delete_pre_read_retries_under_policy`, `test_delete_pre_read_failure_sends_no_delete`, `test_delete_id_is_one_path_segment` |
| Last-account refusal passes through once, never retried | `test_delete_server_refusal_of_last_account_passes_through` |
| Shared #8 rules (representative) | `test_write_http_error_is_mapped_once_without_sleep`, `test_write_uncertain_outcome_carries_the_account_id`, `test_write_not_sent_failure_is_the_m1a_error_once`, `test_closed_client_sends_nothing`, `test_models_results_and_errors_are_private_and_quiet` |

Docstrings (scope, the documented delete effects, the undocumented rest) are QA/PM manual checks.

## Gaps found and how the contract decides them

1. Status changes: the fields page marks `status` read-only and the docs list no endpoint that changes it (move, reorder and merge only). Decided: no status change, `status` never sent, inactive and archived accounts not refused.
2. Writable fields missing from the request pages (`limit`, `order`, `count`, `connection`, `settle`, `billing`): the overview says omission unsets. Decided: copied back verbatim, never changeable. `avg` is excluded because all its subfields are read-only.
3. `currency.main_rate` is optional on the update page but read-only on the fields page. Decided: never sent, as #8.
4. Type list: create and update allow seven values, the fields page lists nine. Decided: changes validated against the seven; read values copied verbatim.
5. `initial_balance=None`: the docs default an omitted value to 0. Decided: ValueError, so clearing never zeroes a balance silently.
6. Delete linked effects: entries move to the default account; the default moves to the highest-balance account; the last account cannot be deleted. Transfers, budgets, child accounts and bank links are undocumented. Decided: the #25 `confirm_linked_effects=True` gate, pre-read refusing tombstones only, no local last-account check, server refusal mapped per M1a.
7. Currency and `initial_balance` changes: effect on balances and entries is undocumented. Decided: passed through without confirmation, because `currency` is a documented required update field; listed as Unspecified.
8. Balance staleness: `recalculated` false means pull again. Decided: the SDK passes the balance through, keeps `recalculated` in `extra` and never recomputes.
9. Name limit 255 (request pages) versus 100 (fields page): 255, as #25.
10. Non-object `connection`: sent as read, without `logo` removal.

## Red run

Environment: Python 3.14 venv outside the repo with `.github/ci-requirements.txt` and httpx 0.29.0, SDK imported from `src/` at `2690be7`.

`PYTHONPATH=src PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q -p pytest_socket --disable-socket --tb=line tests/test_account_writes_acceptance.py`

Observed: **257 failed in 0.23s**. Every failure is an AttributeError for the missing API:

- 74 `'_Accounts' object has no attribute 'update'`
- 65 `module 'toshl_sdk' has no attribute 'AccountCreate'`
- 43 `module 'toshl_sdk' has no attribute 'AccountUpdate'`
- 41 `'_Accounts' object has no attribute 'delete'`
- 34 `'_Accounts' object has no attribute 'create'`

Collection succeeds (257 cases). `ruff format --isolated` and `ruff check --isolated --select E4,E7,E9,F` pass on the new file. scripts/validate.sh was not run; the red result shows that the API is missing, not that the tests are correct against a working implementation.
