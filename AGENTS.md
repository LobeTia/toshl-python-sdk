# Contributing to the Toshl Python SDK

## Product and scope

Build an unofficial, typed Python SDK for Toshl Finance. Read docs/implementation-plan.md and docs/research.md before contributing. The SDK handles API transport and resource models; consuming applications own databases, analysis, and financial records. The repository is public as authorized by the owner. Never commit credentials or personal financial records; public package publication is a separate release decision. The code is licensed AGPL-3.0-only; contributions are accepted under the same license.

## Independent test and implementation workflow

The parent agent is QA/PM. Its implementation changes are limited to GitHub CI and contributor instructions. It may correct mistaken tests only with a documented specification-based reason. It reviews evidence independently.

Test authors and implementation authors are different agents with fresh contexts. They must not message one another, inspect each other's conversations, spawn helpers, or negotiate assertions. Communication goes through QA/PM. Tests and their published contract are the handoff artifact.

Nobody pushes to main directly; every change lands through a pull request. Before any edit, contributors verify their branch and create a task branch if needed. Test branches use test/ and may change only tests/. Implementation branches use impl/ and may not change tests/, .github/, AGENTS.md or CLAUDE.md; their tests/ must equal the commit in .github/acceptance-test-commit. QA/PM branches use qa/. The Contribution boundaries workflow enforces these rules from main's copy of the workflow, comparing each PR against its branch point; any other branch prefix fails. Never merge a PR, change repository settings, or publish a package as a contributor.

The test author writes only tests and a requirements-to-tests report under tests/. Do not implement SDK code, supply production stubs, change CI, or suppress missing imports. Demonstrate a red run. QA/PM reviews and freezes the exact test commit before launching the implementation author.

The implementation author writes production code and packaging only. Tests, test configuration, CI, and these instructions are immutable to that role. Do not skip, xfail, deselect, monkeypatch away, or weaken acceptance checks. Do not add pytest plugins/conftest hooks, test-aware behavior, or alternate implementations on CI. Report a suspected test defect to QA/PM. Only QA/PM may fix it with an explanation and a new frozen baseline.

One issue, one PR. QA/PM creates a qa/<issue>-<topic> branch from main and opens it as a draft PR. The test author pushes test commits to that branch, changing only tests/, and stops. QA/PM reviews them and freezes the head commit T. A different implementation author then pushes implementation commits to the same branch, changing nothing in tests/, .github/, AGENTS.md or CLAUDE.md. QA/PM checks locally that `git diff T <head> -- tests .github AGENTS.md CLAUDE.md` is empty, adds one commit that sets .github/acceptance-test-commit to T, marks the PR ready and merges it once the required checks pass. Until that commit, CI runs the previous pin, so the draft can be red while a contract change is in progress. For a qa/ PR that changes the pin, the Contribution boundaries workflow requires T to be in the branch history and tests/ at the PR head to equal tests/ at T. Separate test/ and impl/ branches remain available for test-only or implementation-only changes under the current pin.

GitHub CI runs the approved tests from the commit pinned in .github/acceptance-test-commit, independently of implementation-branch test files. Passing CI is evidence, not proof: QA/PM must review behavior, diff, and test coverage. Do not claim process isolation is a security sandbox; the agents share machine credentials, so independent review and pinned tests remain necessary.

## GitHub issue tracking

GitHub issues are the source of truth for additional work: https://github.com/LobeTia/toshl-python-sdk/issues. Select one issue before starting; include its number in the branch/task and PR. Record scope, dependencies, acceptance criteria, test baseline, validation, and completion in that issue. Do not silently expand scope or start the whole roadmap. QA/PM updates issue status after review. Current backlog after issue #4: #5 entries, #6 incremental sync, #7 additional reads, #8 writes, #9 async, #10 OAuth, #11 releases.

## Issue #5: typed entry reads and date filters

Read-only entries on the #3 conventions and the #4 paginator. No writes, no sync checkpoint promises.

### Resource and methods

- `client.entries` exposes `get(id: str) -> Entry` (GET /entries/<id>) and keyword-only `list(...) -> list[Entry]`, `list_page(...) -> Page[Entry]`, `iter_pages(..., max_pages: int = 10_000)` and `iter_all(..., max_pages: int = 10_000)` on GET /entries. Required scope `entries:r`; document it, do not check grants locally.
- `list` reads one page, plain list, no Link following, as in #3. The other three behave exactly as the #4 methods, through the same internal paginator: same safety rules, laziness, per-page retries, metadata, errors. Every followed page keeps the full effective query, including `from`, `to` and the `!` keys.
- `get` ID rules are #3's.

### Arguments

All five methods take the same keywords, defaults and validation (iterators add `max_pages`). Validation happens at call time, before any request.

- `from_date: datetime.date` and `to_date: datetime.date`: required, no default. Wire `from` and `to`, encoded `YYYY-MM-DD` via `isoformat()`. A `datetime.datetime` (a `date` subclass), str or other type raises TypeError. `from_date > to_date` raises ValueError; equal bounds are valid.
- `page: int = 0`, `per_page: int = 200` (10..500), `since: str | None`, `include_deleted: bool | None`: #3 rules. `since` stays an opaque nonblank string, not parsed.
- `type: str | None`: one of `expense`, `income`, `transaction`.
- `accounts`, `categories`, `tags`, `locations`: `Sequence[str] | None`, wire names unchanged. `exclude_categories`, `exclude_tags`, `exclude_locations`: wire `!categories`, `!tags`, `!locations`. Tests compare decoded query keys; percent-encoding `!` is allowed.
- Sequences follow #3 (nonblank, comma-free strings, order and duplicates kept), except an empty sequence raises ValueError.
- `repeat: str | None`, `parent: str | None`: nonblank strings, sent literally.
- `search: str | None`: may be empty. `expand: bool | None`: lowercase true/false, bool or None only.
- Omit None values; always send `page`, `per_page`, `from`, `to`.
- Not offered: `ids` (not documented for entries) and any datetime or unbounded form of the date filter.

### Models

Export `Entry`, `EntryTransaction`, `EntryRepeat`, `EntrySplit`, `EntryImport` at package root and reuse `Currency`. All are dataclasses constructible by keyword. Every field except `Entry.id` defaults to None. A response object missing a known key, or with null, gives None.

- `Entry`: `id: str`; `amount: Decimal | None`; `currency: Currency | None`; `date: datetime.date | None`; `desc`, `account`, `category`, `created`, `modified: str | None` (timestamps opaque); `tags: list[str] | None`; `repeat: EntryRepeat | None`; `transaction: EntryTransaction | None`; `split: EntrySplit | None`; `import_: EntryImport | None` (wire `import`); `completed`, `deleted: bool | None`; `extra: dict[str, object]`. No `name` attribute.
- `EntryTransaction`: `id`, `account: str | None`; `amount: Decimal | None`; `currency: Currency | None`; `extra`.
- `EntryRepeat`: `id`, `frequency`, `type`, `status: str | None`; `start`, `end: datetime.date | None`; `interval`, `count`, `iteration: int | None`; `template: bool | None`; `extra`.
- `EntrySplit`: `parent: str | None`; `children: list[str] | None`; `extra`.
- `EntryImport`: `id`, `connection`, `memo`, `payee: str | None`; `pending: bool | None`; `extra`.
- Left in `extra` with their raw decoded values: `location`, `images`, `reminders`, `review`, `settle`, repeat `byday`/`bymonthday`/`bysetpos`/`entries`/`template_start`/`template_end`, and anything unknown. The documented custom `extra` object lands at `Entry.extra["extra"]`, per #3.
- Amounts and rates: #3 money rules (exact Decimal from JSON int or fraction; reject bool, string, non-finite). Keep the sign as sent: no sign checks, no derived entry type, no currency conversion, no range checks.
- Dates: exactly `YYYY-MM-DD` ASCII digits forming a valid calendar date. Anything else (including forms `date.fromisoformat` accepts, such as `20260101`) raises ResponseDecodeError.
- Integers: JSON integers only, not bool or fractional; no range checks.
- Booleans: JSON true/false. `deleted` and `completed` also accept legacy integer 0/1, normalized to bool, exactly as #3's `deleted` (Toshl examples elsewhere send integer flags, and one malformed entry rejects the whole response). Other booleans (`template`, `pending`) accept only true/false.
- Lists of IDs: arrays of strings; order and duplicates preserved; `[]` stays `[]`.
- Nested values: when non-null, `currency`, `transaction`, `repeat`, `split` and `import` must be objects (currency with a string `code`), else ResponseDecodeError. Docs mark some nested fields required. The SDK does not, so tombstones and partial objects parse.
- Enum-like strings (`frequency`, repeat `type`/`status`) accept unknown values. `{"id":"x","deleted":true}` is valid.
- Response shape, whole-response rejection, no decode retries, input immutability and `extra` number handling follow #3.

### Shared behavior

Errors, retries, rate limits, `Page` metadata, lifecycle and closure follow M1a, #2, #3 and #4 unchanged. No logs. Amounts, descriptions, memos, payees, dates, IDs, query values (including date bounds) and extras never appear in model, resource, `Page` or exception str/repr. Validation messages are fixed text.

### Example

The implementation author adds `examples/entries.py` (test branches may change only `tests/`, and pinned CI tests cannot reliably locate `examples/`). It shows `iter_all` with both date bounds and an application-owned function that skips transfers (`transaction` set) and pending imports, then totals per currency code without conversion. Its `__main__` block runs only on synthetic `Entry` objects built in the file: no token, no network. It is not packaged. QA/PM checks that it compiles, that its imports are only `toshl_sdk` and stdlib modules (`sys.stdlib_module_names`), and that it runs offline.

### Ambiguity and smoke test

The docs mark `from`/`to` required, say both must be set to filter by date, and omit both in the example. Requiring paired `date` bounds is a project decision, not a server guarantee. It stays one until a user-authorized smoke test exists; no live calls in this issue.

### Acceptance

- Coverage:
  - all five methods: wire query, defaults, validation (dates, ordering, datetime rejection, empty sequences, `!` keys, enums);
  - multi-page iteration that keeps every filter;
  - each model field, nulls, missing keys, unknown fields and enums, tombstones, exact signed amounts and rates, transfers, repeats, splits, pending imports, strict dates;
  - malformed payloads without retry, ID path safety, privacy, lifecycle.
- The existing 2,593 tests stay unchanged and passing. The test author adds only `tests/test_entries_acceptance.py` and `tests/ACCEPTANCE-5.md`.

Verified primary references: [entry fields](https://developer.toshl.com/docs/entries/), [list entries](https://developer.toshl.com/docs/entries/list/), [get entry](https://developer.toshl.com/docs/entries/get/), [entry locations](https://developer.toshl.com/docs/entries/locations/), [bank imports](https://developer.toshl.com/docs/bank/imports/), [API overview: pagination](https://developer.toshl.com/docs/). Transfer, repeat and pending shapes come from the entry fields page. Python names, strictness, empty-sequence rejection and the fields left in `extra` are project decisions.

## Completed issue #4: safe lazy pagination and page metadata

Accepted in PR #17 with 2,593 passing independent tests on Python 3.11 and 3.14. Test baseline: 641400f1815a86a1bb24e14d91f58adb53746286. Behaviors the contract leaves open (tests/ACCEPTANCE-4.md) were decided by the implementation and are recorded in PR #17; they are not promises until a later contract freezes them.

Adds a page API and lazy iteration for accounts, categories and tags. Issue #3's `list()` is unchanged: one requested page, plain list, no Link following. Entries (#5) must reuse the same machinery. No sync checkpoint promises, no conditional requests (ETag/If-None-Match); 304 stays an HTTPError as today.

### Public API

- Export `Page` at package root and `PaginationError` from `toshl_sdk.errors`.
- `Page[T]` is a frozen generic dataclass: `items: list[T]`, `page: int` (requested page), `next_page`, `previous_page`, `first_page`, `last_page: int | None` (page numbers from Link relations), `rate_limit: RateLimit | None`, `toshl_modified: str | None`.
- Each of `client.accounts`, `client.categories`, `client.tags` gains, with exactly the keyword arguments, defaults and validation of its `list()`:
  - `list_page(...) -> Page[T]`: one page (plus eligible retries); never follows links.
  - `iter_pages(..., max_pages: int = 10_000) -> Iterator[Page[T]]`.
  - `iter_all(..., max_pages: int = 10_000) -> Iterator[T]`: items of `iter_pages` in server order, preserving duplicates.
- `page` is the start page for the iterators. `max_pages` must be a non-bool int (TypeError) and >= 1 (ValueError).

### Metadata

- `rate_limit` is parsed from that page's final HTTP response with the issue #2 rules; `client.rate_limit` keeps updating as before.
- `toshl_modified` is the `Toshl-Modified` value verbatim as an opaque string: no date parsing, trimming beyond HTTP header parsing, or synthesis. None when absent, empty, or present as more than one header field. Never an error.
- Link parsing follows RFC 8288 across all `Link` fields: `<target>` then `;`-separated parameters; `rel` may hold several space-separated, case-insensitive relation types. Recognised: `next`, `previous` (alias `prev`), `first`, `last`; others ignored.
- A relation's page number comes from a target that passes the safety rules below and has exactly one `page` query parameter of ASCII digits.

### Following next links

- Resolve each target against the URL of the request that returned it (relative and absolute both allowed).
- Safe target, checked before any further request: scheme `https`; host exactly `api.toshl.com` (case-insensitive, no trailing dot); port absent or 443; no userinfo; no fragment; raw path byte-equal to the resource path (no trailing slash or percent-encoded variants); no whitespace, control characters or backslashes.
- Effective filters win. The next request is the original effective query with only `page` replaced by the link's page. Link query keys absent from the effective query are appended in link order; link values for effective keys are ignored. Duplicate keys in the link query are malformed.
- The request is always built as `https://api.toshl.com` + resource path, with the existing headers, auth, timeout and no redirects. Credentials are therefore never sent to a link-supplied host.
- Continue while a valid `next` exists, including after short or empty pages. Stop only when no `next` relation is present.
- Raise `PaginationError` without sending a request when:
  - the Link header is syntactically invalid;
  - there are several distinct `next` targets;
  - `next` is unsafe or lacks a valid page;
  - `next` names a page already requested in this iteration (a visited set of page numbers that includes the start page);
  - `max_pages` pages were received and a `next` still exists.
- Invalid `first`/`previous`/`last` only set that field to None. `list_page` never raises PaginationError: a syntactically invalid Link header gives None for every relation, and an invalid next gives `next_page=None`, because nothing is followed.

### Laziness, retries, lifecycle

- Validation happens at call time. No request is sent until the first `next()`, then one page request at a time, only when the previous page's items are exhausted.
- Breaking out, or closing the iterator, sends no further requests.
- Each page request uses the client's RetryPolicy independently: its own `1 + max_retries` attempts and its own wait budget. Decode, model and pagination failures never retry.
- A failure mid-iteration propagates. Already-yielded items stay yielded, with no resume promise.
- After `client.close()`, items already received still yield and the next page fetch raises RuntimeError without network access.
- Response bodies must be arrays of valid models, as in issue #3 (ResponseDecodeError otherwise).

### Errors and privacy

- `PaginationError` subclasses `ResponseDecodeError`. Its `reason` attribute is one of `"malformed"`, `"unsafe"`, `"repeated"`, `"limit"`. Messages are fixed text.
- No link URL, query, host, `Toshl-Modified` value or item data appears in exception, `Page` or iterator str/repr. `Page` repr shows only the item count and page numbers.
- No logs.

### Implementation constraints

- One resource-agnostic internal helper takes the path, effective query and model parser. Request and retry logic is reused from `_Transport`, not duplicated.

### Acceptance

- Coverage:
  - all three resources, multiple pages, relative and absolute links, filter preservation (including `per_page`, `ids`, `since`, an empty `categories`), and empty or short pages with a successor;
  - link parsing (multiple fields, multi-valued rel, unknown rels, quoting);
  - hostile targets (foreign host, http, port, userinfo, protocol-relative, other path), checking that no request reaches them;
  - repeated pages, the page bound, laziness and early termination, per-page retries and rate limits, `Toshl-Modified` edge cases, closure mid-iteration, and privacy.
- The existing 1,221 tests stay unchanged and passing. The test author adds only `tests/test_pagination_acceptance.py` and `tests/ACCEPTANCE-4.md`.

Verified primary references: [API overview: pagination, Link, rate limits](https://developer.toshl.com/docs/), [sync: Toshl-Modified, since](https://developer.toshl.com/docs/sync/), [caching](https://developer.toshl.com/docs/caching/), [accounts list](https://developer.toshl.com/docs/accounts/list/), [categories list](https://developer.toshl.com/docs/categories/list/), [tags list](https://developer.toshl.com/docs/tags/list/), [RFC 8288](https://www.rfc-editor.org/rfc/rfc8288). The docs show only relative, page-only Link examples on /entries and a single Toshl-Modified example. Filter merging, the safety rules, the page bound, the treatment of non-next relations and the header edge cases are project decisions, not server guarantees.

## Issue #3 Account category and tag reads

Implemented in PR #16 with independent test baseline 654a59d67fc32a9b6668cec9d00f9885856e20c6. QA/PM independently validated all 1,221 installed-wheel tests; required CI checks gate merge.

This contract adds single-page reads; issue #4 owns automatic pagination and page metadata. The earlier plan's Page return shape is deferred: for this issue `list()` returns a plain typed list for one requested page. Future pagination must preserve that method or introduce a separately named page API. No Link following or sync checkpoint promises in this issue.

### Resources and queries

Add `client.accounts`, `client.categories`, and `client.tags`. Each exposes `get(id: str)` returning Account, Category, or Tag and keyword-only `list(...)` returning list of the corresponding model. Use GET /accounts, /categories, /tags and GET /<resource>/<id>. Required scopes are accounts:r, categories:r, tags:r respectively; document them, do not attempt to validate a token's remote grants locally.

- Common list arguments: `page: int = 0`, `per_page: int = 200` (tags default 50), `since: str | None = None`, `include_deleted: bool | None = None`, `ids: Sequence[str] | None = None`.
- Accounts additionally accepts `status: str | None = None` (active, inactive, archived).
- Categories additionally accepts `type: str | None = None` (expense, income), `search: str | None = None`.
- Tags additionally accepts `type: str | None = None` (expense, income), `search: str | None = None`, `categories: Sequence[str] | None = None`, `used_with_tags: Sequence[str] | None = None`, `used_with_tags_min: int | None = None`, `used_with_categories: Sequence[str] | None = None`.
- Always send page and per_page; omit optional None values. Encode booleans as lowercase true/false and sequences as comma-separated strings. An empty sequence emits an empty query value (not omission); categories=[] specifically asks for unlinked tags. Preserve order and literal filter values; do not strip, normalize, or parse opaque since values.
- Validate before sending: page is a non-bool int >=0; per_page a non-bool int in 10..500; used_with_tags_min, when supplied, a non-bool int >=1 and requires a nonempty used_with_tags sequence. Wrong types raise TypeError, out-of-range/invalid values raise ValueError. Optional strings must be strings; since must not be empty or whitespace-only; search may be empty. Restrict query status/type to documented values, while unknown response enum strings remain valid. include_deleted accepts only bool or None.
- Sequence parameters accept sequences of nonblank strings, not bare str/bytes; comma-containing elements are rejected to avoid ambiguous wire values. Reject invalid element types with TypeError and blank/comma-containing values with ValueError. Empty sequences are valid. Do not silently drop duplicates.
- get IDs must be nonblank strings, not '.' or '..'; reject wrong types with TypeError and these invalid strings with ValueError before network access. Encode any other ID as one path segment: slash, percent, question mark, hash, and Unicode must never alter resource path, query, or host. Preserve the literal ID without trimming it.

### Response models

Export Account, Category, Tag, and Currency from toshl_sdk. Use typed dataclasses with privacy-safe str/repr. All resource models require a string id; optional known fields default to None for missing or explicit null. No need to reject empty response IDs (the server schema only promises a string). Require an object for get and an array of objects for list; reject the whole response if any element is malformed. Empty lists are valid; preserve order and duplicate IDs.

- Common Account/Category/Tag fields: id: str; name: str | None; modified: str | None (opaque); deleted: bool | None; extra: dict[str, object]. For deleted, accept JSON booleans and legacy integer 0/1, normalizing to bool. Reject all other non-null values including 0.0/1.0; Toshl tag examples contain integer 0 despite the boolean property definition.
- Account additionally has type: str | None, status: str | None, balance: Decimal | None, initial_balance: Decimal | None, limit: Decimal | None, currency: Currency | None.
- Category additionally has type: str | None. Usage counts and other fields remain in extra until promoted by a later contract.
- Tag additionally has type: str | None and category: str | None. Both documented counts and the older count field remain in extra.
- Currency requires code: str; rate: Decimal | None, main_rate: Decimal | None, fixed: bool | None, extra: dict[str, object]. Missing or null account currency becomes None; any supplied non-null currency must be an object with a string code. Do not restrict currency codes or response type/status to a closed enum.
- Money/rates accept JSON integer or fractional numeric values, convert both exactly to Decimal, and reject bool/string/non-finite values. Optional string and bool fields accept only their declared type or null (deleted has the legacy exception above). Wrong response types raise ResponseDecodeError, without retries.
- extra contains every unknown key with its original decoded value, including any server key literally named extra nested under model.extra['extra']. Recursively retain fractional JSON numbers as Decimal and integer values as int. Never mutate input response data or perform currency conversion. Minimal tombstones such as {"id":"x","deleted":true} are valid.

### Shared transport and validation

All six read methods share existing auth/version headers, default and explicit timeouts, disabled redirects, owned/injected lifecycle, bounded GET retries, error details, and client.rate_limit updates. Refactor internal transport as needed without duplicating request/retry logic. A list call retrieves only the requested page (plus eligible retries), even if Link advertises another page. Only HTTP 200 is a valid resource success. Decode/model failures never retry. No SDK logs by default. Names, balances, query contents, IDs, extra fields, and tokens must not appear in model/resource reprs or exception str/repr; explicit attributes still expose data to callers. Client closure prevents further requests through these resources.

Acceptance must cover all three resources, list/get wire contracts, query validation/encoding, defaults, unknown fields/enums, nulls/tombstones, exact money, malformed payloads, ID path safety, auth/redirect boundaries with injected clients, retries/rate limits/errors, and lifecycle. Existing 384 tests remain unchanged and passing. Test author adds tests/test_resources_acceptance.py and tests/ACCEPTANCE-3.md only; no edits to historical acceptance tests. QA/PM alone updates the final pin.

Verified primary references: [accounts list](https://developer.toshl.com/docs/accounts/list/), [accounts get](https://developer.toshl.com/docs/accounts/get/), [account fields](https://developer.toshl.com/docs/accounts/), [categories list](https://developer.toshl.com/docs/categories/list/), [categories get](https://developer.toshl.com/docs/categories/get/), [category fields](https://developer.toshl.com/docs/categories/), [tags list](https://developer.toshl.com/docs/tags/list/), [tags get](https://developer.toshl.com/docs/tags/get/), [tag fields](https://developer.toshl.com/docs/tags/). The Python shapes, validation rules, and deliberate legacy compatibility above are project decisions, not claims that the server enforces them.

## Completed issue #2: bounded read retries and rate-limit metadata

Accepted in PR #15 with 384 passing independent tests on Python 3.11 and 3.14. Test baseline: 56d13fbb04b5b26e08e3bd94047445ffaa95bb32. Behaviors the contract leaves open (listed in tests/ACCEPTANCE-2.md) were decided by the implementation and are recorded in PR #15; they are not promises until a later contract freezes them. This contract supersedes the M1a rule that each call makes exactly one HTTP request. Everything else in M1a stays in force. `RetryPolicy(max_retries=0)` reproduces M1a's one-request behavior, and M1a tests that assert a single request must use it.

- Export `RetryPolicy` and `RateLimit` at package root. `ToshlClient` gains a keyword `retry: RetryPolicy | None = None`; None means `RetryPolicy()` defaults.
- `RetryPolicy` is a frozen, keyword-only dataclass: `max_retries: int = 2`, `initial_backoff: float = 0.5`, `max_backoff: float = 8.0`, `wait_budget: float = 30.0`, `sleep: Callable[[float], None] = time.sleep`, `clock: Callable[[], float] = time.time` (epoch seconds), `jitter: Callable[[], float] = random.random` (returns a value in [0, 1]). `max_retries` must be an int and not a bool (TypeError otherwise) and non-negative (ValueError). The three durations must be finite, non-negative real numbers, not bools (TypeError for wrong types, ValueError for negative or non-finite values). Validation happens at construction, before any network access.
- A call makes at most `1 + max_retries` HTTP requests. It retries only after an HTTPX connection or timeout failure (the M1a ConnectionError and TimeoutError cases) or an HTTP 429, 500, 502, 503 or 504 response. Nothing else is retried: other 4xx including 401, 403, 404, 400 and 409, 501, other 5xx, 3xx, non-200 2xx, and decode failures of a 200 response. Only GET requests exist today; future mutations are never retried by default.
- Delay before retry number k (k = 1, 2, ...): if the failed response carries a valid `Retry-After`, use it. A valid value is either a non-negative integer of delta-seconds, or an HTTP-date, converted to `max(0, date - clock())`. Otherwise use `jitter() * min(max_backoff, initial_backoff * 2 ** (k - 1))`. Call `sleep(delay)` exactly once per retry, even when the delay is 0, and never sleep after the final attempt.
- Wait budget: the delays slept within one call must not exceed `wait_budget` in total. If the next delay would exceed the remaining budget, do not sleep and do not retry: raise the current attempt's error immediately.
- When retries are exhausted or stopped, raise the error that M1a would raise for the last attempt, with the same type and attributes. Each response is closed before the next attempt. A closed client raises RuntimeError without any request or retry. Retries apply equally to owned and injected clients.
- `HTTPError.retry_after: float | None` is the parsed `Retry-After` delay of that response in seconds (HTTP-dates are converted with the policy clock, never negative), and None when the header is absent or invalid.
- `RateLimit` is a frozen dataclass with `limit: int | None` and `remaining: int | None`, parsed from `X-RateLimit-Limit` and `X-RateLimit-Remaining` (Toshl documents no reset header). Only non-negative decimal integer strings are valid; anything else gives None for that field. `client.rate_limit: RateLimit | None` is None before any response. It is updated from every HTTP response received, including error responses and attempts that are retried: set to the parsed `RateLimit` when at least one of the two headers is valid, otherwise None. Do not hardcode quota values.
- No logs by default, still. The privacy rules apply to `RetryPolicy` and `RateLimit` reprs too.

Source contract: https://developer.toshl.com/docs/ (rate limiting) and RFC 9110 section 10.2.3 (Retry-After).

## Completed foundation M1a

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

## Engineering practices

Use explicit typed public interfaces, a reusable HTTPX client, and a small separation between transport, resource methods, and parsing. Keep private helpers private. Never hardcode fixture values or detect pytest. Preserve exact money values with Decimal; do not convert currencies implicitly. Preserve unknown response fields for forward compatibility.

Tests use synthetic data, injected mock transports, and no credentials. Exercise observable public behavior and failure paths rather than private method layout. No real API calls, sleeps, or financial fixtures in normal CI. Future retries must be bounded and read-only; future pagination must reject foreign origins. Do not copy service-specific retry behavior from unrelated SDKs.

Run the workflow commands locally with an installed wheel, not only an editable checkout. CI installs exact tool versions from .github/ci-requirements.txt (bump them deliberately on a qa/ branch); HTTPX comes from the wheel's dependency range. Acceptance invocation is pytest -c /dev/null --confcutdir=<approved-tests> --disable-socket <approved-tests>. CI ignores project pytest configuration. Maintain source compatibility with Python 3.11 through 3.14; CI runs both endpoints initially. Type checks cover source; packaging checks cover wheel/sdist and import outside the checkout.

## Handoff evidence

Report branch and commit, changed paths, commands/results, requirement-to-test coverage, and any unresolved limitation. Test author supplies the observed red failure. Implementation author supplies passing results and confirms the frozen tests are unchanged. No agent may label an unrun check as passing. Do not open or merge a PR unless the task explicitly asks; QA/PM controls acceptance and integration.
