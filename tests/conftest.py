"""Stable parametrize ids for every acceptance test (tech debt TEST-9).

Only this hook lives here; test helpers stay in _support.py. pytest escapes
control and non-ASCII characters of string parameters with backslashes and
escapes them again on a second collection in the same process (mutmut's
stats run, then its clean run), and default object ids can embed memory
addresses. Either breaks mutmut's selection of tests by id, so string and
iterator parameters get ids from _support.safe_id instead.
"""

from collections.abc import Iterator

from _support import safe_id


def pytest_make_parametrize_id(config, val, argname):
    if isinstance(val, (str, bytes)) and safe_id(val) != val:
        return safe_id(val)
    if isinstance(val, Iterator):
        return safe_id(val)
    return None
