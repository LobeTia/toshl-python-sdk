"""Budget create, update and delete models, built on the shared write path."""

import datetime
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Self

from . import errors
from ._budget_models import Budget, BudgetRecurrence
from ._category_tag_writes import _name, _Update
from ._entry_writes import (
    _KEEP,
    _amount,
    _body,
    _code,
    _custom,
    _day,
    _Missing,
    _tags,
    _tree,
)
from ._models import Currency
from ._resources import _segment

_TYPES = ("regular", "delta", "percent")
_FREQUENCIES = ("one-time", "daily", "weekly", "monthly", "yearly")
_SCOPES = ("one", "tail", "all")
_BYDAY = re.compile(r"(?:[+-]?[1-9][0-9]?)?(?:MO|TU|WE|TH|FR|SA|SU)")
_BYMONTHDAY = re.compile(r"[+-]?(?:[1-9]|[12][0-9]|3[01])")
_LAST_DAYS = ("28,29,30,31", "28,29,30", "28,29")
# Keys of a read budget's ``extra`` that update accepts; only "extra" is sent.
_BUDGET_EXTRA = frozenset({"extra", "problem", "median"})
_RECURRENCE_EXTRA = frozenset({"byday", "bymonthday", "bysetpos"})
# Budget filter attribute names and their wire names.
_FILTERS = (
    ("tags", "tags"),
    ("categories", "categories"),
    ("accounts", "accounts"),
    ("exclude_tags", "!tags"),
    ("exclude_categories", "!categories"),
    ("exclude_accounts", "!accounts"),
)


def _unsupported(message: str) -> errors.UnsupportedResourceError:
    return errors.UnsupportedResourceError(message)


def _type(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("Type must be a string.")
    if value not in _TYPES:
        raise ValueError("Invalid budget type.")
    return value


def _number(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        raise TypeError("Number must be a Decimal or an int.")
    number = Decimal(value)
    if not number.is_finite():
        raise ValueError("Number must be finite.")
    return number


def _percent(value: object) -> Decimal:
    number = _number(value)
    if number <= 0:
        raise ValueError("Percent must be greater than 0.")
    return number


def _boolean(value: object) -> bool | None:
    if value is not None and not isinstance(value, bool):
        raise TypeError("Flag must be a boolean.")
    return value


def _text(value: object, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string.")
    return value


def _check_typed(
    type_: str, percent: Decimal | None, delta: Decimal | None
) -> tuple[bool, bool]:
    """Whether the amounts the type needs are missing: (percent, delta)."""
    return type_ == "percent" and percent is None, type_ == "delta" and delta is None


@dataclass(frozen=True, kw_only=True, repr=False)
class BudgetRecurrenceSpec:
    """How a new budget repeats; ``frequency`` is required.

    ``byday`` is one weekday code (``MO``..``SU``) with an optional signed
    number, such as ``-1MO``. ``bymonthday`` is one day (1 to 31, optional
    sign) or, with ``bysetpos="-1"``, one of ``28,29,30,31``, ``28,29,30`` and
    ``28,29``.
    """

    frequency: str
    interval: int | None = None
    start: datetime.date | None = None
    end: datetime.date | None = None
    byday: str | None = None
    bymonthday: str | None = None
    bysetpos: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.frequency, str):
            raise TypeError("Frequency must be a string.")
        if self.frequency not in _FREQUENCIES:
            raise ValueError("Invalid frequency.")
        if self.interval is not None:
            if isinstance(self.interval, bool) or not isinstance(self.interval, int):
                raise TypeError("Interval must be an int.")
            if not 1 <= self.interval <= 127:
                raise ValueError("Interval must be 1 to 127.")
        start = None if self.start is None else _day(self.start)
        end = None if self.end is None else _day(self.end)
        if start is not None and end is not None and end < start:
            raise ValueError("End must not be before start.")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        for label, value in (
            ("Byday", self.byday),
            ("Bymonthday", self.bymonthday),
            ("Bysetpos", self.bysetpos),
        ):
            _text(value, label)
        if self.byday is not None and _BYDAY.fullmatch(self.byday) is None:
            raise ValueError("Invalid byday.")
        last = self.bymonthday in _LAST_DAYS
        if self.bymonthday is not None and not (
            last or _BYMONTHDAY.fullmatch(self.bymonthday)
        ):
            raise ValueError("Invalid bymonthday.")
        if last != (self.bysetpos is not None):
            raise ValueError("Bysetpos goes with the last-day sets only.")
        if self.bysetpos is not None and self.bysetpos != "-1":
            raise ValueError("Invalid bysetpos.")

    def _fields(self) -> dict[str, object]:
        fields: dict[str, object] = {"frequency": self.frequency}
        if self.interval is not None:
            fields["interval"] = self.interval
        if self.start is not None:
            fields["start"] = datetime.date.isoformat(self.start)
        if self.end is not None:
            fields["end"] = datetime.date.isoformat(self.end)
        for key in ("byday", "bymonthday", "bysetpos"):
            value = getattr(self, key)
            if value is not None:
                fields[key] = value
        return fields


@dataclass(frozen=True, kw_only=True, repr=False)
class BudgetCreate:
    """New budget fields; requires ``budgets:rw`` to send.

    ``limit`` and ``rollover_amount`` accept a Decimal or an int, never a
    float. ``type="percent"`` needs ``percent`` and ``type="delta"`` needs
    ``delta``. Filters may be empty lists. ``custom`` is sent as ``extra``.
    """

    name: str
    type: str
    limit: Decimal | int
    currency: str
    percent: Decimal | int | None = None
    delta: Decimal | int | None = None
    rollover: bool | None = None
    rollover_override: bool | None = None
    rollover_amount: Decimal | int | None = None
    recurrence: BudgetRecurrenceSpec | None = None
    tags: Sequence[str] | None = None
    categories: Sequence[str] | None = None
    accounts: Sequence[str] | None = None
    exclude_tags: Sequence[str] | None = None
    exclude_categories: Sequence[str] | None = None
    exclude_accounts: Sequence[str] | None = None
    custom: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        _name(self.name)
        _type(self.type)
        object.__setattr__(self, "limit", _amount(self.limit))
        _code(self.currency)
        percent = None if self.percent is None else _percent(self.percent)
        delta = None if self.delta is None else _number(self.delta)
        object.__setattr__(self, "percent", percent)
        object.__setattr__(self, "delta", delta)
        if any(_check_typed(self.type, percent, delta)):
            raise ValueError("The budget type needs its percent or delta.")
        _boolean(self.rollover)
        _boolean(self.rollover_override)
        if self.rollover_amount is not None:
            object.__setattr__(self, "rollover_amount", _amount(self.rollover_amount))
        if self.recurrence is not None and not isinstance(
            self.recurrence, BudgetRecurrenceSpec
        ):
            raise TypeError("Recurrence must be a BudgetRecurrenceSpec.")
        for attribute, _ in _FILTERS:
            object.__setattr__(self, attribute, _tags(getattr(self, attribute)))
        object.__setattr__(self, "custom", _custom(self.custom))

    def _wire(self) -> bytes:
        fields: dict[str, object] = {
            "name": self.name,
            "type": self.type,
            "limit": self.limit,
            "currency": {"code": self.currency},
        }
        for key in ("percent", "delta", "rollover", "rollover_override"):
            value = getattr(self, key)
            if value is not None:
                fields[key] = value
        if self.rollover_amount is not None:
            fields["rollover_amount"] = self.rollover_amount
        if self.recurrence is not None:
            fields["recurrence"] = self.recurrence._fields()
        for attribute, wire in _FILTERS:
            value = getattr(self, attribute)
            if value is not None:
                fields[wire] = list(value)
        if self.custom is not None:
            fields["extra"] = dict(self.custom)
        return _body(fields)


@dataclass(frozen=True, repr=False)
class BudgetCreated:
    """New ID and optional budget returned by the server."""

    id: str
    budget: Budget | None = None


def _currency_fields(currency: Currency) -> dict[str, object]:
    fields: dict[str, object] = {"code": currency.code}
    if currency.rate is not None:
        fields["rate"] = _tree(currency.rate)
    if currency.fixed is not None:
        fields["fixed"] = currency.fixed
    copied = _tree(dict(currency.extra))
    assert isinstance(copied, dict)
    fields.update(copied)
    return fields


def _recurrence_fields(recurrence: BudgetRecurrence) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key in ("frequency", "interval", "start", "end"):
        value = getattr(recurrence, key)
        if value is not None:
            fields[key] = _tree(value)
    copied = _tree(dict(recurrence.extra))
    assert isinstance(copied, dict)
    fields.update(copied)
    return fields


class BudgetUpdate(_Update):
    """Full budget update, built only by :meth:`from_budget`.

    Requires ``budgets:rw`` to send. Unchanged fields are copied from the read
    budget so nothing is omitted, and so unset, by accident. ``order`` and
    ``recurrence`` cannot be changed; they are sent back as read.
    """

    __slots__ = ("_currency_changed",)
    _currency_changed: bool

    @classmethod
    def from_budget(
        cls,
        budget: Budget,
        *,
        name: str | None | _Missing = _KEEP,
        limit: Decimal | int | None | _Missing = _KEEP,
        currency: str | None | _Missing = _KEEP,
        type: str | None | _Missing = _KEEP,
        percent: Decimal | int | None | _Missing = _KEEP,
        delta: Decimal | int | None | _Missing = _KEEP,
        rollover: bool | None | _Missing = _KEEP,
        rollover_override: bool | None | _Missing = _KEEP,
        rollover_amount: Decimal | int | None | _Missing = _KEEP,
        tags: Sequence[str] | None | _Missing = _KEEP,
        categories: Sequence[str] | None | _Missing = _KEEP,
        accounts: Sequence[str] | None | _Missing = _KEEP,
        exclude_tags: Sequence[str] | None | _Missing = _KEEP,
        exclude_categories: Sequence[str] | None | _Missing = _KEEP,
        exclude_accounts: Sequence[str] | None | _Missing = _KEEP,
    ) -> Self:
        """Build an update from a freshly read ``budget``.

        An omitted keyword keeps the read value. ``None`` clears an optional
        field and raises ValueError on ``name``, ``limit``, ``currency`` or
        ``type``. ``limit`` can change only while the type is ``regular``.
        Raises ``UnsupportedResourceError``, sending nothing, for deleted
        budgets, budgets without ``modified``, budgets of another type,
        budgets lacking a required field after the changes and budgets with
        unknown fields.
        """
        if not isinstance(budget, Budget):
            raise TypeError("Budget required.")
        _segment(budget.id)
        if budget.deleted:
            raise _unsupported("Deleted budgets cannot be updated.") from None
        if not isinstance(budget.modified, str) or not budget.modified.strip():
            raise _unsupported("Budget has no modified value.") from None
        if budget.type not in _TYPES:
            raise _unsupported("Budget has a type this SDK cannot send.") from None
        if any(key not in _BUDGET_EXTRA for key in budget.extra) or (
            budget.recurrence is not None
            and any(key not in _RECURRENCE_EXTRA for key in budget.recurrence.extra)
        ):
            raise _unsupported("Budget has fields this SDK cannot send.") from None
        if name is None or limit is None or currency is None or type is None:
            raise ValueError("Required fields must not be None.")
        picked_name = budget.name if isinstance(name, _Missing) else _name(name)
        picked_type = budget.type if isinstance(type, _Missing) else _type(type)
        assert picked_type is not None
        fields: dict[str, object] = {"id": budget.id, "modified": budget.modified}
        if picked_name is None:
            raise _unsupported("Budget lacks a required field.") from None
        fields["name"] = picked_name
        if isinstance(limit, _Missing):
            if budget.limit is None:
                raise _unsupported("Budget lacks a required field.") from None
            fields["limit"] = _tree(budget.limit)
        else:
            if picked_type != "regular":
                raise ValueError("Limit can change only on a regular budget.")
            fields["limit"] = _amount(limit)
        changed = False
        if isinstance(currency, _Missing):
            if budget.currency is None or not isinstance(budget.currency.code, str):
                raise _unsupported("Budget lacks a required field.") from None
            fields["currency"] = _currency_fields(budget.currency)
        else:
            code = _code(currency)
            if budget.currency is not None and budget.currency.code == code:
                fields["currency"] = _currency_fields(budget.currency)
            else:
                fields["currency"] = {"code": code}
                changed = True
        fields["type"] = picked_type
        picked_percent = (
            budget.percent
            if isinstance(percent, _Missing)
            else None
            if percent is None
            else _percent(percent)
        )
        picked_delta = (
            budget.delta
            if isinstance(delta, _Missing)
            else None
            if delta is None
            else _number(delta)
        )
        if any(_check_typed(picked_type, picked_percent, picked_delta)):
            raise _unsupported("Budget lacks a required field.") from None
        if picked_percent is not None:
            fields["percent"] = _tree(picked_percent)
        if picked_delta is not None:
            fields["delta"] = _tree(picked_delta)
        for key, change in (
            ("rollover", rollover),
            ("rollover_override", rollover_override),
        ):
            flag = getattr(budget, key) if isinstance(change, _Missing) else change
            if flag is not None:
                fields[key] = _boolean(flag)
        if isinstance(rollover_amount, _Missing):
            if budget.rollover_amount is not None:
                fields["rollover_amount"] = _tree(budget.rollover_amount)
        elif rollover_amount is not None:
            fields["rollover_amount"] = _amount(rollover_amount)
        changes = {
            "tags": tags,
            "categories": categories,
            "accounts": accounts,
            "exclude_tags": exclude_tags,
            "exclude_categories": exclude_categories,
            "exclude_accounts": exclude_accounts,
        }
        for attribute, wire in _FILTERS:
            choice = changes[attribute]
            if isinstance(choice, _Missing):
                read = getattr(budget, attribute)
                if read is not None:
                    fields[wire] = _tree(list(read))
            elif choice is not None:
                fields[wire] = list(_tags(choice) or ())
        if budget.order is not None:
            fields["order"] = budget.order
        if budget.recurrence is not None:
            recurrence = _recurrence_fields(budget.recurrence)
            if recurrence:
                fields["recurrence"] = recurrence
        raw = budget.extra.get("extra")
        if raw is not None:
            fields["extra"] = _tree(raw)
        result = object.__new__(cls)
        object.__setattr__(result, "_fields", fields)
        object.__setattr__(result, "_currency_changed", changed)
        _body(fields)  # fail now, before anything is sent
        return result


def _scope(request: BudgetUpdate, scope: object) -> str:
    if not isinstance(scope, str) or scope not in _SCOPES:
        raise ValueError("Scope must be 'one', 'tail' or 'all'.")
    if request._currency_changed and scope != "all":
        raise ValueError("A currency change needs scope 'all'.")
    return scope
