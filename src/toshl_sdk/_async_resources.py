"""Async resources: thin shells over the shared specs.

Queries, validation, request plans and result parsing live in the ``_*Spec``
classes of the sync modules. This module adds only the awaits. The read methods
are derived from their sync twins (``_twin_*``), so names, parameters and
defaults cannot drift apart; the write methods are written out.
"""

import builtins
import datetime
import inspect
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine, Iterator
from typing import Any, Concatenate, ParamSpec, TypeVar, cast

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
from ._sync import SyncCheckpoint, SyncRun

_P = ParamSpec("_P")
_R = TypeVar("_R")
_T = TypeVar("_T")
_Model = TypeVar("_Model")
_Out = TypeVar("_Out")
_Twin = Callable[[Callable[..., Any]], Callable[Concatenate[Any, _P], _Out]]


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


def _twin_call(
    sync: Callable[Concatenate[Any, _P], _R],
) -> Callable[
    [Callable[..., Awaitable[Any]]],
    Callable[Concatenate[Any, _P], Coroutine[Any, Any, _R]],
]:
    """The coroutine twin of a sync method, run by ``impl(self, **arguments)``."""
    signature = inspect.signature(sync)

    def decorate(
        impl: Callable[..., Awaitable[Any]],
    ) -> Callable[Concatenate[Any, _P], Coroutine[Any, Any, _R]]:
        async def method(*args: Any, **kwargs: Any) -> Any:
            owner, arguments = _arguments(signature, args, kwargs)
            return await impl(owner, **arguments)

        _adopt(method, sync)
        return method

    return decorate


def _plain_twin(
    sync: Callable[..., Any],
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Shared body of the plain-method twins: they validate at call time."""
    signature = inspect.signature(sync)

    def decorate(impl: Callable[..., Any]) -> Callable[..., Any]:
        def method(*args: Any, **kwargs: Any) -> Any:
            owner, arguments = _arguments(signature, args, kwargs)
            return impl(owner, **arguments)

        _adopt(method, sync)
        return method

    return decorate


def _twin_iter(
    sync: Callable[Concatenate[Any, _P], Iterator[_T]],
) -> _Twin[_P, AsyncGenerator[_T, None]]:
    """The async-iterator twin of a method returning ``Iterator[_T]``."""
    return cast(_Twin[_P, AsyncGenerator[_T, None]], _plain_twin(sync))


def _twin_run(
    sync: Callable[Concatenate[Any, _P], SyncRun[_T]],
) -> _Twin[_P, AsyncSyncRun[_T]]:
    """The twin of a method returning ``SyncRun[_T]``."""
    return cast(_Twin[_P, AsyncSyncRun[_T]], _plain_twin(sync))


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

    async def create(self, request: AccountCreate) -> AccountCreated:
        return self._create_result(
            await self._transport.write(self._create_plan(request))
        )

    async def update(self, request: AccountUpdate) -> Account | None:
        response = await self._transport.write(self._update_plan(request))
        return self._update_result(request, response)

    async def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        self._delete_check(confirm_linked_effects)
        record = await self._get(id)
        await self._transport.write(self._delete_plan(record, id))

    get = _twin_call(_Accounts.get)(_AsyncReadResource._get)
    list = _twin_call(_Accounts.list)(_AsyncReadResource._list_impl)
    list_page = _twin_call(_Accounts.list_page)(_AsyncReadResource._list_page_impl)
    iter_pages = _twin_iter(_Accounts.iter_pages)(_AsyncReadResource._iter_pages_impl)
    iter_all = _twin_iter(_Accounts.iter_all)(_AsyncReadResource._iter_all_impl)
    sync = _twin_run(_Accounts.sync)(_AsyncReadResource._sync_impl)


class _AsyncCategories(_CategoriesSpec, _AsyncReadResource[Category]):
    def __init__(self, transport: _AsyncTransport) -> None:
        super().__init__(transport, "/categories", Category)

    async def create(self, request: CategoryCreate) -> CategoryCreated:
        return self._create_result(
            await self._transport.write(self._create_plan(request))
        )

    async def update(self, request: CategoryUpdate) -> Category | None:
        response = await self._transport.write(self._update_plan(request))
        return self._update_result(request, response)

    async def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        self._delete_check(confirm_linked_effects)
        record = await self._get(id)
        await self._transport.write(self._delete_plan(record, id))

    get = _twin_call(_Categories.get)(_AsyncReadResource._get)
    list = _twin_call(_Categories.list)(_AsyncReadResource._list_impl)
    list_page = _twin_call(_Categories.list_page)(_AsyncReadResource._list_page_impl)
    iter_pages = _twin_iter(_Categories.iter_pages)(_AsyncReadResource._iter_pages_impl)
    iter_all = _twin_iter(_Categories.iter_all)(_AsyncReadResource._iter_all_impl)
    sync = _twin_run(_Categories.sync)(_AsyncReadResource._sync_impl)


class _AsyncTags(_TagsSpec, _AsyncReadResource[Tag]):
    def __init__(self, transport: _AsyncTransport) -> None:
        super().__init__(transport, "/tags", Tag)

    async def create(self, request: TagCreate) -> TagCreated:
        return self._create_result(
            await self._transport.write(self._create_plan(request))
        )

    async def update(self, request: TagUpdate) -> Tag | None:
        response = await self._transport.write(self._update_plan(request))
        return self._update_result(request, response)

    async def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        self._delete_check(confirm_linked_effects)
        record = await self._get(id)
        await self._transport.write(self._delete_plan(record, id))

    get = _twin_call(_Tags.get)(_AsyncReadResource._get)
    list = _twin_call(_Tags.list)(_AsyncReadResource._list_impl)
    list_page = _twin_call(_Tags.list_page)(_AsyncReadResource._list_page_impl)
    iter_pages = _twin_iter(_Tags.iter_pages)(_AsyncReadResource._iter_pages_impl)
    iter_all = _twin_iter(_Tags.iter_all)(_AsyncReadResource._iter_all_impl)
    sync = _twin_run(_Tags.sync)(_AsyncReadResource._sync_impl)


class _AsyncEntries(_EntriesSpec, _AsyncReadResource[Entry]):
    def __init__(self, transport: _AsyncTransport) -> None:
        super().__init__(transport, "/entries", Entry)

    async def create(self, request: EntryCreate) -> EntryCreated:
        return self._create_result(
            await self._transport.write(self._create_plan(request))
        )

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

    get = _twin_call(_Entries.get)(_AsyncReadResource._get)
    list = _twin_call(_Entries.list)(_AsyncReadResource._list_impl)
    list_page = _twin_call(_Entries.list_page)(_AsyncReadResource._list_page_impl)
    iter_pages = _twin_iter(_Entries.iter_pages)(_AsyncReadResource._iter_pages_impl)
    iter_all = _twin_iter(_Entries.iter_all)(_AsyncReadResource._iter_all_impl)
    sync = _twin_run(_Entries.sync)(_AsyncReadResource._sync_impl)


class _AsyncBudgets(_BudgetsSpec, _AsyncReadResource[Budget]):
    def __init__(self, transport: _AsyncTransport) -> None:
        super().__init__(transport, "/budgets", Budget)

    async def create(self, request: BudgetCreate) -> BudgetCreated:
        return self._create_result(
            await self._transport.write(self._create_plan(request))
        )

    async def update(self, request: BudgetUpdate, *, scope: str) -> Budget | None:
        response = await self._transport.write(self._update_plan(request, scope))
        return self._update_result(request, response)

    async def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        await self._transport.write(self._delete_plan(id, confirm_linked_effects))

    get = _twin_call(_Budgets.get)(_AsyncReadResource._get)
    list = _twin_call(_Budgets.list)(_AsyncReadResource._list_impl)
    list_page = _twin_call(_Budgets.list_page)(_AsyncReadResource._list_page_impl)
    iter_pages = _twin_iter(_Budgets.iter_pages)(_AsyncReadResource._iter_pages_impl)
    iter_all = _twin_iter(_Budgets.iter_all)(_AsyncReadResource._iter_all_impl)
    sync = _twin_run(_Budgets.sync)(_AsyncReadResource._sync_impl)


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

    list = _twin_call(_BudgetHistory.list)(_list_impl)
    list_page = _twin_call(_BudgetHistory.list_page)(_list_page_impl)
    iter_pages = _twin_iter(_BudgetHistory.iter_pages)(_iter_pages_impl)
    iter_all = _twin_iter(_BudgetHistory.iter_all)(_iter_all_impl)


class _AsyncCurrencies(_CurrenciesSpec):
    def __init__(self, transport: _AsyncTransport) -> None:
        self._transport = transport

    async def _list_impl(self, **query: Any) -> builtins.list[SupportedCurrency]:
        params = self._params(**query)
        return _parse_currencies(await self._transport.get("/currencies", params))

    list = _twin_call(_Currencies.list)(_list_impl)


class _AsyncSummary(_SummarySpec):
    def __init__(self, transport: _AsyncTransport) -> None:
        self._transport = transport

    async def _get_impl(self, **query: Any) -> Summary:
        params = self._params(**query)
        return _parse_summary(await self._transport.get("/me/summary", params))

    get = _twin_call(_Summary.get)(_get_impl)


class _AsyncMe:
    def __init__(self, transport: _AsyncTransport) -> None:
        self._transport = transport

    async def get(self) -> Profile:
        """Read the authenticated profile; requires Toshl permission ``user:r``."""
        return _parse_profile(await self._transport.get("/me"))
