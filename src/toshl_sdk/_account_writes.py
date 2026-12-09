"""Account create, update and delete models, built on the shared write path."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Self

from . import errors
from ._category_tag_writes import _name, _Update
from ._entry_writes import (
    _KEEP,
    _amount,
    _body,
    _code,
    _custom,
    _Missing,
    _tree,
)
from ._models import Account, Currency
from ._resources import _segment

_TYPES = (
    "custom",
    "depository",
    "credit_card",
    "loan",
    "mortgage",
    "brokerage",
    "other",
)
# Extra keys of a read account that are known but never sent back.
_NEVER_SENT = frozenset({"review", "recalculated", "avg", "daily_sum_median", "median"})
# Extra keys of a read account that are sent back, raw.
_RAW_KEYS = (
    "name_override",
    "order",
    "count",
    "goal",
    "connection",
    "settle",
    "billing",
    "extra",
)


def _type(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("Type must be a string.")
    if value not in _TYPES:
        raise ValueError("Invalid account type.")
    return value


def _parent(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Parent must be a string.")
    if not value.strip():
        raise ValueError("Parent must not be blank.")
    return value


def _unsupported(message: str) -> errors.UnsupportedResourceError:
    return errors.UnsupportedResourceError(message)


@dataclass(frozen=True, kw_only=True, repr=False)
class AccountCreate:
    """New account fields; requires ``accounts:rw`` to send.

    ``initial_balance`` accepts a Decimal or an int, never a float; omitting it
    lets the server use 0. ``custom`` is sent as ``extra``.
    """

    name: str
    currency: str
    type: str | None = None
    initial_balance: Decimal | int | None = None
    parent: str | None = None
    custom: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        _name(self.name)
        _code(self.currency)
        if self.type is not None:
            _type(self.type)
        if self.initial_balance is not None:
            object.__setattr__(self, "initial_balance", _amount(self.initial_balance))
        _parent(self.parent)
        object.__setattr__(self, "custom", _custom(self.custom))

    def _wire(self) -> bytes:
        fields: dict[str, object] = {
            "name": self.name,
            "currency": {"code": self.currency},
        }
        if self.type is not None:
            fields["type"] = self.type
        if self.initial_balance is not None:
            fields["initial_balance"] = self.initial_balance
        if self.parent is not None:
            fields["parent"] = self.parent
        if self.custom is not None:
            fields["extra"] = dict(self.custom)
        return _body(fields)


@dataclass(frozen=True, repr=False)
class AccountCreated:
    """New ID and optional account returned by the server."""

    id: str
    account: Account | None = None


def _currency_fields(currency: Currency) -> dict[str, object]:
    if not isinstance(currency.code, str):
        raise _unsupported("Account lacks a required field.") from None
    fields: dict[str, object] = {"code": currency.code}
    if currency.rate is not None:
        fields["rate"] = _tree(currency.rate)
    if currency.fixed is not None:
        fields["fixed"] = currency.fixed
    copied = _tree(dict(currency.extra))
    assert isinstance(copied, dict)
    fields.update(copied)
    return fields


def _connection(value: object) -> object:
    copied = _tree(value)
    if isinstance(copied, dict):
        return {k: v for k, v in copied.items() if k != "logo"}
    return copied


class AccountUpdate(_Update):
    """Full account update, built only by :meth:`from_account`.

    Requires ``accounts:rw`` to send. Unchanged fields are copied from the read
    account so nothing is omitted, and so unset, by accident.
    """

    __slots__ = ()

    @classmethod
    def from_account(
        cls,
        account: Account,
        *,
        name: str | None | _Missing = _KEEP,
        currency: str | None | _Missing = _KEEP,
        type: str | None | _Missing = _KEEP,
        initial_balance: Decimal | int | None | _Missing = _KEEP,
        parent: str | None | _Missing = _KEEP,
    ) -> Self:
        """Build an update from a freshly read ``account``.

        An omitted keyword keeps the read value. ``None`` clears ``type`` or
        ``parent`` and raises ValueError on ``name``, ``currency`` or
        ``initial_balance``. Raises ``UnsupportedResourceError``, sending
        nothing, for deleted accounts, accounts without ``modified``, accounts
        lacking a name or currency and accounts with unknown fields.
        """
        if not isinstance(account, Account):
            raise TypeError("Account required.")
        _segment(account.id)
        if account.deleted:
            raise _unsupported("Deleted accounts cannot be updated.") from None
        if not isinstance(account.modified, str) or not account.modified.strip():
            raise _unsupported("Account has no modified value.") from None
        known = {"parent", *_NEVER_SENT, *_RAW_KEYS}
        if any(key not in known for key in account.extra):
            raise _unsupported("Account has fields this SDK cannot send.") from None
        if name is None or currency is None or initial_balance is None:
            raise ValueError("Required fields must not be None.")
        picked_name = account.name if isinstance(name, _Missing) else _name(name)
        if picked_name is None:
            raise _unsupported("Account lacks a required field.") from None
        fields: dict[str, object] = {
            "id": account.id,
            "modified": account.modified,
            "name": picked_name,
        }
        if isinstance(currency, _Missing):
            if account.currency is None:
                raise _unsupported("Account lacks a required field.") from None
            fields["currency"] = _currency_fields(account.currency)
        else:
            code = _code(currency)
            if account.currency is not None and account.currency.code == code:
                fields["currency"] = _currency_fields(account.currency)
            else:
                fields["currency"] = {"code": code}
        picked_type = account.type if isinstance(type, _Missing) else type
        if picked_type is not None:
            fields["type"] = picked_type if isinstance(type, _Missing) else _type(type)
        picked_balance = (
            account.initial_balance
            if isinstance(initial_balance, _Missing)
            else _amount(initial_balance)
        )
        if picked_balance is not None:
            fields["initial_balance"] = _tree(picked_balance)
        if account.limit is not None:
            fields["limit"] = _tree(account.limit)
        if isinstance(parent, _Missing):
            read_parent = account.extra.get("parent")
            if read_parent is not None:
                fields["parent"] = _tree(read_parent)
        elif parent is not None:
            fields["parent"] = _parent(parent)
        for key in _RAW_KEYS:
            raw = account.extra.get(key)
            if raw is not None:
                fields[key] = _connection(raw) if key == "connection" else _tree(raw)
        result = object.__new__(cls)
        object.__setattr__(result, "_fields", fields)
        _body(fields)  # fail now, before anything is sent
        return result
