"""Tech debt 1 (docs/contracts/tech-debt-1.md): public API cleanup.

Synthetic data only, no network. Each test names the rule it covers.
"""

import toshl_sdk as sdk
from toshl_sdk import errors


def test_api2_entry_refusals_are_resource_refusals():
    assert issubclass(errors.UnsupportedEntryError, errors.UnsupportedResourceError)
    assert issubclass(errors.UnsupportedResourceError, errors.ToshlError)
    assert sdk.errors is errors


def test_api4_transport_errors_share_a_public_base():
    assert issubclass(errors.TransportError, errors.ToshlError)
    for name in ("ConnectionError", "TimeoutError"):
        assert issubclass(getattr(errors, name), errors.TransportError), name
    assert not issubclass(errors.WriteOutcomeUnknown, errors.TransportError)
    inner = ValueError("synthetic")
    error = errors.TransportError("x", transport_error=inner)
    assert error.transport_error is inner
    assert errors.TransportError("x").transport_error is None


def test_errors_module_lists_every_public_error():
    public = {
        name
        for name, value in vars(errors).items()
        if isinstance(value, type)
        and issubclass(value, BaseException)
        and value.__module__ == errors.__name__
        and not name.startswith("_")
    }
    assert set(errors.__all__) == public
    assert "TransportError" in public
