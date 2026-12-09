"""Supported currencies: one unpaginated read."""

import builtins
from collections.abc import Sequence

from ._budget_models import SupportedCurrency, _parse_currencies
from ._entries import _filter
from ._params import _put, _text
from ._transport import _Transport


class _CurrenciesSpec:
    """Currency queries without I/O."""

    def _params(
        self,
        *,
        currencies: Sequence[str] | None = None,
        since: str | None = None,
        types: str | None = None,
    ) -> dict[str, str]:
        params: dict[str, str] = {}
        _put(params, "currencies", _filter(currencies))
        _put(params, "since", _text(since, nonblank=True))
        _put(
            params,
            "types",
            _text(types, choices=("fiat", "commodity", "crypto", "deprecated")),
        )
        return params


class _Currencies(_CurrenciesSpec):
    """Supported currencies; requires Toshl permission ``entries:r``."""

    def __init__(self, transport: _Transport) -> None:
        self._transport = transport

    def list(
        self,
        *,
        currencies: Sequence[str] | None = None,
        since: str | None = None,
        types: str | None = None,
    ) -> builtins.list[SupportedCurrency]:
        """Read all supported currencies; requires ``entries:r``. Not paginated."""
        params = self._params(currencies=currencies, since=since, types=types)
        return _parse_currencies(self._transport.get("/currencies", params))
