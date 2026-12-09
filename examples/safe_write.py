"""Create, update and delete entries without guessing at the outcome.

The rules this file shows:

- Updates are built from a fresh read with ``EntryUpdate.from_entry``, so every
  field the caller did not change is sent back as read.
- A repeating entry needs an explicit ``scope``; the SDK refuses to rely on the
  server default (``all``).
- Writes are sent exactly once. ``WriteOutcomeUnknown`` (and a 5xx) means the
  write may or may not have been applied: re-read before doing anything else.

Running the file talks to an ``httpx.MockTransport`` with synthetic data. It
needs no token and makes no network call; the fake server drops the
connection on the second PUT to show the outcome-unknown path.
"""

import datetime
import json
from decimal import Decimal

import httpx

from toshl_sdk import (
    EntryCreate,
    EntryUpdate,
    RetryPolicy,
    ToshlClient,
    errors,
)

_ENTRY = {
    "id": "e9",
    "amount": -12.5,
    "currency": {"code": "EUR"},
    "date": "2026-12-09",
    "account": "a1",
    "category": "c1",
    "desc": "lunch",
    "modified": "2026-12-09 12:00:00.000",
}
_REPEATING = {
    **_ENTRY,
    "id": "r1",
    "repeat": {"start": "2026-01-01", "frequency": "monthly", "interval": 1},
}


def rename(client: ToshlClient, entry_id: str, desc: str) -> None:
    """Change one field; on an unknown outcome, re-read and report."""
    fresh = client.entries.get(entry_id)
    request = EntryUpdate.from_entry(fresh, desc=desc)
    try:
        client.entries.update(request)
        print("updated")
    except errors.WriteOutcomeUnknown:
        # Never resend blindly: the PUT may have been applied.
        after = client.entries.get(entry_id)
        print("outcome unknown, applied:", after.desc == desc)
    except errors.ConflictError:
        print("changed meanwhile: re-read and rebuild the update")


class _FakeToshl:
    def __init__(self) -> None:
        self.puts = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if method == "POST" and path == "/entries":
            return httpx.Response(201, headers={"Location": "/entries/e9"})
        if method == "GET" and path == "/entries/e9":
            return httpx.Response(200, json=_ENTRY)
        if method == "PUT" and path == "/entries/e9":
            self.puts += 1
            if self.puts == 2:
                raise httpx.ReadError("connection dropped", request=request)
            return httpx.Response(200, json={**_ENTRY, **json.loads(request.content)})
        if method == "GET" and path == "/entries/r1":
            return httpx.Response(200, json=_REPEATING)
        if method == "DELETE" and path == "/entries/r1":
            print("DELETE sent with", dict(request.url.params))
            return httpx.Response(204)
        return httpx.Response(404, json={"error_id": "not_found"})


def _main() -> None:
    client = ToshlClient(
        token="synthetic-token",
        transport=httpx.MockTransport(_FakeToshl()),
        retry=RetryPolicy(max_retries=0),
    )
    with client:
        created = client.entries.create(
            EntryCreate(
                amount=Decimal("-12.50"),
                currency="EUR",
                date=datetime.date(2026, 12, 9),
                account="a1",
                category="c1",
                desc="lunch",
            )
        )
        print("created", created.id)

        rename(client, created.id, "team lunch")
        rename(client, created.id, "team lunch")

        try:
            client.entries.delete("r1")
        except errors.UnsupportedEntryError:
            print("refused: a repeating entry needs an explicit scope")
        client.entries.delete("r1", scope="one")


if __name__ == "__main__":
    _main()
