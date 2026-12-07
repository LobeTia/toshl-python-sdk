"""Typed entry data with exact numbers, strict dates and private rendering."""

import datetime
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import cast

from ._models import Currency, _boolean, _currency, _decimal, _string
from .errors import ResponseDecodeError

_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")


@dataclass(repr=False)
class EntryTransaction:
    """Link to the other half of a transfer."""

    id: str | None = None
    account: str | None = None
    amount: Decimal | None = None
    currency: Currency | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class EntryRepeat:
    """Repeat settings of an entry or template."""

    id: str | None = None
    frequency: str | None = None
    type: str | None = None
    status: str | None = None
    start: datetime.date | None = None
    end: datetime.date | None = None
    interval: int | None = None
    count: int | None = None
    iteration: int | None = None
    template: bool | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class EntrySplit:
    """Split relation between a parent entry and its children."""

    parent: str | None = None
    children: list[str] | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class EntryImport:
    """Bank import details, including whether the entry is still pending."""

    id: str | None = None
    connection: str | None = None
    memo: str | None = None
    payee: str | None = None
    pending: bool | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class Entry:
    """Entry attributes expose financial data; default rendering does not.

    Amounts keep the sign sent by Toshl. ``location``, ``images``, ``reminders``,
    ``review``, ``settle`` and unknown fields are kept raw in ``extra``.
    """

    id: str
    amount: Decimal | None = None
    currency: Currency | None = None
    date: datetime.date | None = None
    desc: str | None = None
    account: str | None = None
    category: str | None = None
    created: str | None = None
    modified: str | None = None
    tags: list[str] | None = None
    repeat: EntryRepeat | None = None
    transaction: EntryTransaction | None = None
    split: EntrySplit | None = None
    import_: EntryImport | None = None
    completed: bool | None = None
    deleted: bool | None = None
    extra: dict[str, object] = field(default_factory=dict)


def _mapping(value: object) -> dict[str, object] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ResponseDecodeError("Invalid entry object field.")
    return cast(dict[str, object], value)


def _date(value: object) -> datetime.date | None:
    if value is None:
        return None
    match = _DATE.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ResponseDecodeError("Invalid entry date field.")
    try:
        return datetime.date(*(int(part) for part in match.groups()))
    except ValueError:
        raise ResponseDecodeError("Invalid entry date field.") from None


def _integer(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ResponseDecodeError("Invalid entry integer field.")
    return value


def _strings(value: object) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ResponseDecodeError("Invalid entry string list field.")
    return list(value)


def _rest(values: dict[str, object], known: set[str]) -> dict[str, object]:
    return {k: v for k, v in values.items() if k not in known}


def _transaction(value: object) -> EntryTransaction | None:
    data = _mapping(value)
    if data is None:
        return None
    return EntryTransaction(
        id=_string(data.get("id")),
        account=_string(data.get("account")),
        amount=_decimal(data.get("amount")),
        currency=_currency(data.get("currency")),
        extra=_rest(data, {"id", "account", "amount", "currency"}),
    )


def _repeat(value: object) -> EntryRepeat | None:
    data = _mapping(value)
    if data is None:
        return None
    known = {
        "id",
        "frequency",
        "type",
        "status",
        "start",
        "end",
        "interval",
        "count",
        "iteration",
        "template",
    }
    return EntryRepeat(
        id=_string(data.get("id")),
        frequency=_string(data.get("frequency")),
        type=_string(data.get("type")),
        status=_string(data.get("status")),
        start=_date(data.get("start")),
        end=_date(data.get("end")),
        interval=_integer(data.get("interval")),
        count=_integer(data.get("count")),
        iteration=_integer(data.get("iteration")),
        template=_boolean(data.get("template")),
        extra=_rest(data, known),
    )


def _split(value: object) -> EntrySplit | None:
    data = _mapping(value)
    if data is None:
        return None
    return EntrySplit(
        parent=_string(data.get("parent")),
        children=_strings(data.get("children")),
        extra=_rest(data, {"parent", "children"}),
    )


def _import(value: object) -> EntryImport | None:
    data = _mapping(value)
    if data is None:
        return None
    return EntryImport(
        id=_string(data.get("id")),
        connection=_string(data.get("connection")),
        memo=_string(data.get("memo")),
        payee=_string(data.get("payee")),
        pending=_boolean(data.get("pending")),
        extra=_rest(data, {"id", "connection", "memo", "payee", "pending"}),
    )


def _parse_entry(data: object) -> Entry:
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        raise ResponseDecodeError("Expected entry object with required string.")
    values = cast(dict[str, object], data)
    known = {
        "id",
        "amount",
        "currency",
        "date",
        "desc",
        "account",
        "category",
        "created",
        "modified",
        "tags",
        "repeat",
        "transaction",
        "split",
        "import",
        "completed",
        "deleted",
    }
    return Entry(
        id=cast(str, values["id"]),
        amount=_decimal(values.get("amount")),
        currency=_currency(values.get("currency")),
        date=_date(values.get("date")),
        desc=_string(values.get("desc")),
        account=_string(values.get("account")),
        category=_string(values.get("category")),
        created=_string(values.get("created")),
        modified=_string(values.get("modified")),
        tags=_strings(values.get("tags")),
        repeat=_repeat(values.get("repeat")),
        transaction=_transaction(values.get("transaction")),
        split=_split(values.get("split")),
        import_=_import(values.get("import")),
        completed=_boolean(values.get("completed"), legacy=True),
        deleted=_boolean(values.get("deleted"), legacy=True),
        extra=_rest(values, known),
    )
