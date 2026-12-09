# Toshl SDK research and design decisions

Research date: 7 December 2026. These decisions define a proposed SDK; live API behavior still needs contract verification during implementation.

## Python SDK practices

Use standard package metadata in `pyproject.toml` and a `src/` layout. This separates importable code from repository files and helps tests exercise the installed package. Adopt Hatchling as the build backend, with wheel and source-distribution checks in CI. Backend choice is a project decision, not a PyPA requirement. [PyPA metadata guide](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/), [PyPA layout guidance](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/).

Export a small typed public interface and ship a `py.typed` marker so downstream type checkers recognize inline annotations. Keep implementation modules private. [Python typing specification](https://typing.python.org/en/latest/spec/distributing.html).

Use a reusable HTTPX client for connection pooling and centralized configuration. Support context management and injected transports for tests. Keep ownership explicit: the SDK closes clients it creates, while callers close clients they supply. [HTTPX clients](https://www.python-httpx.org/advanced/clients/), [HTTPX transports](https://www.python-httpx.org/advanced/transports/).

Mature SDKs expose configurable retries, timeouts, structured errors, and pagination helpers. OpenAI's SDK provides examples of these interfaces; its service-specific retry rules should not be copied wholesale. [OpenAI Python SDK](https://github.com/openai/openai-python).

Stripe's SDK uses idempotency keys to make retries safe. Toshl's reviewed documentation does not establish an equivalent guarantee. Our SDK will therefore automatically retry only read requests, and will surface write conflicts for application handling. [Stripe Python SDK](https://github.com/stripe/stripe-python).

## Toshl contracts

The API uses HTTPS and JSON. Version 1 can be selected with an Accept header. Pagination uses zero-based pages and HTTP Link headers. Rate limits are exposed in response headers; do not hardcode the sample quota. `modified` is an opaque string. The overview says omitted update fields may be unset, which makes generic partial-update helpers unsafe until endpoint behavior is verified. [API overview](https://developer.toshl.com/docs/).

Personal tokens use Basic authentication: token as username, empty password. They are user-created, revocable, and documented as non-expiring. Support explicit token injection; examples may read an environment variable, but the SDK must never persist tokens. [Basic authentication](https://developer.toshl.com/docs/basic/).

Entries carry signed amounts, currency details, and relationships for transfers, repeats, and splits. Bank-import metadata can include pending status. Preserve these distinctions so consuming apps can avoid double-counting transfers or treating pending entries as settled. [Entries](https://developer.toshl.com/docs/entries/).

The entries list accepts account/category/tag filters and deletion flags. It documents 10–500 items per page. Its date parameters are marked required, although the request example omits them. Require an explicit date interval in the first high-level entries interface; verify unbounded and incremental requests separately. [List entries](https://developer.toshl.com/docs/entries/list/).

Account balances and currencies are available in account resources; account types extend beyond cash accounts. Preserve the supplied currency and balance rather than silently converting values. [Accounts](https://developer.toshl.com/docs/accounts/).

Incremental sync uses an endpoint-specific `Toshl-Modified` response value as the next `since` parameter, with `include_deleted` for tombstones. Never synthesize this value from local time. Pagination/checkpoint behavior must be verified before promising lossless incremental sync. [Sync](https://developer.toshl.com/docs/sync/).

Errors include HTTP status, an API error ID and description, and sometimes field errors. A 409 represents an update conflict. Parse structured failures and handle non-JSON upstream failures separately. [Errors](https://developer.toshl.com/docs/errors/).

## Architecture decisions

- Start with a synchronous client because the first consumer is a personal finance script. Add async only after the synchronous contract stabilizes.
- Use HTTPX plus standard-library dataclasses, Decimal, and date. Avoid a model framework dependency initially; add one only if model complexity justifies it.
- Parse JSON fractional numbers directly into Decimal before model construction. Keep amounts and exchange rates exact, and never aggregate across currencies implicitly.
- Handwrite a narrow resource layer. Toshl describes JSON Hyper-Schema; a complete, maintained OpenAPI specification has not been established by this research, so generation is not the initial strategy.
- Provide typed models for stable fields, preserve unknown response fields, and tolerate new enum-like strings. Track missing versus explicit null where behavior depends on it. Deleted resources may contain only a subset of fields.
- Keep runtime dependencies small and use compatible dependency ranges. Lock development tooling separately; do not pin downstream applications to the development lockfile.
- Keep the SDK stateless regarding financial storage. Database schemas, reporting, categorization rules, scheduled jobs, and bank credential collection are outside its scope.

## Questions to resolve in implementation

Before adding each resource, inspect its exact list/get documentation and scope requirements. Verify token permissions and API access against a user-authorized read-only account. Record only synthetic fixtures in Git.

Resolve the entries date ambiguity, pagination filter retention, multi-page sync checkpoint selection, and minimal tombstone shape before shipping related behavior. Verify current Python and dependency support when creating package metadata. OAuth refresh flows, update omission semantics, and Decimal request serialization are gates for later milestones, not blockers for planning or the first read-only client.

## httpx versus forks (issue #37, 2026-12-09)

Findings:

- The claim is true. `httpx2` is a Pydantic-maintained fork of httpx 0.28.1, BSD-3-Clause, first released 2026-05-11, latest 2.18.1 on 2026-12-07 with several releases a week. [PyPI](https://pypi.org/project/httpx2/), [README](https://github.com/pydantic/httpx2/blob/cfa97dfdc8254fc4307115429620efbb6d21ca52/README.md).
- It renames the package (`import httpx2`) and pins its own `httpcore2`; it claims no other public API change, but the types are distinct: `httpx2.Timeout` rejects an `httpx.Timeout`. [Changelog 2.0.0b1 and 2.17.0](https://github.com/pydantic/httpx2/blob/cfa97dfdc8254fc4307115429620efbb6d21ca52/src/httpx2/CHANGELOG.md).
- Moved to httpx2: openai `"httpx2>=2.12.0, <3"` ([v3.66.0](https://github.com/openai/openai-python/blob/v3.66.0/pyproject.toml)), anthropic `"httpx2>=2.0.0, <3"` ([v2.18.0](https://github.com/anthropics/anthropic-sdk-python/blob/v2.18.0/pyproject.toml)), google-genai `"httpx2>=2.0.0, <3.0.0"` with an optional `httpx` extra ([v3.8.0](https://github.com/googleapis/python-genai/blob/v3.8.0/pyproject.toml)), mistralai `"httpx2 >=2.13.0"` ([v3.9.0](https://github.com/mistralai/client-python/blob/v3.9.0/pyproject.toml)), huggingface_hub `"httpx2>=2.0.0, <3"` ([v2.6.0](https://github.com/huggingface/huggingface_hub/blob/v2.6.0/setup.py)). OpenAI types `http_client: httpx2.Client`. [_client.py](https://github.com/openai/openai-python/blob/v3.66.0/src/openai/_client.py).
- Still on httpx: stripe (`requests`, optional `httpx`) ([v17.1.0](https://github.com/stripe/stripe-python/blob/v17.1.0/pyproject.toml)), cohere `httpx = ">=0.25.0"` ([7.3.3](https://github.com/cohere-ai/cohere-python/blob/7.3.3/pyproject.toml)), groq `"httpx>=0.23.0, <1"` ([v1.7.0](https://github.com/groq/groq-python/blob/v1.7.0/pyproject.toml)), pydantic-ai `"httpx>=0.27"` ([v2.80.0](https://github.com/pydantic/pydantic-ai/blob/v2.80.0/pyproject.toml)).
- httpx is not abandoned: 0.29.0 shipped 2026-11-26 after almost two years without a release, raising the minimum Python to 3.10. The 1.0 line exists only as dev pre-releases (1.0.dev6, 2026-08-31). [Changelog at 0.29.0](https://github.com/encode/httpx/blob/0.29.0/CHANGELOG.md), [PyPI](https://pypi.org/project/httpx/#history).
- This repo declares `httpx>=0.27,<1` and Python >=3.11, so 0.29 is already allowed and the 1.0 pre-releases are excluded. [pyproject.toml](../pyproject.toml), [M1a](contracts/m1a.md).

Recommendation: stay on httpx for the first release; no M1a amendment. httpx still ships and covers our narrow sync use. httpx2 is seven months old, run by one vendor, and changes behavior in minor releases. Our first consumer is a personal script, not an app that shares a client with the AI SDKs. Supporting both, as google-genai does, would double the public types for little gain.

Revisit trigger: switch, with an M1a amendment and a major version, if any of these happens: httpx goes 12 months without a release, a security advisory against httpx stays unpatched for 30 days, httpx 1.0 ships with breaking changes, or a real consumer needs to pass an httpx2 client.
