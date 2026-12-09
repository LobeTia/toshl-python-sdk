"""Read-only budgets, budget history, currencies and the user summary."""

import builtins
import datetime
from collections.abc import Iterator, Sequence

from ._budget_models import (
    Budget,
    BudgetHistory,
    Summary,
    SupportedCurrency,
    _parse_budget,
    _parse_currencies,
    _parse_history,
    _parse_summary,
)
from ._budget_writes import BudgetCreate, BudgetCreated, BudgetUpdate, _scope
from ._entries import _day, _filter
from ._pagination import Page, _check_max_pages, _Paginator
from ._params import _put, _query, _segment, _text
from ._resources import _ReadBase, _ReadResource
from ._sync import SyncCheckpoint, SyncRun
from ._transport import _Transport, _WritePlan, _Written
from ._write_core import _created, _updated


def _flag(value: bool | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise TypeError("Query flag requires a boolean.")
    return "true" if value else "false"


def _range(from_date: datetime.date, to_date: datetime.date) -> dict[str, str]:
    start = _day(from_date)
    end = _day(to_date)
    if from_date > to_date:
        raise ValueError("from_date must not be after to_date.")
    return {"from": start, "to": end}


class _BudgetsSpec(_ReadBase[Budget]):
    """Budget queries and writes without I/O; the client classes add the sends."""

    def _parse(self, data: object) -> Budget:
        return _parse_budget(data)

    def _sync_params(
        self, *, from_date: datetime.date, to_date: datetime.date, per_page: int
    ) -> dict[str, str]:
        return self._params(
            from_date=from_date,
            to_date=to_date,
            per_page=per_page,
            include_deleted=True,
        )

    def _create_plan(self, request: BudgetCreate) -> _WritePlan:
        if not isinstance(request, BudgetCreate):
            raise TypeError("Expected a BudgetCreate request.")
        return _WritePlan("POST", self._path, request._wire(), None)

    def _create_result(self, response: _Written) -> BudgetCreated:
        return BudgetCreated(
            *_created(
                response.status,
                response.headers.get("Location"),
                response.content,
                "budgets",
                self._parse,
            )
        )

    def _update_plan(self, request: BudgetUpdate, scope: str) -> _WritePlan:
        if not isinstance(request, BudgetUpdate):
            raise TypeError("Expected a BudgetUpdate request.")
        picked = _scope(request, scope)
        return _WritePlan(
            "PUT",
            self._member(request.id),
            request._wire(),
            None,
            resource_id=request.id,
            params={"update": picked},
        )

    def _update_result(
        self, request: BudgetUpdate, response: _Written
    ) -> Budget | None:
        return _updated(response.status, request.id, response.content, self._parse)

    def _delete_plan(self, id: str, confirm_linked_effects: bool) -> _WritePlan:
        if confirm_linked_effects is not True:
            raise ValueError("Linked effects must be explicitly confirmed.")
        return _WritePlan("DELETE", self._member(id), None, None, resource_id=id)

    def _params(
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
    ) -> dict[str, str]:
        bounds = _range(from_date, to_date)
        params = _query(page, per_page, since, include_deleted, None)
        params.update(bounds)
        _put(params, "tags", _filter(tags))
        _put(params, "categories", _filter(categories))
        _put(params, "accounts", _filter(accounts))
        _put(params, "search", _text(search))
        _put(params, "parent", _text(parent, nonblank=True))
        _put(params, "expand", _flag(expand))
        _put(params, "has_problem", _flag(has_problem))
        _put(params, "one_iteration_only", _flag(one_iteration_only))
        return params


class _Budgets(_BudgetsSpec, _ReadResource[Budget]):
    """Budgets; every read requires Toshl permission ``budgets:r``."""

    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/budgets", Budget)

    def create(self, request: BudgetCreate) -> BudgetCreated:
        """Create a budget; requires ``budgets:rw``.

        Sends exactly one POST and never retries. A 403 can mean a second
        general monthly budget or a third budget on a free account.
        """
        return self._create_result(self._transport.write(self._create_plan(request)))

    def update(self, request: BudgetUpdate, *, scope: str) -> Budget | None:
        """Full update; requires ``budgets:rw``. Re-read after a conflict.

        ``scope`` is ``"one"``, ``"tail"`` or ``"all"`` and is always sent as
        ``update=<scope>``; it has no default. A currency change needs
        ``"all"``. Toshl warns that some changes to past or future budgets can
        be lost.
        """
        response = self._transport.write(self._update_plan(request, scope))
        return self._update_result(request, response)

    def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        """Delete a budget; requires ``budgets:rw``.

        Sends one DELETE with no pre-read. Related data updates asynchronously,
        and which iterations of a recurring budget go is undocumented.
        Explicit confirmation acknowledges these effects.
        """
        self._transport.write(self._delete_plan(id, confirm_linked_effects))

    def get(self, id: str) -> Budget:
        """Read one budget; requires ``budgets:r``. ID is a literal segment."""
        return self._get(id)

    def list(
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
        """Read one page; requires ``budgets:r``. Does not follow Link headers."""
        return self._list(
            self._params(
                from_date=from_date,
                to_date=to_date,
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                tags=tags,
                categories=categories,
                accounts=accounts,
                search=search,
                parent=parent,
                expand=expand,
                has_problem=has_problem,
                one_iteration_only=one_iteration_only,
            )
        )

    def list_page(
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
        """Read one page with metadata; requires ``budgets:r``. Never follows links."""
        return self._list_page(
            self._params(
                from_date=from_date,
                to_date=to_date,
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                tags=tags,
                categories=categories,
                accounts=accounts,
                search=search,
                parent=parent,
                expand=expand,
                has_problem=has_problem,
                one_iteration_only=one_iteration_only,
            )
        )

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
        max_pages: int = 10_000,
    ) -> Iterator[Page[Budget]]:
        """Lazily follow safe next links from ``page``; requires ``budgets:r``."""
        return self._iter_pages(
            self._params(
                from_date=from_date,
                to_date=to_date,
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                tags=tags,
                categories=categories,
                accounts=accounts,
                search=search,
                parent=parent,
                expand=expand,
                has_problem=has_problem,
                one_iteration_only=one_iteration_only,
            ),
            max_pages,
        )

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
        max_pages: int = 10_000,
    ) -> Iterator[Budget]:
        """Lazily yield every item of ``iter_pages`` in server order."""
        return self._iter_all(
            self._params(
                from_date=from_date,
                to_date=to_date,
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                tags=tags,
                categories=categories,
                accounts=accounts,
                search=search,
                parent=parent,
                expand=expand,
                has_problem=has_problem,
                one_iteration_only=one_iteration_only,
            ),
            max_pages,
        )

    def sync(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        checkpoint: SyncCheckpoint | None = None,
        per_page: int = 200,
        max_pages: int = 10_000,
    ) -> SyncRun[Budget]:
        """Incremental read of changed and deleted budgets; needs ``budgets:r``."""
        return self._sync(
            self._sync_params(from_date=from_date, to_date=to_date, per_page=per_page),
            checkpoint,
            max_pages,
        )


class _HistorySpec:
    """History queries without I/O."""

    def _request(
        self,
        budget_id: str,
        to_date: datetime.date,
        from_date: datetime.date | None,
        page: int,
        per_page: int,
    ) -> tuple[str, dict[str, str]]:
        """Path and query of a history read; validates every argument."""
        segment = _segment(budget_id)
        end = _day(to_date)
        start = None if from_date is None else _day(from_date)
        if from_date is not None and from_date > to_date:
            raise ValueError("from_date must not be after to_date.")
        params = _query(page, per_page, None, None, None)
        _put(params, "from", start)
        params["to"] = end
        return "/budgets/" + segment + "/history", params


class _BudgetHistory(_HistorySpec):
    """Budget history; every read requires Toshl permission ``budgets:r``."""

    def __init__(self, transport: _Transport) -> None:
        self._transport = transport

    def list(
        self,
        budget_id: str,
        *,
        to_date: datetime.date,
        from_date: datetime.date | None = None,
        page: int = 0,
        per_page: int = 200,
    ) -> builtins.list[BudgetHistory]:
        """Read one page; requires ``budgets:r``. Does not follow Link headers."""
        paginator = self._pages(budget_id, to_date, from_date, page, per_page)
        return paginator.page().items

    def list_page(
        self,
        budget_id: str,
        *,
        to_date: datetime.date,
        from_date: datetime.date | None = None,
        page: int = 0,
        per_page: int = 200,
    ) -> Page[BudgetHistory]:
        """Read one page with metadata; requires ``budgets:r``. Never follows links."""
        return self._pages(budget_id, to_date, from_date, page, per_page).page()

    def iter_pages(
        self,
        budget_id: str,
        *,
        to_date: datetime.date,
        from_date: datetime.date | None = None,
        page: int = 0,
        per_page: int = 200,
        max_pages: int = 10_000,
    ) -> Iterator[Page[BudgetHistory]]:
        """Lazily follow safe next links from ``page``; requires ``budgets:r``."""
        paginator = self._pages(budget_id, to_date, from_date, page, per_page)
        _check_max_pages(max_pages)
        return paginator.pages(max_pages)

    def iter_all(
        self,
        budget_id: str,
        *,
        to_date: datetime.date,
        from_date: datetime.date | None = None,
        page: int = 0,
        per_page: int = 200,
        max_pages: int = 10_000,
    ) -> Iterator[BudgetHistory]:
        """Lazily yield every item of ``iter_pages`` in server order."""
        paginator = self._pages(budget_id, to_date, from_date, page, per_page)
        _check_max_pages(max_pages)
        return paginator.items(max_pages)

    def _pages(
        self,
        budget_id: str,
        to_date: datetime.date,
        from_date: datetime.date | None,
        page: int,
        per_page: int,
    ) -> _Paginator[BudgetHistory]:
        path, params = self._request(budget_id, to_date, from_date, page, per_page)
        return _Paginator(self._transport, path, params, _parse_history)


class _CurrenciesSpec:
    """Currency queries without I/O."""

    def _params(
        self,
        *,
        currencies: Sequence[str] | None = None,
        since: str | None = None,
        types: str | None = None,
    ) -> dict[str, str]:
        params: dict[str, str] = {}
        _put(params, "currencies", _filter(currencies))
        _put(params, "since", _text(since, nonblank=True))
        _put(
            params,
            "types",
            _text(types, choices=("fiat", "commodity", "crypto", "deprecated")),
        )
        return params


class _Currencies(_CurrenciesSpec):
    """Supported currencies; requires Toshl permission ``entries:r``."""

    def __init__(self, transport: _Transport) -> None:
        self._transport = transport

    def list(
        self,
        *,
        currencies: Sequence[str] | None = None,
        since: str | None = None,
        types: str | None = None,
    ) -> builtins.list[SupportedCurrency]:
        """Read all supported currencies; requires ``entries:r``. Not paginated."""
        params = self._params(currencies=currencies, since=since, types=types)
        return _parse_currencies(self._transport.get("/currencies", params))


class _SummarySpec:
    """Summary queries without I/O."""

    def _params(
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
    ) -> dict[str, str]:
        params = _range(from_date, to_date)
        _put(params, "currency", _text(currency, nonblank=True))
        _put(params, "accounts", _filter(accounts))
        _put(params, "categories", _filter(categories))
        _put(params, "tags", _filter(tags))
        _put(params, "locations", _filter(locations))
        _put(params, "!categories", _filter(exclude_categories))
        _put(params, "!tags", _filter(exclude_tags))
        _put(params, "!locations", _filter(exclude_locations))
        _put(params, "search", _text(search))
        return params


class _Summary(_SummarySpec):
    """Summary of a date range; requires ``entries:r``, ``budgets:r``, ``accounts:r``."""

    def __init__(self, transport: _Transport) -> None:
        self._transport = transport

    def get(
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
        """Read GET /me/summary; needs ``entries:r``, ``budgets:r``, ``accounts:r``.

        ``currency`` only asks the server to compute; the SDK converts nothing.
        """
        params = self._params(
            from_date=from_date,
            to_date=to_date,
            currency=currency,
            accounts=accounts,
            categories=categories,
            tags=tags,
            locations=locations,
            exclude_categories=exclude_categories,
            exclude_tags=exclude_tags,
            exclude_locations=exclude_locations,
            search=search,
        )
        return _parse_summary(self._transport.get("/me/summary", params))
