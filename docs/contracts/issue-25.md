# Issue #25: category and tag writes

Create, update and delete of categories and tags on the #8 write machinery. Excluded: merge, sums, bulk, changing `custom` or `name_override` on update. M1a to #8 stay in force; #8 rules apply unless replaced here.

## Methods

Scopes `categories:rw` and `tags:rw` are documented, not checked.

- `client.categories.create(request: CategoryCreate) -> CategoryCreated`: POST /categories.
- `client.categories.update(request: CategoryUpdate) -> Category | None`: PUT /categories/<id>.
- `client.categories.delete(id: str, *, confirm_linked_effects: bool) -> None`: GET, then DELETE /categories/<id>.
- `client.tags.create(request: TagCreate) -> TagCreated`, `update(request: TagUpdate) -> Tag | None` and `delete(id, *, confirm_linked_effects)`, on /tags the same way.

IDs follow #3. No query string is sent.

## Request models

All six are exported at the package root, frozen, with private reprs, and validate at construction like #8.

- `CategoryCreate(*, name: str, type: str, custom: Mapping[str, object] | None = None)`.
- `TagCreate(*, name: str, type: str, category: str | None = None, custom: ... = None)`.
- `CategoryUpdate.from_category(category, *, name, type)` and `TagUpdate.from_tag(tag, *, name, type, category)`. Direct construction raises TypeError. An omitted keyword keeps the read value. `None` on `name` or `type` raises ValueError; `None` on a tag's `category` clears it.
- `CategoryCreated(id, category: Category | None)` and `TagCreated(id, tag: Tag | None)`.
- Validation: `name` a nonblank str of at most 255 characters; `type` exactly `expense` or `income`; `category` a nonblank str; `custom` per #8.
- `from_category` and `from_tag` raise the new `errors.UnsupportedResourceError(ToshlError)`, sending nothing, when the record:
  - has `deleted` true or lacks a nonblank `modified`;
  - has a read `type` other than `expense` or `income`, even when a type change is requested;
  - lacks `name` after the changes;
  - is a tag with `meta_tag` true;
  - has an extra key outside `name_override`, `extra`, `counts`, plus `count` and `meta_tag` for tags.

## Wire body

- Create sends `name`, `type`, and, when set, `category` and `extra` (from `custom`).
- Update sends `id`, `modified` verbatim, `name`, `type`, and, when read or set, `category`, raw `name_override` and raw `extra`.
- Update never sends the read-only `deleted`, `counts`, `count` or `meta_tag`.
- A cleared field is omitted; JSON null is never sent for a top-level field.

## Responses

- Any 2xx is success. Docs: create 201 with Location, update 200 with the body, delete 204.
- Location rules are those of #8 with prefixes `https://api.toshl.com/categories/` and `/categories/`, or `.../tags/` and `/tags/`. A Location that names the other resource is unusable.
- Bodies parse as #3 models.
- `WriteResponseError` and `WriteOutcomeUnknown` are reused. Their `resource_id` carries the category or tag ID under the #8 rules; `entry_id` is None for these resources.

## Delete and linked effects

The docs say only "Some related data is updated asynchronously". What happens to entries in a deleted category, to tags whose primary category it was, to budgets, or to entries carrying a deleted tag is undocumented. Delete is therefore supported only with explicit acknowledgement:

- `confirm_linked_effects` must be exactly `True`. Omitted raises TypeError; any other value raises ValueError. No request is sent.
- The docstring states that linked effects are undocumented and applied server-side, maybe asynchronously.
- Delete then pre-reads under RetryPolicy (#3 get). It raises `UnsupportedResourceError`, sending no DELETE, for a category or tag whose `type` is not `expense` or `income`, a deleted record, or a tag whose `meta_tag` is anything other than false, 0, null or absent. A pre-read whose `id` differs raises ResponseDecodeError.

## Errors, retries, privacy

#8 applies unchanged: one request per write, no sleep, the not-sent classification, 400/404/409/429/5xx mapping, no exception chaining, and `rate_limit` updates. Names, IDs, `modified`, category links, custom data, bodies and Location values never appear in any str or repr. No logs, output or warnings.

## Acceptance

- Coverage, per resource:
  - create: exact bodies, omitted optionals, each validation failure with no request, 201 with or without a body, hostile, mismatched or cross-resource Location;
  - update: verbatim `id`, `modified`, `name_override` and `extra`; read-only exclusion; clearing a tag's `category`; each refusal; direct construction failing; 200 and 204;
  - delete: missing, False and non-bool confirmation; system and meta-tag refusals; pre-read id mismatch; pre-read retries; 200 and 204;
  - errors, transport classification, unusable 2xx, privacy, lifecycle, closure.
- All existing tests at the pinned baseline stay unchanged. The test author adds only `tests/test_category_tag_writes_acceptance.py` and `tests/ACCEPTANCE-25.md`.
- No live mutation tests.

## Decided gaps

- UnsupportedResourceError is raised without chaining (`__cause__` None, context suppressed), as #8's errors.
- UnsupportedResourceError is neither an HTTPError nor a ResponseDecodeError: it represents a local eligibility refusal, not an HTTP or parsing failure.
- Unsupported read types: update and delete refuse (UnsupportedResourceError, nothing sent) any category whose read `type` is not exactly `expense` or `income`, including missing, null, non-string and `system`. A requested type change does not lift the refusal. The same rule applies to tags.
- Tag delete proceeds only when the read `meta_tag` is false, 0, null or absent; any other value (true, 1, strings, lists) is refused.
- Delete refuses a pre-read with `deleted` true or legacy 1 (UnsupportedResourceError, no DELETE).
- A pre-read that fails (transport error after the read retries, non-200, bad body) raises the M1a read error and sends no DELETE; it is never WriteOutcomeUnknown.
- `from_category` given a non-Category and `from_tag` given a non-Tag raise TypeError.
- An invalid string ID raises ValueError; a non-string ID raises TypeError, following the #3 segment rules.
- A read tag `category` of `""` is sent back as `""` (#8: values read are sent verbatim; only None is omitted).
- An empty `Location` header counts as present and unusable (WriteResponseError).
- An update 2xx body with the request's id but invalid fields raises WriteResponseError.
- Writes never sleep by any means: neither the policy's sleep nor `time.sleep`.
- Update applies the same `meta_tag` allowlist as delete: false, 0, null or absent; any other value is refused.
- A read `name` of `""` or whitespace is preserved verbatim under #8. Missing or null means "lacks name" unless a requested replacement supplies it.
- Read response parsing precedes write eligibility checks. A malformed known field (such as a non-string `type`) raises ResponseDecodeError under #3; UnsupportedResourceError applies to an otherwise parsed record or a directly constructed read model.
- Acceptance tests may temporarily instrument `time.sleep` to detect forbidden waits; this does not permit replacing SDK behavior or adding implementation stubs.

- WriteResponseError and WriteOutcomeUnknown gain a `resource_id: str | None` attribute: the ID of the written record for every resource (None when unverified, as in #8). For entries it equals `entry_id`, which stays for compatibility. Category and tag errors set `resource_id`; their `entry_id` is None.

- The 255 name limit comes from the create and update pages. The resource pages say 100; the server may answer 400.
- The category resource page marks `counts` read/write, but every subfield is read-only, so `counts` is never sent.
- The tag example shows `count` and `"deleted": 0`; both are read as in #3, and `count` is never sent.
- `custom` cannot be changed on update. Read `extra` goes back verbatim, keeping the #8 rule that updates are built only from a read model.
- The confirmation flag is chosen over excluding delete: it keeps the API symmetric and makes an undocumented effect an explicit caller decision.
- Category type `system` and meta tags are refused because writes accept only `expense` or `income` and `meta_tag` is undocumented.

## Unspecified

- Server effects of delete on entries, tags and budgets.
- Whether a tag's `type` must match its category's type.
- Whether changing a category `type` is accepted.
- TypeError versus ValueError where not named; error precedence; JSON key order.
- How delete treats a pre-read tombstone or a non-empty 2xx body.
- Any inheritance relationship between UnsupportedResourceError and UnsupportedEntryError beyond the required ToshlError base.
- Whether unknown extra keys on a delete pre-read cause additional refusals.

Verified primary references: [category fields](https://developer.toshl.com/docs/categories/), [create category](https://developer.toshl.com/docs/categories/create/), [update category](https://developer.toshl.com/docs/categories/update/), [delete category](https://developer.toshl.com/docs/categories/delete/), [tag fields](https://developer.toshl.com/docs/tags/), [create tag](https://developer.toshl.com/docs/tags/create/), [update tag](https://developer.toshl.com/docs/tags/update/), [delete tag](https://developer.toshl.com/docs/tags/delete/), [API overview](https://developer.toshl.com/docs/), [errors](https://developer.toshl.com/docs/errors/).
