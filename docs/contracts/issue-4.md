# Completed issue #4: safe lazy pagination and page metadata

Accepted in PR #17 with 2,593 passing independent tests on Python 3.11 and 3.14. Test baseline: 641400f1815a86a1bb24e14d91f58adb53746286. Behaviors the contract leaves open (tests/ACCEPTANCE-4.md) were decided by the implementation and are recorded in PR #17; they are not promises until a later contract freezes them.

Adds a page API and lazy iteration for accounts, categories and tags. Issue #3's `list()` is unchanged: one requested page, plain list, no Link following. Entries (#5) must reuse the same machinery. No sync checkpoint promises, no conditional requests (ETag/If-None-Match); 304 stays an HTTPError as today.

## Public API

- Export `Page` at package root and `PaginationError` from `toshl_sdk.errors`.
- `Page[T]` is a frozen generic dataclass: `items: list[T]`, `page: int` (requested page), `next_page`, `previous_page`, `first_page`, `last_page: int | None` (page numbers from Link relations), `rate_limit: RateLimit | None`, `toshl_modified: str | None`.
- Each of `client.accounts`, `client.categories`, `client.tags` gains, with exactly the keyword arguments, defaults and validation of its `list()`:
  - `list_page(...) -> Page[T]`: one page (plus eligible retries); never follows links.
  - `iter_pages(..., max_pages: int = 10_000) -> Iterator[Page[T]]`.
  - `iter_all(..., max_pages: int = 10_000) -> Iterator[T]`: items of `iter_pages` in server order, preserving duplicates.
- `page` is the start page for the iterators. `max_pages` must be a non-bool int (TypeError) and >= 1 (ValueError).

## Metadata

- `rate_limit` is parsed from that page's final HTTP response with the issue #2 rules; `client.rate_limit` keeps updating as before.
- `toshl_modified` is the `Toshl-Modified` value verbatim as an opaque string: no date parsing, trimming beyond HTTP header parsing, or synthesis. None when absent, empty, or present as more than one header field. Never an error.
- Link parsing follows RFC 8288 across all `Link` fields: `<target>` then `;`-separated parameters; `rel` may hold several space-separated, case-insensitive relation types. Recognised: `next`, `previous` (alias `prev`), `first`, `last`; others ignored.
- A relation's page number comes from a target that passes the safety rules below and has exactly one `page` query parameter of ASCII digits.

## Following next links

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

## Laziness, retries, lifecycle

- Validation happens at call time. No request is sent until the first `next()`, then one page request at a time, only when the previous page's items are exhausted.
- Breaking out, or closing the iterator, sends no further requests.
- Each page request uses the client's RetryPolicy independently: its own `1 + max_retries` attempts and its own wait budget. Decode, model and pagination failures never retry.
- A failure mid-iteration propagates. Already-yielded items stay yielded, with no resume promise.
- After `client.close()`, items already received still yield and the next page fetch raises RuntimeError without network access.
- Response bodies must be arrays of valid models, as in issue #3 (ResponseDecodeError otherwise).

## Errors and privacy

- `PaginationError` subclasses `ResponseDecodeError`. Its `reason` attribute is one of `"malformed"`, `"unsafe"`, `"repeated"`, `"limit"`. Messages are fixed text.
- No link URL, query, host, `Toshl-Modified` value or item data appears in exception, `Page` or iterator str/repr. `Page` repr shows only the item count and page numbers.
- No logs.

## Implementation constraints

- One resource-agnostic internal helper takes the path, effective query and model parser. Request and retry logic is reused from `_Transport`, not duplicated.

## Acceptance

- Coverage:
  - all three resources, multiple pages, relative and absolute links, filter preservation (including `per_page`, `ids`, `since`, an empty `categories`), and empty or short pages with a successor;
  - link parsing (multiple fields, multi-valued rel, unknown rels, quoting);
  - hostile targets (foreign host, http, port, userinfo, protocol-relative, other path), checking that no request reaches them;
  - repeated pages, the page bound, laziness and early termination, per-page retries and rate limits, `Toshl-Modified` edge cases, closure mid-iteration, and privacy.
- The existing 1,221 tests stay unchanged and passing. The test author adds only `tests/test_pagination_acceptance.py` and `tests/ACCEPTANCE-4.md`.

Verified primary references: [API overview: pagination, Link, rate limits](https://developer.toshl.com/docs/), [sync: Toshl-Modified, since](https://developer.toshl.com/docs/sync/), [caching](https://developer.toshl.com/docs/caching/), [accounts list](https://developer.toshl.com/docs/accounts/list/), [categories list](https://developer.toshl.com/docs/categories/list/), [tags list](https://developer.toshl.com/docs/tags/list/), [RFC 8288](https://www.rfc-editor.org/rfc/rfc8288). The docs show only relative, page-only Link examples on /entries and a single Toshl-Modified example. Filter merging, the safety rules, the page bound, the treatment of non-next relations and the header edge cases are project decisions, not server guarantees.
