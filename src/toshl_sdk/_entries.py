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
    _parse_created,
    _parse_updated,
)
from ._pagination import Page
from ._resources import _put, _query, _ReadResource, _segment, _sequence, _text
from ._sync import SyncCheckpoint, SyncRun
from ._transport import _Transport


def _day(value: datetime.date) -> str:
    if not isinstance(value, datetime.date) or isinstance(value, datetime.datetime):
        raise TypeError("Date bound must be a date, not a datetime.")
    return datetime.date.isoformat(value)


def _filter(value: Sequence[str] | None) -> str | None:
    text = _sequence(value)
    if text == "":
        raise ValueError("Query sequence must not be empty.")
    return text


class _Entries(_ReadResource[Entry]):
    """Entries; every read requires Toshl permission ``entries:r``."""

    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/entries", Entry)

    def _parse(self, data: object) -> Entry:
        return _parse_entry(data)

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
            self._params(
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
            ),
            checkpoint,
            max_pages,
        )

    def create(self, request: EntryCreate) -> EntryCreated:
        """Create a plain entry; requires ``entries:rw``.

        Sends exactly one POST and never retries or sleeps, whatever the
        ``RetryPolicy``. The ID comes from the ``Location`` header, which is
        never followed. A 5xx (``ServerError``) is not proof that nothing was
        created, and ``WriteOutcomeUnknown`` means the outcome is unknown:
        re-read before repeating. A 2xx with an unusable response raises
        ``WriteResponseError``: the entry was created.
        """
        if not isinstance(request, EntryCreate):
            raise TypeError("create requires an EntryCreate.")
        written = self._transport.write("POST", self._path, request._wire(), None)
        return _parse_created(
            written.status, written.headers.get("Location"), written.content
        )

    def update(self, request: EntryUpdate) -> Entry | None:
        """Replace an entry with a full PUT; requires ``entries:rw``.

        Build ``request`` with ``EntryUpdate.from_entry`` from a fresh read.
        Sends exactly one PUT and never retries or sleeps. Returns the updated
        entry, or None when the response has no body. A 400 can mean the entry
        changed since it was read. On a 409 (``ConflictError``), re-read the
        entry, then rebuild the request with ``EntryUpdate.from_entry``. A 5xx
        (``ServerError``) or ``WriteOutcomeUnknown`` is not proof that nothing
        was applied: re-read before repeating.
        """
        if not isinstance(request, EntryUpdate):
            raise TypeError("update requires an EntryUpdate.")
        path = self._path + "/" + _segment(request.id)
        written = self._transport.write("PUT", path, request._wire(), request.id)
        return _parse_updated(written.status, request.id, written.content)

    def delete(self, id: str) -> None:
        """Delete a plain entry; requires ``entries:rw``.

        Reads the entry first, under the ``RetryPolicy``, and raises
        ``UnsupportedEntryError`` without deleting when it has a repeat or is
        a transfer. The DELETE itself is sent once and never retried. A change
        between the read and the DELETE is a known residual race. A 5xx
        (``ServerError``) or ``WriteOutcomeUnknown`` is not proof that nothing
        was deleted: re-read before repeating.
        """
        entry = self._get(id)
        if entry.id != id:
            raise errors.ResponseDecodeError("Entry does not match the request.")
        if entry.repeat is not None or entry.transaction is not None:
            raise errors.UnsupportedEntryError(
                "Repeats and transfers are not supported."
            ) from None
        self._transport.write("DELETE", self._path + "/" + _segment(id), None, id)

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
