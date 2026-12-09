"""Helpers shared by the acceptance tests.

A plain module, imported as a sibling of the test files: pytest's default
"prepend" import mode puts tests/ (no __init__.py) on sys.path, also when
validate.sh runs a copy of tests/. Only helpers that behave the
same in every file live here; helpers that read a file's own constants (token,
secret, markers) stay in that file.
"""

import dataclasses
import datetime
import inspect
import json
import re
from collections.abc import Iterator

import httpx
import pytest


class Stream(httpx.SyncByteStream):
    """Response body that records whether the client closed it."""

    def __init__(self, content):
        self.content = content
        self.closed = False

    def __iter__(self):
        yield self.content

    def close(self):
        self.closed = True


# Default client timeouts as sent in every request's ``timeout`` extension.
DEFAULT_TIMEOUT = {"connect": 5, "pool": 5, "read": 30, "write": 30}
# Fixed clock and jitter of the recording retry policy (``make``).
CLOCK = 1_700_000_000.0
JITTER = 0.5


class FailingStream(Stream):
    """Response body whose read fails with a transport error carrying ``secret``."""

    def __init__(self, exc_type, secret):
        super().__init__(b"")
        self.exc_type = exc_type
        self.secret = secret

    def __iter__(self):
        raise self.exc_type(self.secret)
        yield b""  # pragma: no cover


class Wire(httpx.MockTransport):
    """Answers scripted steps in order and records every request it receives.

    A step is ``(status, content, headers)``; an exception class to raise
    (HTTPX request errors get the request; the raised instance is kept in
    ``raised``); ``("body-fails", exc_type[, status])`` for a response whose
    body read fails; or a callable taking the request and returning a step
    tuple. Each test file subclasses it to set ``secret``, the text of every
    raised error, and ``buffered``: True builds responses from ``content``
    (kept in ``responses``) instead of a closable ``Stream`` (in ``streams``).
    """

    secret = "synthetic-wire-secret"
    buffered = False
    unexpected = "unexpected request"

    def __init__(self, steps):
        self.steps = list(steps)
        self.requests = []
        self.streams = []
        self.responses = []
        self.raised = []
        self.closed = False
        super().__init__(self.handle)

    def handle(self, request):
        self.requests.append(request)
        assert len(self.requests) <= len(self.steps), self.unexpected
        step = self.steps[len(self.requests) - 1]
        if isinstance(step, type) and issubclass(step, Exception):
            if issubclass(step, httpx.RequestError):
                exc = step(self.secret, request=request)
            else:
                exc = step(self.secret)
            self.raised.append(exc)
            raise exc
        if callable(step):
            step = step(request)
        if step[0] == "body-fails":
            status = step[2] if len(step) > 2 else 200
            stream = FailingStream(step[1], self.secret)
            self.streams.append(stream)
            return httpx.Response(status, stream=stream)
        status, content, headers = step
        if self.buffered:
            if isinstance(content, str):
                content = content.encode()
            response = httpx.Response(status, content=content, headers=headers)
            self.responses.append(response)
            return response
        stream = Stream(content)
        self.streams.append(stream)
        return httpx.Response(status, stream=stream, headers=headers)

    def close(self):
        self.closed = True
        super().close()


def make(wire, token, *, sleeps=None, max_retries=3, recording=True, **kwargs):
    """A ToshlClient on ``wire``; ``retry`` defaults per test family.

    ``recording`` (write tests): a policy with ``max_retries`` that appends
    every sleep to ``sleeps`` and uses the fixed ``CLOCK`` and ``JITTER``.
    Otherwise (read tests): ``RetryPolicy(sleep=no_sleep)``, defaults kept.
    """
    import toshl_sdk as sdk

    if "retry" not in kwargs:
        if recording:
            sleeps = [] if sleeps is None else sleeps
            kwargs["retry"] = sdk.RetryPolicy(
                max_retries=max_retries,
                sleep=sleeps.append,
                clock=lambda: CLOCK,
                jitter=lambda: JITTER,
            )
        else:
            kwargs["retry"] = sdk.RetryPolicy(sleep=no_sleep)
    return sdk.ToshlClient(token=token, transport=wire, **kwargs)


def assert_markers_private(markers, *values):
    """No marker appears in the str or repr of any value."""
    rendered = texts(*values)
    for marker in markers:
        assert marker not in rendered, marker


class LocalDate(datetime.date):
    """A date subclass that is not a datetime: accepted as a bound."""


class LocalDateTime(datetime.datetime):
    """A datetime subclass: rejected as a bound."""


_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")


def safe_id(value):
    """A stable test id: ASCII, printable, no backslash, no memory address.

    pytest escapes control and non-ASCII characters with backslashes, and a
    second collection in the same process (mutmut's stats run, then its clean
    run) escapes them again; default reprs embed addresses that change per
    process. Both break mutmut's test selection by id.
    """
    if isinstance(value, Iterator):
        return type(value).__name__
    if isinstance(value, bytes):
        value = value.decode("latin-1")
    text = _ADDRESS.sub("", value if isinstance(value, str) else repr(value))
    return "".join(
        char
        if char.isascii() and char.isprintable() and char != "\\"
        else f"U{ord(char):04X}"
        for char in text
    )


def no_sleep(_):
    pytest.fail("unexpected sleep")


def rel(target, relation="next"):
    return ("Link", f'<{target}>; rel="{relation}"')


def ids(*values):
    return json.dumps([{"id": value} for value in values]).encode()


def query(request):
    """Decoded query of a request, checking that no key is repeated."""
    items = request.url.params.multi_items()
    assert len({key for key, _ in items}) == len(items)
    return dict(items)


def drain(iterator):
    yielded = []
    try:
        for value in iterator:
            yielded.append(value)
    except AssertionError:
        raise
    except Exception as exc:
        return yielded, exc
    return yielded, None


def flat(method, yielded):
    if method == "iter_pages":
        return [item.id for page in yielded for item in page.items]
    return [item.id for item in yielded]


def in_depth(axis, cases, depth, smoke):
    """Rows for a shared grid, per AGENTS.md "Test budget and depth".

    Axis values in ``depth`` run every case; the other axis values run only
    ``smoke``. A row is ``(axis value, *case)``; scalar cases are wrapped.
    """
    rows = []
    for value in axis:
        for case in cases if value in depth else smoke:
            rows.append((value, *case) if isinstance(case, tuple) else (value, case))
    return rows


def per_type(keys, values):
    """Malformed-field rows for fields that share a parser (TEST-11).

    Every bad value on the first key, the first bad value on the others: the
    other keys only need to prove they reach the same parser.
    """
    keys = list(keys)
    return [(keys[0], value) for value in values] + [
        (key, values[0]) for key in keys[1:]
    ]


def one_per_key(cases):
    """The first case for each distinct leading element (field or key name)."""
    seen = {}
    for case in cases:
        seen.setdefault(case[0], case)
    return list(seen.values())


def shape(function):
    return {
        name: (parameter.kind, parameter.default)
        for name, parameter in inspect.signature(function).parameters.items()
    }


def texts(*values):
    rendered = "".join(repr(value) + str(value) for value in values)
    # Default reprs embed memory addresses, whose hex digits can contain the
    # numeric leak markers by chance. Addresses are not data: drop them.
    return re.sub(r"0x[0-9a-fA-F]+", "0x", rendered)


def sdk_logs(caplog):
    """Records on any logger other than httpx and httpcore; must be none."""
    return [
        record
        for record in caplog.records
        if record.name.split(".")[0] not in ("httpx", "httpcore")
    ]


def assert_quiet(caplog, capsys, recwarn):
    """No SDK log records, no stdout or stderr output and no warnings."""
    assert sdk_logs(caplog) == []
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")
    assert [str(w.message) for w in recwarn] == []


def assert_not_chained(exc):
    """M1a errors: no cause, and no reachable context."""
    assert exc.__cause__ is None
    assert exc.__context__ is None or exc.__suppress_context__ is True


def assert_unchained(exc):
    """#8 errors: raised without chaining, cause None and context suppressed."""
    assert exc.__cause__ is None
    assert exc.__suppress_context__ is True


def reply(content=b"", status=200, headers=()):
    if isinstance(content, str):
        content = content.encode()
    return status, content, list(headers)


@dataclasses.dataclass(frozen=True)
class Num:
    """A JSON number token exactly as written on the wire."""

    token: str


def _reject_constant(name):
    raise AssertionError(f"non-finite JSON constant {name}")


def _unique_pairs(pairs):
    keys = [key for key, _ in pairs]
    assert len(set(keys)) == len(keys), "duplicate JSON key"
    return dict(pairs)


def wire_json(content):
    """Parse raw JSON bytes strictly: UTF-8, unique keys, literal number tokens."""
    return json.loads(
        content.decode("utf-8"),
        parse_float=Num,
        parse_int=Num,
        parse_constant=_reject_constant,
        object_pairs_hook=_unique_pairs,
    )


def cycle_dict():
    value = {"a": 1}
    value["self"] = value
    return value


def cycle_list():
    value = [1]
    value.append({"k": value})
    return {"list": value}
