# Issue #34: property tests

`tests/test_properties.py`: 12 properties, profile `toshl-properties` (derandomized, 500 examples, no deadline or database). Grid cases pinned as `@example`.

- Decimal: JSON tokens (41 integer, 40 fraction, 3 exponent digits at most) decode exactly. Amounts inside ±10^15 round-trip. Out-of-range amounts send nothing.
- Links: generated headers parse. Next targets built from scheme, userinfo, host, port, path and fragment are followed only when all parts are safe. Printable-ASCII targets (60 characters at most) never leave the origin.
- Retry-After: up to 25 delta digits against budgets of 0 to 10^6, dates from 1970 to 9999, invalid values fall back to backoff.
- Checkpoints: round-trip; altered documents rejected.
- Privacy: generated secrets never appear in reprs.

Narrowed: no RFC 850 dates (century rule unset); integer tokens in `extra` stay int (#3).

Bug: integer token `-0` decodes as `Decimal("0")`; #5 keeps the sign.
