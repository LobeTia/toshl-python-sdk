# Toshl Python SDK

An unofficial typed Python SDK for Toshl Finance. The repository is public; no PyPI release has been published.

The first implementation supports authenticated profile reads through `ToshlClient.me.get()`, typed profile data, exact Decimal values in unknown JSON fields, structured errors, explicit timeouts, redirect prevention, and client cleanup. Reads are retried with bounded, jittered backoff that honors `Retry-After` (configure or disable with `RetryPolicy`, for example `RetryPolicy(max_retries=0)`), and `client.rate_limit` exposes the quota headers of the latest response. Accounts, categories and tags support `get(id)`, single-page `list(...)`, `list_page(...)` with Link and `Toshl-Modified` metadata, and lazy `iter_pages(...)`/`iter_all(...)` that follow only safe `next` links on api.toshl.com. Python 3.11 or newer is required. Account, category, and tag resources expose typed `get(id)` and single-page `list(...)` methods through `client.accounts`, `client.categories`, and `client.tags`. List methods accept explicit page/filter arguments and do not follow pagination links. Account balances and currency rates use exact Decimal values. Entries, automatic pagination, writes, and OAuth remain future work.

## Quality and contribution workflow

The suite contains 1,221 independently authored acceptance cases, validated locally against an installed wheel. GitHub CI gates changes on Python 3.11 and 3.14. For each issue, tests are frozen before a separate agent implements the SDK. No live Toshl account calls were made.

- [GitHub issues](https://github.com/LobeTia/toshl-python-sdk/issues) track all additional work, including acceptance criteria and dependencies.
- [Contributor instructions](AGENTS.md) define role separation, branch rules, the public contract, and validation commands.
- [Implementation plan](docs/implementation-plan.md) describes the longer-term architecture and milestones.
- [Research and decisions](docs/research.md) records primary sources and design rationale.
- [First implementation PR](https://github.com/LobeTia/toshl-python-sdk/pull/1) records validation and review evidence.

Database storage, dashboards, and financial analysis belong in consuming applications. Never commit credentials or personal financial data. Package-release preparation is tracked in [issue #11](https://github.com/LobeTia/toshl-python-sdk/issues/11).

## License

Copyright (C) 2026 Mattia Lobertini. Licensed under the GNU Affero General Public License v3.0 only (`AGPL-3.0-only`); see [LICENSE](LICENSE).
