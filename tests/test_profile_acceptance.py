"""M1a public acceptance contract. All records and credentials are synthetic."""

import base64
import logging
from decimal import Decimal
from importlib import metadata, resources

import httpx
import pytest
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from toshl_sdk import Profile, RetryPolicy, ToshlClient, errors

TOKEN = "synthetic-token-7af39"
EMAIL = "private-person@example.invalid"
FIRST = "SyntheticFirstSecret"
LAST = "SyntheticLastSecret"
BODY_SECRET = "opaque-response-secret-32c"
QUERY_SECRET = "private-query-marker-93a"
AUTH = "Basic " + base64.b64encode((TOKEN + ":").encode()).decode()
DEFAULT_TIMEOUT = {"connect": 5.0, "pool": 5.0, "read": 30.0, "write": 30.0}


class RecordingTransport(httpx.MockTransport):
    def __init__(
        self, status=200, content=b'{"id":"person-7"}', handler=None, headers=None
    ):
        self.requests = []
        self.close_calls = 0

        def respond(request):
            self.requests.append(request)
            if handler is not None:
                return handler(request)
            return httpx.Response(status, content=content, headers=headers)

        super().__init__(respond)

    def close(self):
        self.close_calls += 1
        super().close()


def assert_private(value):
    rendered = str(value) + repr(value)
    for secret in (
        TOKEN,
        AUTH,
        AUTH.removeprefix("Basic "),
        EMAIL,
        FIRST,
        LAST,
        BODY_SECRET,
        QUERY_SECRET,
    ):
        assert secret not in rendered


def test_installed_distribution():
    dist = metadata.distribution("toshl-python-sdk")
    requires_python = dist.metadata.get("Requires-Python")
    assert requires_python
    supported = SpecifierSet(requires_python)
    assert "3.10" not in supported
    for version in ("3.11", "3.12", "3.13", "3.14"):
        assert version in supported
    deps = [Requirement(item) for item in dist.requires or []]
    httpx_deps = [item for item in deps if item.name.lower() == "httpx"]
    assert httpx_deps
    assert any(item.specifier for item in httpx_deps)
    assert all(
        spec.operator not in ("==", "===")
        for item in httpx_deps
        for spec in item.specifier
    )
    assert resources.files("toshl_sdk").joinpath("py.typed").is_file()
    assert any(str(path) == "toshl_sdk/py.typed" for path in dist.files or [])


def test_request_contract_and_no_eager_network():
    transport = RecordingTransport()
    client = ToshlClient(token=TOKEN, transport=transport)
    assert transport.requests == []
    assert_private(client)
    with client as entered:
        assert entered is client
        for _ in range(2):
            assert isinstance(client.me.get(), Profile)
    assert len(transport.requests) == 2
    for request in transport.requests:
        assert request.method == "GET"
        assert str(request.url) == "https://api.toshl.com/me"
        assert request.headers["authorization"] == AUTH
        assert (
            request.headers["accept"]
            == "application/vnd.toshl+json; version=1, application/json"
        )
        assert request.content == b""
        assert request.extensions["timeout"] == DEFAULT_TIMEOUT
    assert transport.close_calls == 1


@pytest.mark.parametrize("injected", [False, True])
@pytest.mark.parametrize(
    "timeout,expected",
    [
        (None, DEFAULT_TIMEOUT),
        (2.5, {"connect": 2.5, "pool": 2.5, "read": 2.5, "write": 2.5}),
        (
            httpx.Timeout(connect=1, pool=2, read=3, write=4),
            {"connect": 1, "pool": 2, "read": 3, "write": 4},
        ),
    ],
)
def test_timeout_overrides(injected, timeout, expected):
    transport = RecordingTransport()
    with httpx.Client(transport=transport, timeout=99) as supplied:
        kwargs = {"http_client": supplied} if injected else {"transport": transport}
        with ToshlClient(token=TOKEN, timeout=timeout, **kwargs) as client:
            client.me.get()
        assert len(transport.requests) == 1
        assert transport.requests[0].extensions["timeout"] == expected


def test_injected_client_cannot_override_origin_auth_or_version():
    transport = RecordingTransport()
    with httpx.Client(
        transport=transport,
        base_url="https://other.invalid/root/",
        auth=("wrong-user", "wrong-password"),
        headers={"Accept": "text/plain"},
    ) as supplied:
        with ToshlClient(token=TOKEN, http_client=supplied) as client:
            client.me.get()
        request = transport.requests[0]
        assert str(request.url) == "https://api.toshl.com/me"
        assert request.headers["authorization"] == AUTH
        assert (
            request.headers["accept"]
            == "application/vnd.toshl+json; version=1, application/json"
        )
        assert not supplied.is_closed


def test_nonblank_token_is_not_trimmed():
    transport = RecordingTransport()
    with ToshlClient(token="  synthetic-token  ", transport=transport) as client:
        client.me.get()
    expected = base64.b64encode(b"  synthetic-token  :").decode()
    assert transport.requests[0].headers["authorization"] == "Basic " + expected


@pytest.mark.parametrize("token", [None, "", " ", "\t\n"])
def test_invalid_token_fails_before_network(token):
    transport = RecordingTransport()
    with pytest.raises((TypeError, ValueError)):
        ToshlClient(token=token, transport=transport)
    assert transport.requests == []


def test_missing_token_and_mutually_exclusive_inputs():
    transport = RecordingTransport()
    with pytest.raises(TypeError):
        ToshlClient(transport=transport)
    with httpx.Client(transport=transport) as supplied:
        with pytest.raises(ValueError):
            ToshlClient(token=TOKEN, http_client=supplied, transport=transport)
        assert not supplied.is_closed
    assert transport.requests == []


def test_profile_all_fields_nested_extras_and_exact_decimals():
    body = (
        b'{"id":"0019","email":"private-person@example.invalid",'
        b'"first_name":"SyntheticFirstSecret","last_name":"SyntheticLastSecret",'
        b'"modified":"opaque-v9","extra":{"keep":true},'
        b'"future":{"list":[0.12345678901234567890123456789,1e-40,null,7]},'
        b'"new_flag":false}'
    )
    with ToshlClient(token=TOKEN, transport=RecordingTransport(content=body)) as client:
        profile = client.me.get()
    assert isinstance(profile, Profile)
    assert (
        profile.id,
        profile.email,
        profile.first_name,
        profile.last_name,
        profile.modified,
    ) == ("0019", EMAIL, FIRST, LAST, "opaque-v9")
    assert profile.extra == {
        "extra": {"keep": True},
        "future": {
            "list": [
                Decimal("0.12345678901234567890123456789"),
                Decimal("1e-40"),
                None,
                7,
            ]
        },
        "new_flag": False,
    }
    assert all(
        isinstance(value, Decimal) for value in profile.extra["future"]["list"][:2]
    )
    assert_private(profile)


@pytest.mark.parametrize(
    "body",
    [
        b'{"id":"x"}',
        b'{"id":"x","email":null,"first_name":null,"last_name":null,"modified":null}',
    ],
)
def test_optional_fields_and_empty_extras(body):
    with ToshlClient(token=TOKEN, transport=RecordingTransport(content=body)) as client:
        profile = client.me.get()
    assert profile.id == "x"
    assert all(
        getattr(profile, field) is None
        for field in ("email", "first_name", "last_name", "modified")
    )
    assert profile.extra == {}


INVALID_PROFILES = [
    b"",
    b"not JSON",
    b"{",
    b"null",
    b"[]",
    b'"text"',
    b"1",
    b"true",
    b"{}",
    b'{"id":null}',
    b'{"id":1}',
    b'{"id":true}',
    b'{"id":[]}',
]
INVALID_PROFILES += [
    ('{"id":"x","' + field + '":' + value + "}").encode()
    for field in ("email", "first_name", "last_name", "modified")
    for value in ("17", "false", "[]", "{}")
]


@pytest.mark.parametrize("body", INVALID_PROFILES)
def test_invalid_success_profiles(body):
    transport = RecordingTransport(content=body)
    with ToshlClient(token=TOKEN, transport=transport) as client:
        with pytest.raises(errors.ResponseDecodeError) as caught:
            client.me.get()
    assert isinstance(caught.value, errors.ToshlError)
    assert len(transport.requests) == 1
    assert_private(caught.value)


@pytest.mark.parametrize("status", [201, 202, 204, 206, 299])
def test_only_200_is_profile_success(status):
    transport = RecordingTransport(status=status)
    with ToshlClient(token=TOKEN, transport=transport) as client:
        with pytest.raises(errors.ResponseDecodeError):
            client.me.get()
    assert len(transport.requests) == 1


STATUS_ERRORS = [
    (400, "ValidationError"),
    (401, "AuthenticationError"),
    (403, "PermissionDeniedError"),
    (404, "NotFoundError"),
    (409, "ConflictError"),
    (429, "RateLimitError"),
    (500, "ServerError"),
    (502, "ServerError"),
    (503, "ServerError"),
    (599, "ServerError"),
    (302, "HTTPError"),
    (304, "HTTPError"),
    (402, "HTTPError"),
    (418, "HTTPError"),
]


@pytest.mark.parametrize("status,error_name", STATUS_ERRORS)
@pytest.mark.parametrize("json_body", [True, False])
def test_status_mapping_no_retry_and_safe_errors(status, error_name, json_body, caplog):
    body = (
        b'{"id":"synthetic_error","description":"opaque-response-secret-32c",'
        b'"fields":[{"field":"email","error":"private-person@example.invalid"}]}'
    )
    if not json_body:
        body = b"<html>opaque-response-secret-32c private-person@example.invalid</html>"
    transport = RecordingTransport(
        status=status, content=body, headers={"Retry-After": "0"}
    )
    # Issue #2: these statuses are retryable, so the one-request check needs
    # the no-retry policy. Other statuses keep the default policy.
    retry = RetryPolicy(max_retries=0) if status in (429, 500, 502, 503) else None
    with caplog.at_level(logging.DEBUG):
        with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
            with pytest.raises(getattr(errors, error_name)) as caught:
                client.me.get()
    error = caught.value
    assert type(error) is getattr(errors, error_name)
    assert isinstance(error, errors.HTTPError)
    assert isinstance(error, errors.ToshlError)
    assert error.status_code == status
    assert error.error_id == ("synthetic_error" if json_body else None)
    assert isinstance(error.fields, list)
    if json_body:
        assert len(error.fields) == 1
        field = error.fields[0]
        # The contract allows either mapping or typed field-error objects.
        assert (field["field"] if isinstance(field, dict) else field.field) == "email"
        assert (field["error"] if isinstance(field, dict) else field.error) == EMAIL
    else:
        assert error.fields == []
    assert_private(error)
    assert_private(caplog.text)
    assert len(transport.requests) == 1


@pytest.mark.parametrize(
    "body", [b"{}", b"null", b"[]", b'{"id":17}', b'{"id":null,"fields":null}']
)
def test_unavailable_error_details(body):
    with ToshlClient(
        token=TOKEN, transport=RecordingTransport(status=400, content=body)
    ) as client:
        with pytest.raises(errors.ValidationError) as caught:
            client.me.get()
    assert caught.value.error_id is None
    assert caught.value.fields == []


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("injected", [False, True])
def test_redirects_never_followed(status, injected):
    transport = RecordingTransport(
        status=status,
        headers={"Location": "https://foreign.invalid/leak?secret=" + QUERY_SECRET},
    )
    with httpx.Client(transport=transport, follow_redirects=True) as supplied:
        kwargs = {"http_client": supplied} if injected else {"transport": transport}
        with ToshlClient(token=TOKEN, **kwargs) as client:
            with pytest.raises(errors.HTTPError) as caught:
                client.me.get()
    assert caught.value.status_code == status
    assert len(transport.requests) == 1
    assert_private(caught.value)


@pytest.mark.parametrize(
    "httpx_error,sdk_error",
    [
        (httpx.ConnectError, "ConnectionError"),
        (httpx.ConnectTimeout, "TimeoutError"),
        (httpx.ReadTimeout, "TimeoutError"),
        (httpx.WriteTimeout, "TimeoutError"),
        (httpx.PoolTimeout, "TimeoutError"),
    ],
)
def test_transport_failures_are_wrapped_without_retries_or_leaks(
    httpx_error, sdk_error, caplog
):
    def fail(request):
        raise httpx_error(
            f"{TOKEN} {AUTH} {EMAIL} {BODY_SECRET} ?q={QUERY_SECRET}", request=request
        )

    transport = RecordingTransport(handler=fail)
    # Issue #2: transport failures are retryable; keep M1a's one-request check.
    retry = RetryPolicy(max_retries=0)
    with caplog.at_level(logging.DEBUG):
        with ToshlClient(token=TOKEN, transport=transport, retry=retry) as client:
            with pytest.raises(getattr(errors, sdk_error)) as caught:
                client.me.get()
    assert isinstance(caught.value, errors.ToshlError)
    assert len(transport.requests) == 1
    assert transport.close_calls == 1
    assert_private(caught.value)
    assert_private(caplog.text)


@pytest.mark.parametrize("injected", [False, True])
@pytest.mark.parametrize("status", [200, 401])
def test_context_ownership_even_when_get_raises(injected, status):
    transport = RecordingTransport(status=status)
    with httpx.Client(transport=transport) as supplied:
        kwargs = {"http_client": supplied} if injected else {"transport": transport}
        client = ToshlClient(token=TOKEN, **kwargs)
        if status == 200:
            with client:
                client.me.get()
        else:
            with pytest.raises(errors.AuthenticationError), client:
                client.me.get()
        assert transport.close_calls == (0 if injected else 1)
        assert not supplied.is_closed
        client.close()
        client.close()
        before = len(transport.requests)
        with pytest.raises(RuntimeError):
            client.me.get()
        assert len(transport.requests) == before
        if injected:
            assert (
                supplied.get("https://example.invalid/still-open").status_code == status
            )


@pytest.mark.parametrize("injected", [False, True])
def test_close_before_first_request_is_idempotent(injected):
    transport = RecordingTransport()
    with httpx.Client(transport=transport) as supplied:
        kwargs = {"http_client": supplied} if injected else {"transport": transport}
        client = ToshlClient(token=TOKEN, **kwargs)
        client.close()
        client.close()
        with pytest.raises(RuntimeError):
            client.me.get()
        assert transport.requests == []
        assert transport.close_calls == (0 if injected else 1)
        assert not supplied.is_closed


def test_no_sdk_logs_by_default(caplog):
    with caplog.at_level(logging.DEBUG):
        with ToshlClient(token=TOKEN, transport=RecordingTransport()) as client:
            client.me.get()
    assert not [
        record for record in caplog.records if record.name.startswith("toshl_sdk")
    ]


def test_fresh_isolated_import_has_no_network_or_output():
    import subprocess
    import sys

    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            (
                "import pytest_socket; pytest_socket.disable_socket(); "
                "from toshl_sdk import ToshlClient, Profile; import toshl_sdk.errors"
            ),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert result.stderr == ""


@pytest.mark.parametrize(
    "body",
    [
        b'{"id":"x","future":NaN}',
        b'{"id":"x","future":Infinity}',
        b'{"id":"x","future":-Infinity}',
        b'{"id":"x","email":"private-person@example.invalid","first_name":17}',
        b"opaque-response-secret-32c private-person@example.invalid",
    ],
)
def test_invalid_json_and_private_decode_failures(body, caplog):
    transport = RecordingTransport(content=body)
    with caplog.at_level(logging.DEBUG):
        with ToshlClient(token=TOKEN, transport=transport) as client:
            with pytest.raises(errors.ResponseDecodeError) as caught:
                client.me.get()
    assert_private(caught.value)
    assert_private(caplog.text)
    assert len(transport.requests) == 1
