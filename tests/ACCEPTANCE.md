# M1a acceptance handoff

Author role: independent test author. Branch: `test/m1a-profile-acceptance`.
Only `tests/**` is changed. The commit containing this report is the proposed
frozen baseline; QA/PM supplies the exact accepted SHA to CI.

## Contract and scope

`AGENT.md` selects M1a and overrides the broader future milestone plan. These
are black-box public API tests, with synthetic records and HTTPX mock transports.
No SDK stubs, implementation, import fallback, skip, xfail, test plugin, or
project pytest configuration is supplied. Retry behavior is expressly one
request per call. Runtime tests never locate source files in the checkout.

Toshl's documented error envelope uses `id`, `description`, and optional
`fields: [{field, error}]`, independently confirmed at
<https://developer.toshl.com/docs/errors/> on 2026-12-07 and confirmed by QA/PM.
The SDK's public attribute is `error_id`. Field entries may be mappings or
objects exposing the documented fields; tests do not prescribe internal models.
`NaN` and infinities are invalid JSON numbers, so successful bodies containing
them must raise the contracted `ResponseDecodeError`.

## Requirement mapping

All functions below are in `test_profile_acceptance.py`. There are **20 test
functions and 113 planned parameter-expanded cases**, counted by static AST
inspection of parameter fixtures. This is not a successful pytest collection.

| Requirement | Test function(s), without `test_` prefix | Cases |
| --- | --- | ---: |
| Installed distribution name, Python floor/current supported endpoints, HTTPX range, installed wheel typing marker | installed_distribution | 1 |
| Lazy construction, GET origin/path, exact Basic auth and Accept/version, empty body, default phase timeouts, reusable request behavior, client repr | request_contract_and_no_eager_network | 1 |
| None/default, numeric and per-phase timeout overrides for owned and injected clients | timeout_overrides | 6 |
| Injected origin/auth/header defaults cannot override endpoint contract | injected_client_cannot_override_origin_auth_or_version | 1 |
| Nonblank token preserved verbatim | nonblank_token_is_not_trimmed | 1 |
| Missing, null, empty, whitespace token; mutually exclusive inputs; no request | invalid_token_fails_before_network; missing_token_and_mutually_exclusive_inputs | 5 |
| Public Profile, all known fields, opaque ID/modification, nested unknown keys, collision with `extra`, exact high precision/exponent Decimal values, safe repr | profile_all_fields_nested_extras_and_exact_decimals | 1 |
| Missing and null optionals, empty extras | optional_fields_and_empty_extras | 2 |
| Malformed JSON, wrong top-level shape, missing/wrong ID, every optional field with number/bool/array/object | invalid_success_profiles | 29 |
| Only 200 succeeds, even when other 2xx bodies contain a valid profile | only_200_is_profile_success | 5 |
| Every specified HTTP subclass, superclass relationships, generic statuses, JSON/non-JSON failure, explicit fields inspection, safe str/repr/logs, no retry including Retry-After | status_mapping_no_retry_and_safe_errors | 28 |
| Missing/unavailable error ID and fields | unavailable_error_details | 5 |
| Redirects never followed, including injected follow_redirects=True and foreign Location with private query | redirects_never_followed | 10 |
| Connection failure and all four timeout phases wrapped, no retry, safe exception/log rendering, owned transport cleanup | transport_failures_are_wrapped_without_retries_or_leaks | 5 |
| Context cleanup on success/error; injected client remains usable; repeated close; no request after close | context_ownership_even_when_get_raises | 4 |
| Close before use, idempotency, owned/injected ownership | close_before_first_request_is_idempotent | 2 |
| No SDK logs by default, even with DEBUG capture | no_sdk_logs_by_default | 1 |
| Fresh installed-package import with sockets disabled and isolated Python path | fresh_isolated_import_has_no_network_or_output | 1 |
| Non-finite JSON rejection and private malformed/invalid profile body redaction | invalid_json_and_private_decode_failures | 5 |

## Commands and observed red evidence

Local tooling lives solely in ignored `.venv/` under this project. Environment:
Python 3.12.16, pytest 9.2.0, pytest-socket 0.8.1, HTTPX 0.29.0, packaging 26.4.

Setup used:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install pytest pytest-socket httpx packaging ruff
```

Exact acceptance invocation from the repository directory:

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest \
  -p pytest_socket -c /dev/null --confcutdir="$PWD/tests" \
  --disable-socket "$PWD/tests"
```

Observed exit **2**, with:

```text
collected 0 items / 1 error
ERROR collecting test_profile_acceptance.py
from toshl_sdk import Profile, ToshlClient, errors
E   ModuleNotFoundError: No module named 'toshl_sdk'
Interrupted: 1 error during collection
1 error in 0.09s
```

This is the intended missing-implementation failure: no `pyproject.toml` or SDK
exists yet. No test body has run and no wheel installation or successful
collection is claimed. An initial local command omitted CI's
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, causing duplicate pytest-socket registration
(exit 3). The command above corrects that invocation error and matches CI's
autoload policy; it is not an SDK failure or a hidden test change.

Independent checks, without supplying any fake SDK:

```sh
.venv/bin/python -m compileall -q tests
.venv/bin/ruff check --isolated --select E4,E7,E9,F tests
.venv/bin/ruff format --check --isolated tests
```

Compilation and selected syntax/undefined-name lint pass. Formatting passes.
AST inspection separately evaluates only the literal parameter fixture values,
checks parameter dimensions, and counts 113 cases across 20 functions. It does
not import the test module, suppress imports, or pretend to execute pytest.
Full Ruff style rules also suggest merging nested context statements (`SIM117`);
these are style suggestions, not syntax or collection defects. CI lints source,
not acceptance tests.

For implementation validation, build/install the wheel first, export this
approved `tests/` tree into an independent directory, change working directory
outside the checkout, and run the same pytest command with absolute test paths
and that environment's Python. CI already does this with its pinned test commit.
The fresh-import case adds `python -I` and explicitly disables sockets in the
child interpreter; it does not inherit cwd/PYTHONPATH as an import source.

## Limits and review responsibilities

- Missing implementation prevents full collection and execution. Static checks
  cannot establish that all assertions will execute successfully on an SDK.
- Installed metadata and `py.typed` are checked; source layout, Hatchling backend,
  sdist marker, build validity, and downstream source typing are build/review/CI
  responsibilities. Runtime tests do not read a possibly unrelated checkout.
- Python 3.11 and 3.14 are CI endpoints; the local red evidence uses 3.12 only.
- `user:r` is an API permission requirement, not a header or local token property.
  No synthetic test can verify a real token's grant. No live call is made.
- Client ownership is observed through injected clients and owned mock transport
  closure. Tests deliberately do not inspect private HTTPX client attributes.
- Privacy covers default str/repr and captured logs, not explicit error detail
  inspection or caller-owned HTTPX event hooks. Full traceback cause chains are
  outside the stated rendering contract.
- Tests can establish examples and invariants, not prove the absence of all
  unsafe behavior. QA/PM must review implementation and packaging independently.

After commit/push handoff this author freezes the branch and does not interact
with the implementation author. No PR or merge is performed by this role.
