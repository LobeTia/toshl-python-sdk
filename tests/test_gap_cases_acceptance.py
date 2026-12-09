"""Cases the tech-debt review found missing (TEST-2, TEST-3, TEST-5 to TEST-8).

Synthetic data only: mock transports, injected clocks and policies, no
network or sleeps. Each group names the finding it closes; rows added to
existing grids (hostile links, HTTP-date times, the 300 status) live in
those files.
"""

import datetime
import json
from decimal import Decimal

import httpx
import pytest
from _support import Wire as SupportWire
from _support import cycle_dict, cycle_list, query, reply
from _support import make as support_make

import toshl_sdk as sdk
from toshl_sdk import errors

TOKEN = "synthetic-private-token-gaps"
SECRET = "synthetic-private-record-gaps"
NOW = 1_700_000_000.0


class Wire(SupportWire):
    secret = SECRET


def make(wire, **kwargs):
    return support_make(wire, TOKEN, recording=False, **kwargs)


# TEST-2: a next link with a C1 control byte (0x9F), sent as a raw header
# byte (a str header cannot carry it). The 0x7F and empty-path cases are rows
# of the test_pagination_acceptance.py grids.


@pytest.mark.parametrize("method", ["list_page", "iter_pages", "iter_all"])
def test_next_link_with_a_c1_control_byte_is_never_requested(method):
    link = '</tags?page=1&q=\x9f>; rel="next"'.encode("latin-1")
    wire = Wire([(200, b'[{"id":"a"}]', [(b"Link", link)])])
    with make(wire) as client:
        result = client.tags.list_page() if method == "list_page" else None
        if method == "list_page":
            assert result.next_page is None
        else:
            with pytest.raises(errors.PaginationError) as caught:
                list(getattr(client.tags, method)())
            assert caught.value.reason in ("malformed", "unsafe")
    assert len(wire.requests) == 1
