"""Entries resource: reads with required date bounds, and plain-entry writes."""

import builtins
import datetime
from collections.abc import Iterator, Sequence

from . import errors
from ._entry_models import Entry, _parse_entry
from ._entry_writes import (
    EntryCreate,
    EntryCreated,
    EntryUpdate,
    _scope,
)
from ._pagination import Page
from ._params import _put, _query, _sequence, _text
from ._resources import _ReadBase, _ReadResource
from ._sync import SyncCheckpoint, SyncRun
from ._transport import _Transport, _WritePlan, _Written
from ._write_core import _created, _updated


def _day(value: datetime.date) -> str:
    if not isinstance(value, datetime.date) or isinstance(value, datetime.datetime):
        raise TypeError("Date bound must be a date, not a datetime.")
    return datetime.date.isoformat(value)


def _filter(value: Sequence[str] | None) -> str | None:
    text = _sequence(value)
    if text == "":
        raise ValueError("Query sequence must not be empty.")
    return text


class _EntriesSpec(_ReadBase[Entry]):
    """Entry queries and writes without I/O; the client classes add the sends."""

    def _parse(self, data: object) -> Entry:
        return _parse_entry(data)

    def _sync_params(
        self, *, from_date: datetime.date, to_date: datetime.date, per_page: int
    ) -> dict[str, str]:
        return self._params(
            from_date=from_date,
            to_date=to_date,
            page=0,
            per_page=per_page,
            since=None,
            include_deleted=True,
            type=None,
            accounts=None,
            categories=None,
            tags=None,
            locations=None,
            exclude_categories=None,
            exclude_tags=None,
            exclude_locations=None,
            repeat=None,
            parent=None,
            search=None,
            expand=None,
        )

    def _create_plan(self, request: EntryCreate) -> _WritePlan:
        if not isinstance(request, EntryCreate):
            raise TypeError("create requires an EntryCreate.")
        return _WritePlan(method="POST", path=self._path, content=request._wire())

    def _create_result(self, written: _Written) -> EntryCreated:
        return EntryCreated(
            *_created(
                written.status,
                written.headers.get("Location"),
                written.content,
                "entries",
                _parse_entry,
            )
        )

    def _update_plan(
        self,
        request: EntryUpdate,
        scope: str | None,
        delete_after_date: datetime.date | None,
        delete_after_count: int | None,
    ) -> _WritePlan:
        if not isinstance(request, EntryUpdate):
            raise TypeError("update requires an EntryUpdate.")
        checked = _scope(scope)
        params: dict[str, str] = {}
        if delete_after_date is not None and delete_after_count is not None:
            raise ValueError("Give either delete_after_date or delete_after_count.")
        if delete_after_date is not None:
            params["delete_after_date"] = _day(delete_after_date)
        elif delete_after_count is not None:
            if isinstance(delete_after_count, bool) or not isinstance(
                delete_after_count, int
            ):
                raise TypeError("delete_after_count must be an int.")
            if delete_after_count < 1:
                raise ValueError("delete_after_count must be at least 1.")
            params["delete_after_count"] = str(delete_after_count)
        if request._has_repeat() != (checked is not None):
            raise errors.UnsupportedEntryError(
                "A repeating entry needs a scope, and only it takes one."
            ) from None
        if params and checked is None:
            raise errors.UnsupportedEntryError(
                "delete_after needs a repeating entry and a scope."
            ) from None
        if checked is not None:
            params["update"] = checked
        return _WritePlan(
            method="PUT",
            path=self._member(request.id),
            content=request._wire(),
            entry_id=request.id,
            params=params,
        )

    def _update_result(self, request: EntryUpdate, written: _Written) -> Entry | None:
        return _updated(
            written.status, request.id, written.content, _parse_entry, entry=True
        )

    def _delete_check(
        self, scope: str | None, confirm_linked_effects: bool
    ) -> str | None:
        """Validate a delete before its pre-read; returns the checked scope.

        Unlike the strict deletes (``_confirm_linked_effects``), an entry delete
        takes any bool here: confirmation is required only once the pre-read
        shows a transfer, in ``_delete_plan``.
        """
        checked = _scope(scope)
        if not isinstance(confirm_linked_effects, bool):
            raise TypeError("confirm_linked_effects must be a bool.")
        return checked

    def _delete_plan(
        self, entry: Entry, id: str, checked: str | None, confirm_linked_effects: bool
    ) -> _WritePlan:
        if entry.id != id:
            raise errors.ResponseDecodeError("Entry does not match the request.")
        if (entry.repeat is not None) != (checked is not None):
            raise errors.UnsupportedEntryError(
                "A repeating entry needs a scope, and only it takes one."
            ) from None
        if entry.transaction is not None and not confirm_linked_effects:
            raise errors.UnsupportedEntryError(
                "Deleting a transfer needs confirm_linked_effects=True."
            ) from None
        params = None if checked is None else {"delete": checked}
        return _WritePlan(
            method="DELETE",
            path=self._member(id),
            content=None,
            entry_id=id,
            params=params,
        )

    def _params(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        page: int,
        per_page: int,
        since: str | None,
        include_deleted: bool | None,
        type: str | None,
        accounts: Sequence[str] | None,
        categories: Sequence[str] | None,
        tags: Sequence[str] | None,
        locations: Sequence[str] | None,
        exclude_categories: Sequence[str] | None,
        exclude_tags: Sequence[str] | None,
        exclude_locations: Sequence[str] | None,
        repeat: str | None,
        parent: str | None,
        search: str | None,
        expand: bool | None,
    ) -> dict[str, str]:
        start = _day(from_date)
        end = _day(to_date)
        if from_date > to_date:
            raise ValueError("from_date must not be after to_date.")
        params = _query(page, per_page, since, include_deleted, None)
        params["from"] = start
        params["to"] = end
        _put(
            params,
            "type",
            _text(type, choices=("expense", "income", "transaction")),
        )
        _put(params, "accounts", _filter(accounts))
        _put(params, "categories", _filter(categories))
        _put(params, "tags", _filter(tags))
        _put(params, "locations", _filter(locations))
        _put(params, "!categories", _filter(exclude_categories))
        _put(params, "!tags", _filter(exclude_tags))
        _put(params, "!locations", _filter(exclude_locations))
        _put(params, "repeat", _text(repeat, nonblank=True))
        _put(params, "parent", _text(parent, nonblank=True))
        _put(params, "search", _text(search))
        if expand is not None:
            if not isinstance(expand, bool):
                raise TypeError("expand requires a boolean.")
            params["expand"] = "true" if expand else "false"
        return params


class _Entries(_EntriesSpec, _ReadResource[Entry]):
    """Entries; every read requires Toshl permission ``entries:r``."""

    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/entries", Entry)

    def get(self, id: str) -> Entry:
        """Read one entry; requires ``entries:r``. ID is a literal segment."""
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
        """Read one page; requires ``entries:r``. Does not follow Link headers."""
        return self._list(
            self._params(
                from_date=from_date,
                to_date=to_date,
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                type=type,
                accounts=accounts,
                categories=categories,
                tags=tags,
                locations=locations,
                exclude_categories=exclude_categories,
                exclude_tags=exclude_tags,
                exclude_locations=exclude_locations,
                repeat=repeat,
                parent=parent,
                search=search,
                expand=expand,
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
        """Read one page with metadata; requires ``entries:r``. Never follows links."""
        return self._list_page(
            self._params(
                from_date=from_date,
                to_date=to_date,
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                type=type,
                accounts=accounts,
                categories=categories,
                tags=tags,
                locations=locations,
                exclude_categories=exclude_categories,
                exclude_tags=exclude_tags,
                exclude_locations=exclude_locations,
                repeat=repeat,
                parent=parent,
                search=search,
                expand=expand,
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
        max_pages: int = 10_000,
    ) -> Iterator[Page[Entry]]:
        """Lazily follow safe next links from ``page``; requires ``entries:r``."""
        return self._iter_pages(
            self._params(
                from_date=from_date,
                to_date=to_date,
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                type=type,
                accounts=accounts,
                categories=categories,
                tags=tags,
                locations=locations,
                exclude_categories=exclude_categories,
                exclude_tags=exclude_tags,
                exclude_locations=exclude_locations,
                repeat=repeat,
                parent=parent,
                search=search,
                expand=expand,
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
        max_pages: int = 10_000,
    ) -> Iterator[Entry]:
        """Lazily yield every item of ``iter_pages`` in server order."""
        return self._iter_all(
            self._params(
                from_date=from_date,
                to_date=to_date,
                page=page,
                per_page=per_page,
                since=since,
                include_deleted=include_deleted,
                type=type,
                accounts=accounts,
                categories=categories,
                tags=tags,
                locations=locations,
                exclude_categories=exclude_categories,
                exclude_tags=exclude_tags,
                exclude_locations=exclude_locations,
                repeat=repeat,
                parent=parent,
                search=search,
                expand=expand,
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
    ) -> SyncRun[Entry]:
        """Incremental read of changed and deleted entries; needs ``entries:r``."""
        return self._sync(
            self._sync_params(from_date=from_date, to_date=to_date, per_page=per_page),
            checkpoint,
            max_pages,
        )

    def create(self, request: EntryCreate) -> EntryCreated:
        """Create an entry; requires ``entries:rw``.

        Sends exactly one POST and never retries or sleeps, whatever the
        ``RetryPolicy``. The ID comes from the ``Location`` header, which is
        never followed. A 5xx (``ServerError``) is not proof that nothing was
        created, and ``WriteOutcomeUnknown`` means the outcome is unknown:
        re-read before repeating. A 2xx with an unusable response raises
        ``WriteResponseError``: the entry was created.
        """
        return self._create_result(self._transport.write(self._create_plan(request)))

    def update(
        self,
        request: EntryUpdate,
        *,
        scope: str | None = None,
        delete_after_date: datetime.date | None = None,
        delete_after_count: int | None = None,
    ) -> Entry | None:
        """Replace an entry with a full PUT; requires ``entries:rw``.

        Build ``request`` with ``EntryUpdate.from_entry`` from a fresh read.
        Sends exactly one PUT and never retries or sleeps. Returns the updated
        entry, or None when the response has no body. A 400 can mean the entry
        changed since it was read. On a 409 (``ConflictError``), re-read the
        entry, then rebuild the request with ``EntryUpdate.from_entry``. A 5xx
        (``ServerError``) or ``WriteOutcomeUnknown`` is not proof that nothing
        was applied: re-read before repeating.

        A repeating entry needs an explicit ``scope``, sent as the ``update``
        parameter: ``"all"`` updates all entries in the repeat, ``"one"`` only
        this entry and ``"tail"`` this entry and all following ones. The SDK
        never relies on the server default (``all``). Toshl warns that when
        ``update`` is used, all changes made on the entries will be lost.
        ``delete_after_date`` or ``delete_after_count`` (at most one) delete
        the entries in the repeat after that date or count; they need a
        repeating entry and a ``scope``. A ``scope`` on an entry that does not
        repeat, or a repeating entry without one, raises
        ``UnsupportedEntryError`` and sends nothing. Updating a transfer makes
        the server update its companion entry automatically; the SDK does not
        read or change the companion.
        """
        plan = self._update_plan(request, scope, delete_after_date, delete_after_count)
        return self._update_result(request, self._transport.write(plan))

    def delete(
        self,
        id: str,
        *,
        scope: str | None = None,
        confirm_linked_effects: bool = False,
    ) -> None:
        """Delete an entry; requires ``entries:rw``.

        Reads the entry first, under the ``RetryPolicy``. The DELETE itself is
        sent once and never retried. A change between the read and the DELETE
        is a known residual race. A 5xx (``ServerError``) or
        ``WriteOutcomeUnknown`` is not proof that nothing was deleted: re-read
        before repeating.

        A repeating entry needs an explicit ``scope``, sent as the ``delete``
        parameter: ``"all"`` deletes all entries in the repeat, ``"one"`` only
        this entry and ``"tail"`` this entry and all following ones. The SDK
        never relies on the server default (``all``). A ``scope`` on an entry
        that does not repeat, or a repeating entry without one, raises
        ``UnsupportedEntryError`` without deleting. Deleting one half of a
        transfer has an undocumented effect on its companion, so it also
        raises ``UnsupportedEntryError`` unless ``confirm_linked_effects`` is
        True (ignored for other entries).
        """
        checked = self._delete_check(scope, confirm_linked_effects)
        entry = self._get(id)
        plan = self._delete_plan(entry, id, checked, confirm_linked_effects)
        self._transport.write(plan)
