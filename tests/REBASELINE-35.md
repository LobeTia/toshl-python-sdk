# Issue #35: grids trimmed after the property tests

Cases 14,037 to 7,467. Coverage unchanged: 2025/2064 lines, 643/664 branches, none lost. Only parametrization changed (`_support.in_depth`, `one_per_key`); no assertion edited.

Reason, every group: AGENTS.md "Test budget and depth". A shared grid runs in full on one representative; the rest keep smoke cases.

| File | Trimmed | Before | After | Covered by |
|---|---|---|---|---|
| entries | model grids (malformed, dates, integers, flags, amounts) | 2,390 | 558 | same tests on `get`/`list_page`; decode property |
| entries | arguments; sequence keys; fixed messages | 904 | 190 | same tests on `list`, key `accounts` |
| entries | generic hostile targets | 215 | 77 | pagination on tags; link-safety properties |
| entries | status, retries | 90 | 34 | `get`, `list_page` |
| additional reads | budget/history model grids | 1,982 | 486 | `budgets.list`, `budgets.get`, `history.list` |
| additional reads | arguments, ids, date bounds, shapes | 1,157 | 461 | each resource's `list`/`get` |
| additional reads | generic hostile targets | 477 | 139 | `iter_all` per resource; pagination |
| additional reads | status, retries, 403 Retry-After | 252 | 76 | `budgets.list`/`get`; Retry-After properties |
| pagination | accounts and categories grids | 993 | 467 | tags; link properties |
| resources | grids off tags | 623 | 268 | tags `list` |
| entry writes | update/delete error grids | 225 | 87 | create |
| sync | checkpoint JSON; resource grids | 207 | 102 | `test_checkpoint_from_json_rejects_any_other_shape`; tags/entries |
