"""Page metadata, RFC 8288 Link parsing and safe lazy pagination."""

import re
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass
from typing import Generic, Literal, TypeVar
from urllib.parse import unquote_plus

from ._rate_limit import RateLimit, _parse_rate_limit
from ._transport import _Reply, _Transport
from .errors import PaginationError, ResponseDecodeError

_T = TypeVar("_T")
_Reason = Literal["malformed", "unsafe", "repeated", "limit"]

_SCHEME = "https"
_HOST = "api.toshl.com"
_RELATIONS = {
    "next": "next",
    "previous": "previous",
    "prev": "previous",
    "first": "first",
    "last": "last",
}
_OWS = " \t"
_TOKEN = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
# RFC 3986 appendix B: split a reference into its components without normalizing.
_REFERENCE = re.compile(
    r"(?:([^:/?#]+):)?(?://([^/?#]*))?([^?#]*)(?:\?([^#]*))?(?:#(.*))?", re.DOTALL
)


@dataclass(frozen=True, repr=False)
class Page(Generic[_T]):
    """One requested page and its response metadata.

    ``next_page``, ``previous_page``, ``first_page`` and ``last_page`` are page
    numbers taken from safe Link targets, or None. ``toshl_modified`` is the
    opaque ``Toshl-Modified`` header value. repr shows only the item count and
    page numbers.
    """

    items: list[_T]
    page: int
    next_page: int | None = None
    previous_page: int | None = None
    first_page: int | None = None
    last_page: int | None = None
    rate_limit: RateLimit | None = None
    toshl_modified: str | None = None

    def __repr__(self) -> str:
        return (
            f"Page(items={len(self.items)}, page={self.page}, "
            f"next_page={self.next_page}, previous_page={self.previous_page}, "
            f"first_page={self.first_page}, last_page={self.last_page})"
        )


class _Defect(Exception):
    def __init__(self, reason: _Reason) -> None:
        super().__init__(reason)
        self.reason: _Reason = reason


@dataclass(frozen=True)
class _Link:
    page: int
    extra: tuple[tuple[str, str], ...]


_Resolved = tuple[str, str | None, str, str | None, str | None]


def _skip(text: str, index: int) -> int:
    while index < len(text) and text[index] in _OWS:
        index += 1
    return index


def _token(text: str, index: int) -> tuple[str, int]:
    match = _TOKEN.match(text, index)
    if match is None:
        raise _Defect("malformed")
    return match.group(), match.end()


def _param_value(text: str, index: int) -> tuple[str, int]:
    if index >= len(text) or text[index] != '"':
        return _token(text, index)
    chars: list[str] = []
    index += 1
    while index < len(text):
        char = text[index]
        if char == '"':
            return "".join(chars), index + 1
        if char == "\\":
            index += 1
            if index == len(text):
                break
            char = text[index]
        chars.append(char)
        index += 1
    raise _Defect("malformed")


def _parse_field(text: str) -> list[tuple[str, list[str]]]:
    """Parse one Link field value into (target, relation types) pairs."""
    links: list[tuple[str, list[str]]] = []
    index = 0
    while True:
        index = _skip(text, index)
        if index == len(text):
            return links
        if text[index] == ",":  # empty list element, RFC 9110 section 5.6.1
            index += 1
            continue
        if text[index] != "<":
            raise _Defect("malformed")
        end = text.find(">", index + 1)
        if end < 0:
            raise _Defect("malformed")
        target = text[index + 1 : end]
        index = end + 1
        rel: str | None = None
        while True:
            index = _skip(text, index)
            if index == len(text) or text[index] == ",":
                break
            if text[index] != ";":
                raise _Defect("malformed")
            name, index = _token(text, _skip(text, index + 1))
            index = _skip(text, index)
            value = ""
            if index < len(text) and text[index] == "=":
                value, index = _param_value(text, _skip(text, index + 1))
            if rel is None and name.lower() == "rel":
                rel = value
        types = (rel or "").replace("\t", " ").split(" ")
        links.append((target, [t.lower() for t in types if t and t.isascii()]))


def _relations(fields: list[str]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {name: [] for name in set(_RELATIONS.values())}
    for field in fields:
        for target, types in _parse_field(field):
            for relation in types:
                name = _RELATIONS.get(relation)
                if name is not None:
                    grouped[name].append(target)
    return grouped


def _remove_dots(path: str) -> str:
    """RFC 3986 section 5.2.4: drop ``.`` and ``..`` segments of a merged path."""
    output: list[str] = []
    segments = path.split("/")
    for index, segment in enumerate(segments):
        last = index == len(segments) - 1
        if segment == ".":
            if last:
                output.append("")
        elif segment == "..":
            if len(output) > 1:
                output.pop()
            if last:
                output.append("")
        else:
            output.append(segment)
    return "/".join(output)


def _resolve(target: str, path: str, query: str) -> _Resolved:
    """Resolve against https://api.toshl.com<path>?<query> (RFC 3986 5.2.2).

    Dot segments of a relative path are removed as RFC 3986 requires; an absolute
    path or URL is compared raw, so the path comparison stays strict.
    """
    match = _REFERENCE.fullmatch(target)
    if match is None:  # unreachable: every string matches the appendix B pattern
        raise _Defect("malformed")
    scheme, authority, ref_path, ref_query, fragment = match.groups()
    if scheme is not None:
        return scheme.lower(), authority, ref_path, ref_query, fragment
    if authority is not None:
        return _SCHEME, authority, ref_path, ref_query, fragment
    if not ref_path:
        return _SCHEME, _HOST, path, query if ref_query is None else ref_query, fragment
    if not ref_path.startswith("/"):
        ref_path = _remove_dots(path[: path.rfind("/") + 1] + ref_path)
    return _SCHEME, _HOST, ref_path, ref_query, fragment


def _is_origin(authority: str | None) -> bool:
    if authority is None or "@" in authority:
        return False
    host, colon, port = authority.partition(":")
    return host.isascii() and host.lower() == _HOST and (not colon or port == "443")


def _is_suspicious(char: str) -> bool:
    code = ord(char)
    return char.isspace() or char == "\\" or code < 0x20 or 0x7F <= code <= 0x9F


def _validate(target: str, resolved: _Resolved, path: str) -> _Link:
    if any(_is_suspicious(char) for char in target):
        raise _Defect("unsafe")
    scheme, authority, ref_path, query, fragment = resolved
    if (
        scheme != _SCHEME
        or not _is_origin(authority)
        or ref_path != path
        or fragment is not None
    ):
        raise _Defect("unsafe")
    pairs: list[tuple[str, str, str]] = []
    for piece in (query or "").split("&"):
        if piece:
            raw_key, _, raw_value = piece.partition("=")
            try:
                key = unquote_plus(raw_key, errors="strict")
                value = unquote_plus(raw_value, errors="strict")
            except UnicodeDecodeError:
                raise _Defect("malformed") from None
            pairs.append((key, raw_value, value))
    keys = [key for key, _, _ in pairs]
    if len(set(keys)) != len(keys):
        raise _Defect("malformed")
    pages = [raw for key, raw, _ in pairs if key == "page"]
    if len(pages) != 1 or not (pages[0].isascii() and pages[0].isdigit()):
        raise _Defect("malformed")
    try:
        number = int(pages[0])
    except ValueError:  # beyond the interpreter's integer string limit
        raise _Defect("malformed") from None
    extra = tuple((key, value) for key, _, value in pairs if key != "page")
    return _Link(number, extra)


def _single(targets: list[str], path: str, query: str) -> _Link | None:
    """The one target of a relation; several distinct targets are malformed."""
    distinct = {_resolve(target, path, query): target for target in targets}
    if not distinct:
        return None
    if len(distinct) > 1:
        raise _Defect("malformed")
    ((resolved, target),) = distinct.items()
    return _validate(target, resolved, path)


def _number(targets: list[str], path: str, query: str) -> int | None:
    try:
        link = _single(targets, path, query)
    except _Defect:
        return None
    return None if link is None else link.page


def _check_max_pages(max_pages: int) -> None:
    if isinstance(max_pages, bool) or not isinstance(max_pages, int):
        raise TypeError("max_pages must be an int.")
    if max_pages < 1:
        raise ValueError("max_pages must be at least 1.")


class _PagerCore(Generic[_T]):
    """Everything about pages that is not I/O, shared by both paginators.

    ``query`` is the effective query, including ``page``; ``parse`` turns one
    array element into a model; link keys in ``ignore`` are never taken over.
    """

    def __init__(
        self,
        path: str,
        query: dict[str, str],
        parse: Callable[[object], _T],
        ignore: frozenset[str],
    ) -> None:
        self._path = path
        self._query = query
        self._parse = parse
        self._ignore = ignore

    def _advance(
        self,
        follow: _Link | _Reason | None,
        visited: set[int],
        received: int,
        max_pages: int,
    ) -> dict[str, str] | None:
        """The query of the next page, None after the last; raises on defects."""
        if follow is None:
            return None
        if isinstance(follow, str):
            raise PaginationError(follow)
        if follow.page in visited:
            raise PaginationError("repeated")
        if received >= max_pages:
            raise PaginationError("limit")
        visited.add(follow.page)
        return self._next_query(follow)

    def _next_query(self, link: _Link) -> dict[str, str]:
        """Effective filters win: replace only page, append unknown link keys."""
        query = dict(self._query, page=str(link.page))
        for key, value in link.extra:
            if key not in self._query and key not in self._ignore:
                query[key] = value
        return query

    def _build(
        self, reply: _Reply, query: dict[str, str]
    ) -> tuple[Page[_T], _Link | _Reason | None]:
        if not isinstance(reply.data, list):
            raise ResponseDecodeError("Expected resource array.")
        items = [self._parse(item) for item in reply.data]
        follow: _Link | _Reason | None
        numbers: dict[str, int | None] = dict.fromkeys(("previous", "first", "last"))
        try:
            grouped = _relations(reply.headers.get_list("Link"))
        except _Defect as defect:
            follow = defect.reason
        else:
            for name in numbers:
                numbers[name] = _number(grouped[name], self._path, reply.query)
            try:
                follow = _single(grouped["next"], self._path, reply.query)
            except _Defect as defect:
                follow = defect.reason
        modified = reply.headers.get_list("Toshl-Modified")
        page = Page(
            items=items,
            page=int(query["page"]),
            next_page=follow.page if isinstance(follow, _Link) else None,
            previous_page=numbers["previous"],
            first_page=numbers["first"],
            last_page=numbers["last"],
            rate_limit=_parse_rate_limit(reply.headers),
            toshl_modified=modified[0] if len(modified) == 1 and modified[0] else None,
        )
        return page, follow


class _Paginator(_PagerCore[_T]):
    """Resource-agnostic pages of a JSON array resource at ``path``.

    Requests and retries go through ``_Transport``.
    """

    def __init__(
        self,
        transport: _Transport,
        path: str,
        query: dict[str, str],
        parse: Callable[[object], _T],
        ignore: frozenset[str] = frozenset(),
    ) -> None:
        super().__init__(path, query, parse, ignore)
        self._transport = transport

    def page(self) -> Page[_T]:
        """Fetch the requested page only; Link targets are never followed."""
        return self._fetch(self._query)[0]

    def pages(self, max_pages: int) -> Generator[Page[_T], None, None]:
        query = self._query
        visited = {int(query["page"])}
        received = 0
        while True:
            page, follow = self._fetch(query)
            received += 1
            yield page
            following = self._advance(follow, visited, received, max_pages)
            if following is None:
                return
            query = following

    def items(self, max_pages: int) -> Iterator[_T]:
        pages = self.pages(max_pages)
        try:
            for page in pages:
                yield from page.items
        finally:
            pages.close()

    def _fetch(self, query: dict[str, str]) -> tuple[Page[_T], _Link | _Reason | None]:
        return self._build(self._transport.fetch(self._path, query), query)
