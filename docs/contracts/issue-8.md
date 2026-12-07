# Issue #8 (slice 1): entry writes

Create, update and delete of plain entries. Excluded: repeats, transfers, bulk writes, other resources. M1a to #7 stay in force.

## Methods

These are on `client.entries`, with scope `entries:rw` (documented, not checked):

- `create(request: EntryCreate) -> EntryCreated`: POST /entries.
- `update(request: EntryUpdate) -> Entry | None`: PUT /entries/<id>.
- `delete(id: str) -> None`: GET, then DELETE /entries/<id>.

IDs follow the #3 rules and form one path segment. No query string is sent: the repeat-only `update`/`delete` parameters, default `all`, never are.

## Request models

`EntryCreate`, `EntryUpdate` and `EntryCreated` are exported at the package root. They are frozen with private reprs and validate at construction (fixed messages).

- `EntryCreate` has keyword-only fields.
  - Required: `amount: Decimal`, `currency: str` (the code), `date: datetime.date`, `account: str`, `category: str`.
  - Optional: `desc`, `tags: Sequence[str]`, `completed: bool` and `custom: Mapping[str, object]` (wire name `extra`). Each defaults to None.
  - There is no `repeat`, `transaction`, `id` or `modified`.
- `EntryUpdate` cannot be constructed directly (TypeError). It is built only through `EntryUpdate.from_entry(entry, *, amount, currency, date, account, category, desc, tags, completed)`.
  - An omitted keyword keeps the read value.
  - `None` clears `desc`, `tags` or `completed`. On a required field, `None` raises ValueError.
  - A new `currency` drops the read `rate` and `fixed`.
  - This closes the lost-tags hazard by construction: unchanged fields are copied from the read Entry, so nothing is omitted, and therefore unset, by accident.
- `from_entry` raises `errors.UnsupportedEntryError(ToshlError)`, sending no request, when the entry:
  - has `repeat` or `transaction`;
  - has `deleted` true;
  - lacks a nonblank `modified`;
  - lacks a required field after the changes;
  - has an `extra` key other than `location`, `images`, `reminders`, `review`, `settle` or `extra`.
- Validation rules:
  - `amount`: a finite Decimal, not a bool, strictly between -10^15 and 10^15.
  - `currency`: matches `[A-Z0-9_]{2,10}`.
  - `date`: a `date`, not a `datetime`.
  - `account`, `category`: nonblank.
  - `desc`: at most 255 characters.
  - `tags`: follow the #5 sequence rules, but empty means no tags.
  - `custom`: a tree of str-keyed dicts, lists, str, int, Decimal, bool and None. Anything else raises TypeError.
  
## Wire body

- The body is UTF-8 JSON with `Content-Type: application/json`. Auth, Accept, timeouts and no-redirects follow M1a.
- Create sends only the fields that are set.
- Update sends:
  - `id`, required by the docs;
  - `modified`, verbatim;
  - every writable field that was read, plus the changes: amount, currency (`code`, `rate`, `fixed`, its `extra`), date, desc, account, category, tags, completed, `split`, `import`, and the raw `location`, `images`, `reminders`, `review`, `settle` and `extra`.
- Update never sends the read-only fields `created`, `deleted`, `currency.main_rate`, or image `path`, `filename`, `type` and `status`.
- Unset versus null: the docs say an omitted field is unset. A cleared field is therefore omitted. The SDK never sends JSON null for an entry field; nested `extra` values travel verbatim.
- Decimals, nested included, are written as their exact `str(Decimal)` token, no float. `1.10`, `-0.0` and `1E+2` are kept as written.

## Responses

- Any 2xx is success. Location headers are never followed.
- `create` returns `EntryCreated(id: str, entry: Entry | None)`.
  - `id` comes from `Location`, either `https://api.toshl.com/entries/<segment>` or `/entries/<segment>`, with no userinfo, port, query or fragment. The segment is percent-decoded.
  - A non-empty body is parsed as an Entry (#5). Without a valid Location, `id` comes from that body. If both are present they must match.
- `update` returns the parsed Entry, or None for an empty body (for example 204).
- A 2xx with an unusable body or Location raises `errors.WriteResponseError(ResponseDecodeError)`, with `status_code` and `entry_id: str | None`. It means applied, response unusable.
- Errors follow M1a, with the error id taken from the body key `id`:
  - 400 ValidationError, which covers a changed `modified`;
  - 404 NotFoundError;
  - 409 ConflictError: re-read, then rebuild with `from_entry`;
  - 5xx ServerError. Its docstring says a 5xx on a write is not proof that nothing was applied.

## Delete pre-read

`delete` reads the entry first, under RetryPolicy. If the fresh entry has `repeat` or `transaction`, it raises `UnsupportedEntryError` and sends no DELETE. A change between that read and the DELETE is a known residual race.

## Retries and uncertain outcomes

- Each POST, PUT and DELETE makes exactly one request and never sleeps, whatever the RetryPolicy. The policy governs reads only.
- `httpx.ConnectError`, `ConnectTimeout` and `PoolTimeout` mean the request was not sent. They raise the M1a ConnectionError or TimeoutError.
- Any other transport failure on a write raises `errors.WriteOutcomeUnknown(ToshlError)`.
  - It is not a ConnectionError or TimeoutError subclass, so read-retry handlers cannot swallow it.
  - Attributes: `method` (`"POST"`, `"PUT"` or `"DELETE"`), `entry_id: str | None` (None for create) and `transport_error`, which is not chained.
  - It is never retried. Callers re-read before acting.

## Privacy

Amounts, descriptions, tags, IDs, dates, `modified`, custom data, bodies and Location values never appear in any model, result or exception str/repr. No logs, output or warnings.

## Acceptance

- Coverage:
  - create: exact bodies, Decimal tokens, omitted optionals, every validation failure without a request, 201 with or without a body, hostile or mismatched Location;
  - update: preservation of every writable field, verbatim `id` and `modified`, read-only exclusion, clearing, currency change, each `UnsupportedEntryError` case, direct construction failing, no query string, 200 and 204;
  - delete: the pre-read refusal, 200 and 204, pre-read retries;
  - errors: 400 with fields, 404, 409, 429 and 5xx with exactly one write request and no sleep even when `max_retries > 0`; the outcome-unknown classification for each HTTPX failure class; unusable 2xx;
  - privacy, lifecycle and closure.
- The existing 12,343 tests stay unchanged. The test author adds only `tests/test_entry_writes_acceptance.py` and `tests/ACCEPTANCE-8.md`.
- There are no live mutation tests. Live tests need separately authorized disposable records with cleanup.

## Follow-ups (separate issues)

- Repeats with `update`/`delete` modes; transfers and companion effects.
- Location, images, reminders, split and rates on create; bulk writes.
- Accounts, categories, tags, budgets and `/me` writes.

## Decided gaps

- Create sends `currency` as `{"code": X}` and dates as `YYYY-MM-DD`. `amount` accepts `Decimal` or `int` (converted exactly), never float. Date arguments follow #5 (`date` and subclasses, not `datetime`).
- Only None is omitted. Values such as `[]`, `{}` and `""` are sent as given; `None` on desc, tags or completed means unset (omitted).
- Copied read values are sent exactly as read: never trimmed, truncated, normalized or re-validated. Validation applies only to explicit changes. This includes long `desc` values and whitespace in IDs and tags.
- Nested parts keep unknown keys: on update, `currency.extra`, `split.extra` and `import.extra` go back merged into their objects. `split` and `import` omit only None subfields. Images keep every key except the four read-only ones.
- Currency: setting the same code is no change (rate, fixed and extra stay). A different code sends exactly `{"code": new}`.
- `custom` and other free-form values accept only dict (str keys), list, str, int, bool, None and finite Decimal. They are deep-copied when the request is built. Cycles and non-finite numbers raise ValueError before anything is sent.
- A wrong request type passed to create or update raises TypeError.
- delete refuses only entries with `repeat` or `transaction`. Its pre-read follows #5 get. A pre-read whose `id` differs from the requested ID raises ResponseDecodeError and sends no DELETE.
- Location: absent means the id comes from the body. Present but unusable (any port including 443, a trailing-dot host, a trailing slash, extra segments, or a segment decoding to blank, `.` or `..`) raises WriteResponseError, even if the body is usable. When the id is unverified (unusable Location, mismatch or bad body), `WriteResponseError.entry_id` is None.
- An update 2xx body whose `id` differs from the request raises WriteResponseError. A body that is empty or only whitespace counts as empty: update returns None and create takes the id from Location.
- Transport failures: only ConnectError, ConnectTimeout and PoolTimeout mean not sent. Every other failure is WriteOutcomeUnknown, whatever the HTTP status: any other httpx exception, including UnsupportedProtocol, ProxyError and failures while reading a response body, and any OSError.
- Writes update `client.rate_limit` from any response received. A Retry-After on a write error is parsed into `retry_after` but never causes a sleep or retry.
- WriteResponseError, UnsupportedEntryError and WriteOutcomeUnknown are raised without chaining (`__cause__` None, context suppressed), so no body or request is reachable through the exception chain. WriteOutcomeUnknown keeps `transport_error` as in M1a.
- For update errors, `WriteResponseError.entry_id` is the request's entry ID, including when the response carries another id.
- Docstrings for the scope, the ServerError caveat and the 409 guidance are checked by QA/PM, not by tests.

- A full PUT through `from_entry` only. There is no merge-style patch (milestone 4).
- `delete` takes an id and pre-reads it, because the repeat and transfer check needs fresh data.
- Unknown entry fields block updates instead of being dropped.
- A 202 counts as success: the docs say related data updates asynchronously.

## Unspecified

- Whether a given validation failure is TypeError or ValueError, where this contract does not name it.
- delete of an entry whose pre-read is a tombstone.
- How delete treats a non-empty 2xx body (it still returns None or raises WriteResponseError).

- JSON key order and whitespace.
- Whether Toshl accepts the nested read-only subfields that are not documented.
- Which validation error wins when several apply.
- Server effects on `review`, `settle`, `split` and `import`.

Verified primary references: [create entry](https://developer.toshl.com/docs/entries/create/), [update entry](https://developer.toshl.com/docs/entries/update/), [delete entry](https://developer.toshl.com/docs/entries/delete/), [entry fields](https://developer.toshl.com/docs/entries/), [API overview](https://developer.toshl.com/docs/), [errors](https://developer.toshl.com/docs/errors/). Python shapes, errors and failure classification are project decisions.
