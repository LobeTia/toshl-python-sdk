"""Total entries per currency code over a date range, without conversion.

The SDK returns entries as Toshl sent them. Which entries count, and how they
add up, is the application's decision: this example skips transfers and pending
bank imports. Running the file totals synthetic entries; it needs no token and
makes no network call.
"""

import datetime
from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal

from toshl_sdk import Currency, Entry, EntryImport, EntryTransaction, ToshlClient


def totals_per_currency(entries: Iterable[Entry]) -> dict[str, Decimal]:
    """Sum amounts per currency code, skipping transfers and pending imports."""
    totals: defaultdict[str, Decimal] = defaultdict(Decimal)
    for entry in entries:
        if entry.transaction is not None:
            continue
        if entry.import_ is not None and entry.import_.pending:
            continue
        if entry.amount is None or entry.currency is None:
            continue
        totals[entry.currency.code] += entry.amount
    return dict(totals)


def read_totals(
    token: str, from_date: datetime.date, to_date: datetime.date
) -> dict[str, Decimal]:
    """Read every entry between both bounds and total them."""
    with ToshlClient(token=token) as client:
        entries = client.entries.iter_all(from_date=from_date, to_date=to_date)
        return totals_per_currency(entries)


def _synthetic() -> list[Entry]:
    eur = Currency(code="EUR")
    usd = Currency(code="USD")
    return [
        Entry(id="1", amount=Decimal("-12.50"), currency=eur),
        Entry(id="2", amount=Decimal("100"), currency=eur),
        Entry(id="3", amount=Decimal("-3.20"), currency=usd),
        Entry(
            id="4",
            amount=Decimal("-50"),
            currency=eur,
            transaction=EntryTransaction(id="5", account="b"),
        ),
        Entry(
            id="6",
            amount=Decimal("-9.99"),
            currency=eur,
            import_=EntryImport(pending=True),
        ),
    ]


if __name__ == "__main__":
    for code, total in sorted(totals_per_currency(_synthetic()).items()):
        print(code, total)
