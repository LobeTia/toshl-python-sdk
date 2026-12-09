"""Query and path validation shared by every resource; a leaf module."""

from collections.abc import Sequence
from urllib.parse import quote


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
