# Issue #3 acceptance handoff

Contract: the selected issue #3 section of AGENTS.md at baseline
`09dafedbc3e2b6afd3bad76eb9cf3c5f508b1c4b`, with the inherited M1a / issue #2
transport contracts. PR: https://github.com/LobeTia/toshl-python-sdk/pull/16.
Branch: `qa/3-resource-reads`. This handoff changes only this report and
`tests/test_resources_acceptance.py`; the 384 historical tests are unchanged.

## Requirement-to-test map

All parametrized resource cases use accounts, categories and tags; transport
cases marked `READS` exercise both list and get for all three resources.

| Requirement | Tests |
| --- | --- |
| Root exports, dataclasses, typed list/get, URL, GET, auth/version, defaults, one page despite Link | `test_public_model_exports`, `test_typed_defaults_wire_single_page` |
| All common/resource query arguments, literal values, duplicate/order preservation, lowercase booleans, empty sequences, omitted None, keyword-only list | `test_all_query_encoding`, `test_none_empty_and_keyword_only` |
| All documented status/type values, page zero and per_page boundaries | `test_allowed_filter_values`, encoding/default tests, invalid-query matrix |
| Wrong query scalar types (including bool-as-int), range errors, blank since, enum restrictions, sequence container/element types, blanks/commas, dependent tag minimum | `test_invalid_query_rejected_before_io`, `test_min_requires_nonempty_tags` |
| Invalid IDs fail locally; reserved characters, percent, Unicode, whitespace, slash, traversal-like text remain one literal segment | `test_invalid_id`, `test_id_is_one_literal_path_segment` |
| Optional null/missing fields, empty response ID, legacy deleted 0/1 normalization, unknown enums | `test_null_tombstones_and_unknown_enums`, default tests |
| Exact Decimal money/rates including integers, no currency conversion, exported Currency, optional currency fields | `test_money_currency_exact_and_safe`, `test_currency_missing_and_null_optional_fields` |
| Unknown fields including literal extra key, nested fractions as Decimal and integers as int, counts remain extra | `test_extras_recursive_precision_and_privacy` |
| Empty list, stable ordering, duplicate IDs, minimal tombstones | `test_list_order_duplicates_and_tombstones` |
| Malformed known fields, currency/code, bool/string/nonfinite money, deleted floats; bad element rejects whole list; no retry | `test_malformed_known_fields_fail_whole_response_without_retry` |
| Wrong root containers, malformed JSON, missing ID, null/scalar/invalid list elements | `test_invalid_shapes_json`, `test_wrong_container` |
| Only HTTP 200 success; inherited error mapping and explicit error attributes; nonretryable status handling | `test_status_errors_no_retry_and_rate_limit` |
| All retryable statuses, connection/timeouts, owned/injected clients, Retry-After/backoff, response closure | `test_retry_shared_transport` |
| Retry bound/budget, final error metadata, all timeout classes, transport_error and no exception cause | `test_retry_exhaustion_and_budget`, `test_transport_error_exhaustion_privacy` |
| Rate limit on successes/errors/retried attempts, malformed individual fields and clearing | `test_status_errors_no_retry_and_rate_limit`, `test_rate_limit_updates_at_retry_and_resets` |
| Injected base URL/auth/redirect defaults cannot override SDK boundary, default/explicit timeouts, injected ownership and closed SDK | `test_injected_auth_timeout_redirect_and_lifecycle` |
| Owned lifecycle including exceptional context exit and no requests after close | `test_owned_context_closes_after_error`, default tests |
| Model/resource/client/currency repr privacy; error and query/body privacy; no SDK logs | extras/money tests, `test_error_raw_body_and_query_privacy`, `test_decode_error_redacts_payload`, transport-error tests |

Tests compare parsed query values, not parameter ordering. Logging assertions
inspect SDK logger names after enabling debug capture; HTTPX logs and caller
hooks are not required to be suppressed. No live API calls, credentials, real
financial records, sleeps, alternate SDK definitions, import suppression, skips,
xfails, pytest hooks, or production monkeypatching are used. Synthetic HTTPX
transports bound every expected request. New exports are accessed through the
normally imported real `toshl_sdk` module at test execution time: this permits
collection and preserves ordinary failures when the API does not exist.

## Observed red evidence

Local interpreter: Python 3.12. Installed tools match `.github/ci-requirements.txt`:
build 1.6.1, mypy 2.4.1, packaging 26.4, pytest 9.2.0, pytest-socket 0.8.1,
ruff 0.17.6, twine 7.0.0. HTTPX resolved to 0.29.0 from the wheel's range.
The existing ignored `.venv/` was used; logs/build products are ignored in `dist/`.

Commands run from the repository root:

```sh
.venv/bin/python -m build --wheel
.venv/bin/python -m pip install --force-reinstall --no-deps dist/toshl_python_sdk-0.1.0-py3-none-any.whl
.venv/bin/python -m py_compile tests/test_resources_acceptance.py
.venv/bin/ruff check tests/test_resources_acceptance.py
.venv/bin/ruff format --check tests/test_resources_acceptance.py
.venv/bin/python -m pytest -c /dev/null --confcutdir=tests --disable-socket tests --tb=short -q
```

Wheel build and install succeeded. Import location was verified as
`.venv/lib/python3.12/site-packages/toshl_sdk/__init__.py`, not `src/`.
Syntax, Ruff check and formatting passed. Final full suite result:

```text
837 failed, 384 passed in 7.13s
```

Representative genuine baseline failures:

```text
AttributeError: 'ToshlClient' object has no attribute 'accounts'
AttributeError: 'ToshlClient' object has no attribute 'categories'
AttributeError: 'ToshlClient' object has no attribute 'tags'
AttributeError: module 'toshl_sdk' has no attribute 'Account'
```

All 1,221 tests collected and executed; there was no collection limitation.
All 837 new cases are red because issue #3 is absent. Consequently these red
results establish the missing API, not correctness of downstream assertions
against a working implementation. The unchanged historical 384 cases passed
in the same full invocation. The complete local output is `dist/issue3-red.log`.

## Limits and review work

Python 3.11 and 3.14 are CI endpoints; this author did not run them locally.
CI remains pinned to the prior acceptance baseline until QA/PM updates the pin;
a green draft run therefore does not prove issue #3 acceptance.

Runtime tests verify public types/dataclasses, not every static annotation.
Required scope documentation, shared internal transport architecture, and
absence of mutation of internal decoded input require source/documentation
review: a wire-only black-box caller cannot observe an internal parser's input
object identity. Byte payloads are immutable and their expected content is
checked through public outputs. No direct parser interface or constructor
semantics are invented for these checks.

The existing issue #2 suite retains the exhaustive shared retry arithmetic,
HTTP-date, malformed header, policy validation and packaging coverage; the new
suite verifies that each new operation participates in that transport behavior.
It does not reproduce the entire historical cross product. Automatic page
following, pagination metadata, token scope verification, writes, async, sync
checkpoints and closed response enums are intentionally outside issue #3.

QA/PM must review the contract/tests and freeze the pushed test commit before
starting the independent implementation author. The author stops after the
push and PR link; no ready/merge/watch action is part of this handoff.
