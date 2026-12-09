# Issue #28 acceptance handoff

Branch: `qa/28-repeat-transfer-writes`, from `origin/main` at `369e516`. Pre-release mode: the test
author drafted [issue-28.md](../docs/contracts/issue-28.md) and its AGENTS.md index entry (delegated
by QA/PM) together with `tests/test_repeat_transfer_writes_acceptance.py` and this report. No SDK
code, stubs, conftest, skips or xfails.

## Scope and depth

201 collected cases in 37 test functions, within the 600/150 budget. Shared #8 behavior gets one
representative test per write: a 409 and a ReadTimeout on a scoped repeating update (one PUT, no
sleep, `WriteOutcomeUnknown` with method and entry id), and a 503 on a scoped repeating delete. The
rest targets #28 rules. Helpers come from `tests/_support.py`; `Wire`, `make` and builders are
local because they read this file's token and secret.

## Requirement-to-test map

| Requirement | Tests |
| --- | --- |
| Exports; `EntryCreate.repeat`/`transaction`; `RepeatRule`, `TransferCompanion`, `update` and `delete` signatures; frozen models; no scope on create, no `delete_after_*` on delete, scope keyword-only | `test_new_names_are_exported`, `test_signatures`, `test_rule_models_are_frozen`, `test_write_methods_take_no_other_repeat_arguments` |
| Create bodies: repeat required and optional fields, transfer companion with exact rate tokens, both together, no query | `test_create_repeating_minimal_body_is_exact`, `test_create_repeating_optional_fields`, `test_create_transfer_body_is_exact`, `test_create_repeating_transfer_sends_both` |
| Rule validation and boundaries (frequency set, interval 1..127, count >= 1, dates not datetimes, nonblank strs, code regex, rate > 0 finite, bool `fixed`) | `test_repeat_rule_validation`, `test_repeat_rule_accepts_boundaries`, `test_transfer_companion_validation` |
| Invalid combinations: end with count, end before start, companion account equal to the entry account; wrong rule types | `test_invalid_combinations_raise_value_error`, `test_create_wrong_rule_types_raise_type_error` |
| Update: explicit scope sent as `update=<scope>`, each value; parsed response | `test_update_repeating_sends_explicit_scope`, `test_update_repeating_returns_parsed_entry`, `test_update_repeating_transfer_sends_both_and_the_scope` |
| Update: missing scope on a repeat refused, nothing sent (read, read transfer, constructed); scope on a plain or transfer entry refused; invalid scope values | `test_update_repeating_without_scope_sends_nothing`, `test_update_scope_on_non_repeating_entry_sends_nothing`, `test_update_invalid_scope_sends_nothing` |
| `delete_after_date` / `delete_after_count`: sent with the scope; validation and mutual exclusion; need a repeat and a scope | `test_update_sends_delete_after_with_scope`, `test_update_invalid_delete_after_sends_nothing`, `test_delete_after_needs_a_repeat_and_a_scope` |
| Update body: every writable repeat field back, template fields never; documented repeat extras accepted | `test_update_sends_every_writable_repeat_field_back`, `test_update_accepts_each_documented_repeat_extra` |
| Transfer update: companion copied verbatim (amount, currency extras, no `main_rate`), no confirmation, no query, unchanged by entry changes | `test_update_transfer_copies_companion_without_confirmation`, `test_update_transfer_changes_leave_companion_verbatim`, `test_update_transfer_minimal_companion` |
| Refusals kept or added | `test_from_entry_refuses_incomplete_or_unknown_rules`, `test_from_entry_keeps_the_8_refusals_for_repeats_and_transfers` |
| Delete: `delete=<scope>` on the DELETE only; refusals after the pre-read (no scope, scope on plain or transfer, unconfirmed transfer, repeating transfer missing either); proceeds with the required arguments; scope and flag validated before the pre-read | `test_delete_repeating_sends_explicit_scope`, `test_delete_refusals_send_only_the_pre_read`, `test_delete_proceeds_with_the_required_arguments`, `test_delete_invalid_scope_sends_nothing`, `test_delete_confirmation_must_be_a_bool` |
| Shared #8 rules (representative) | `test_repeating_update_errors_follow_8_once_without_sleep`, `test_repeating_delete_error_is_sent_once_without_sleep` |
| Privacy and quiet | `test_rules_and_scopes_are_private`, plus `assert_quiet` in the refusal tests |

Docstrings (the quoted update, delete and companion effects) are QA/PM manual checks.

## Gaps found and how the contract decides them

- Where the scope goes: a keyword on `update` and `delete`, not on `from_entry`, so the #8 `from_entry` signature and its frozen tests stay.
- Scope missing or misplaced: `UnsupportedEntryError` in both methods (delete can only know after the pre-read); invalid values TypeError/ValueError before any request.
- Create takes no scope: the create page lists no query parameters and there is no series yet.
- `delete_after_*` are on the update page only; offered on update only, at most one, needing a repeat and a scope. Count at least 1, since 0 would delete the whole tail.
- Changing a rule or companion on update is out of scope; the read values go back verbatim.
- Repeat fields sent on update: the update page's list plus the read/write fields from the fields page, so nothing is unset by omission; `template*` never.
- `interval` maximum 127 (request pages) over 255 (fields page).
- Rule strings (`byday`, ...) are not parsed.
- `end` before `start` and a companion on the same account are refused locally; the docs are silent.
- Transfer delete needs `confirm_linked_effects=True` because its companion effect is undocumented; transfer update does not, because it is documented.
- A read repeat missing `start`, `frequency` or `interval`, or a transfer missing `account` or `currency.code`, is still refused: the update page requires them whenever the object is sent.
- Unknown keys inside `repeat` or `transaction` block updates, as #8 does for entries.

## Change to a frozen test

`tests/test_entry_writes_acceptance.py::test_entry_create_signature_is_keyword_only`: the expected
parameter set gains `repeat` and `transaction`, both keyword-only with default None. Required by
the contract's extension of `EntryCreate`. No other assertion changed.

These #8 tests still pass unchanged but now hold for a different reason, and QA/PM may want to
reword them: `test_entry_create_has_no_such_field[repeat|transaction]` (a str value is a wrong
type, still TypeError); `test_from_entry_refuses_unsupported_entries` and
`test_from_entry_refuses_unsupported_reads` repeat/transaction cases (each fixture lacks a
required rule field); `test_delete_refuses_repeats_and_transfers` (no scope or no confirmation).

## Red run

Against `origin/main` (`369e516`), the wheel installed into a scratch venv, tests run from a copy
outside the checkout:

- `test_repeat_transfer_writes_acceptance.py`: 171 failed, 30 passed of 201. Failures:
  `AttributeError: module 'toshl_sdk' has no attribute 'RepeatRule'` / `'TransferCompanion'`,
  `TypeError: _Entries.update() got an unexpected keyword argument 'scope'` (and `delete()` with
  `scope` or `confirm_linked_effects`), and `UnsupportedEntryError: Repeats and transfers are not
  supported.` from `from_entry` and `delete`.
- The 30 passing cases are refusal and argument-error guards that the current blanket refusal or
  missing keywords already satisfy; they are paired with positive tests that fail today.
- Whole suite: 172 failed, 14,066 passed; the extra failure is the edited #8 signature test.

## Not run

`scripts/validate.sh` (expected to fail until implementation). No live calls: live tests need
separately authorized disposable records.
