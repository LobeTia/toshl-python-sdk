"""Remaining limit of each budget in one month, without currency conversion.

The SDK returns budgets as Toshl sent them. Each remaining limit (``limit -
amount``) stays in the budget's own currency, so budgets in different
currencies are never added together. Running the file prints synthetic data; it
needs no token and makes no network call.
"""

import datetime
from collections.abc import Iterable
from decimal import Decimal

from toshl_sdk import Budget, Currency, Summary, SummaryTotals, ToshlClient


def remaining_limits(budgets: Iterable[Budget]) -> dict[str, tuple[str, Decimal]]:
    """Map budget ID to its currency code and remaining limit.

    Budgets that are deleted or lack a limit, an amount or a currency are
    skipped.
    """
    result: dict[str, tuple[str, Decimal]] = {}
    for budget in budgets:
        if budget.deleted:
            continue
        if budget.limit is None or budget.amount is None or budget.currency is None:
            continue
        result[budget.id] = (budget.currency.code, budget.limit - budget.amount)
    return result


def read_month(
    token: str, month_start: datetime.date, month_end: datetime.date
) -> tuple[dict[str, tuple[str, Decimal]], Summary]:
    """Read one month's budgets and the summary of the same range."""
    with ToshlClient(token=token) as client:
        budgets = client.budgets.iter_all(from_date=month_start, to_date=month_end)
        limits = remaining_limits(budgets)
        summary = client.summary.get(from_date=month_start, to_date=month_end)
    return limits, summary


def _synthetic() -> tuple[list[Budget], Summary]:
    eur = Currency(code="EUR")
    usd = Currency(code="USD")
    budgets = [
        Budget(id="1", limit=Decimal(300), amount=Decimal("120.40"), currency=eur),
        Budget(id="2", limit=Decimal(80), amount=Decimal("95.10"), currency=usd),
        Budget(
            id="3", limit=Decimal(50), amount=Decimal(0), currency=eur, deleted=True
        ),
        Budget(id="4", limit=Decimal(10), currency=eur),
    ]
    summary = Summary(
        expenses=SummaryTotals(sum=Decimal("-215.50")),
        incomes=SummaryTotals(sum=Decimal(1000)),
        balance=Decimal("784.50"),
    )
    return budgets, summary


if __name__ == "__main__":
    synthetic_budgets, synthetic_summary = _synthetic()
    for budget_id, (code, left) in sorted(remaining_limits(synthetic_budgets).items()):
        print(budget_id, code, left)
    if synthetic_summary.balance is not None:
        print("balance", synthetic_summary.balance)
