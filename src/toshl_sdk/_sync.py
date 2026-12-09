"""Checkpoints and checkpointed incremental runs over the lazy paginator."""

import itertools
import json
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from typing import Generic, Literal, TypeVar

from ._pagination import Page, _Paginator
from .errors import CheckpointError

_T = TypeVar("_T")

_RESOURCES = ("accounts", "categories", "tags", "entries", "budgets")
_OMITTED = frozenset({"page", "per_page", "since", "include_deleted"})
_KEYS = {"version", "resource", "scope", "value"}
_BAD_JSON = "Invalid sync checkpoint JSON."


def _scope_of(params: dict[str, str]) -> tuple[tuple[str, str], ...]:
    """The effective query minus paging, ``since`` and ``include_deleted``."""
    return tuple(sorted((k, v) for k, v in params.items() if k not in _OMITTED))


def _reject_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(_BAD_JSON)
        result[key] = value
    return result


def _reject_constant(_: str) -> object:
    raise ValueError(_BAD_JSON)


@dataclass(frozen=True, kw_only=True, repr=False)
class SyncCheckpoint:
    """Where the next incremental read of one resource starts.

    ``value`` is a ``Toshl-Modified`` header value, kept verbatim. ``scope``
    holds the query filters the checkpoint belongs to as ``(key, value)`` pairs
    sorted by key. repr shows only ``resource``.
    """

    resource: str
    scope: tuple[tuple[str, str], ...]
    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.resource, str):
            raise TypeError("Checkpoint resource must be a string.")
        if not isinstance(self.value, str):
            raise TypeError("Checkpoint value must be a string.")
        if not isinstance(self.scope, tuple):
            raise TypeError("Checkpoint scope must be a tuple.")
        for pair in self.scope:
            if (
                not isinstance(pair, tuple)
                or len(pair) != 2
                or not all(isinstance(part, str) for part in pair)
            ):
                raise TypeError("Checkpoint scope requires pairs of strings.")
        if self.resource not in _RESOURCES:
            raise ValueError("Unknown checkpoint resource.")
        if not self.value.strip():
            raise ValueError("Checkpoint value must not be blank.")
        keys = [key for key, _ in self.scope]
        if any(a >= b for a, b in itertools.pairwise(keys)):
            raise ValueError("Checkpoint scope must be sorted with unique keys.")

    def __repr__(self) -> str:
        return f"SyncCheckpoint(resource={self.resource!r})"

    def to_json(self) -> str:
        """Serialize as a JSON object; keep it private, it holds the value."""
        return json.dumps(
            {
                "version": 1,
                "resource": self.resource,
                "scope": [list(pair) for pair in self.scope],
                "value": self.value,
            }
        )

    @classmethod
    def from_json(cls, text: str) -> "SyncCheckpoint":
        """Read exactly what ``to_json`` writes; anything else is a ValueError."""
        if not isinstance(text, str):
            raise TypeError("Checkpoint JSON must be a string.")
        try:
            data = json.loads(
                text,
                object_pairs_hook=_reject_duplicates,
                parse_constant=_reject_constant,
            )
            return cls._from_data(data)
        except (ValueError, TypeError, RecursionError):
            raise ValueError(_BAD_JSON) from None

    @classmethod
    def _from_data(cls, data: object) -> "SyncCheckpoint":
        if not isinstance(data, dict) or set(data) != _KEYS:
            raise ValueError(_BAD_JSON)
        version = data["version"]
        if type(version) is not int or version != 1:
            raise ValueError(_BAD_JSON)
        scope = data["scope"]
        if not isinstance(scope, list):
            raise TypeError(_BAD_JSON)
        pairs: list[tuple[str, str]] = []
        for pair in scope:
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or not isinstance(pair[0], str)
                or not isinstance(pair[1], str)
            ):
                raise ValueError(_BAD_JSON)
            pairs.append((pair[0], pair[1]))
        resource = data["resource"]
        value = data["value"]
        if not isinstance(resource, str) or not isinstance(value, str):
            raise TypeError(_BAD_JSON)
        return cls(resource=resource, scope=tuple(pairs), value=value)


_State = Literal["running", "done", "stopped"]


class _RunCore(Generic[_T]):
    """Lifecycle of a checkpointed run, without any I/O.

    Shared by ``SyncRun`` and ``AsyncSyncRun``: the first page fixes the
    checkpoint value, exhaustion makes the checkpoint, anything else stops the
    run for good.
    """

    def __init__(self, resource: str, scope: tuple[tuple[str, str], ...]) -> None:
        self._resource = resource
        self._scope = scope
        self._value: str | None = None
        self._checkpoint: SyncCheckpoint | None = None
        self._state: _State = "running"

    def _first_page(self, page: Page[_T]) -> None:
        value = page.toshl_modified
        if value is None or not value.strip():
            raise CheckpointError
        self._value = value

    def _finish(self) -> None:
        assert self._value is not None
        self._checkpoint = SyncCheckpoint(
            resource=self._resource, scope=self._scope, value=self._value
        )
        self._state = "done"

    @property
    def checkpoint(self) -> SyncCheckpoint:
        """The next checkpoint; RuntimeError until the run is exhausted normally."""
        if self._checkpoint is None:
            raise RuntimeError("Sync run has no checkpoint.")
        return self._checkpoint


class SyncRun(_RunCore[_T], Iterator[_T]):
    """Every changed and deleted record of one incremental read, in server order.

    Duplicates are kept; deduplicate by ``id``. ``checkpoint`` is available only
    after the run was exhausted normally. A run that failed or was closed yields
    nothing more and never has a checkpoint.
    """

    def __init__(
        self,
        paginator: _Paginator[_T],
        resource: str,
        scope: tuple[tuple[str, str], ...],
        max_pages: int,
    ) -> None:
        super().__init__(resource, scope)
        self._items = self._generate(paginator, max_pages)

    def _generate(
        self, paginator: _Paginator[_T], max_pages: int
    ) -> Generator[_T, None, None]:
        pages = paginator.pages(max_pages)
        try:
            for number, page in enumerate(pages):
                if number == 0:
                    self._first_page(page)
                yield from page.items
        finally:
            pages.close()

    def __next__(self) -> _T:
        if self._state != "running":
            raise StopIteration
        try:
            return next(self._items)
        except StopIteration:
            self._finish()
            raise
        except BaseException:
            self._state = "stopped"
            raise

    def close(self) -> None:
        """Stop the run; no further request is sent and no checkpoint is made."""
        if self._state == "running":
            self._state = "stopped"
            self._items.close()
