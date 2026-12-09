# Toshl Python SDK implementation plan

Build a small, typed SDK for reliable access to Toshl financial data. The repository is now public. The profile-read foundation landed in PR #1, retries and rate-limit metadata in PR #15, and single-page account/category/tag reads are implemented in PR #16. The remaining work is tracked in GitHub issues #4–#11.

## Scope and proposed interface

Repository name: `toshl-python-sdk`. Proposed distribution name: `toshl-python-sdk`; import name: `toshl_sdk`. On 2026-12-09 the name was unused on PyPI and TestPyPI (the JSON API returned 404 for both). PyPI has no reservation without an upload, so the name stays unclaimed until the first authorized release ([release policy](release-policy.md)). Target Python 3.11 and newer, with the supported interpreter matrix confirmed in milestone 1.

The first release reads profile, account, category, tag, and entry data using a personal access token. It includes errors, pagination, and financial types. Writes, OAuth lifecycle management, async, and broader endpoints follow later.

Illustrative target API only; this code is not runnable yet:

```python
import os
from datetime import date
from toshl_sdk import ToshlClient

with ToshlClient(token=os.environ["TOSHL_TOKEN"]) as client:
    account_page = client.accounts.list(per_page=100)
    for entry in client.entries.iter_all(
        from_date=date(2026, 1, 1),
        to_date=date(2026, 12, 31),
    ):
        consume(entry)  # application-owned processing
```

Implemented resource methods use `get(id)` and `list(...) -> list[T]` for one explicit page. Issue #4 will add a separately named page API and `iter_all(...) -> Iterator[T]`, preserving the existing single-page list method. A page exposes items, next-page information, and response metadata. Iteration is lazy and performs no additional request until needed. Map Python parameter names to API wire names centrally.

## Package structure

Create in milestone 1:

```text
pyproject.toml
src/toshl_sdk/
    __init__.py
    py.typed
    _client.py
    _transport.py
    _pagination.py
    _serialization.py
    errors.py
    models/
    resources/
tests/
    unit/
    integration/
    fixtures/
examples/
.github/workflows/ci.yml
```

Resource modules declare endpoint parameters and response mapping. Shared transport owns authentication, request construction, timeouts, retries, and error mapping. Models handle parsing without network calls. Public exports are explicit; internal modules are not compatibility promises.

## Core behavior contracts

**Transport.** Use HTTPS to `api.toshl.com`, select API version 1, verify TLS, and disable automatic redirects. Authenticate with token-as-username Basic auth. Reject pagination links outside the configured API origin before attaching credentials. Encode IDs as path segments. An injected HTTPX client or mock transport supports testing without production requests.

**Timeouts and retries.** Proposed defaults: connect/pool 5 seconds and read/write 30 seconds; these are per-phase limits, not an overall deadline. Allow configuration. Retry GET connection/timeout failures and 429/500/502/503/504 responses at most twice, with exponential backoff and jitter. Respect valid Retry-After values; if the requested delay exceeds a configured wait budget, surface the failure. Do not retry authentication, validation, or conflict failures, or any mutation by default. Allow retries to be disabled and inject time/sleep behavior for deterministic tests.

**Errors.** Define a common ToshlError with connection, timeout, response-decoding, and HTTP subclasses. Map authentication, permission, not-found, validation, conflict, rate-limit, and server failures to specific types. Preserve status, API error ID, and field errors for programmatic inspection. Exception strings and default logs exclude credentials, query contents, financial descriptions, and raw bodies. Raw error details require explicit inspection.

**Money and models.** Use Decimal for monetary values and rates, date for calendar dates, and strings for IDs and opaque modification markers. Do not pass fractional JSON through float. Retain currency codes and unknown fields. Support missing optional properties, explicit null, unknown enum values, and minimal deletion records. No implicit currency conversion or sign changes.

**Pagination.** Follow validated Link next relations, resolve relative URLs, preserve effective filters, and stop only when the next link is absent. Detect repeated next links and malformed pages. Do not mistake a short or empty page for completion if a next link exists. Expose rate-limit and modification metadata without logging response bodies.

**Security and lifecycle.** No import-time networking, global credential state, automatic token files, telemetry, or financial data persistence. Close owned clients on success and exception; leave injected clients open. Unit tests use synthetic records and have no network requirement.

## Milestone 1 Package and transport foundation

Dependencies: none. Add package metadata, src layout, typing marker, HTTPX transport, token auth, exceptions, and a profile read method as the first vertical slice. Add Ruff, mypy, pytest, and build validation in GitHub Actions. Use Hatchling; verify interpreter/dependency compatibility before declaring the support matrix.

Acceptance criteria:

- Wheel and source distribution build; installation and import work outside the checkout.
- The wheel contains the typing marker; public imports pass a downstream type-check example.
- Mocked tests cover Basic auth, request headers, timeout mapping, JSON/non-JSON errors, retry exhaustion, Retry-After handling, redirects, redaction, and owned/injected client cleanup.
- CI exercises supported Python versions, lint, types, tests, and package builds without secrets.

## Milestone 2 Read-only resources and pagination

Depends on milestone 1. Add account, category, tag, and entry models and resource methods. Inspect and record each endpoint's parameters and required scopes. Add Page[T] and lazy iteration. Require paired entry date bounds initially, validate ordering, and map list filters correctly.

Acceptance criteria:

- Tests cover multiple pages, relative/absolute next links, preserved filters, empty pages with a successor, repeated links, hostile origins, and lazy early termination.
- Amounts such as 0.1 and high-precision rates retain their JSON decimal values; IDs remain strings.
- Fixtures cover transfers, pending imports, missing fields, new fields, and tombstones.
- A user-authorized optional live smoke test reads a small date range and reconciles IDs/counts with Toshl for that same range; it never runs by default or stores real records in Git.
- Examples and API docs clearly distinguish SDK operations from application analysis. This is the first usable private release.

## Milestone 3 Incremental reads and additional resources

Depends on milestone 2. Add explicit since/include_deleted support, modification metadata, budgets, currencies, and account summaries as needed. Provide an example of application-owned checkpointing; do not add a database dependency.

Acceptance criteria:

- Confirm entry date-filter behavior during incremental reads and document the supported sync contract.
- Establish a safe server-provided checkpoint across paginated results before advertising lossless sync. If the API does not provide sufficient guarantees, document a reconciliation strategy rather than claiming them.
- Interrupted runs do not commit a new application checkpoint; replay safely deduplicates by ID and applies tombstones.
- Resource and query scope are part of checkpoint identity. Tests cover changed records, deletions, replay, and mid-pagination failures.

## Milestone 4 Explicit writes

Depends on milestones 1–2 and endpoint contract verification. Add create/update/delete for selected resources in small increments. Keep request models separate from response models and distinguish unset values from explicit null.

Acceptance criteria:

- Verify update omission semantics per endpoint; do not implement a merge-style patch based on assumptions.
- Decimal serialization emits the exact JSON numeric representation accepted by Toshl, without a float round-trip.
- Document linked effects such as transfer companion updates. Never retry a write automatically without a verified server idempotency guarantee.
- Test conflicts, empty success responses, validation errors, read-only field exclusion, and write timeouts with uncertain outcomes.
- Live mutation tests use separately authorized disposable records and explicit cleanup, never normal financial records.

## Milestone 5 Async and OAuth

Depends on stable synchronous contracts. Add AsyncToshlClient with matching resource names and behavior, shared parsing, cancellation-aware retries, and async context management. Add explicit OAuth bearer-token support and refresh handling as a separate feature if needed by consumers.

Acceptance criteria: sync/async behavior parity, cancellation cleanup, refresh concurrency control, redaction, and clear caller ownership of token storage. Verify current OAuth documentation and account requirements before implementing an authorization flow.

## Milestone 6 Release readiness

Depends on the milestones selected for a release; broad endpoint coverage is not a prerequisite. Maintain a coverage list and changelog. Use 0.x versions while interfaces evolve, call out breaking changes, and adopt a stable compatibility policy for 1.0. Include migration notes for public API or Python-support changes.

Acceptance criteria: reproducible build instructions, clean-environment installation, documented supported Python versions, tested examples, dependency review, and no credentials or private fixtures in artifacts. The repository is public; obtain explicit authorization before package publication; choose a license and verify package-name availability before publishing. Do not add a public publishing workflow now.

## Next implementation session

Select one GitHub issue. Issue #4 adds pagination on top of the implemented resource reads; issue #5 adds entries after pagination is ready. Follow AGENTS.md: independent test author, QA/PM review and frozen baseline, then a different implementation author. Do not implement the whole roadmap in one session.

Rationale and source links: [Research and decisions](research.md).
