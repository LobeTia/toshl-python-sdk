# Issue #3 Account category and tag reads

Implemented in PR #16 with independent test baseline 654a59d67fc32a9b6668cec9d00f9885856e20c6. QA/PM independently validated all 1,221 installed-wheel tests; required CI checks gate merge.

This contract adds single-page reads; issue #4 owns automatic pagination and page metadata. The earlier plan's Page return shape is deferred: for this issue `list()` returns a plain typed list for one requested page. Future pagination must preserve that method or introduce a separately named page API. No Link following or sync checkpoint promises in this issue.

## Resources and queries

Add `client.accounts`, `client.categories`, and `client.tags`. Each exposes `get(id: str)` returning Account, Category, or Tag and keyword-only `list(...)` returning list of the corresponding model. Use GET /accounts, /categories, /tags and GET /<resource>/<id>. Required scopes are accounts:r, categories:r, tags:r respectively; document them, do not attempt to validate a token's remote grants locally.

- Common list arguments: `page: int = 0`, `per_page: int = 200` (tags default 50), `since: str | None = None`, `include_deleted: bool | None = None`, `ids: Sequence[str] | None = None`.
- Accounts additionally accepts `status: str | None = None` (active, inactive, archived).
- Categories additionally accepts `type: str | None = None` (expense, income), `search: str | None = None`.
- Tags additionally accepts `type: str | None = None` (expense, income), `search: str | None = None`, `categories: Sequence[str] | None = None`, `used_with_tags: Sequence[str] | None = None`, `used_with_tags_min: int | None = None`, `used_with_categories: Sequence[str] | None = None`.
- Always send page and per_page; omit optional None values. Encode booleans as lowercase true/false and sequences as comma-separated strings. An empty sequence emits an empty query value (not omission); categories=[] specifically asks for unlinked tags. Preserve order and literal filter values; do not strip, normalize, or parse opaque since values.
- Validate before sending: page is a non-bool int >=0; per_page a non-bool int in 10..500; used_with_tags_min, when supplied, a non-bool int >=1 and requires a nonempty used_with_tags sequence. Wrong types raise TypeError, out-of-range/invalid values raise ValueError. Optional strings must be strings; since must not be empty or whitespace-only; search may be empty. Restrict query status/type to documented values, while unknown response enum strings remain valid. include_deleted accepts only bool or None.
- Sequence parameters accept sequences of nonblank strings, not bare str/bytes; comma-containing elements are rejected to avoid ambiguous wire values. Reject invalid element types with TypeError and blank/comma-containing values with ValueError. Empty sequences are valid. Do not silently drop duplicates.
- get IDs must be nonblank strings, not '.' or '..'; reject wrong types with TypeError and these invalid strings with ValueError before network access. Encode any other ID as one path segment: slash, percent, question mark, hash, and Unicode must never alter resource path, query, or host. Preserve the literal ID without trimming it.

## Response models

Export Account, Category, Tag, and Currency from toshl_sdk. Use typed dataclasses with privacy-safe str/repr. All resource models require a string id; optional known fields default to None for missing or explicit null. No need to reject empty response IDs (the server schema only promises a string). Require an object for get and an array of objects for list; reject the whole response if any element is malformed. Empty lists are valid; preserve order and duplicate IDs.

- Common Account/Category/Tag fields: id: str; name: str | None; modified: str | None (opaque); deleted: bool | None; extra: dict[str, object]. For deleted, accept JSON booleans and legacy integer 0/1, normalizing to bool. Reject all other non-null values including 0.0/1.0; Toshl tag examples contain integer 0 despite the boolean property definition.
- Account additionally has type: str | None, status: str | None, balance: Decimal | None, initial_balance: Decimal | None, limit: Decimal | None, currency: Currency | None.
- Category additionally has type: str | None. Usage counts and other fields remain in extra until promoted by a later contract.
- Tag additionally has type: str | None and category: str | None. Both documented counts and the older count field remain in extra.
- Currency requires code: str; rate: Decimal | None, main_rate: Decimal | None, fixed: bool | None, extra: dict[str, object]. Missing or null account currency becomes None; any supplied non-null currency must be an object with a string code. Do not restrict currency codes or response type/status to a closed enum.
- Money/rates accept JSON integer or fractional numeric values, convert both exactly to Decimal, and reject bool/string/non-finite values. Optional string and bool fields accept only their declared type or null (deleted has the legacy exception above). Wrong response types raise ResponseDecodeError, without retries.
- extra contains every unknown key with its original decoded value, including any server key literally named extra nested under model.extra['extra']. Recursively retain fractional JSON numbers as Decimal and integer values as int. Never mutate input response data or perform currency conversion. Minimal tombstones such as {"id":"x","deleted":true} are valid.

## Shared transport and validation

All six read methods share existing auth/version headers, default and explicit timeouts, disabled redirects, owned/injected lifecycle, bounded GET retries, error details, and client.rate_limit updates. Refactor internal transport as needed without duplicating request/retry logic. A list call retrieves only the requested page (plus eligible retries), even if Link advertises another page. Only HTTP 200 is a valid resource success. Decode/model failures never retry. No SDK logs by default. Names, balances, query contents, IDs, extra fields, and tokens must not appear in model/resource reprs or exception str/repr; explicit attributes still expose data to callers. Client closure prevents further requests through these resources.

Acceptance must cover all three resources, list/get wire contracts, query validation/encoding, defaults, unknown fields/enums, nulls/tombstones, exact money, malformed payloads, ID path safety, auth/redirect boundaries with injected clients, retries/rate limits/errors, and lifecycle. Existing 384 tests remain unchanged and passing. Test author adds tests/test_resources_acceptance.py and tests/ACCEPTANCE-3.md only; no edits to historical acceptance tests. QA/PM alone updates the final pin.

Verified primary references: [accounts list](https://developer.toshl.com/docs/accounts/list/), [accounts get](https://developer.toshl.com/docs/accounts/get/), [account fields](https://developer.toshl.com/docs/accounts/), [categories list](https://developer.toshl.com/docs/categories/list/), [categories get](https://developer.toshl.com/docs/categories/get/), [category fields](https://developer.toshl.com/docs/categories/), [tags list](https://developer.toshl.com/docs/tags/list/), [tags get](https://developer.toshl.com/docs/tags/get/), [tag fields](https://developer.toshl.com/docs/tags/). The Python shapes, validation rules, and deliberate legacy compatibility above are project decisions, not claims that the server enforces them.
