"""Read resources, local query validation and lazy pagination."""

import builtins
from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING, Generic, TypeVar, cast
from urllib.parse import quote

from . import errors
from ._models import Account, Category, Tag, _parse_model, _ResourceModel
from ._pagination import Page, _check_max_pages, _Paginator
from ._sync import SyncCheckpoint, SyncRun, _scope_of
from ._transport import _Transport

if TYPE_CHECKING:
    from ._account_writes import AccountCreate, AccountCreated, AccountUpdate
    from ._category_tag_writes import (
        CategoryCreate,
        CategoryCreated,
        CategoryUpdate,
        TagCreate,
        TagCreated,
        TagUpdate,
    )

_Model = TypeVar("_Model")


def _integer(value: int, minimum: int, maximum: int | None = None) -> str:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("Query integer required.")
    if value < minimum or (maximum is not None and value > maximum):
        raise ValueError("Query integer out of range.")
    return str(value)


def _text(
    value: str | None, *, nonblank: bool = False, choices: tuple[str, ...] | None = None
) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Query string required.")
    if (nonblank and not value.strip()) or (
        choices is not None and value not in choices
    ):
        raise ValueError("Invalid query string.")
    return value


def _sequence(value: Sequence[str] | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError("Query sequence required.")
    for element in value:
        if not isinstance(element, str):
            raise TypeError("Query sequence requires strings.")
        if not element.strip() or "," in element:
            raise ValueError("Invalid query sequence element.")
    return ",".join(value)


def _query(
    page: int,
    per_page: int,
    since: str | None,
    include_deleted: bool | None,
    ids: Sequence[str] | None,
) -> dict[str, str]:
    params = {"page": _integer(page, 0), "per_page": _integer(per_page, 10, 500)}
    _put(params, "since", _text(since, nonblank=True))
    if include_deleted is not None:
        if not isinstance(include_deleted, bool):
            raise TypeError("include_deleted requires a boolean.")
        params["include_deleted"] = "true" if include_deleted else "false"
    _put(params, "ids", _sequence(ids))
    return params


def _segment(id: str) -> str:
    """Validate a resource ID and encode it as exactly one path segment."""
    if not isinstance(id, str):
        raise TypeError("Resource ID must be a string.")
    if not id.strip() or id in (".", ".."):
        raise ValueError("Invalid resource ID.")
    return quote(id, safe="")


def _put(params: dict[str, str], key: str, value: str | None) -> None:
    if value is not None:
        params[key] = value


class _ReadResource(Generic[_Model]):
    def __init__(self, transport: _Transport, path: str, model: type[_Model]) -> None:
        self._transport = transport
        self._path = path
        self._model = model

    def _get(self, id: str) -> _Model:
        data = self._transport.get(self._path + "/" + _segment(id))
        return self._parse(data)

    def _parse(self, data: object) -> _Model:
        return cast(_Model, _parse_model(data, cast(type[_ResourceModel], self._model)))

    def _pages(self, params: dict[str, str]) -> _Paginator[_Model]:
        return _Paginator(self._transport, self._path, params, self._parse)

    def _sync(
        self,
        params: dict[str, str],
        checkpoint: SyncCheckpoint | None,
        max_pages: int,
    ) -> SyncRun[_Model]:
        resource = self._path.lstrip("/")
        scope = _scope_of(params)
        if checkpoint is not None:
            if not isinstance(checkpoint, SyncCheckpoint):
                raise TypeError("checkpoint must be a SyncCheckpoint or None.")
            if checkpoint.resource != resource or checkpoint.scope != scope:
                raise ValueError("Checkpoint does not match this sync.")
            params["since"] = checkpoint.value
        _check_max_pages(max_pages)
        return SyncRun(self._sync_pages(params), resource, scope, max_pages)

    def _sync_pages(self, params: dict[str, str]) -> _Paginator[_Model]:
        return _Paginator(
            self._transport,
            self._path,
            params,
            self._parse,
            ignore=frozenset({"since", "include_deleted", "from", "to"}),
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


class _Accounts(_ReadResource[Account]):
    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/accounts", Account)

    def create(self, request: "AccountCreate") -> "AccountCreated":
        """Create an account; requires ``accounts:rw``."""
        from ._account_writes import AccountCreate, AccountCreated
        from ._category_tag_writes import _created

        if not isinstance(request, AccountCreate):
            raise TypeError("Expected an AccountCreate request.")
        response = self._transport.write("POST", self._path, request._wire(), None)
        return AccountCreated(
            *_created(
                response.status,
                response.headers.get("Location"),
                response.content,
                "accounts",
                self._parse,
            )
        )

    def update(self, request: "AccountUpdate") -> Account | None:
        """Full update; requires ``accounts:rw``. Re-read after a conflict."""
        from ._account_writes import AccountUpdate
        from ._category_tag_writes import _updated

        if not isinstance(request, AccountUpdate):
            raise TypeError("Expected an AccountUpdate request.")
        response = self._transport.write(
            "PUT",
            self._path + "/" + _segment(request.id),
            request._wire(),
            None,
            resource_id=request.id,
        )
        return _updated(response.status, request.id, response.content, self._parse)

    def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        """Delete after a read; requires ``accounts:rw`` and ``accounts:r``.

        Documented effects: the only account cannot be deleted, its entries
        move to the default account, and deleting the default account makes the
        account with the highest balance the default. Related data updates
        asynchronously. Effects on transfers, budgets, child accounts and bank
        connections are undocumented and applied server-side. A change between
        the pre-read and DELETE remains a race.
        """
        if confirm_linked_effects is not True:
            raise ValueError("Linked effects must be explicitly confirmed.")
        record = self._get(id)
        if record.id != id:
            raise errors.ResponseDecodeError(
                "Resource does not match request."
            ) from None
        if record.deleted:
            raise errors.UnsupportedResourceError(
                "Resource cannot be written."
            ) from None
        self._transport.write(
            "DELETE",
            self._path + "/" + _segment(id),
            None,
            None,
            resource_id=id,
        )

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
            self._params(per_page=per_page, include_deleted=True),
            checkpoint,
            max_pages,
        )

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


class _Categories(_ReadResource[Category]):
    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/categories", Category)

    def create(self, request: "CategoryCreate") -> "CategoryCreated":
        """Create a category; requires ``categories:rw``."""
        from ._category_tag_writes import CategoryCreate, CategoryCreated, _created

        if not isinstance(request, CategoryCreate):
            raise TypeError("Expected a CategoryCreate request.")
        response = self._transport.write("POST", self._path, request._wire(), None)
        return CategoryCreated(
            *_created(
                response.status,
                response.headers.get("Location"),
                response.content,
                "categories",
                self._parse,
            )
        )

    def update(self, request: "CategoryUpdate") -> Category | None:
        """Full update; requires ``categories:rw``. Re-read after a conflict."""
        from ._category_tag_writes import CategoryUpdate, _updated

        if not isinstance(request, CategoryUpdate):
            raise TypeError("Expected a CategoryUpdate request.")
        response = self._transport.write(
            "PUT",
            self._path + "/" + _segment(request.id),
            request._wire(),
            None,
            resource_id=request.id,
        )
        return _updated(response.status, request.id, response.content, self._parse)

    def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        """Delete after a read; requires ``categories:rw`` and ``categories:r``.

        Linked effects are undocumented and applied server-side, maybe
        asynchronously. Explicit confirmation acknowledges these effects.
        A change between the pre-read and DELETE remains a race.
        """
        from ._category_tag_writes import _eligible

        if confirm_linked_effects is not True:
            raise ValueError("Linked effects must be explicitly confirmed.")
        record = self._get(id)
        if record.id != id:
            raise errors.ResponseDecodeError(
                "Resource does not match request."
            ) from None
        _eligible(record)
        self._transport.write(
            "DELETE",
            self._path + "/" + _segment(id),
            None,
            None,
            resource_id=id,
        )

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
            self._params(per_page=per_page, include_deleted=True),
            checkpoint,
            max_pages,
        )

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


class _Tags(_ReadResource[Tag]):
    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/tags", Tag)

    def create(self, request: "TagCreate") -> "TagCreated":
        """Create a tag; requires ``tags:rw``."""
        from ._category_tag_writes import TagCreate, TagCreated, _created

        if not isinstance(request, TagCreate):
            raise TypeError("Expected a TagCreate request.")
        response = self._transport.write("POST", self._path, request._wire(), None)
        return TagCreated(
            *_created(
                response.status,
                response.headers.get("Location"),
                response.content,
                "tags",
                self._parse,
            )
        )

    def update(self, request: "TagUpdate") -> Tag | None:
        """Full update; requires ``tags:rw``. Re-read after a conflict."""
        from ._category_tag_writes import TagUpdate, _updated

        if not isinstance(request, TagUpdate):
            raise TypeError("Expected a TagUpdate request.")
        response = self._transport.write(
            "PUT",
            self._path + "/" + _segment(request.id),
            request._wire(),
            None,
            resource_id=request.id,
        )
        return _updated(response.status, request.id, response.content, self._parse)

    def delete(self, id: str, *, confirm_linked_effects: bool) -> None:
        """Delete after a read; requires ``tags:rw`` and ``tags:r``.

        Linked effects are undocumented and applied server-side, maybe
        asynchronously. Explicit confirmation acknowledges these effects.
        A change between the pre-read and DELETE remains a race.
        """
        from ._category_tag_writes import _eligible

        if confirm_linked_effects is not True:
            raise ValueError("Linked effects must be explicitly confirmed.")
        record = self._get(id)
        if record.id != id:
            raise errors.ResponseDecodeError(
                "Resource does not match request."
            ) from None
        _eligible(record)
        self._transport.write(
            "DELETE",
            self._path + "/" + _segment(id),
            None,
            None,
            resource_id=id,
        )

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
            self._params(per_page=per_page, include_deleted=True),
            checkpoint,
            max_pages,
        )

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
