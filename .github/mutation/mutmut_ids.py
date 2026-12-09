"""Pytest plugin for the mutation workflow: stable test ids.

One approved acceptance test is parametrized with a list iterator whose id is
its repr, which contains a memory address, so the id changes on every process.
mutmut selects tests by id and fails to find those, which turns every mutant
they cover into "suspicious". This plugin strips ` at 0x...` from generated
ids so selection works, without touching tests/.

It also collapses runs of backslashes: after a first collection and test run in
the same process (mutmut's stats run, then its clean run) the escaped ids of
parameters containing backslashes are escaped again, so the ids recorded by one
run no longer match the next.
"""

import re

from _pytest import python

_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")
_BACKSLASHES = re.compile(r"\\+")
_original = python._ascii_escaped_by_config


def _stable(val, config):
    return _BACKSLASHES.sub(r"\\", _ADDRESS.sub("", _original(val, config)))


python._ascii_escaped_by_config = _stable
