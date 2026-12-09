"""Async resources: thin shells over the shared specs.

Queries, validation, request plans and result parsing live in the ``_*Spec``
classes of the sync modules. This module adds only the awaits. The read methods
are derived from their sync twins (``_twin_*``), so names, parameters and
defaults cannot drift apart; the write methods are written out and take their
sync twin's docstring (``_doc_from``).
"""

import builtins
import datetime
import inspect
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from typing import Any, TypeVar, cast

from ._account_writes import AccountCreate, AccountCreated, AccountUpdate
from ._async_pagination import _AsyncPaginator
from ._async_sync import AsyncSyncRun
from ._async_transport import _AsyncTransport
from ._budget_models import (
    Budget,
    BudgetHistory,
    Summary,
    SupportedCurrency,
    _parse_currencies,
    _parse_history,
    _parse_summary,
)
from ._budget_writes import BudgetCreate, BudgetCreated, BudgetUpdate
from ._budgets import (
    _BudgetHistory,
    _Budgets,
    _BudgetsSpec,
    _Currencies,
    _CurrenciesSpec,
    _HistorySpec,
    _Summary,
    _SummarySpec,
)
from ._category_tag_writes import (
    CategoryCreate,
    CategoryCreated,
    CategoryUpdate,
    TagCreate,
    TagCreated,
    TagUpdate,
)
from ._entries import _Entries, _EntriesSpec
from ._entry_models import Entry
from ._entry_writes import EntryCreate, EntryCreated, EntryUpdate
from ._models import Account, Category, Tag
from ._pagination import Page, _check_max_pages
from ._profile import Profile, _parse_profile
from ._resources import (
    _SYNC_IGNORE,
    _Accounts,
    _AccountsSpec,
    _Categories,
    _CategoriesSpec,
    _ReadBase,
    _Tags,
    _TagsSpec,
)
from ._sync import SyncCheckpoint

_Model = TypeVar("_Model")
_Method = TypeVar("_Method", bound=Callable[..., object])


def _arguments(
    signature: inspect.Signature, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> tuple[Any, dict[str, Any]]:
    """Bind a call to the sync signature, fill defaults, split off ``self``."""
    bound = signature.bind(*args, **kwargs)
    bound.apply_defaults()
    arguments = dict(bound.arguments)
    owner = arguments.pop(next(iter(signature.parameters)))
    return owner, arguments


def _adopt(method: Callable[..., Any], sync: Callable[..., Any]) -> None:
    """Make ``method`` report the sync twin's name, docs and signature."""
    method.__name__ = sync.__name__
    method.__qualname__ = sync.__qualname__
    method.__doc__ = sync.__doc__
    method.__wrapped__ = sync  # type: ignore[attr-defined]


def _doc_from(sync: Callable[..., object]) -> Callable[[_Method], _Method]:
    """Give a written-out async method its sync twin's docstring."""

    def decorate(method: _Method) -> _Method:
        method.__doc__ = sync.__doc__
        return method

    return decorate


def _twin_call(
    sync: Callable[..., object], impl: Callable[..., Awaitable[Any]]
) -> Callable[[_Method], _Method]:
    """The coroutine twin of a sync method, run by ``impl(self, **arguments)``.

    The decorated stub only declares the public signature; the twin replaces it.
    """
    signature = inspect.signature(sync)

    def decorate(stub: _Method) -> _Method:
        async def method(*args: Any, **kwargs: Any) -> Any:
            owner, arguments = _arguments(signature, args, kwargs)
            return await impl(owner, **arguments)

        _adopt(method, sync)
        return cast(_Method, method)

    return decorate


def _twin_plain(
    sync: Callable[..., object], impl: Callable[..., Any]
) -> Callable[[_Method], _Method]:
    """The twin of a method that returns an async iterator or sync run.

    Plain methods validate at call time. The decorated stub only declares the
    public signature; the twin replaces it.
    """
    signature = inspect.signature(sync)

    def decorate(stub: _Method) -> _Method:
        def method(*args: Any, **kwargs: Any) -> Any:
            owner, arguments = _arguments(signature, args, kwargs)
            return impl(owner, **arguments)

        _adopt(method, sync)
        return cast(_Method, method)

    return decorate


class _AsyncReadResource(_ReadBase[_Model]):
    """Async reads of one resource; the ``_impl`` methods back the twins."""

    _params: Callable[..., dict[str, str]]
    _sync_params: Callable[..., dict[str, str]]

    def __init__(
        self, transport: _AsyncTransport, path: str, model: type[_Model]
    ) -> None:
        super().__init__(path, model)
        self._transport = transport

    async def _get(self, id: str) -> _Model:
        return self._parse(await self._transport.get(self._member(id)))

    def _pages(self, params: dict[str, str]) -> _AsyncPaginator[_Model]:
        return _AsyncPaginator(self._transport, self._path, params, self._parse)

    async def _list_impl(self, **query: Any) -> builtins.list[_Model]:
        return (await self._pages(self._params(**query)).page()).items

    async def _list_page_impl(self, **query: Any) -> Page[_Model]:
        return await self._pages(self._params(**query)).page()

    def _iter_pages_impl(
        self, *, max_pages: int, **query: Any
    ) -> AsyncGenerator[Page[_Model], None]:
        params = self._params(**query)
        _check_max_pages(max_pages)
        return self._pages(params).pages(max_pages)

    def _iter_all_impl(
        self, *, max_pages: int, **query: Any
    ) -> AsyncGenerator[_Model, None]:
        params = self._params(**query)
        _check_max_pages(max_pages)
        return self._pages(params).items(max_pages)

    def _sync_impl(
        self,
        *,
        checkpoint: SyncCheckpoint | None,
        max_pages: int,
        **query: Any,
    ) -> AsyncSyncRun[_Model]:
        params = self._sync_params(**query)
        resource, scope = self._sync_setup(params, checkpoint, max_pages)
        paginator: _AsyncPaginator[_Model] = _AsyncPaginator(
            self._transport, self._path, params, self._parse, ignore=_SYNC_IGNORE
        )
        return AsyncSyncRun(paginator, resource, scope, max_pages)


class _AsyncAccounts(_AccountsSpec, _AsyncReadResource[Account]):
    def __init__(self, transport: _AsyncTransport) -> None:
        super().__init__(transport, "/accounts", Account)

    @_doc_from(_Accounts.create)
    async def create(self, request: AccountCreate) -> AccountCreated:
        return self._create_result(
            await self._transport.write(self._create_plan(request))
        )

    @_doc_from(_Accounts.update)
    async def update(self, request: AccountUpdate) -> Account | None:
        response = await self._transport.write(self._update_plan(request))
        return self._update_result(request, response)

    @_doc_from(_Accounts.delete)
    async def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        self._delete_check(confirm_linked_effects)
        record = await self._get(id)
        await self._transport.write(self._delete_plan(record, id))

    @_twin_call(_Accounts.get, _AsyncReadResource._get)
    async def get(self, id: str) -> Account:
        raise NotImplementedError

    @_twin_call(_Accounts.list, _AsyncReadResource._list_impl)
    async def list(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        status: str | None = None,
    ) -> builtins.list[Account]:
        raise NotImplementedError

    @_twin_call(_Accounts.list_page, _AsyncReadResource._list_page_impl)
    async def list_page(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        status: str | None = None,
    ) -> Page[Account]:
        raise NotImplementedError

    @_twin_plain(_Accounts.iter_pages, _AsyncReadResource._iter_pages_impl)
    def iter_pages(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        status: str | None = None,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Page[Account], None]:
        raise NotImplementedError

    @_twin_plain(_Accounts.iter_all, _AsyncReadResource._iter_all_impl)
    def iter_all(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        status: str | None = None,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Account, None]:
        raise NotImplementedError

    @_twin_plain(_Accounts.sync, _AsyncReadResource._sync_impl)
    def sync(
        self,
        *,
        checkpoint: SyncCheckpoint | None = None,
        per_page: int = 200,
        max_pages: int = 10000,
    ) -> AsyncSyncRun[Account]:
        raise NotImplementedError


class _AsyncCategories(_CategoriesSpec, _AsyncReadResource[Category]):
    def __init__(self, transport: _AsyncTransport) -> None:
        super().__init__(transport, "/categories", Category)

    @_doc_from(_Categories.create)
    async def create(self, request: CategoryCreate) -> CategoryCreated:
        return self._create_result(
            await self._transport.write(self._create_plan(request))
        )

    @_doc_from(_Categories.update)
    async def update(self, request: CategoryUpdate) -> Category | None:
        response = await self._transport.write(self._update_plan(request))
        return self._update_result(request, response)

    @_doc_from(_Categories.delete)
    async def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        self._delete_check(confirm_linked_effects)
        record = await self._get(id)
        await self._transport.write(self._delete_plan(record, id))

    @_twin_call(_Categories.get, _AsyncReadResource._get)
    async def get(self, id: str) -> Category:
        raise NotImplementedError

    @_twin_call(_Categories.list, _AsyncReadResource._list_impl)
    async def list(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        type: str | None = None,
        search: str | None = None,
    ) -> builtins.list[Category]:
        raise NotImplementedError

    @_twin_call(_Categories.list_page, _AsyncReadResource._list_page_impl)
    async def list_page(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        type: str | None = None,
        search: str | None = None,
    ) -> Page[Category]:
        raise NotImplementedError

    @_twin_plain(_Categories.iter_pages, _AsyncReadResource._iter_pages_impl)
    def iter_pages(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        type: str | None = None,
        search: str | None = None,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Page[Category], None]:
        raise NotImplementedError

    @_twin_plain(_Categories.iter_all, _AsyncReadResource._iter_all_impl)
    def iter_all(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        type: str | None = None,
        search: str | None = None,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Category, None]:
        raise NotImplementedError

    @_twin_plain(_Categories.sync, _AsyncReadResource._sync_impl)
    def sync(
        self,
        *,
        checkpoint: SyncCheckpoint | None = None,
        per_page: int = 200,
        max_pages: int = 10000,
    ) -> AsyncSyncRun[Category]:
        raise NotImplementedError


class _AsyncTags(_TagsSpec, _AsyncReadResource[Tag]):
    def __init__(self, transport: _AsyncTransport) -> None:
        super().__init__(transport, "/tags", Tag)

    @_doc_from(_Tags.create)
    async def create(self, request: TagCreate) -> TagCreated:
        return self._create_result(
            await self._transport.write(self._create_plan(request))
        )

    @_doc_from(_Tags.update)
    async def update(self, request: TagUpdate) -> Tag | None:
        response = await self._transport.write(self._update_plan(request))
        return self._update_result(request, response)

    @_doc_from(_Tags.delete)
    async def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        self._delete_check(confirm_linked_effects)
        record = await self._get(id)
        await self._transport.write(self._delete_plan(record, id))

    @_twin_call(_Tags.get, _AsyncReadResource._get)
    async def get(self, id: str) -> Tag:
        raise NotImplementedError

    @_twin_call(_Tags.list, _AsyncReadResource._list_impl)
    async def list(
        self,
        *,
        page: int = 0,
        per_page: int = 50,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        type: str | None = None,
        search: str | None = None,
        categories: Sequence[str] | None = None,
        used_with_tags: Sequence[str] | None = None,
        used_with_tags_min: int | None = None,
        used_with_categories: Sequence[str] | None = None,
    ) -> builtins.list[Tag]:
        raise NotImplementedError

    @_twin_call(_Tags.list_page, _AsyncReadResource._list_page_impl)
    async def list_page(
        self,
        *,
        page: int = 0,
        per_page: int = 50,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        type: str | None = None,
        search: str | None = None,
        categories: Sequence[str] | None = None,
        used_with_tags: Sequence[str] | None = None,
        used_with_tags_min: int | None = None,
        used_with_categories: Sequence[str] | None = None,
    ) -> Page[Tag]:
        raise NotImplementedError

    @_twin_plain(_Tags.iter_pages, _AsyncReadResource._iter_pages_impl)
    def iter_pages(
        self,
        *,
        page: int = 0,
        per_page: int = 50,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        type: str | None = None,
        search: str | None = None,
        categories: Sequence[str] | None = None,
        used_with_tags: Sequence[str] | None = None,
        used_with_tags_min: int | None = None,
        used_with_categories: Sequence[str] | None = None,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Page[Tag], None]:
        raise NotImplementedError

    @_twin_plain(_Tags.iter_all, _AsyncReadResource._iter_all_impl)
    def iter_all(
        self,
        *,
        page: int = 0,
        per_page: int = 50,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        type: str | None = None,
        search: str | None = None,
        categories: Sequence[str] | None = None,
        used_with_tags: Sequence[str] | None = None,
        used_with_tags_min: int | None = None,
        used_with_categories: Sequence[str] | None = None,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Tag, None]:
        raise NotImplementedError

    @_twin_plain(_Tags.sync, _AsyncReadResource._sync_impl)
    def sync(
        self,
        *,
        checkpoint: SyncCheckpoint | None = None,
        per_page: int = 50,
        max_pages: int = 10000,
    ) -> AsyncSyncRun[Tag]:
        raise NotImplementedError


class _AsyncEntries(_EntriesSpec, _AsyncReadResource[Entry]):
    def __init__(self, transport: _AsyncTransport) -> None:
        super().__init__(transport, "/entries", Entry)

    @_doc_from(_Entries.create)
    async def create(self, request: EntryCreate) -> EntryCreated:
        return self._create_result(
            await self._transport.write(self._create_plan(request))
        )

    @_doc_from(_Entries.update)
    async def update(
        self,
        request: EntryUpdate,
        *,
        scope: str | None = None,
        delete_after_date: datetime.date | None = None,
        delete_after_count: int | None = None,
    ) -> Entry | None:
        plan = self._update_plan(request, scope, delete_after_date, delete_after_count)
        return self._update_result(request, await self._transport.write(plan))

    @_doc_from(_Entries.delete)
    async def delete(
        self,
        id: str,
        *,
        scope: str | None = None,
        confirm_linked_effects: bool = False,
    ) -> None:
        checked = self._delete_check(scope, confirm_linked_effects)
        entry = await self._get(id)
        plan = self._delete_plan(entry, id, checked, confirm_linked_effects)
        await self._transport.write(plan)

    @_twin_call(_Entries.get, _AsyncReadResource._get)
    async def get(self, id: str) -> Entry:
        raise NotImplementedError

    @_twin_call(_Entries.list, _AsyncReadResource._list_impl)
    async def list(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        type: str | None = None,
        accounts: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        tags: Sequence[str] | None = None,
        locations: Sequence[str] | None = None,
        exclude_categories: Sequence[str] | None = None,
        exclude_tags: Sequence[str] | None = None,
        exclude_locations: Sequence[str] | None = None,
        repeat: str | None = None,
        parent: str | None = None,
        search: str | None = None,
        expand: bool | None = None,
    ) -> builtins.list[Entry]:
        raise NotImplementedError

    @_twin_call(_Entries.list_page, _AsyncReadResource._list_page_impl)
    async def list_page(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        type: str | None = None,
        accounts: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        tags: Sequence[str] | None = None,
        locations: Sequence[str] | None = None,
        exclude_categories: Sequence[str] | None = None,
        exclude_tags: Sequence[str] | None = None,
        exclude_locations: Sequence[str] | None = None,
        repeat: str | None = None,
        parent: str | None = None,
        search: str | None = None,
        expand: bool | None = None,
    ) -> Page[Entry]:
        raise NotImplementedError

    @_twin_plain(_Entries.iter_pages, _AsyncReadResource._iter_pages_impl)
    def iter_pages(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        type: str | None = None,
        accounts: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        tags: Sequence[str] | None = None,
        locations: Sequence[str] | None = None,
        exclude_categories: Sequence[str] | None = None,
        exclude_tags: Sequence[str] | None = None,
        exclude_locations: Sequence[str] | None = None,
        repeat: str | None = None,
        parent: str | None = None,
        search: str | None = None,
        expand: bool | None = None,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Page[Entry], None]:
        raise NotImplementedError

    @_twin_plain(_Entries.iter_all, _AsyncReadResource._iter_all_impl)
    def iter_all(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        type: str | None = None,
        accounts: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        tags: Sequence[str] | None = None,
        locations: Sequence[str] | None = None,
        exclude_categories: Sequence[str] | None = None,
        exclude_tags: Sequence[str] | None = None,
        exclude_locations: Sequence[str] | None = None,
        repeat: str | None = None,
        parent: str | None = None,
        search: str | None = None,
        expand: bool | None = None,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Entry, None]:
        raise NotImplementedError

    @_twin_plain(_Entries.sync, _AsyncReadResource._sync_impl)
    def sync(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        checkpoint: SyncCheckpoint | None = None,
        per_page: int = 200,
        max_pages: int = 10000,
    ) -> AsyncSyncRun[Entry]:
        raise NotImplementedError


class _AsyncBudgets(_BudgetsSpec, _AsyncReadResource[Budget]):
    def __init__(self, transport: _AsyncTransport) -> None:
        super().__init__(transport, "/budgets", Budget)

    @_doc_from(_Budgets.create)
    async def create(self, request: BudgetCreate) -> BudgetCreated:
        return self._create_result(
            await self._transport.write(self._create_plan(request))
        )

    @_doc_from(_Budgets.update)
    async def update(self, request: BudgetUpdate, *, scope: str) -> Budget | None:
        response = await self._transport.write(self._update_plan(request, scope))
        return self._update_result(request, response)

    @_doc_from(_Budgets.delete)
    async def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        await self._transport.write(self._delete_plan(id, confirm_linked_effects))

    @_twin_call(_Budgets.get, _AsyncReadResource._get)
    async def get(self, id: str) -> Budget:
        raise NotImplementedError

    @_twin_call(_Budgets.list, _AsyncReadResource._list_impl)
    async def list(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        tags: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        accounts: Sequence[str] | None = None,
        search: str | None = None,
        parent: str | None = None,
        expand: bool | None = None,
        has_problem: bool | None = None,
        one_iteration_only: bool | None = None,
    ) -> builtins.list[Budget]:
        raise NotImplementedError

    @_twin_call(_Budgets.list_page, _AsyncReadResource._list_page_impl)
    async def list_page(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        tags: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        accounts: Sequence[str] | None = None,
        search: str | None = None,
        parent: str | None = None,
        expand: bool | None = None,
        has_problem: bool | None = None,
        one_iteration_only: bool | None = None,
    ) -> Page[Budget]:
        raise NotImplementedError

    @_twin_plain(_Budgets.iter_pages, _AsyncReadResource._iter_pages_impl)
    def iter_pages(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        tags: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        accounts: Sequence[str] | None = None,
        search: str | None = None,
        parent: str | None = None,
        expand: bool | None = None,
        has_problem: bool | None = None,
        one_iteration_only: bool | None = None,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Page[Budget], None]:
        raise NotImplementedError

    @_twin_plain(_Budgets.iter_all, _AsyncReadResource._iter_all_impl)
    def iter_all(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        tags: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        accounts: Sequence[str] | None = None,
        search: str | None = None,
        parent: str | None = None,
        expand: bool | None = None,
        has_problem: bool | None = None,
        one_iteration_only: bool | None = None,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Budget, None]:
        raise NotImplementedError

    @_twin_plain(_Budgets.sync, _AsyncReadResource._sync_impl)
    def sync(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        checkpoint: SyncCheckpoint | None = None,
        per_page: int = 200,
        max_pages: int = 10000,
    ) -> AsyncSyncRun[Budget]:
        raise NotImplementedError


class _AsyncBudgetHistory(_HistorySpec):
    def __init__(self, transport: _AsyncTransport) -> None:
        self._transport = transport

    def _pages(
        self,
        *,
        budget_id: str,
        to_date: datetime.date,
        from_date: datetime.date | None,
        page: int,
        per_page: int,
    ) -> _AsyncPaginator[BudgetHistory]:
        path, params = self._request(budget_id, to_date, from_date, page, per_page)
        return _AsyncPaginator(self._transport, path, params, _parse_history)

    async def _list_impl(self, **query: Any) -> builtins.list[BudgetHistory]:
        return (await self._pages(**query).page()).items

    async def _list_page_impl(self, **query: Any) -> Page[BudgetHistory]:
        return await self._pages(**query).page()

    def _iter_pages_impl(
        self, *, max_pages: int, **query: Any
    ) -> AsyncGenerator[Page[BudgetHistory], None]:
        paginator = self._pages(**query)
        _check_max_pages(max_pages)
        return paginator.pages(max_pages)

    def _iter_all_impl(
        self, *, max_pages: int, **query: Any
    ) -> AsyncGenerator[BudgetHistory, None]:
        paginator = self._pages(**query)
        _check_max_pages(max_pages)
        return paginator.items(max_pages)

    @_twin_call(_BudgetHistory.list, _list_impl)
    async def list(
        self,
        budget_id: str,
        *,
        to_date: datetime.date,
        from_date: datetime.date | None = None,
        page: int = 0,
        per_page: int = 200,
    ) -> builtins.list[BudgetHistory]:
        raise NotImplementedError

    @_twin_call(_BudgetHistory.list_page, _list_page_impl)
    async def list_page(
        self,
        budget_id: str,
        *,
        to_date: datetime.date,
        from_date: datetime.date | None = None,
        page: int = 0,
        per_page: int = 200,
    ) -> Page[BudgetHistory]:
        raise NotImplementedError

    @_twin_plain(_BudgetHistory.iter_pages, _iter_pages_impl)
    def iter_pages(
        self,
        budget_id: str,
        *,
        to_date: datetime.date,
        from_date: datetime.date | None = None,
        page: int = 0,
        per_page: int = 200,
        max_pages: int = 10000,
    ) -> AsyncGenerator[Page[BudgetHistory], None]:
        raise NotImplementedError

    @_twin_plain(_BudgetHistory.iter_all, _iter_all_impl)
    def iter_all(
        self,
        budget_id: str,
        *,
        to_date: datetime.date,
        from_date: datetime.date | None = None,
        page: int = 0,
        per_page: int = 200,
        max_pages: int = 10000,
    ) -> AsyncGenerator[BudgetHistory, None]:
        raise NotImplementedError


class _AsyncCurrencies(_CurrenciesSpec):
    def __init__(self, transport: _AsyncTransport) -> None:
        self._transport = transport

    async def _list_impl(self, **query: Any) -> builtins.list[SupportedCurrency]:
        params = self._params(**query)
        return _parse_currencies(await self._transport.get("/currencies", params))

    @_twin_call(_Currencies.list, _list_impl)
    async def list(
        self,
        *,
        currencies: Sequence[str] | None = None,
        since: str | None = None,
        types: str | None = None,
    ) -> builtins.list[SupportedCurrency]:
        raise NotImplementedError


class _AsyncSummary(_SummarySpec):
    def __init__(self, transport: _AsyncTransport) -> None:
        self._transport = transport

    async def _get_impl(self, **query: Any) -> Summary:
        params = self._params(**query)
        return _parse_summary(await self._transport.get("/me/summary", params))

    @_twin_call(_Summary.get, _get_impl)
    async def get(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        currency: str | None = None,
        accounts: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        tags: Sequence[str] | None = None,
        locations: Sequence[str] | None = None,
        exclude_categories: Sequence[str] | None = None,
        exclude_tags: Sequence[str] | None = None,
        exclude_locations: Sequence[str] | None = None,
        search: str | None = None,
    ) -> Summary:
        raise NotImplementedError


class _AsyncMe:
    def __init__(self, transport: _AsyncTransport) -> None:
        self._transport = transport

    async def get(self) -> Profile:
        """Read the authenticated profile; requires Toshl permission ``user:r``."""
        return _parse_profile(await self._transport.get("/me"))
