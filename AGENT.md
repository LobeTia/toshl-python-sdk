# Contributing to the Toshl Python SDK

## Product and scope

Build an unofficial, typed Python SDK for Toshl Finance. Read docs/implementation-plan.md and docs/research.md before contributing. The SDK handles API transport and resource models; consuming applications own databases, analysis, and financial records. The repository is public as authorized by the owner. Never commit credentials or personal financial records; public package publication is a separate release decision. The code is licensed AGPL-3.0-only; contributions are accepted under the same license.

## Independent test and implementation workflow

The parent agent is QA/PM. Its implementation changes are limited to GitHub CI and contributor instructions. It may correct mistaken tests only with a documented specification-based reason. It reviews evidence independently.

Test authors and implementation authors are different agents with fresh contexts. They must not message one another, inspect each other's conversations, spawn helpers, or negotiate assertions. Communication goes through QA/PM. Tests and their published contract are the handoff artifact.

Nobody pushes to main directly; every change lands through a pull request. Before any edit, contributors verify their branch and create a task branch if needed. Test branches use test/ and may change only tests/. Implementation branches use impl/ and may not change tests/, .github/, AGENT.md or AGENTS.md; their tests/ must equal the commit in .github/acceptance-test-commit. QA/PM branches use qa/. The Contribution boundaries workflow enforces these rules from main's copy of the workflow, comparing each PR against its branch point; any other branch prefix fails. Never merge a PR, change repository settings, or publish a package as a contributor.

The test author writes only tests and a requirements-to-tests report under tests/. Do not implement SDK code, supply production stubs, change CI, or suppress missing imports. Demonstrate a red run. QA/PM reviews and freezes the exact test commit before launching the implementation author.

The implementation author writes production code and packaging only. Tests, test configuration, CI, and these instructions are immutable to that role. Do not skip, xfail, deselect, monkeypatch away, or weaken acceptance checks. Do not add pytest plugins/conftest hooks, test-aware behavior, or alternate implementations on CI. Report a suspected test defect to QA/PM. Only QA/PM may fix it with an explanation and a new frozen baseline.

GitHub CI runs the approved tests from the commit pinned in .github/acceptance-test-commit, independently of implementation-branch test files. Passing CI is evidence, not proof: QA/PM must review behavior, diff, and test coverage. Do not claim process isolation is a security sandbox; the agents share machine credentials, so independent review and pinned tests remain necessary.

## GitHub issue tracking

GitHub issues are the source of truth for additional work: https://github.com/LobeTia/toshl-python-sdk/issues. Select one issue before starting; include its number in the branch/task and PR. Record scope, dependencies, acceptance criteria, test baseline, validation, and completion in that issue. Do not silently expand scope or start the whole roadmap. QA/PM updates issue status after review. Current backlog: #2 retries, #3 account/category/tag reads, #4 pagination, #5 entries, #6 incremental sync, #7 additional reads, #8 writes, #9 async, #10 OAuth, #11 releases.

## Completed foundation M1a

M1a was accepted in PR #1 with 113 passing independent tests on Python 3.11 and 3.14. Test baseline: d7c3df1675c6032b5ee421c585dcf015815dd7cc. The following contract remains the foundation until QA/PM explicitly updates it for a selected issue. In particular, issue #2 must revise the one-request contract while retaining a configurable no-retry mode.

Implement the package and authenticated profile-read vertical slice from milestone 1. This is a subset of milestone 1: retries, pagination, broader resources, OAuth, and writes are deferred. For this item each call makes exactly one HTTP request; do not silently implement retries.

Public contract:

- Python >=3.11, distribution toshl-python-sdk, import toshl_sdk, src layout, Hatchling, py.typed included in wheel and sdist. Runtime dependency HTTPX; use compatible ranges, not exact application pins.
- Export ToshlClient and Profile at package root; export errors from toshl_sdk.errors.
- ToshlClient(*, token: str, http_client: httpx.Client | None = None, transport: httpx.BaseTransport | None = None, timeout: httpx.Timeout | float | None = None). Supplying both http_client and transport raises ValueError. Missing/empty/whitespace-only tokens fail before network access. Do not trim a nonempty token silently. None timeout means SDK defaults, not unlimited time.
- client.me.get() returns Profile, with id: str, email/first_name/last_name as str | None, modified: str | None, and extra: dict[str, object] preserving unknown JSON keys. Missing optional properties become None. Require a JSON object and string id. Reject invalid known-field types with ResponseDecodeError. Preserve fractional numbers in extras as Decimal, without a float round-trip.
- GET https://api.toshl.com/me with Basic auth (token username, empty password) and Accept: application/vnd.toshl+json; version=1, application/json. Required Toshl permission is user:r. Never follow redirects, including when an injected client defaults to following them. Do not trust an injected base_url or auth over this contract.
- Default connect/pool timeouts 5 seconds and read/write 30 seconds; explicit timeout overrides apply to the request, including with injected clients.
- Context manager and close() close SDK-owned clients/transports, including after errors. Injected clients stay open. close() is idempotent and subsequent SDK requests raise RuntimeError without network access. Construction/import makes no network requests.
- ToshlError base; ConnectionError and TimeoutError wrap HTTPX connection/timeout failures, keep the HTTPX exception as transport_error (None if constructed without one), and do not chain it as __cause__; ResponseDecodeError covers invalid successful JSON/profile shape. HTTPError has status_code, error_id (str | None), description (str | None, the API's error description), and fields (list of field error objects; empty if unavailable). AuthenticationError=401, PermissionDeniedError=403, NotFoundError=404, ValidationError=400, ConflictError=409, RateLimitError=429, ServerError=5xx; all subclass HTTPError. Other non-2xx statuses use HTTPError, including redirects. Non-JSON HTTP failures remain HTTP errors, not decode errors. Only 200 is a valid profile success; other 2xx statuses raise ResponseDecodeError.
- Exception str/repr, client repr, profile repr, and SDK-emitted logs must not disclose token, auth value, email/name, raw response/error body, or request query. Profile attributes intentionally expose data to callers. Do not emit logs by default. Preserve field errors for explicit inspection, not default rendering.

These are project choices consistent with the plan. Source contract: https://developer.toshl.com/docs/me/get/ and https://developer.toshl.com/docs/basic/.

## Engineering practices

Use explicit typed public interfaces, a reusable HTTPX client, and a small separation between transport, resource methods, and parsing. Keep private helpers private. Never hardcode fixture values or detect pytest. Preserve exact money values with Decimal; do not convert currencies implicitly. Preserve unknown response fields for forward compatibility.

Tests use synthetic data, injected mock transports, and no credentials. Exercise observable public behavior and failure paths rather than private method layout. No real API calls, sleeps, or financial fixtures in normal CI. Future retries must be bounded and read-only; future pagination must reject foreign origins. Do not copy service-specific retry behavior from unrelated SDKs.

Run the workflow commands locally with an installed wheel, not only an editable checkout. CI installs exact tool versions from .github/ci-requirements.txt (bump them deliberately on a qa/ branch); HTTPX comes from the wheel's dependency range. Acceptance invocation is pytest -c /dev/null --confcutdir=<approved-tests> --disable-socket <approved-tests>. CI ignores project pytest configuration. Maintain source compatibility with Python 3.11 through 3.14; CI runs both endpoints initially. Type checks cover source; packaging checks cover wheel/sdist and import outside the checkout.

## Handoff evidence

Report branch and commit, changed paths, commands/results, requirement-to-test coverage, and any unresolved limitation. Test author supplies the observed red failure. Implementation author supplies passing results and confirms the frozen tests are unchanged. No agent may label an unrun check as passing. Do not open or merge a PR unless the task explicitly asks; QA/PM controls acceptance and integration.
