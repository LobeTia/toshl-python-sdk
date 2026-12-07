"""Typed resource data with exact numbers and private default rendering."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import cast

from .errors import ResponseDecodeError


@dataclass(repr=False)
class Currency:
    """Currency data, preserved without conversion or code restrictions."""

    code: str
    rate: Decimal | None = None
    main_rate: Decimal | None = None
    fixed: bool | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class _ResourceModel:
    id: str
    name: str | None = None
    modified: str | None = None
    deleted: bool | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class Account(_ResourceModel):
    """Account attributes expose financial data; default rendering does not."""

    type: str | None = None
    status: str | None = None
    balance: Decimal | None = None
    initial_balance: Decimal | None = None
    limit: Decimal | None = None
    currency: Currency | None = None


@dataclass(repr=False)
class Category(_ResourceModel):
    """Category data, including unknown fields in extra."""

    type: str | None = None


@dataclass(repr=False)
class Tag(_ResourceModel):
    """Tag data, including usage counts in extra."""

    type: str | None = None
    category: str | None = None


def _object(data: object, required: str) -> dict[str, object]:
    if not isinstance(data, dict) or not isinstance(data.get(required), str):
        raise ResponseDecodeError("Expected resource object with required string.")
    return cast(dict[str, object], data)


def _string(value: object) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ResponseDecodeError("Invalid resource string field.")
    return value


def _boolean(value: object, *, legacy: bool = False) -> bool | None:
    if value is None or isinstance(value, bool):
        return value
    if legacy and type(value) is int and value in (0, 1):
        return bool(value)
    raise ResponseDecodeError("Invalid resource boolean field.")


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ResponseDecodeError("Invalid resource numeric field.")
    number = Decimal(value)
    if not number.is_finite():
        raise ResponseDecodeError("Invalid resource numeric field.")
    return number


def _currency(value: object) -> Currency | None:
    if value is None:
        return None
    data = _object(value, "code")
    known = {"code", "rate", "main_rate", "fixed"}
    return Currency(
        code=cast(str, data["code"]),
        rate=_decimal(data.get("rate")),
        main_rate=_decimal(data.get("main_rate")),
        fixed=_boolean(data.get("fixed")),
        extra={k: v for k, v in data.items() if k not in known},
    )


def _parse_model(data: object, model: type[_ResourceModel]) -> _ResourceModel:
    values = _object(data, "id")
    known = {"id", "name", "modified", "deleted", "type"}
    # Build fresh containers; parsing never removes or replaces source values.
    common = _ResourceModel(
        id=cast(str, values["id"]),
        name=_string(values.get("name")),
        modified=_string(values.get("modified")),
        deleted=_boolean(values.get("deleted"), legacy=True),
    )
    kind = _string(values.get("type"))
    result: _ResourceModel
    if model is Account:
        known.update({"status", "balance", "initial_balance", "limit", "currency"})
        result = Account(
            id=common.id,
            name=common.name,
            modified=common.modified,
            deleted=common.deleted,
            type=kind,
            status=_string(values.get("status")),
            balance=_decimal(values.get("balance")),
            initial_balance=_decimal(values.get("initial_balance")),
            limit=_decimal(values.get("limit")),
            currency=_currency(values.get("currency")),
        )
    elif model is Tag:
        known.add("category")
        result = Tag(
            id=common.id,
            name=common.name,
            modified=common.modified,
            deleted=common.deleted,
            type=kind,
            category=_string(values.get("category")),
        )
    else:
        result = Category(
            id=common.id,
            name=common.name,
            modified=common.modified,
            deleted=common.deleted,
            type=kind,
        )
    result.extra = {k: v for k, v in values.items() if k not in known}
    return result
