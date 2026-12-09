# Contributing to the Toshl Python SDK

## Product and scope

Build an unofficial, typed Python SDK for Toshl Finance. Read README.md (the user-facing feature set) and docs/research.md (design decisions) before contributing. The SDK handles API transport and resource models; consuming applications own databases, analysis, and financial records. The repository is public as authorized by the owner. Never commit credentials or personal financial records; public package publication is a separate release decision. The code is licensed AGPL-3.0-only; contributions are accepted under the same license.

## Contracts

Each issue's acceptance contract lives in docs/contracts/. Read every contract before contributing: later contracts build on earlier ones, and all of them stay in force unless a later contract explicitly replaces a rule. A contract's own line such as "M1a to #26 stay in force" names what it builds on; it never ends a contract it leaves out. Handoff reports (tests/ACCEPTANCE-*.md) were removed once their issues closed; they stay readable in git history (`git log --diff-filter=D -- "tests/ACCEPTANCE-*"`).

- [M1a: package and profile read](docs/contracts/m1a.md)
- [Issue #2: bounded read retries and rate-limit metadata](docs/contracts/issue-2.md)
- [Issue #3: account, category and tag reads](docs/contracts/issue-3.md)
- [Issue #4: safe lazy pagination and page metadata](docs/contracts/issue-4.md)
- [Issue #5: typed entry reads and date filters](docs/contracts/issue-5.md)
- [Issue #6: incremental reads and checkpoints](docs/contracts/issue-6.md)
- [Issue #7: budgets, currencies and the user summary](docs/contracts/issue-7.md)
- [Issue #8 (slice 1): entry writes](docs/contracts/issue-8.md)
- [Issue #25: category and tag writes](docs/contracts/issue-25.md)
- [Issue #26: account writes](docs/contracts/issue-26.md)
- [Issue #27: budget writes](docs/contracts/issue-27.md)
- [Issue #28: repeating-entry and transfer writes](docs/contracts/issue-28.md)
- [Issue #10: OAuth bearer tokens and refresh](docs/contracts/issue-10.md)
- [Issue #9: asynchronous client](docs/contracts/issue-9.md)
- [Issue #32: public type completeness](docs/contracts/issue-32.md)
- [Tech debt 1: public API cleanup before the first release](docs/contracts/tech-debt-1.md)

Only QA/PM edits AGENTS.md, CLAUDE.md and docs/contracts/. Every other role treats them as read-only.

## Roles

- **QA/PM**: the parent agent. Writes contracts, decides every contract gap, freezes tests, verifies, pins and merges. It never writes tests or SDK code, and it may correct a frozen test only with a documented specification-based reason and a new frozen baseline.
- **Test author** (Claude Opus): writes acceptance tests and the handoff report under tests/ only. No SDK code, stubs or throwaway implementations, even outside the repo. Demonstrates a red run.
- **Test reviewer** (Claude Sonnet): reads only the contract and the tests. Reports assertions that contradict the contract, contract rules with no test, and tests that would pass against a wrong implementation. Changes nothing.
- **Implementation author** (Claude Sonnet): writes production code, packaging and examples only: src/, pyproject.toml, examples/. Never skips, xfails, deselects or weakens tests, and adds no conftest, plugins or test-aware behavior. Reports suspected test defects to QA/PM instead of working around them.

Each role is a separate agent with a fresh context. Roles do not message each other, read each other's conversations, spawn helpers or negotiate assertions; everything goes through QA/PM. The agents share machine credentials, so process isolation is not a security sandbox: frozen tests, automated checks and QA/PM review remain necessary.

## Issue workflow

One issue, one branch, one PR.

1. **Branch.** QA/PM creates `qa/<issue>-<topic>` from main and opens a draft PR.
2. **Contract.** QA/PM commits docs/contracts/issue-<n>.md and its index entry above.
3. **Tests.** The test author pushes tests/test_<topic>_acceptance.py and puts the handoff report (requirement-to-test map, every contract gap found, red run) in the PR description.
4. **Review.** The test reviewer reports on the tests against the contract.
5. **Decide.** QA/PM rules on every reviewer finding and every gap. Each gap is either frozen (added to the contract's "Decided gaps" section, with tests added by the test author) or listed in the contract's "Unspecified" section, which promises nothing. No gap is left for the implementation author to decide silently.
6. **Freeze.** QA/PM freezes the branch head as the test baseline T.
7. **Implement.** The implementation author pushes commits on top of T.
8. **Accept.** QA/PM checks that `git diff T <head> -- tests .github AGENTS.md CLAUDE.md docs/contracts` is empty and records "tests unchanged since T" (with the commit) in the PR, runs scripts/validate.sh, marks the PR ready, merges it once the required checks pass and closes the issue with the baseline and PR. CI runs the head's own tests; the freeze is this recorded check, not a pinned file.

README and other user documentation are not updated per issue; QA/PM refreshes them at the end of the implementation loop. CHANGELOG.md is QA/PM-owned too: a public change gets its "Unreleased" line by the time its PR merges, written or approved by QA/PM.

## Pre-release mode (until the first release)

The owner decided on 2026-12-09 that, until the first release, issues follow a lighter loop: plan, tests, implementation. The full workflow above returns after the first release. Package publication is not planned for now (#11 closed); a technical-debt pass is next.

1. **Plan.** QA/PM creates `qa/<issue>-<topic>` from main. The test author drafts a short contract (docs/contracts/issue-<n>.md, at most about one page: scope, rules, decided gaps, unspecified) together with the tests; QA/PM reviews and owns it.
2. **Tests.** Same rules as above, with no separate test-reviewer round. The test author lists gaps in the handoff report and decides them in the contract draft; QA/PM may overrule before freezing. QA/PM freezes that commit as T.
3. **Implement and accept.** Unchanged: the implementation author builds on T without touching tests, and QA/PM records "tests unchanged since T" in the PR, runs validate.sh and merges once the required checks pass.

Issues with no production behavior (test refactors, property tests, CI workflows, research decisions) may be done by a single agent. QA/PM records the re-baseline reason in the PR.

## Test budget and depth

- Shared behavior is tested once, in depth, in the issue that introduces it: transport, retries, errors, privacy, logging, pagination, sync and write safety. Later issues that reuse it test it on one representative method at full depth; every other resource or method gets a few smoke cases plus the rules specific to it. Do not re-run shared grids across every resource.
- Budget per issue: at most 150 test functions and 600 collected cases. Exceeding it needs a written justification in the handoff report, naming the cases and the defect class each extra group would catch. The test reviewer flags redundant parametrization as a finding.
- scripts/validate.sh fails when acceptance-test branch coverage of toshl_sdk falls below 95%. Coverage, not case count, is the measure of breadth.

## Automated checks

- **Contribution boundaries** (runs from main's copy of boundaries.yml, so a branch cannot edit it):
  - Branch prefixes: `qa/` for issue work, reviewed by the owner before merge; `test/` (tests/ only) and `impl/` (only src/, examples/ and pyproject.toml) for single-role fixes; `dependabot/` (only .github/*.txt requirement files and .github/workflows/). Anything else fails.
- **Validate**: one job on Python 3.14 runs scripts/validate.sh against the head's own tests, with lint and type checks that target Python 3.11, 100% installed-package SDK type completeness via basedpyright (external annotations excluded), and a 95% branch-coverage floor.
- **Weekly**: Python 3.11 with the minimum supported HTTPX, 3.12 and 3.13 (tests only, `--tests-only`), and a full validate.sh on 3.14 with the newest HTTPX, every Monday and on demand. Not a merge gate; a failure becomes an issue.
- main requires a PR and the Validate and Contribution boundaries checks. No force pushes or deletion.

## GitHub issue tracking

GitHub issues are the source of truth for additional work: https://github.com/LobeTia/toshl-python-sdk/issues. Include the issue number in the branch and PR. Do not silently expand scope or start the whole roadmap. The initial backlog is done (as of 2026-12-09): reads, pagination, incremental sync, all writes, OAuth (#10), the async client (#9), and the #31 tooling. New work starts as a new issue.

## Engineering practices

Use explicit typed public interfaces, a reusable HTTPX client, and a small separation between transport, resource methods, and parsing. Keep private helpers private. Never hardcode fixture values or detect pytest. Preserve exact money values with Decimal; do not convert currencies implicitly. Preserve unknown response fields for forward compatibility.

Tests use synthetic data, injected mock transports, and no credentials. Exercise observable public behavior and failure paths rather than private method layout. No real API calls, sleeps, or financial fixtures in normal CI. Retries must be bounded and read-only; pagination must reject foreign origins. Do not copy service-specific retry behavior from unrelated SDKs.

Validate with `scripts/validate.sh`, the same script CI runs: `scripts/validate.sh [--python PATH] [--tests DIR] [--httpx VERSION] [--tests-only] [--verbose]`. It is silent on success (exit 0) and prints only the failing step on failure, with at most 40 failing tests listed. Keep it that way in reports too: state "validate.sh passed" rather than pasting output, and quote only failure lines. Use --verbose only to debug. It builds the wheel and sdist, installs the wheel into a fresh venv with the exact tools from .github/ci-requirements.txt (HTTPX comes from the wheel's dependency range), runs Ruff and mypy targeting Python 3.11, runs the acceptance tests from a copy outside the checkout with sockets disabled, and runs any examples/*.py offline. Maintain source compatibility with Python 3.11 through 3.14.

## Handoff evidence

Report branch and commit, changed paths, commands/results, requirement-to-test coverage, and any unresolved limitation. Test author supplies the observed red failure. Implementation author supplies passing results and confirms the frozen tests are unchanged. No agent may label an unrun check as passing. Do not open or merge a PR unless the task explicitly asks; QA/PM controls acceptance and integration.
