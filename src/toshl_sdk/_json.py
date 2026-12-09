"""Strict JSON decoding shared by the transport and the OAuth token reply."""

import json
from decimal import Decimal
from typing import NoReturn

from . import errors


def _reject_constant(value: str) -> NoReturn:
    raise ValueError("Invalid JSON numeric constant.")


def _decode(content: bytes) -> object:
    try:
        result: object = json.loads(
            content, parse_float=Decimal, parse_constant=_reject_constant
        )
        return result
    except (ValueError, UnicodeError, RecursionError):
        raise errors.ResponseDecodeError("Invalid JSON response.") from None
