"""Lazy async pagination: the I/O twin of ``_pagination._Paginator``."""

from collections.abc import AsyncGenerator, Callable
from typing import TypeVar

from ._async_transport import _AsyncTransport
from ._pagination import Page, _Link, _PagerCore, _Reason

_T = TypeVar("_T")


class _AsyncPaginator(_PagerCore[_T]):
    """Resource-agnostic pages of a JSON array resource at ``path``.

    The generators send nothing until the first ``__anext__``. Requests and
    retries go through ``_AsyncTransport``.
    """

    def __init__(
        self,
        transport: _AsyncTransport,
        path: str,
        query: dict[str, str],
        parse: Callable[[object], _T],
        ignore: frozenset[str] = frozenset(),
    ) -> None:
        super().__init__(path, query, parse, ignore)
        self._transport = transport

    async def page(self) -> Page[_T]:
        """Fetch the requested page only; Link targets are never followed."""
        return (await self._fetch(self._query))[0]

    async def pages(self, max_pages: int) -> AsyncGenerator[Page[_T], None]:
        query = self._query
        visited = {int(query["page"])}
        received = 0
        while True:
            page, follow = await self._fetch(query)
            received += 1
            yield page
            following = self._advance(follow, visited, received, max_pages)
            if following is None:
                return
            query = following

    async def items(self, max_pages: int) -> AsyncGenerator[_T, None]:
        pages = self.pages(max_pages)
        try:
            async for page in pages:
                for item in page.items:
                    yield item
        finally:
            await pages.aclose()

    async def _fetch(
        self, query: dict[str, str]
    ) -> tuple[Page[_T], _Link | _Reason | None]:
        return self._build(await self._transport.fetch(self._path, query), query)
