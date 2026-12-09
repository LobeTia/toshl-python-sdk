"""The user summary of a date range."""

import datetime
from collections.abc import Sequence

from ._budget_models import Summary, _parse_summary
from ._budgets import _range
from ._entries import _filter
from ._params import _put, _text
from ._transport import _Transport


class _SummarySpec:
    """Summary queries without I/O."""

    def _params(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        currency: str | None = None,
        accounts: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        tags: Sequence[str] | None = None,
        locations: Sequence[str] | None = None,
        exclude_categories: Sequence[str] | None = None,
        exclude_tags: Sequence[str] | None = None,
        exclude_locations: Sequence[str] | None = None,
        search: str | None = None,
    ) -> dict[str, str]:
        params = _range(from_date, to_date)
        _put(params, "currency", _text(currency, nonblank=True))
        _put(params, "accounts", _filter(accounts))
        _put(params, "categories", _filter(categories))
        _put(params, "tags", _filter(tags))
        _put(params, "locations", _filter(locations))
        _put(params, "!categories", _filter(exclude_categories))
        _put(params, "!tags", _filter(exclude_tags))
        _put(params, "!locations", _filter(exclude_locations))
        _put(params, "search", _text(search))
        return params


class _Summary(_SummarySpec):
    """Summary of a date range; requires ``entries:r``, ``budgets:r``, ``accounts:r``."""

    def __init__(self, transport: _Transport) -> None:
        self._transport = transport

    def get(
        self,
        *,
        from_date: datetime.date,
        to_date: datetime.date,
        currency: str | None = None,
        accounts: Sequence[str] | None = None,
        categories: Sequence[str] | None = None,
        tags: Sequence[str] | None = None,
        locations: Sequence[str] | None = None,
        exclude_categories: Sequence[str] | None = None,
        exclude_tags: Sequence[str] | None = None,
        exclude_locations: Sequence[str] | None = None,
        search: str | None = None,
    ) -> Summary:
        """Read GET /me/summary; needs ``entries:r``, ``budgets:r``, ``accounts:r``.

        ``currency`` only asks the server to compute; the SDK converts nothing.
        """
        params = self._params(
            from_date=from_date,
            to_date=to_date,
            currency=currency,
            accounts=accounts,
            categories=categories,
            tags=tags,
            locations=locations,
            exclude_categories=exclude_categories,
            exclude_tags=exclude_tags,
            exclude_locations=exclude_locations,
            search=search,
        )
        return _parse_summary(self._transport.get("/me/summary", params))
