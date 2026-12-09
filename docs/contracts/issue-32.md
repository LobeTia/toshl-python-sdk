# Issue #32: public type completeness

Part of #31. Add a public typing quality gate without changing SDK behavior or its public API. All previous contracts remain in force.

## Deliverable

- Pin `basedpyright==1.40.2` in `.github/ci-requirements.txt` as validation tooling only, not a runtime dependency.
- QA/PM adds an installed-wheel `basedpyright --verifytypes toshl_sdk --ignoreexternal` step to `scripts/validate.sh`, outside the source checkout, using the validation environment's Python and targeting Python 3.11. It must fail on incomplete SDK types; the required completeness score is 100%.
- Do not use baseline files, diagnostic suppression of SDK defects, `Any`, renamed/hidden public symbols, removed exports, or replacement stubs to achieve the score.
- The implementation author adds accurate explicit annotations to ambiguous public symbols. Preserve signatures, values, runtime behavior, exports, resource methods, and supported Python 3.11–3.14 compatibility. This issue does not add resource features or alter HTTPX.
- Keep existing lint, mypy, test, coverage and example gates. Validation remains silent on success and prints the failing step on failure.

## Acceptance and roles

- A separate test author adds only `tests/test_public_typing_acceptance.py` and `tests/ACCEPTANCE-32.md`.
- Verify the installed package's completeness is exactly 100%, with no unknown or ambiguous public types. Use the pinned checker with the current test interpreter, from a temporary directory outside the checkout; do not rely on an editable source import or project configuration.
- Include a small downstream typing smoke check that exercises resource access and representative existing return types. It must catch loss of concrete public typing, without asserting private module layouts or duplicating existing runtime behavior tests.
- Tests must retain the existing public exports and must not substitute fake SDK implementations or accept `Any` as a workaround. Existing historical tests remain unchanged.
- Demonstrate a red result against the current SDK before implementation. Review and freeze the tests before the separate implementation author starts. QA/PM owns CI changes and final verification; the implementer may edit `src/` only for this issue.
- The user has authorized separate Codex agents for the test-author, read-only reviewer and implementation roles in place of unavailable Claude agents.

## Decided gaps

- The installed wheel, not source inference inside the repository, is the subject of the completeness gate.
- A 100% score measures annotation completeness, not runtime correctness; all earlier runtime acceptance checks still apply.
- Public resources may retain internal class names; accurate annotations must preserve their accessible methods and return types.
- `HTTPError.fields` has concrete public type `list[dict[str, object]]`, matching its existing constructor input and empty-list default. Both write errors expose `resource_id: str | None` and `entry_id: str | None`. Downstream checks cover these repair targets explicitly, since completeness alone would accept a complete but incorrect annotation.
- `--ignoreexternal` is required to scope completeness to this SDK. Without it, basedpyright 1.40.2 reports incomplete stdlib `decimal`/`numbers` stubs and propagates those into SDK models. Those external annotations cannot be repaired by this SDK. This documented flag still reports the SDK's own missing annotations; downstream smoke tests independently check concrete types.
- Put the validation interpreter's bin directory first on the checker's PATH, as well as supplying `--pythonpath`: in 1.40.2, verifytypes did not discover the installed wheel with `--pythonpath` alone. Tests must verify nonempty package discovery and must not accept a missing-package failure as the expected red result.

## Unspecified

- Placement of annotations at class scope versus instance assignment, provided public typing and runtime behavior are equivalent.
- Exact diagnostic text and order emitted by the checker.

Primary references: [basedpyright typed libraries](https://docs.basedpyright.com/latest/usage/typed-libraries/), [command-line options](https://docs.basedpyright.com/latest/configuration/command-line/).
