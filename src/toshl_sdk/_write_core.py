"""Write helpers shared by every resource: JSON trees, encoding, responses.

Custom data, IDs and response bodies never appear in a repr, str or exception
message of anything here.
"""

import enum
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import FrozenInstanceError
from decimal import Decimal
from typing import Literal, Protocol, TypeVar
from urllib.parse import unquote

from . import errors
from ._json import _decode
from ._models import Currency


class Keep(enum.Enum):
    """Type of ``KEEP``, the default of every ``from_*`` keyword.

    ``KEEP`` means "keep the value that was read". Wrappers around
    ``EntryUpdate.from_entry`` and the other ``from_*`` builders can take
    ``str | None | Keep = KEEP`` and pass it through unchanged.
    """

    KEEP = enum.auto()


KEEP = Keep.KEEP
"""Keep the read value: the default of every ``from_*`` keyword."""

Scope = Literal["one", "tail", "all"]
"""Which iterations of a repeating entry or budget a write affects."""

_LOCATION_SEGMENT = re.compile(r"[A-Za-z0-9._~!$&'()*+,;=:@%-]+")
_JSON_SPACE = b" \t\r\n"


# Validated copies of free-form JSON


def _copy_tree(value: object, active: tuple[int, ...] = ()) -> object:
    """Validated deep copy of a free-form JSON tree."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Custom data must be finite.")
        return Decimal(value)
    if isinstance(value, (dict, list)):
        if id(value) in active:
            raise ValueError("Custom data must not contain cycles.")
        path = (*active, id(value))
        if isinstance(value, list):
            return [_copy_tree(item, path) for item in value]
        copied: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("Custom data keys must be strings.")
            copied[key] = _copy_tree(item, path)
        return copied
    raise TypeError("Custom data must use dicts, lists, strings, ints and Decimals.")


def _tree(value: object) -> object:
    try:
        return _copy_tree(value)
    except RecursionError:
        raise ValueError("Custom data is nested too deeply.") from None


def _custom(value: Mapping[str, object] | None) -> dict[str, object] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise TypeError("Custom data must be a mapping.")
    copied = _tree(dict(value))
    assert isinstance(copied, dict)
    return copied


# Encoding


def _encode(value: object) -> str:
    """JSON text of a validated tree; Decimals keep their exact digits."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Numbers must be finite.")
        return str(Decimal(value))
    if isinstance(value, list):
        return "[" + ",".join(_encode(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{"
            + ",".join(json.dumps(str(k)) + ":" + _encode(v) for k, v in value.items())
            + "}"
        )
    raise TypeError("Value cannot be encoded.")


def _body(fields: dict[str, object]) -> bytes:
    try:
        return _encode(fields).encode("ascii")
    except RecursionError:
        raise ValueError("Request is nested too deeply.") from None


# Read records sent back


def _unsupported(
    message: str, error: type[errors.ToshlError] = errors.UnsupportedResourceError
) -> errors.ToshlError:
    """The refusal raised, sending nothing, for a record this SDK cannot write."""
    return error(message)


def _currency_fields(
    currency: Currency,
    lacking: str | None,
    error: type[errors.ToshlError] = errors.UnsupportedResourceError,
) -> dict[str, object]:
    """A read currency sent back: code, rate, fixed and unknown keys.

    ``lacking`` is the refusal message when the code is not a string; None
    skips that check (budgets check the code before calling).
    """
    if lacking is not None and not isinstance(currency.code, str):
        raise _unsupported(lacking, error) from None
    fields: dict[str, object] = {"code": currency.code}
    if currency.rate is not None:
        fields["rate"] = _tree(currency.rate)
    if currency.fixed is not None:
        fields["fixed"] = currency.fixed
    copied = _tree(dict(currency.extra))
    assert isinstance(copied, dict)
    fields.update(copied)
    return fields


# Update requests


class _Update:
    __slots__ = ("_fields",)
    _fields: dict[str, object]

    def __init__(self, *args: object, **kwargs: object) -> None:
        raise TypeError("Build an update from a read resource.")

    def __setattr__(self, name: str, value: object) -> None:
        raise FrozenInstanceError("Update is frozen.")

    def __delattr__(self, name: str) -> None:
        raise FrozenInstanceError("Update is frozen.")

    @property
    def id(self) -> str:
        value = self._fields["id"]
        assert isinstance(value, str)
        return value

    def _wire(self) -> bytes:
        return _body(self._fields)


# Responses


def _blank(content: bytes) -> bool:
    return not content.strip(_JSON_SPACE)


def _location_id(location: str, resource: str = "entries") -> str | None:
    """ID from a ``Location`` for one record of the expected resource."""
    for prefix in (f"https://api.toshl.com/{resource}/", f"/{resource}/"):
        if location.startswith(prefix):
            segment = location[len(prefix) :]
            break
    else:
        return None
    if _LOCATION_SEGMENT.fullmatch(segment) is None:
        return None
    try:
        decoded = unquote(segment, errors="strict")
    except UnicodeDecodeError:
        return None
    if not decoded.strip() or decoded in (".", ".."):
        return None
    return decoded


def _usable_id(value: str) -> bool:
    return bool(value.strip()) and value not in (".", "..")


class _HasId(Protocol):
    @property
    def id(self) -> str: ...


_Record = TypeVar("_Record", bound=_HasId)


def _created(
    status: int,
    location: str | None,
    content: bytes,
    resource: str,
    parse: Callable[[object], _Record],
) -> tuple[str, _Record | None]:
    located = None
    if location is not None:
        located = _location_id(location, resource)
        if located is None:
            raise errors.WriteResponseError(status) from None
    if _blank(content):
        if located is None:
            raise errors.WriteResponseError(status) from None
        return located, None
    record = _response_record(content, parse)
    if (
        record is None
        or not _usable_id(record.id)
        or (located is not None and located != record.id)
    ):
        raise errors.WriteResponseError(status) from None
    return record.id, record


def _response_record(
    content: bytes, parse: Callable[[object], _Record]
) -> _Record | None:
    try:
        return parse(_decode(content))
    except errors.ResponseDecodeError:
        return None


def _updated(
    status: int,
    id: str,
    content: bytes,
    parse: Callable[[object], _Record],
) -> _Record | None:
    """The updated record, or None for an empty body."""
    if _blank(content):
        return None
    record = _response_record(content, parse)
    if record is None or record.id != id:
        raise errors.WriteResponseError(status, resource_id=id) from None
    return record
