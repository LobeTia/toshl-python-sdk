"""Checkpointed incremental runs over the async paginator."""

from collections.abc import AsyncGenerator, AsyncIterator
from typing import TypeVar

from ._async_pagination import _AsyncPaginator
from ._sync import _RunCore

_T = TypeVar("_T")


class AsyncSyncRun(_RunCore[_T], AsyncIterator[_T]):
    """Every changed and deleted record of one incremental read, in server order.

    The async twin of ``SyncRun``: iterate with ``async for``, stop early with
    ``await run.aclose()``. Duplicates are kept; deduplicate by ``id``.
    ``checkpoint`` is available only after the run was exhausted normally. A
    run that failed or was closed yields nothing more and never has a
    checkpoint. One task consumes a run at a time.
    """

    def __init__(
        self,
        paginator: _AsyncPaginator[_T],
        resource: str,
        scope: tuple[tuple[str, str], ...],
        max_pages: int,
    ) -> None:
        super().__init__(resource, scope)
        self._items = self._generate(paginator, max_pages)

    async def _generate(
        self, paginator: _AsyncPaginator[_T], max_pages: int
    ) -> AsyncGenerator[_T, None]:
        pages = paginator.pages(max_pages)
        try:
            number = 0
            async for page in pages:
                if number == 0:
                    self._first_page(page)
                number += 1
                for item in page.items:
                    yield item
        finally:
            await pages.aclose()

    async def __anext__(self) -> _T:
        if self._state != "running":
            raise StopAsyncIteration
        try:
            return await self._items.__anext__()
        except StopAsyncIteration:
            self._finish()
            raise
        except BaseException:
            self._state = "stopped"
            raise

    async def aclose(self) -> None:
        """Stop the run; no further request is sent and no checkpoint is made."""
        if self._state == "running":
            self._state = "stopped"
            await self._items.aclose()
