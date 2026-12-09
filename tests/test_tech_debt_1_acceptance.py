"""Tech debt 1 (docs/contracts/tech-debt-1.md): public API cleanup.

Synthetic data only, no network. Each test names the rule it covers.
"""

import toshl_sdk as sdk
from toshl_sdk import errors


def test_api2_entry_refusals_are_resource_refusals():
    assert issubclass(errors.UnsupportedEntryError, errors.UnsupportedResourceError)
    assert issubclass(errors.UnsupportedResourceError, errors.ToshlError)
    assert sdk.errors is errors
