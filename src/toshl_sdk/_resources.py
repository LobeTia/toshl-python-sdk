"""Account, category and tag resources: reads, lazy pagination and writes."""

import builtins
from collections.abc import Callable, Iterator, Sequence
from typing import Generic, Literal, Protocol, TypeVar, cast

from . import errors
from ._account_writes import AccountCreate, AccountCreated, AccountUpdate
from ._category_tag_writes import (
    CategoryCreate,
    CategoryCreated,
    CategoryUpdate,
    TagCreate,
    TagCreated,
    TagUpdate,
    _eligible,
)
from ._models import Account, Category, Tag, _parse_model, _ResourceModel
from ._pagination import Page, _check_max_pages, _Paginator
from ._params import _integer, _put, _query, _segment, _sequence, _text
from ._sync import SyncCheckpoint, SyncRun, _scope_of
from ._transport import _Transport, _WritePlan, _Written
from ._write_core import _created, _HasId, _Update, _updated

_Model = TypeVar("_Model")


_SYNC_IGNORE = frozenset({"since", "include_deleted", "from", "to"})


class _ReadBase(Generic[_Model]):
    """What both clients share about one readable resource: no I/O."""

    def __init__(self, path: str, model: type[_Model]) -> None:
        self._path = path
        self._model = model

    def _parse(self, data: object) -> _Model:
        return cast(_Model, _parse_model(data, cast(type[_ResourceModel], self._model)))

    def _member(self, id: str) -> str:
        """Path of one record; the ID is validated and encoded as one segment."""
        return self._path + "/" + _segment(id)

    def _sync_setup(
        self,
        params: dict[str, str],
        checkpoint: SyncCheckpoint | None,
        max_pages: int,
    ) -> tuple[str, tuple[tuple[str, str], ...]]:
        """Validate a sync call; returns the resource name and checkpoint scope."""
        resource = self._path.lstrip("/")
        scope = _scope_of(params)
        if checkpoint is not None:
            if not isinstance(checkpoint, SyncCheckpoint):
                raise TypeError("checkpoint must be a SyncCheckpoint or None.")
            if checkpoint.resource != resource or checkpoint.scope != scope:
                raise ValueError("Checkpoint does not match this sync.")
            params["since"] = checkpoint.value
        _check_max_pages(max_pages)
        return resource, scope


class _ReadResource(_ReadBase[_Model]):
    def __init__(self, transport: _Transport, path: str, model: type[_Model]) -> None:
        super().__init__(path, model)
        self._transport = transport

    def _get(self, id: str) -> _Model:
        return self._parse(self._transport.get(self._member(id)))

    def _pages(self, params: dict[str, str]) -> _Paginator[_Model]:
        return _Paginator(self._transport, self._path, params, self._parse)

    def _sync(
        self,
        params: dict[str, str],
        checkpoint: SyncCheckpoint | None,
        max_pages: int,
    ) -> SyncRun[_Model]:
        resource, scope = self._sync_setup(params, checkpoint, max_pages)
        return SyncRun(self._sync_pages(params), resource, scope, max_pages)

    def _sync_pages(self, params: dict[str, str]) -> _Paginator[_Model]:
        return _Paginator(
            self._transport,
            self._path,
            params,
            self._parse,
            ignore=_SYNC_IGNORE,
        )

    def _list(self, params: dict[str, str]) -> list[_Model]:
        return self._pages(params).page().items

    def _list_page(self, params: dict[str, str]) -> Page[_Model]:
        return self._pages(params).page()

    def _iter_pages(
        self, params: dict[str, str], max_pages: int
    ) -> Iterator[Page[_Model]]:
        _check_max_pages(max_pages)
        return self._pages(params).pages(max_pages)

    def _iter_all(self, params: dict[str, str], max_pages: int) -> Iterator[_Model]:
        _check_max_pages(max_pages)
        return self._pages(params).items(max_pages)


def _confirm_linked_effects(confirm: object) -> None:
    """Strict deletes (accounts, categories, tags, budgets) need exactly True.

    Entries differ on purpose: ``confirm_linked_effects`` there is an optional
    bool, required only for half of a transfer (``_EntriesSpec._delete_plan``).
    """
    if confirm is not True:
        raise ValueError("Linked effects must be explicitly confirmed.")


def _same_record(record_id: str, id: str) -> None:
    if record_id != id:
        raise errors.ResponseDecodeError("Resource does not match request.") from None


class _Wired(Protocol):
    def _wire(self) -> bytes: ...


_Create = TypeVar("_Create", bound=_Wired)
_Created = TypeVar("_Created")
_Change = TypeVar("_Change", bound=_Update)
_Record = TypeVar("_Record", bound=_HasId)


class _PlainWrites(_ReadBase[_Record], Generic[_Record, _Create, _Created, _Change]):
    """Create, update and delete plans for accounts, categories and tags.

    Driven by the class attributes below; ``_check_deletable`` refuses a
    pre-read record that cannot be deleted. No I/O: the clients add the sends.
    """

    _create_type: type[_Create]
    _create_error: str
    _created_type: Callable[[str, _Record | None], _Created]
    _update_type: type[_Change]
    _update_error: str

    def _check_deletable(self, record: _Record) -> None:
        """Raise UnsupportedResourceError if ``record`` cannot be deleted."""

    def _create_plan(self, request: _Create) -> _WritePlan:
        if not isinstance(request, self._create_type):
            raise TypeError(self._create_error)
        return _WritePlan(method="POST", path=self._path, content=request._wire())

    def _create_result(self, response: _Written) -> _Created:
        return self._created_type(
            *_created(
                response.status,
                response.headers.get("Location"),
                response.content,
                self._path.lstrip("/"),
                self._parse,
            )
        )

    def _update_plan(self, request: _Change) -> _WritePlan:
        if not isinstance(request, self._update_type):
            raise TypeError(self._update_error)
        return _WritePlan(
            method="PUT",
            path=self._member(request.id),
            content=request._wire(),
            resource_id=request.id,
        )

    def _update_result(self, request: _Change, response: _Written) -> _Record | None:
        return _updated(response.status, request.id, response.content, self._parse)

    def _delete_check(self, confirm_linked_effects: bool) -> None:
        _confirm_linked_effects(confirm_linked_effects)

    def _delete_plan(self, record: _Record, id: str) -> _WritePlan:
        _same_record(record.id, id)
        self._check_deletable(record)
        return _WritePlan(
            method="DELETE", path=self._member(id), content=None, resource_id=id
        )


class _AccountsSpec(
    _PlainWrites[Account, AccountCreate, AccountCreated, AccountUpdate]
):
    """Account queries and writes without I/O; the client classes add the sends."""

    _create_type = AccountCreate
    _create_error = "Expected an AccountCreate request."
    _created_type = AccountCreated
    _update_type = AccountUpdate
    _update_error = "Expected an AccountUpdate request."

    def _check_deletable(self, record: Account) -> None:
        if record.deleted:
            raise errors.UnsupportedResourceError(
                "Resource cannot be written."
            ) from None

    def _sync_params(self, *, per_page: int) -> dict[str, str]:
        return self._params(per_page=per_page, include_deleted=True)

    def _params(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        status: str | None = None,
    ) -> dict[str, str]:
        params = _query(page, per_page, since, include_deleted, ids)
        _put(
            params, "status", _text(status, choices=("active", "inactive", "archived"))
        )
        return params


class _Accounts(_AccountsSpec, _ReadResource[Account]):
    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/accounts", Account)

    def create(self, request: AccountCreate) -> AccountCreated:
        """Create an account; requires ``accounts:rw``."""
        return self._create_result(self._transport.write(self._create_plan(request)))

    def update(self, request: AccountUpdate) -> Account | None:
        """Full update; requires ``accounts:rw``. Re-read after a conflict."""
        response = self._transport.write(self._update_plan(request))
        return self._update_result(request, response)

    def delete(self, id: str, *, confirm_linked_effects: Literal[True]) -> None:
        """Delete after a read; requires ``accounts:rw`` and ``accounts:r``.

        Documented effects: the only account cannot be deleted, its entries
        move to the default account, and deleting the default account makes the
        account with the highest balance the default. Related data updates
        asynchronously. Effects on transfers, budgets, child accounts and bank
        connections are undocumented and applied server-side. A change between
        the pre-read and DELETE remains a race.
        """
        self._delete_check(confirm_linked_effects)
        record = self._get(id)
        self._transport.write(self._delete_plan(record, id))

    def get(self, id: str) -> Account:
        """Read one account; requires ``accounts:r``. ID is a literal segment."""
        return self._get(id)

    def list(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        status: str | None = None,
    ) -> builtins.list[Account]:
        """Read one page; requires ``accounts:r``. Does not follow Link headers."""
        return self._list(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                status=status,
            )
        )

    def list_page(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        status: str | None = None,
    ) -> Page[Account]:
        """Read one page with metadata; requires ``accounts:r``. Never follows links."""
        return self._list_page(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                status=status,
            )
        )

    def iter_pages(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        status: str | None = None,
        max_pages: int = 10_000,
    ) -> Iterator[Page[Account]]:
        """Lazily follow safe next links from ``page``; requires ``accounts:r``."""
        return self._iter_pages(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                status=status,
            ),
            max_pages,
        )

    def iter_all(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        status: str | None = None,
        max_pages: int = 10_000,
    ) -> Iterator[Account]:
        """Lazily yield every item of ``iter_pages`` in server order."""
        return self._iter_all(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                status=status,
            ),
            max_pages,
        )

    def sync(
        self,
        *,
        checkpoint: SyncCheckpoint | None = None,
        per_page: int = 200,
        max_pages: int = 10_000,
    ) -> SyncRun[Account]:
        """Incremental read of changes and deletions; requires ``accounts:r``."""
        return self._sync(
            self._sync_params(per_page=per_page),
            checkpoint,
            max_pages,
        )


class _CategoriesSpec(
    _PlainWrites[Category, CategoryCreate, CategoryCreated, CategoryUpdate]
):
    """Category queries and writes without I/O; the client classes add the sends."""

    _create_type = CategoryCreate
    _create_error = "Expected a CategoryCreate request."
    _created_type = CategoryCreated
    _update_type = CategoryUpdate
    _update_error = "Expected a CategoryUpdate request."

    def _check_deletable(self, record: Category) -> None:
        _eligible(record)

    def _sync_params(self, *, per_page: int) -> dict[str, str]:
        return self._params(per_page=per_page, include_deleted=True)

    def _params(
        self,
        *,
        page: int = 0,
        per_page: int = 200,
        since: str | None = None,
        include_deleted: bool | None = None,
        ids: Sequence[str] | None = None,
        type: str | None = None,
        search: str | None = None,
    ) -> dict[str, str]:
        params = _query(page, per_page, since, include_deleted, ids)
        _put(params, "type", _text(type, choices=("expense", "income")))
        _put(params, "search", _text(search))
        return params


class _Categories(_CategoriesSpec, _ReadResource[Category]):
    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/categories", Category)

    def create(self, request: CategoryCreate) -> CategoryCreated:
        """Create a category; requires ``categories:rw``."""
        return self._create_result(self._transport.write(self._create_plan(request)))

    def update(self, request: CategoryUpdate) -> Category | None:
        """Full update; requires ``categories:rw``. Re-read after a conflict."""
        response = self._transport.write(self._update_plan(request))
        return self._update_result(request, response)

    def delete(self, id: str, *, confirm_linked_effects: Literal[True]) -> None:
        """Delete after a read; requires ``categories:rw`` and ``categories:r``.

        Linked effects are undocumented and applied server-side, maybe
        asynchronously. Explicit confirmation acknowledges these effects.
        A change between the pre-read and DELETE remains a race.
        """
        self._delete_check(confirm_linked_effects)
        record = self._get(id)
        self._transport.write(self._delete_plan(record, id))

    def get(self, id: str) -> Category:
        """Read one category; requires ``categories:r``. ID is a literal segment."""
        return self._get(id)

    def list(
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
        """Read one page; requires ``categories:r``. Does not follow Link headers."""
        return self._list(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                type=type,
                search=search,
            )
        )

    def list_page(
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
        """Read one page with metadata; requires ``categories:r``. Never follows links."""
        return self._list_page(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                type=type,
                search=search,
            )
        )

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
        max_pages: int = 10_000,
    ) -> Iterator[Page[Category]]:
        """Lazily follow safe next links from ``page``; requires ``categories:r``."""
        return self._iter_pages(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                type=type,
                search=search,
            ),
            max_pages,
        )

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
        max_pages: int = 10_000,
    ) -> Iterator[Category]:
        """Lazily yield every item of ``iter_pages`` in server order."""
        return self._iter_all(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                type=type,
                search=search,
            ),
            max_pages,
        )

    def sync(
        self,
        *,
        checkpoint: SyncCheckpoint | None = None,
        per_page: int = 200,
        max_pages: int = 10_000,
    ) -> SyncRun[Category]:
        """Incremental read of changes and deletions; requires ``categories:r``."""
        return self._sync(
            self._sync_params(per_page=per_page),
            checkpoint,
            max_pages,
        )


class _TagsSpec(_PlainWrites[Tag, TagCreate, TagCreated, TagUpdate]):
    """Tag queries and writes without I/O; the client classes add the sends."""

    _create_type = TagCreate
    _create_error = "Expected a TagCreate request."
    _created_type = TagCreated
    _update_type = TagUpdate
    _update_error = "Expected a TagUpdate request."

    def _check_deletable(self, record: Tag) -> None:
        _eligible(record)

    def _sync_params(self, *, per_page: int) -> dict[str, str]:
        return self._params(per_page=per_page, include_deleted=True)

    def _params(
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
    ) -> dict[str, str]:
        params = _query(page, per_page, since, include_deleted, ids)
        _put(params, "type", _text(type, choices=("expense", "income")))
        _put(params, "search", _text(search))
        _put(params, "categories", _sequence(categories))
        _put(params, "used_with_tags", _sequence(used_with_tags))
        _put(params, "used_with_categories", _sequence(used_with_categories))
        if used_with_tags_min is not None:
            params["used_with_tags_min"] = _integer(used_with_tags_min, 1)
            if not used_with_tags:
                raise ValueError("Tag minimum requires a nonempty tag sequence.")
        return params


class _Tags(_TagsSpec, _ReadResource[Tag]):
    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/tags", Tag)

    def create(self, request: TagCreate) -> TagCreated:
        """Create a tag; requires ``tags:rw``."""
        return self._create_result(self._transport.write(self._create_plan(request)))

    def update(self, request: TagUpdate) -> Tag | None:
        """Full update; requires ``tags:rw``. Re-read after a conflict."""
        response = self._transport.write(self._update_plan(request))
        return self._update_result(request, response)

    def delete(self, id: str, *, confirm_linked_effects: Literal[True]) -> None:
        """Delete after a read; requires ``tags:rw`` and ``tags:r``.

        Linked effects are undocumented and applied server-side, maybe
        asynchronously. Explicit confirmation acknowledges these effects.
        A change between the pre-read and DELETE remains a race.
        """
        self._delete_check(confirm_linked_effects)
        record = self._get(id)
        self._transport.write(self._delete_plan(record, id))

    def get(self, id: str) -> Tag:
        """Read one tag; requires ``tags:r``. ID is a literal segment."""
        return self._get(id)

    def list(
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
        """Read one page; requires ``tags:r``. Empty categories selects unlinked tags.

        Sequences preserve order and duplicates; no Link headers are followed.
        """
        return self._list(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                type=type,
                search=search,
                categories=categories,
                used_with_tags=used_with_tags,
                used_with_tags_min=used_with_tags_min,
                used_with_categories=used_with_categories,
            )
        )

    def list_page(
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
        """Read one page with metadata; requires ``tags:r``. Never follows links."""
        return self._list_page(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                type=type,
                search=search,
                categories=categories,
                used_with_tags=used_with_tags,
                used_with_tags_min=used_with_tags_min,
                used_with_categories=used_with_categories,
            )
        )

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
        max_pages: int = 10_000,
    ) -> Iterator[Page[Tag]]:
        """Lazily follow safe next links from ``page``; requires ``tags:r``."""
        return self._iter_pages(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                type=type,
                search=search,
                categories=categories,
                used_with_tags=used_with_tags,
                used_with_tags_min=used_with_tags_min,
                used_with_categories=used_with_categories,
            ),
            max_pages,
        )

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
        max_pages: int = 10_000,
    ) -> Iterator[Tag]:
        """Lazily yield every item of ``iter_pages`` in server order."""
        return self._iter_all(
            self._params(
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                ids=ids,
                type=type,
                search=search,
                categories=categories,
                used_with_tags=used_with_tags,
                used_with_tags_min=used_with_tags_min,
                used_with_categories=used_with_categories,
            ),
            max_pages,
        )

    def sync(
        self,
        *,
        checkpoint: SyncCheckpoint | None = None,
        per_page: int = 50,
        max_pages: int = 10_000,
    ) -> SyncRun[Tag]:
        """Incremental read of changes and deletions; requires ``tags:r``."""
        return self._sync(
            self._sync_params(per_page=per_page),
            checkpoint,
            max_pages,
        )
