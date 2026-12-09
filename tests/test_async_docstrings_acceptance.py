"""Tech-debt DOC-2: async methods share their sync twin's docstring.

Every public method of every ``AsyncToshlClient`` resource has a docstring
identical to the same method on the matching ``ToshlClient`` resource, and
none is empty. This covers the written-out async write methods, which used to
have no docstring at all.
"""

import inspect

import httpx

import toshl_sdk as sdk

TOKEN = "synthetic-personal-token-b2a1"


def close_without_loop(client):
    """Run ``aclose()`` to completion without an event loop.

    validate.sh blocks the socketpair an asyncio loop needs; closing a client
    over a mock transport never suspends, so the coroutine finishes at once.
    """
    closing = client.aclose()
    try:
        closing.send(None)
    except StopIteration:
        return
    closing.close()
    raise AssertionError("aclose() suspended")


def public_methods(resource):
    return {
        name: member
        for name, member in inspect.getmembers(type(resource), callable)
        if not name.startswith("_")
    }


def resources(client):
    return {
        name: value
        for name, value in vars(client).items()
        if not name.startswith("_")
    }


def test_async_resources_share_sync_docstrings():
    wire = httpx.MockTransport(lambda request: httpx.Response(500))
    sync_client = sdk.ToshlClient(token=TOKEN, transport=wire)
    async_client = sdk.AsyncToshlClient(token=TOKEN, transport=wire)
    try:
        sync_resources = resources(sync_client)
        async_resources = resources(async_client)
        assert sync_resources.keys() == async_resources.keys()
        checked = 0
        for name, sync_resource in sync_resources.items():
            sync_methods = public_methods(sync_resource)
            async_methods = public_methods(async_resources[name])
            assert sync_methods.keys() == async_methods.keys(), name
            for method, sync_method in sync_methods.items():
                where = f"{name}.{method}"
                assert sync_method.__doc__, f"{where} has no sync docstring"
                assert async_methods[method].__doc__ == sync_method.__doc__, where
                checked += 1
        # Nine resources; the five writable ones add create, update and delete.
        assert checked >= 15 + len(sync_resources)
    finally:
        sync_client.close()
        close_without_loop(async_client)
