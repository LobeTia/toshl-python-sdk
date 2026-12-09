# Issue #32 acceptance handoff

Branch: `qa/32-public-type-completeness`.
Production baseline: `f92c343`; contract clarifications: `54c4082` and `acdfe20`.
Changed paths: `tests/test_public_typing_acceptance.py` and this report only.
Historical tests, SDK source, packaging and CI files are unchanged by this role.

## Cases and coverage

Three test functions / three collected cases, no parametrization:

- `test_existing_public_exports_remain_available`: retains all 32 existing package-root exports and all 18 public exception classes. Uses public imports and `__all__`, without naming implementation modules or resource classes. Additional exports are not prohibited by this check.
- `test_installed_wheel_has_complete_public_types`: checks wheel metadata, rejects editable installation and verifies that the imported package and checker's resolved package root agree with the installed distribution. Requires basedpyright 1.40.2, a nonzero known-symbol count, zero ambiguous and unknown exported symbols, exact score 1, and a successful exit. Runs `--verifytypes toshl_sdk --ignoreexternal`, targeting Python 3.11. Both the launcher and `--pythonpath` use `sys.executable`; the interpreter's bin directory leads PATH. The checker runs in an OS temporary directory, independent of the checkout and its configuration. No baseline, substitute SDK, stub, or diagnostic suppression is supplied.
- `test_downstream_resource_access_preserves_concrete_types`: checks an unexecuted consumer file in a separate OS temporary directory with an explicit strict configuration, `reportAny` and `reportExplicitAny` errors. `typing.assert_type` checks exact model types through all nine resource accessors; representative list, page, iterator and sync generic types; create/update/delete results for entries, categories and tags; Decimal/date/opaque-string/extra model fields; and rate-limit/error attributes. Ordinary assignability alone could accept Any; exact assertions and explicit Any diagnostics prevent that escape on the sampled surface. No private class names/layouts are asserted and no SDK methods execute.

The completeness test covers the public annotation surface as defined by the pinned checker. The consumer smoke guards against replacing concrete resource types with Any, object or a less-specific interface on the sampled operations. Historical runtime tests continue to own behavior, signatures, transport, privacy and coverage. This issue does not duplicate their grids or add runtime branch coverage. The 150-function/600-case budget is respected.

## Actual red evidence

Built the original SDK with Python 3.12.16 into a wheel and installed it non-editably into the dedicated ignored `.venv/issue32-author` environment. Installed tools from `.github/ci-requirements.txt`. Ran:

```sh
.venv/issue32-author/bin/python -m build --wheel --outdir .venv/issue32-author/dist
.venv/issue32-author/bin/python -m pip install .venv/issue32-author/dist/*.whl
env PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/issue32-author/bin/python -I -m pytest -q -p pytest_socket --disable-socket -c /dev/null tests/test_public_typing_acceptance.py
```

Observed: **1 failed, 2 passed**. Failure:

```text
FAILED tests/test_public_typing_acceptance.py::test_installed_wheel_has_complete_public_types
AssertionError: {'withKnownType': 54, 'withAmbiguousType': 14, 'withUnknownType': 0}
assert 14 == 0
```

A separate invocation of the identical checker command from an OS temporary directory confirmed exit 1, completeness score `0.7941176470588235` (79.4%), and package root ending in `.venv/issue32-author/lib/python3.12/site-packages/toshl_sdk`. This is a real incomplete-wheel failure, not failure to locate the package. Public ambiguities include `ToshlClient`, `HTTPError.fields`, both write error `resource_id` attributes and the affected exception classes. The consumer smoke and export retention test both pass against that wheel, as expected: they prevent regression while the completeness case drives explicit annotations.

Ruff check and formatting passed for the new test file. No whole-suite passing claim is made; QA/PM owns final `scripts/validate.sh` verification after implementation. No production code, stubs or throwaway implementations were written, and no mutations or API calls occur in the consumer smoke.

## Gaps, rulings and limitations

- Tool discovery: `--pythonpath` alone in basedpyright 1.40.2's verifytypes path did not find the installed package. The test puts the test interpreter's bin directory first on PATH and verifies its resolved package root. QA/PM froze this in `54c4082`.
- External completeness: the initial unscoped run reported 60.3% with external stdlib incompleteness propagating into SDK types. QA/PM explicitly requires `--ignoreexternal` in `54c4082`; the test asserts that flag's JSON state is true. SDK-owned ambiguity still produces the real red result above. The downstream smoke checks concrete SDK types independently.
- Reviewer blocker resolved under QA/PM ruling `acdfe20`: the consumer now asserts `HTTPError.fields` is exactly `list[dict[str, object]]` and checks both `resource_id` and compatibility `entry_id` on each write error as `str | None`. Completeness alone would accept a complete but incorrect annotation on these repair targets. This extends the existing smoke case without new test functions. Targeted installed-original-wheel rerun remains **1 failed, 2 passed**; Ruff check and formatting pass.
- No remaining contract gaps were identified. Annotation placement and exact diagnostic wording/order remain unspecified and unasserted.
- Bans on arbitrary SDK suppression, replacement stubs, hidden symbols or unrelated runtime changes also need QA/PM diff review; finite consumer smoke checks cannot prove the absence of every possible workaround. Python 3.11–3.14 compatibility remains subject to existing validation/matrix checks. This author observed Python 3.12.16 only.
