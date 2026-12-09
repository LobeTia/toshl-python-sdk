"""Entry write models, validation, JSON encoding and response parsing.

Amounts, descriptions, tags, IDs, dates, ``modified`` values and custom data
never appear in a repr, str or exception message of anything here.
"""

import datetime
import enum
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import FrozenInstanceError, dataclass
from decimal import Decimal
from typing import Self
from urllib.parse import unquote

from . import errors
from ._entry_models import Entry, EntryRepeat, EntryTransaction, _parse_entry
from ._models import Currency
from ._resources import _segment, _sequence
from ._transport import _decode

_LIMIT = Decimal(10**15)
_CURRENCY = re.compile(r"[A-Z0-9_]{2,10}")
_MAX_DESC = 255
# Extra keys of a read entry that are sent back on update, raw.
_RAW_KEYS = ("location", "images", "reminders", "review", "settle", "extra")
_READ_ONLY_IMAGE_KEYS = frozenset({"path", "filename", "type", "status"})
_LOCATION_PREFIXES = ("https://api.toshl.com/entries/", "/entries/")
_LOCATION_SEGMENT = re.compile(r"[A-Za-z0-9._~!$&'()*+,;=:@%-]+")
_JSON_SPACE = b" \t\r\n"
_FREQUENCIES = ("daily", "weekly", "monthly", "yearly")
_SCOPES = ("one", "tail", "all")
_MAX_INTERVAL = 127
# Extra keys of a read repeat: sent back, or (template_*) dropped as read-only.
_REPEAT_SENT = ("byday", "bymonthday", "bysetpos", "entries")
_REPEAT_DROPPED = ("template_start", "template_end")


class _Missing(enum.Enum):
    """Type of the default of ``from_entry`` changes: keep the read value."""

    KEEP = enum.auto()


_KEEP = _Missing.KEEP


# Validation


def _amount(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        raise TypeError("Amount must be a Decimal or an int.")
    number = Decimal(value)
    if not number.is_finite() or not -_LIMIT < number < _LIMIT:
        raise ValueError("Amount must be finite and within the allowed range.")
    return number


def _code(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("Currency must be a string.")
    if _CURRENCY.fullmatch(value) is None:
        raise ValueError("Currency must be a code of 2 to 10 characters A-Z, 0-9, _.")
    return value


def _day(value: object) -> datetime.date:
    if not isinstance(value, datetime.date) or isinstance(value, datetime.datetime):
        raise TypeError("Date must be a date, not a datetime.")
    return datetime.date(value.year, value.month, value.day)


def _name(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("Account and category must be strings.")
    if not value.strip():
        raise ValueError("Account and category must not be blank.")
    return value


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("Repeat rule text must be a string.")
    if not value.strip():
        raise ValueError("Repeat rule text must not be blank.")
    return value


def _rule_int(value: object, low: int, high: int | None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("Repeat rule numbers must be ints.")
    if value < low or (high is not None and value > high):
        raise ValueError("Repeat rule number is out of range.")
    return int(value)


def _rate(value: object) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        raise TypeError("Rate must be a Decimal or an int.")
    number = Decimal(value)
    if not number.is_finite() or number <= 0:
        raise ValueError("Rate must be finite and greater than 0.")
    return number


def _scope(value: object) -> str | None:
    """Validated update or delete scope; None when not given."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Scope must be a string.")
    if value not in _SCOPES:
        raise ValueError("Scope must be 'one', 'tail' or 'all'.")
    return value


def _desc(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Description must be a string.")
    if len(value) > _MAX_DESC:
        raise ValueError("Description is too long.")
    return value


def _tags(value: Sequence[str] | None) -> tuple[str, ...] | None:
    if value is None:
        return None
    _sequence(value)
    return tuple(value)


def _flag(value: object) -> bool | None:
    if value is not None and not isinstance(value, bool):
        raise TypeError("Completed must be a boolean.")
    return value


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


# Request models


@dataclass(frozen=True, kw_only=True, eq=False, repr=False)
class RepeatRule:
    """Repeat rule of a new entry; validated at construction.

    ``count`` can be given instead of ``end``, never both. ``byday``,
    ``bymonthday`` and ``bysetpos`` are sent as written: the server may answer
    400 for a syntax it does not accept.
    """

    start: datetime.date
    frequency: str
    interval: int
    end: datetime.date | None = None
    count: int | None = None
    byday: str | None = None
    bymonthday: str | None = None
    bysetpos: str | None = None

    def __post_init__(self) -> None:
        start = _day(self.start)
        end = None if self.end is None else _day(self.end)
        if not isinstance(self.frequency, str):
            raise TypeError("Frequency must be a string.")
        if self.frequency not in _FREQUENCIES:
            raise ValueError("Frequency must be daily, weekly, monthly or yearly.")
        values: dict[str, object] = {
            "start": start,
            "end": end,
            "interval": _rule_int(self.interval, 1, _MAX_INTERVAL),
            "count": None if self.count is None else _rule_int(self.count, 1, None),
            "byday": None if self.byday is None else _text(self.byday),
            "bymonthday": None if self.bymonthday is None else _text(self.bymonthday),
            "bysetpos": None if self.bysetpos is None else _text(self.bysetpos),
        }
        if end is not None and values["count"] is not None:
            raise ValueError("Give either end or count, not both.")
        if end is not None and end < start:
            raise ValueError("End must not be before start.")
        for name, value in values.items():
            object.__setattr__(self, name, value)

    def _fields(self) -> dict[str, object]:
        fields: dict[str, object] = {
            "start": datetime.date.isoformat(self.start),
            "frequency": self.frequency,
            "interval": self.interval,
        }
        if self.end is not None:
            fields["end"] = datetime.date.isoformat(self.end)
        for name in ("count", "byday", "bymonthday", "bysetpos"):
            value = getattr(self, name)
            if value is not None:
                fields[name] = value
        return fields


@dataclass(frozen=True, kw_only=True, eq=False, repr=False)
class TransferCompanion:
    """The other half of a new transfer: its account and currency.

    ``rate`` and ``fixed`` are optional. Validated at construction.
    """

    account: str
    currency: str
    rate: Decimal | int | None = None
    fixed: bool | None = None

    def __post_init__(self) -> None:
        values: dict[str, object] = {
            "account": _name(self.account),
            "currency": _code(self.currency),
            "rate": _rate(self.rate),
            "fixed": _flag(self.fixed),
        }
        for name, value in values.items():
            object.__setattr__(self, name, value)

    def _fields(self) -> dict[str, object]:
        currency: dict[str, object] = {"code": self.currency}
        if self.rate is not None:
            currency["rate"] = self.rate
        if self.fixed is not None:
            currency["fixed"] = self.fixed
        return {"account": self.account, "currency": currency}


@dataclass(frozen=True, kw_only=True, eq=False, repr=False)
class EntryCreate:
    """Fields of a new entry; ``custom`` is sent as ``extra``.

    Validates at construction and keeps private copies of ``tags`` and
    ``custom``. ``amount`` accepts a Decimal or an int, never a float. Toshl
    permission ``entries:rw`` is needed to send it.
    """

    amount: Decimal | int
    currency: str
    date: datetime.date
    account: str
    category: str
    desc: str | None = None
    tags: Sequence[str] | None = None
    completed: bool | None = None
    custom: Mapping[str, object] | None = None
    repeat: RepeatRule | None = None
    transaction: TransferCompanion | None = None

    def __post_init__(self) -> None:
        if self.repeat is not None and not isinstance(self.repeat, RepeatRule):
            raise TypeError("repeat must be a RepeatRule.")
        if self.transaction is not None and not isinstance(
            self.transaction, TransferCompanion
        ):
            raise TypeError("transaction must be a TransferCompanion.")
        values = {
            "amount": _amount(self.amount),
            "currency": _code(self.currency),
            "date": _day(self.date),
            "account": _name(self.account),
            "category": _name(self.category),
            "desc": _desc(self.desc),
            "tags": _tags(self.tags),
            "completed": _flag(self.completed),
            "custom": _custom(self.custom),
        }
        if (
            self.transaction is not None
            and self.transaction.account == values["account"]
        ):
            raise ValueError("A transfer needs two different accounts.")
        for name, value in values.items():
            object.__setattr__(self, name, value)

    def _wire(self) -> bytes:
        fields: dict[str, object] = {
            "amount": self.amount,
            "currency": {"code": self.currency},
            "date": datetime.date.isoformat(self.date),
            "account": self.account,
            "category": self.category,
        }
        if self.desc is not None:
            fields["desc"] = self.desc
        if self.tags is not None:
            fields["tags"] = list(self.tags)
        if self.completed is not None:
            fields["completed"] = self.completed
        if self.custom is not None:
            fields["extra"] = dict(self.custom)
        if self.repeat is not None:
            fields["repeat"] = self.repeat._fields()
        if self.transaction is not None:
            fields["transaction"] = self.transaction._fields()
        return _body(fields)


@dataclass(frozen=True, repr=False)
class EntryCreated:
    """Result of a create: the new ID and the entry, when the response had one."""

    id: str
    entry: Entry | None = None


def _unsupported(message: str) -> errors.UnsupportedEntryError:
    return errors.UnsupportedEntryError(message)


def _scalar(value: object, kind: type) -> object:
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise TypeError("Entry field has an unexpected type.")
    return value


def _nested(known: dict[str, object], extra: Mapping[str, object]) -> dict[str, object]:
    fields = {key: _tree(value) for key, value in known.items() if value is not None}
    copied = _tree(dict(extra))
    assert isinstance(copied, dict)
    fields.update(copied)
    return fields


def _currency_fields(currency: Currency) -> dict[str, object]:
    if not isinstance(currency.code, str):
        raise _unsupported("Entry lacks a required field.") from None
    return _nested(
        {"code": currency.code, "rate": currency.rate, "fixed": currency.fixed},
        currency.extra,
    )


def _images(value: object) -> object:
    copied = _tree(value)
    if isinstance(copied, list):
        return [
            {k: v for k, v in item.items() if k not in _READ_ONLY_IMAGE_KEYS}
            if isinstance(item, dict)
            else item
            for item in copied
        ]
    return copied


def _repeat_fields(repeat: EntryRepeat) -> dict[str, object]:
    if repeat.start is None or repeat.frequency is None or repeat.interval is None:
        raise _unsupported("Repeat lacks a required field.") from None
    if any(key not in _REPEAT_SENT + _REPEAT_DROPPED for key in repeat.extra):
        raise _unsupported("Repeat has fields this SDK cannot send.") from None
    known: dict[str, object] = {
        "id": None if repeat.id is None else _scalar(repeat.id, str),
        "start": datetime.date.isoformat(_day(repeat.start)),
        "end": None
        if repeat.end is None
        else datetime.date.isoformat(_day(repeat.end)),
        "frequency": _scalar(repeat.frequency, str),
        "interval": _scalar(repeat.interval, int),
        "count": None if repeat.count is None else _scalar(repeat.count, int),
        "iteration": None
        if repeat.iteration is None
        else _scalar(repeat.iteration, int),
        "type": None if repeat.type is None else _scalar(repeat.type, str),
        "status": None if repeat.status is None else _scalar(repeat.status, str),
    }
    sent = {k: v for k, v in repeat.extra.items() if k in _REPEAT_SENT}
    return _nested(known, sent)


def _transaction_fields(item: EntryTransaction) -> dict[str, object]:
    if item.account is None or item.currency is None or item.extra:
        raise _unsupported(
            "Transfer lacks or has fields this SDK cannot send."
        ) from None
    known: dict[str, object] = {
        "id": None if item.id is None else _scalar(item.id, str),
        "account": _scalar(item.account, str),
        "amount": None if item.amount is None else _scalar(item.amount, Decimal),
        "currency": _currency_fields(item.currency),
    }
    return _nested(known, {})


class EntryUpdate:
    """A full update of an entry, built only by :meth:`from_entry`.

    Unchanged fields are copied from the entry that was read, so nothing is
    omitted (and so unset) by accident. Toshl permission ``entries:rw`` is
    needed to send it.
    """

    __slots__ = ("_fields", "_id", "_modified")

    _id: str
    _modified: str
    _fields: dict[str, object]

    def __init__(self, *args: object, **kwargs: object) -> None:
        raise TypeError("EntryUpdate is built with EntryUpdate.from_entry.")

    def __setattr__(self, name: str, value: object) -> None:
        raise FrozenInstanceError("EntryUpdate is frozen.")

    def __delattr__(self, name: str) -> None:
        raise FrozenInstanceError("EntryUpdate is frozen.")

    @property
    def id(self) -> str:
        """ID of the entry to update."""
        return self._id

    @property
    def modified(self) -> str:
        """The ``modified`` value of the read entry, sent verbatim."""
        return self._modified

    @classmethod
    def from_entry(
        cls,
        entry: Entry,
        *,
        amount: Decimal | int | None | _Missing = _KEEP,
        currency: str | None | _Missing = _KEEP,
        date: datetime.date | None | _Missing = _KEEP,
        account: str | None | _Missing = _KEEP,
        category: str | None | _Missing = _KEEP,
        desc: str | None | _Missing = _KEEP,
        tags: Sequence[str] | None | _Missing = _KEEP,
        completed: bool | None | _Missing = _KEEP,
    ) -> Self:
        """Build an update from a freshly read ``entry``.

        An omitted keyword keeps the read value. ``None`` clears ``desc``,
        ``tags`` or ``completed`` and raises ValueError on a required field. A
        new ``currency`` drops the read rate and fixed flag. A repeat and a
        transfer companion are copied back unchanged. Raises
        ``UnsupportedEntryError``, sending nothing, for deleted entries,
        entries without ``modified``, entries lacking a required field
        (including an incomplete repeat or companion) and entries with
        unknown fields.
        """
        if not isinstance(entry, Entry):
            raise TypeError("Entry required.")
        _segment(entry.id)
        if entry.deleted:
            raise _unsupported("Deleted entries cannot be updated.") from None
        if not isinstance(entry.modified, str) or not entry.modified.strip():
            raise _unsupported("Entry has no modified value.") from None
        if any(key not in _RAW_KEYS for key in entry.extra):
            raise _unsupported("Entry has fields this SDK cannot send.") from None
        for name, value in (
            ("amount", amount),
            ("currency", currency),
            ("date", date),
            ("account", account),
            ("category", category),
        ):
            if value is None:
                raise ValueError(f"{name.capitalize()} must not be None.")
        fields: dict[str, object] = {"id": entry.id, "modified": entry.modified}
        fields["amount"] = cls._pick_amount(entry, amount)
        fields["currency"] = cls._pick_currency(entry, currency)
        fields["date"] = cls._pick_date(entry, date)
        fields["account"] = cls._pick_text(entry.account, account)
        fields["category"] = cls._pick_text(entry.category, category)
        if isinstance(desc, _Missing):
            read_desc = entry.desc
            if read_desc is not None:
                fields["desc"] = _scalar(read_desc, str)
        elif desc is not None:
            fields["desc"] = _desc(desc)
        if isinstance(tags, _Missing):
            if entry.tags is not None:
                fields["tags"] = _tree(list(entry.tags))
        elif tags is not None:
            fields["tags"] = list(_tags(tags) or ())
        if isinstance(completed, _Missing):
            if entry.completed is not None:
                fields["completed"] = _scalar(entry.completed, bool)
        elif completed is not None:
            fields["completed"] = _flag(completed)
        if entry.split is not None:
            fields["split"] = _nested(
                {"parent": entry.split.parent, "children": entry.split.children},
                entry.split.extra,
            )
        if entry.import_ is not None:
            item = entry.import_
            fields["import"] = _nested(
                {
                    "id": item.id,
                    "connection": item.connection,
                    "memo": item.memo,
                    "payee": item.payee,
                    "pending": item.pending,
                },
                item.extra,
            )
        if entry.repeat is not None:
            fields["repeat"] = _repeat_fields(entry.repeat)
        if entry.transaction is not None:
            fields["transaction"] = _transaction_fields(entry.transaction)
        for key in _RAW_KEYS:
            raw = entry.extra.get(key)
            if raw is not None:
                fields[key] = _images(raw) if key == "images" else _tree(raw)
        update = object.__new__(cls)
        object.__setattr__(update, "_id", entry.id)
        object.__setattr__(update, "_modified", entry.modified)
        object.__setattr__(update, "_fields", fields)
        _body(fields)  # fail now, before anything is sent
        return update

    @staticmethod
    def _pick_amount(entry: Entry, change: Decimal | int | None | _Missing) -> object:
        if not isinstance(change, _Missing):
            return _amount(change)
        if entry.amount is None:
            raise _unsupported("Entry lacks a required field.") from None
        return _tree(_scalar(entry.amount, Decimal))

    @staticmethod
    def _pick_currency(entry: Entry, change: str | None | _Missing) -> object:
        if not isinstance(change, _Missing):
            code = _code(change)
            if entry.currency is not None and entry.currency.code == code:
                return _currency_fields(entry.currency)
            return {"code": code}
        if entry.currency is None:
            raise _unsupported("Entry lacks a required field.") from None
        return _currency_fields(entry.currency)

    @staticmethod
    def _pick_date(entry: Entry, change: datetime.date | None | _Missing) -> object:
        if not isinstance(change, _Missing):
            return datetime.date.isoformat(_day(change))
        if entry.date is None:
            raise _unsupported("Entry lacks a required field.") from None
        return datetime.date.isoformat(_day(entry.date))

    @staticmethod
    def _pick_text(read: str | None, change: str | None | _Missing) -> object:
        if not isinstance(change, _Missing):
            return _name(change)
        if read is None:
            raise _unsupported("Entry lacks a required field.") from None
        return _scalar(read, str)

    def _has_repeat(self) -> bool:
        return "repeat" in self._fields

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


def _parse_created(status: int, location: str | None, content: bytes) -> EntryCreated:
    located: str | None = None
    if location is not None:
        located = _location_id(location)
        if located is None:
            raise errors.WriteResponseError(status, None) from None
    if _blank(content):
        if located is None:
            raise errors.WriteResponseError(status, None) from None
        return EntryCreated(located, None)
    try:
        entry = _parse_entry(_decode(content))
    except errors.ResponseDecodeError:
        entry = None
    if entry is None or not _usable_id(entry.id):
        raise errors.WriteResponseError(status, None) from None
    if located is not None and located != entry.id:
        raise errors.WriteResponseError(status, None) from None
    return EntryCreated(entry.id, entry)


def _parse_updated(status: int, entry_id: str, content: bytes) -> Entry | None:
    if _blank(content):
        return None
    try:
        entry = _parse_entry(_decode(content))
    except errors.ResponseDecodeError:
        entry = None
    if entry is None or entry.id != entry_id:
        raise errors.WriteResponseError(status, entry_id) from None
    return entry
