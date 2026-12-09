"""Tech debt 1 (docs/contracts/tech-debt-1.md): public API cleanup.

Synthetic data only, no network. Each test names the rule it covers.
"""

import inspect
import typing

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


def resource_types():
    """Sync and async resource classes, without building a client."""
    client = sdk.ToshlClient(token="synthetic-token-td1")
    try:
        return {name: type(value) for name, value in vars(client).items()}
    finally:
        client.close()


def test_api5_scope_and_strict_confirmation_types():
    assert typing.get_args(sdk.Scope) == ("one", "tail", "all")
    types = resource_types()
    budgets = typing.get_type_hints(types["budgets"].update)
    assert budgets["scope"] == sdk.Scope
    for method in ("update", "delete"):
        hints = typing.get_type_hints(getattr(types["entries"], method))
        assert hints["scope"] == sdk.Scope | None, method
    for name in ("accounts", "categories", "tags", "budgets"):
        hints = typing.get_type_hints(types[name].delete)
        assert hints["confirm_linked_effects"] == typing.Literal[True], name
    entry_delete = typing.get_type_hints(types["entries"].delete)
    assert entry_delete["confirm_linked_effects"] is bool


def test_api7_entry_spec_names_have_no_aliases():
    for old in ("RepeatRule", "TransferCompanion"):
        assert not hasattr(sdk, old), old
        assert old not in sdk.__all__
    for new in ("EntryRepeatSpec", "EntryTransactionSpec"):
        assert new in sdk.__all__


def test_api8_keep_is_public_and_the_from_default():
    assert isinstance(sdk.KEEP, sdk.Keep)
    assert list(sdk.Keep) == [sdk.KEEP]
    builders = (
        sdk.EntryUpdate.from_entry,
        sdk.CategoryUpdate.from_category,
        sdk.TagUpdate.from_tag,
        sdk.AccountUpdate.from_account,
        sdk.BudgetUpdate.from_budget,
    )
    for builder in builders:
        keywords = [
            parameter
            for parameter in inspect.signature(builder).parameters.values()
            if parameter.kind is inspect.Parameter.KEYWORD_ONLY
        ]
        assert keywords, builder
        for parameter in keywords:
            assert parameter.default is sdk.KEEP, (builder, parameter.name)
            hints = typing.get_type_hints(builder)
            assert sdk.Keep in typing.get_args(hints[parameter.name])
