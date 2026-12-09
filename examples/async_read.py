"""Concurrent reads and an incremental entry sync with the async client.

One ``AsyncToshlClient`` serves several tasks on one event loop. ``iter_all``
and ``sync`` return async iterators; the checkpoint is available only after a
sync run was consumed to the end. ``main`` uses a real token; running the file
injects an ``httpx.MockTransport`` with synthetic data, so it needs no token and
makes no network call.
"""

import asyncio
import datetime
import os

import httpx

from toshl_sdk import AsyncToshlClient, Entry, RetryPolicy, SyncCheckpoint

FROM = datetime.date(2026, 1, 1)
TO = datetime.date(2026, 12, 31)


async def read(client: AsyncToshlClient, checkpoint: SyncCheckpoint | None) -> str:
    """Read the profile and accounts concurrently, then sync entries.

    Returns the next checkpoint as JSON for the application to store.
    """
    profile, accounts = await asyncio.gather(
        client.me.get(), client.accounts.list(per_page=100)
    )
    print("profile", profile.id, "accounts", len(accounts))

    changed: dict[str, Entry] = {}
    run = client.entries.sync(from_date=FROM, to_date=TO, checkpoint=checkpoint)
    async for entry in run:
        if entry.deleted:
            changed.pop(entry.id, None)
        else:
            changed[entry.id] = entry
    for entry in changed.values():
        code = entry.currency.code if entry.currency else "?"
        print("entry", entry.id, entry.amount, code)
    return run.checkpoint.to_json()


async def main() -> None:
    """Read real data; needs TOSHL_TOKEN with user:r, accounts:r, entries:r."""
    async with AsyncToshlClient(token=os.environ["TOSHL_TOKEN"]) as client:
        print(await read(client, None))


def _fake_api(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/me":
        return httpx.Response(200, json={"id": "42"})
    if request.url.path == "/accounts":
        return httpx.Response(200, json=[{"id": "a1", "name": "cash"}])
    if request.url.path == "/entries":
        entries = [
            {"id": "e1", "amount": -12.5, "currency": {"code": "EUR"}},
            {"id": "e2", "deleted": True},
        ]
        return httpx.Response(
            200, json=entries, headers={"Toshl-Modified": "2026-12-09 10:00:00.000"}
        )
    return httpx.Response(404, json={"error_id": "not_found"})


async def _offline() -> None:
    client = AsyncToshlClient(
        token="synthetic-token",
        transport=httpx.MockTransport(_fake_api),
        retry=RetryPolicy(max_retries=0),
    )
    async with client:
        stored = await read(client, None)
        checkpoint = SyncCheckpoint.from_json(stored)
        print("checkpoint stored for", checkpoint.resource)
        await read(client, checkpoint)


if __name__ == "__main__":
    asyncio.run(_offline())
