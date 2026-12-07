"""Single-page read resources and local query validation."""

from collections.abc import Sequence
from typing import Generic, TypeVar, cast
from urllib.parse import quote

from ._models import Account, Category, Tag, _parse_model, _ResourceModel
from ._transport import _Transport
from .errors import ResponseDecodeError

_Model = TypeVar("_Model", bound=_ResourceModel)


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


def _put(params: dict[str, str], key: str, value: str | None) -> None:
    if value is not None:
        params[key] = value


class _ReadResource(Generic[_Model]):
    def __init__(self, transport: _Transport, path: str, model: type[_Model]) -> None:
        self._transport = transport
        self._path = path
        self._model = model

    def _get(self, id: str) -> _Model:
        if not isinstance(id, str):
            raise TypeError("Resource ID must be a string.")
        if not id.strip() or id in (".", ".."):
            raise ValueError("Invalid resource ID.")
        data = self._transport.get(self._path + "/" + quote(id, safe=""))
        return cast(_Model, _parse_model(data, self._model))

    def _list(self, params: dict[str, str]) -> list[_Model]:
        data = self._transport.get(self._path, params)
        if not isinstance(data, list):
            raise ResponseDecodeError("Expected resource array.")
        return [cast(_Model, _parse_model(item, self._model)) for item in data]


class _Accounts(_ReadResource[Account]):
    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/accounts", Account)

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
    ) -> list[Account]:
        """Read one page; requires ``accounts:r``. Does not follow Link headers."""
        params = _query(page, per_page, since, include_deleted, ids)
        _put(
            params, "status", _text(status, choices=("active", "inactive", "archived"))
        )
        return self._list(params)


class _Categories(_ReadResource[Category]):
    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/categories", Category)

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
    ) -> list[Category]:
        """Read one page; requires ``categories:r``. Does not follow Link headers."""
        params = _query(page, per_page, since, include_deleted, ids)
        _put(params, "type", _text(type, choices=("expense", "income")))
        _put(params, "search", _text(search))
        return self._list(params)


class _Tags(_ReadResource[Tag]):
    def __init__(self, transport: _Transport) -> None:
        super().__init__(transport, "/tags", Tag)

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
    ) -> list[Tag]:
        """Read one page; requires ``tags:r``. Empty categories selects unlinked tags.

        Sequences preserve order and duplicates; no Link headers are followed.
        """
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
        return self._list(params)
