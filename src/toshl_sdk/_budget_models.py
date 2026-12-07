"""Typed budget, history, currency and summary data with exact numbers."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import cast

from ._entry_models import _integer, _mapping, _rest, _strings
from ._models import Currency, _boolean, _currency, _decimal, _string
from .errors import ResponseDecodeError


@dataclass(repr=False)
class BudgetRecurrence:
    """Recurrence of a budget; ``byday``, ``bymonthday`` and ``bysetpos`` stay in extra."""

    frequency: str | None = None
    start: str | None = None
    end: str | None = None
    interval: int | None = None
    iteration: int | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class Budget:
    """Budget attributes expose financial data; default rendering does not.

    Dates are opaque strings. Amounts are stored values, never converted.
    ``problem``, ``median`` and unknown fields are kept raw in ``extra``.
    """

    id: str
    parent: str | None = None
    name: str | None = None
    modified: str | None = None
    type: str | None = None
    status: str | None = None
    from_: str | None = None
    to: str | None = None
    limit: Decimal | None = None
    limit_planned: Decimal | None = None
    amount: Decimal | None = None
    planned: Decimal | None = None
    history_amount_median: Decimal | None = None
    rollover_amount: Decimal | None = None
    rollover_amount_planned: Decimal | None = None
    percent: Decimal | None = None
    delta: Decimal | None = None
    currency: Currency | None = None
    rollover: bool | None = None
    rollover_override: bool | None = None
    recalculated: bool | None = None
    deleted: bool | None = None
    order: int | None = None
    recurrence: BudgetRecurrence | None = None
    tags: list[str] | None = None
    categories: list[str] | None = None
    accounts: list[str] | None = None
    exclude_tags: list[str] | None = None
    exclude_categories: list[str] | None = None
    exclude_accounts: list[str] | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class BudgetHistory:
    """One past iteration of a budget."""

    budget_id: str | None = None
    from_: str | None = None
    to: str | None = None
    limit: Decimal | None = None
    limit_planned: Decimal | None = None
    amount: Decimal | None = None
    planned: Decimal | None = None
    rollover_amount: Decimal | None = None
    rollover_amount_planned: Decimal | None = None
    currency: Currency | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class SupportedCurrency:
    """A currency Toshl supports; ``code`` is the key of the response object."""

    code: str
    name: str | None = None
    symbol: str | None = None
    modified: str | None = None
    type: str | None = None
    precision: int | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class SummaryTotals:
    """Totals of expenses or incomes in a summary."""

    sum: Decimal | None = None
    sum_planned: Decimal | None = None
    daily_median: Decimal | None = None
    all_time_avg: Decimal | None = None
    count: int | None = None
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(repr=False)
class Summary:
    """Summary of a date range; amounts are never converted by the SDK."""

    from_: str | None = None
    to: str | None = None
    expenses: SummaryTotals | None = None
    incomes: SummaryTotals | None = None
    budget: Budget | None = None
    left: Decimal | None = None
    left_planned: Decimal | None = None
    balance: Decimal | None = None
    extra: dict[str, object] = field(default_factory=dict)


def _element(data: object) -> dict[str, object]:
    if not isinstance(data, dict):
        raise ResponseDecodeError("Expected an object.")
    return cast(dict[str, object], data)


def _recurrence(value: object) -> BudgetRecurrence | None:
    data = _mapping(value)
    if data is None:
        return None
    return BudgetRecurrence(
        frequency=_string(data.get("frequency")),
        start=_string(data.get("start")),
        end=_string(data.get("end")),
        interval=_integer(data.get("interval")),
        iteration=_integer(data.get("iteration")),
        extra=_rest(data, {"frequency", "start", "end", "interval", "iteration"}),
    )


def _parse_budget(data: object) -> Budget:
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        raise ResponseDecodeError("Expected budget object with required string.")
    values = cast(dict[str, object], data)
    known = {
        "id",
        "parent",
        "name",
        "modified",
        "type",
        "status",
        "from",
        "to",
        "limit",
        "limit_planned",
        "amount",
        "planned",
        "history_amount_median",
        "rollover_amount",
        "rollover_amount_planned",
        "percent",
        "delta",
        "currency",
        "rollover",
        "rollover_override",
        "recalculated",
        "deleted",
        "order",
        "recurrence",
        "tags",
        "categories",
        "accounts",
        "!tags",
        "!categories",
        "!accounts",
    }
    return Budget(
        id=cast(str, values["id"]),
        parent=_string(values.get("parent")),
        name=_string(values.get("name")),
        modified=_string(values.get("modified")),
        type=_string(values.get("type")),
        status=_string(values.get("status")),
        from_=_string(values.get("from")),
        to=_string(values.get("to")),
        limit=_decimal(values.get("limit")),
        limit_planned=_decimal(values.get("limit_planned")),
        amount=_decimal(values.get("amount")),
        planned=_decimal(values.get("planned")),
        history_amount_median=_decimal(values.get("history_amount_median")),
        rollover_amount=_decimal(values.get("rollover_amount")),
        rollover_amount_planned=_decimal(values.get("rollover_amount_planned")),
        percent=_decimal(values.get("percent")),
        delta=_decimal(values.get("delta")),
        currency=_currency(values.get("currency")),
        rollover=_boolean(values.get("rollover")),
        rollover_override=_boolean(values.get("rollover_override")),
        recalculated=_boolean(values.get("recalculated")),
        deleted=_boolean(values.get("deleted"), legacy=True),
        order=_integer(values.get("order")),
        recurrence=_recurrence(values.get("recurrence")),
        tags=_strings(values.get("tags")),
        categories=_strings(values.get("categories")),
        accounts=_strings(values.get("accounts")),
        exclude_tags=_strings(values.get("!tags")),
        exclude_categories=_strings(values.get("!categories")),
        exclude_accounts=_strings(values.get("!accounts")),
        extra=_rest(values, known),
    )


def _parse_history(data: object) -> BudgetHistory:
    values = _element(data)
    known = {
        "budget_id",
        "from",
        "to",
        "limit",
        "limit_planned",
        "amount",
        "planned",
        "rollover_amount",
        "rollover_amount_planned",
        "currency",
    }
    return BudgetHistory(
        budget_id=_string(values.get("budget_id")),
        from_=_string(values.get("from")),
        to=_string(values.get("to")),
        limit=_decimal(values.get("limit")),
        limit_planned=_decimal(values.get("limit_planned")),
        amount=_decimal(values.get("amount")),
        planned=_decimal(values.get("planned")),
        rollover_amount=_decimal(values.get("rollover_amount")),
        rollover_amount_planned=_decimal(values.get("rollover_amount_planned")),
        currency=_currency(values.get("currency")),
        extra=_rest(values, known),
    )


def _parse_currencies(data: object) -> list[SupportedCurrency]:
    values = _element(data)
    result: list[SupportedCurrency] = []
    for code, value in values.items():
        if not code:
            raise ResponseDecodeError("Empty currency code.")
        item = _element(value)
        result.append(
            SupportedCurrency(
                code=code,
                name=_string(item.get("name")),
                symbol=_string(item.get("symbol")),
                modified=_string(item.get("modified")),
                type=_string(item.get("type")),
                precision=_integer(item.get("precision")),
                extra=_rest(item, {"name", "symbol", "modified", "type", "precision"}),
            )
        )
    return result


def _totals(value: object) -> SummaryTotals | None:
    data = _mapping(value)
    if data is None:
        return None
    return SummaryTotals(
        sum=_decimal(data.get("sum")),
        sum_planned=_decimal(data.get("sum_planned")),
        daily_median=_decimal(data.get("daily_median")),
        all_time_avg=_decimal(data.get("all_time_avg")),
        count=_integer(data.get("count")),
        extra=_rest(
            data, {"sum", "sum_planned", "daily_median", "all_time_avg", "count"}
        ),
    )


def _parse_summary(data: object) -> Summary:
    values = _element(data)
    known = {
        "from",
        "to",
        "expenses",
        "incomes",
        "budget",
        "left",
        "left_planned",
        "balance",
    }
    raw_budget = values.get("budget")
    return Summary(
        from_=_string(values.get("from")),
        to=_string(values.get("to")),
        expenses=_totals(values.get("expenses")),
        incomes=_totals(values.get("incomes")),
        budget=None if raw_budget is None else _parse_budget(raw_budget),
        left=_decimal(values.get("left")),
        left_planned=_decimal(values.get("left_planned")),
        balance=_decimal(values.get("balance")),
        extra=_rest(values, known),
    )
