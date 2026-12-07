# Issue #4 acceptance handoff

Contract: the "Issue #4: safe lazy pagination and page metadata" section of
AGENTS.md at `749d87593b221fa49ab5af4d812de782276ca2da` (head of draft PR #17),
with the M1a, issue #2 and issue #3 contracts that stay in force. Branch:
`qa/4-pagination`. This handoff adds only `tests/test_pagination_acceptance.py`
and this report; the 1,221 historical tests are unchanged.

## Requirement-to-test map

Every test runs for accounts, categories and tags. "Iterators" means both
`iter_pages` and `iter_all`. A recording `httpx.MockTransport` answers scripted
steps in order, fails the test on any unscripted request, and every test that
follows links checks that each recorded request went to `https://api.toshl.com`
plus the resource path with SDK auth, Accept and timeout.

| Requirement | Tests |
| --- | --- |
| `Page` export, frozen generic dataclass, listed fields; `PaginationError` subclasses `ResponseDecodeError` | `test_page_and_pagination_error_exports`, `test_list_page_one_request_with_metadata` |
| Same keyword arguments, defaults and validation as `list()`; `max_pages=10_000`; keyword-only; unknown keywords rejected | `test_signatures_mirror_list`, `test_keyword_only_and_exact_arguments`, `test_invalid_arguments_rejected_at_call_time`, `test_effective_filters_win_and_link_keys_append` (first request equals `list()` wire query) |
| `list_page`: one page plus eligible retries, never follows, metadata from final response; `list()` unchanged | `test_list_page_one_request_with_metadata`, `test_list_page_retries_and_uses_final_response_metadata`, `test_list_is_unchanged_plain_single_page` |
| Multiple pages, relative (`?page=`, `/path`, `path`) and absolute links, port 443, host case | `test_iterates_multiple_pages` |
| Effective filters win, only `page` replaced, absent link keys appended in link order, from the original query on every page; `per_page`, `ids`, `since`, empty `categories` | `test_effective_filters_win_and_link_keys_append`, `test_empty_categories_and_comma_target_survive` |
| Continue after short or empty pages, stop only when no `next` | `test_short_and_empty_pages_continue_until_no_next` |
| Start page, server order, duplicates preserved | `test_start_page_and_server_order_with_duplicates` |
| RFC 8288 parsing: several fields, lists in one field, multi-valued and case-insensitive rel, `prev` alias, unknown rels, token and quoted values, quoted commas and semicolons, quoted-pair, commas in targets, OWS/BWS, first `rel` wins, digits with leading zeros | `test_link_relations` |
| Invalid `first`/`previous`/`last` only null that field | `test_link_relations` (`invalid-non-next-relations`, `unsafe-non-next-relations`) |
| Syntactically invalid header: every relation None in `list_page`; `malformed` in iterators, no request | `test_malformed_link_header_gives_no_relations_in_list_page`, `test_malformed_link_header_stops_iteration` |
| Hostile targets (foreign host, host suffix, trailing dot, subdomain, IP, http, other scheme, port, userinfo, protocol-relative, other path, trailing slash, percent-encoded path, path case, fragment, whitespace, control, backslash); next without a valid page | `test_invalid_next_is_none_in_list_page`, `test_invalid_next_is_never_requested` (on the first and on a later page) |
| Duplicate link query keys are `malformed` | `test_duplicate_link_query_keys_are_malformed` |
| Several distinct `next` targets raise; identical ones count as one | `test_several_distinct_next_targets_stop`, `test_identical_next_targets_are_one_next` |
| Visited page numbers including the start page (`repeated`) | `test_repeated_page_is_never_requested` |
| Page bound (`limit`), exactly `max_pages` allowed, `max_pages` validation at call time | `test_page_bound_stops_before_extra_request`, `test_page_bound_allows_exactly_max_pages`, `test_max_pages_validated_at_call_time` |
| Laziness: no request before first `next()`, one page at a time after items run out | `test_iter_all_is_lazy_per_page`, `test_iter_pages_is_lazy_per_page` |
| Break or `close()` sends nothing more | `test_early_termination_sends_nothing_more` |
| Per-page attempts, wait budget, backoff count; per-page and client rate limit | `test_each_page_has_own_attempts_budget_and_rate_limit`, `test_backoff_restarts_for_each_page`, `test_retry_exhaustion_mid_iteration_propagates`, `test_page_rate_limit_parsing` |
| Decode/model failures never retry; arrays of valid models; mid-iteration failures propagate after yielded items | `test_decode_failures_mid_iteration_never_retry`, `test_first_page_decode_failure_never_retries`, `test_http_errors_mid_iteration_propagate` |
| 304 stays `HTTPError`; no conditional request headers; no redirects | `test_http_errors_mid_iteration_propagate`, `test_no_conditional_requests_on_later_pages` |
| Injected client base URL, auth, params, redirects and timeout cannot change later pages | `test_injected_client_cannot_redirect_later_pages` |
| `Toshl-Modified`: verbatim, opaque, absent, empty, two fields, per page, never an error | `test_toshl_modified`, `test_toshl_modified_is_per_page` |
| Closure mid-iteration (owned, injected, context exit) and closed client | `test_close_mid_iteration_yields_received_items_only`, `test_context_exit_mid_iter_pages_blocks_next_fetch`, `test_closed_client_sends_nothing` |
| `reason` values, fixed messages, no link, query, host, `Toshl-Modified` or item data in exception, `Page` or iterator str/repr; `Page` repr shows count and page numbers; no logs | `test_pagination_error_is_fixed_and_private`, `test_page_repr_shows_only_count_and_page_numbers`, `test_iteration_emits_no_sdk_logs` |

Case count: 1,372 new cases in 44 test functions.

No real network, credentials, sleeps or wall clock: retries inject `sleep`,
`clock` and `jitter`, and the default test policy fails on any sleep. No skips,
xfails, hooks, conftest, stubs or monkeypatching. New names are looked up on the
real `toshl_sdk` module at test run time, so the file collects against today's
SDK and fails on the missing API.

## Observed red evidence

Run on 2026-12-07 with Python 3.11.14 in a fresh temp venv built from
`.github/ci-requirements.txt` (build 1.6.1, mypy 2.4.1, packaging 26.4,
pytest 9.2.0, pytest-socket 0.8.1, ruff 0.17.6, twine 7.0.0); HTTPX 0.29.0 came
from the wheel's range. The wheel was built from the checkout at the contract
commit and installed into that venv; import resolved to the venv's
site-packages. Tests ran from a copy of `tests/` in the temp dir:

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -p pytest_socket -c /dev/null \
  --confcutdir=<tmp>/tests --disable-socket <tmp>/tests
```

```text
1369 failed, 1224 passed in 16.50s
```

All 1,369 failures are in the new file and all are the missing API:

```text
574 AttributeError: '_<Resource>' object has no attribute 'iter_pages'
484 AttributeError: '_<Resource>' object has no attribute 'iter_all'
310 AttributeError: '_<Resource>' object has no attribute 'list_page'
  1 AttributeError: module 'toshl_sdk' has no attribute 'Page'
```

The 1,224 passes are the 1,221 historical tests plus the three
`test_list_is_unchanged_plain_single_page` cases, which check behavior issue #3
already provides. With the new file removed, the same command gives
`1221 passed`. All 2,593 tests collected; no collection errors. These red
results prove the API is missing, not that the downstream assertions are right
against a working implementation.

Static checks, all passing: `ruff format --check --isolated tests`,
`ruff check --isolated --select E4,E7,E9,F tests`, `python -m compileall -q tests`.

## Contract gaps (not tested, or tested loosely)

1. Reason for some link defects. The contract maps syntax errors, duplicate
   link keys, unsafe targets, repeats and the bound to reasons, but not
   "several distinct next targets", "next lacks a valid page", or targets with
   whitespace, control characters or backslashes (a parser may call these
   either malformed or unsafe). Tests accept `malformed` or `unsafe` there.
2. Error timing. The contract does not say whether the PaginationError comes
   before or after the offending page (or its items) is yielded. Tests accept
   either, but check that earlier pages were yielded and no extra request was
   sent.
3. In `list_page`, whether several distinct `next` targets, duplicate link
   query keys, or a `next` equal to the requested page give `next_page=None`.
   Not tested.
4. Distinctness of targets: compared raw or after resolution. Only clearly
   different targets are tested.
5. Dot segments (`/x/../tags`, `./tags`), same-host protocol-relative links
   (`//api.toshl.com/...`), `https:/tags` without authority, empty port, empty
   userinfo, empty fragment, scheme case and percent-encoded digits in `page`
   are not covered: the raw-path and resolution rules leave them open.
6. Empty Link field values and empty list elements (RFC 9110 `#` rule), and a
   trailing `;` without a parameter, are not tested as valid or invalid.
7. `Toshl-Modified` with leading or trailing whitespace, or whitespace only:
   "trimming beyond HTTP header parsing" depends on which layer parses headers
   with a mock transport. Not tested. `Toshl-Modified` on a retried page is not
   tested (only `rate_limit` is stated to come from the final response).
8. Precedence when several stop conditions hold at once (for example the bound
   is reached and `next` is also unsafe). Not tested.
9. `Page` may carry fields beyond the listed eight; the tests check a subset.
   `Page` equality and the exact repr format are not specified.
10. Whether calling an iterator on a closed client raises at call time or on the
    first `next()`. Tests accept either.
11. The default `max_pages=10_000` is checked through the signature only, not by
    fetching 10,000 pages.
12. Not black-box testable, left for source review: one resource-agnostic
    internal helper, reuse of `_Transport` request and retry logic, and reuse
    by entries (#5).

## Limits

Python 3.14 was not run locally. CI stays on the previous pin until QA/PM
updates it, so a green draft run does not prove issue #4 acceptance. QA/PM
reviews and freezes the pushed test commit before the implementation author
starts.
