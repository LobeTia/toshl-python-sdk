# Completed foundation M1a

M1a was accepted in PR #1 with 113 passing independent tests on Python 3.11 and 3.14. Test baseline: d7c3df1675c6032b5ee421c585dcf015815dd7cc. The following contract remains the foundation until QA/PM explicitly updates it for a selected issue. In particular, issue #2 must revise the one-request contract while retaining a configurable no-retry mode.

Implement the package and authenticated profile-read vertical slice from milestone 1. This is a subset of milestone 1: retries, pagination, broader resources, OAuth, and writes are deferred. For this item each call made exactly one HTTP request; issue #2 above replaces that rule.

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
