# Toshl Python SDK

An unofficial typed Python SDK for Toshl Finance. The repository is public; no PyPI release has been published.

The first implementation supports authenticated profile reads through `ToshlClient.me.get()`, typed profile data, exact Decimal values in unknown JSON fields, structured errors, explicit timeouts, redirect prevention, and client cleanup. Reads are retried with bounded, jittered backoff that honors `Retry-After` (configure or disable with `RetryPolicy`, for example `RetryPolicy(max_retries=0)`), and `client.rate_limit` exposes the quota headers of the latest response. Python 3.11 or newer is required. Accounts, entries, pagination, writes, and OAuth are future work.

## Quality and contribution workflow

Features so far passed 384 independently authored acceptance tests, with GitHub CI on Python 3.11 and 3.14. For each issue, tests are frozen before a separate agent implements the SDK. No live Toshl account calls were made.

- [GitHub issues](https://github.com/LobeTia/toshl-python-sdk/issues) track all additional work, including acceptance criteria and dependencies.
- [Contributor instructions](AGENTS.md) define role separation, branch rules, the public contract, and validation commands.
- [Implementation plan](docs/implementation-plan.md) describes the longer-term architecture and milestones.
- [Research and decisions](docs/research.md) records primary sources and design rationale.
- [First implementation PR](https://github.com/LobeTia/toshl-python-sdk/pull/1) records validation and review evidence.

Database storage, dashboards, and financial analysis belong in consuming applications. Never commit credentials or personal financial data. Package-release preparation is tracked in [issue #11](https://github.com/LobeTia/toshl-python-sdk/issues/11).

## License

Copyright (C) 2026 Mattia Lobertini. Licensed under the GNU Affero General Public License v3.0 only (`AGPL-3.0-only`); see [LICENSE](LICENSE).
