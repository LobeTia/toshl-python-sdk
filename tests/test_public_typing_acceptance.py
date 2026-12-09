"""Issue #32: inspect the installed wheel, never source-tree inference."""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
from importlib.metadata import distribution, version
from pathlib import Path

import toshl_sdk

ROOT_EXPORTS = {
    "Account",
    "Budget",
    "BudgetHistory",
    "BudgetRecurrence",
    "Category",
    "CategoryCreate",
    "CategoryCreated",
    "CategoryUpdate",
    "Currency",
    "Entry",
    "EntryCreate",
    "EntryCreated",
    "EntryImport",
    "EntryRepeat",
    "EntrySplit",
    "EntryTransaction",
    "EntryUpdate",
    "Page",
    "Profile",
    "RateLimit",
    "RetryPolicy",
    "Summary",
    "SummaryTotals",
    "SupportedCurrency",
    "SyncCheckpoint",
    "SyncRun",
    "Tag",
    "TagCreate",
    "TagCreated",
    "TagUpdate",
    "ToshlClient",
    "errors",
}
ERROR_EXPORTS = {
    "ToshlError",
    "ConnectionError",
    "TimeoutError",
    "ResponseDecodeError",
    "PaginationError",
    "CheckpointError",
    "WriteResponseError",
    "UnsupportedResourceError",
    "UnsupportedEntryError",
    "WriteOutcomeUnknown",
    "HTTPError",
    "AuthenticationError",
    "PermissionDeniedError",
    "NotFoundError",
    "ValidationError",
    "ConflictError",
    "RateLimitError",
    "ServerError",
}


def run_checker(directory, *arguments):
    assert version("basedpyright") == "1.40.2"
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    # 1.40.2's verifytypes resolver uses PATH even with --pythonpath supplied.
    # Keep both discovery paths on the interpreter running these wheel tests.
    environment["PATH"] = (
        str(Path(sys.executable).parent) + os.pathsep + environment.get("PATH", "")
    )
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "basedpyright",
            "--pythonpath",
            sys.executable,
            "--pythonversion",
            "3.11",
            "--outputjson",
            *arguments,
        ],
        cwd=directory,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.stdout, result.stderr
    return result, json.loads(result.stdout)


def test_existing_public_exports_remain_available():
    assert ROOT_EXPORTS <= set(toshl_sdk.__all__)
    for name in ROOT_EXPORTS:
        assert hasattr(toshl_sdk, name), name
    for name in ERROR_EXPORTS:
        assert issubclass(getattr(toshl_sdk.errors, name), Exception), name


def test_installed_wheel_has_complete_public_types():
    installed = distribution("toshl-python-sdk")
    assert installed.read_text("WHEEL") is not None, (
        "Install a built wheel before testing"
    )
    package_directory = Path(installed.locate_file("toshl_sdk")).resolve()
    assert Path(toshl_sdk.__file__).resolve().parent == package_directory
    direct_url = json.loads(installed.read_text("direct_url.json") or "{}")
    assert not direct_url.get("dir_info", {}).get("editable", False)
    # tempfile chooses the OS temporary area, independently of pytest's rootdir.
    with tempfile.TemporaryDirectory(prefix="toshl-public-types-") as temporary:
        result, report = run_checker(
            temporary, "--verifytypes", "toshl_sdk", "--ignoreexternal"
        )
    completeness = report["typeCompleteness"]
    assert Path(completeness["packageRootDirectory"]).resolve() == package_directory
    assert completeness["ignoreUnknownTypesFromImports"] is True
    counts = completeness["exportedSymbolCounts"]
    assert counts["withKnownType"] > 0, report
    assert counts["withAmbiguousType"] == 0, counts
    assert counts["withUnknownType"] == 0, counts
    assert completeness["completenessScore"] == 1, completeness
    assert result.returncode == 0, result.stdout + result.stderr


DOWNSTREAM = """
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import assert_type
from toshl_sdk import (
    Account, Budget, BudgetHistory, Category, CategoryCreate, CategoryCreated,
    CategoryUpdate, Entry, EntryCreate, EntryCreated, EntryUpdate, Page, Profile,
    RateLimit, Summary, SupportedCurrency, SyncCheckpoint, SyncRun, Tag,
    TagCreate, TagCreated, TagUpdate, ToshlClient,
)
from toshl_sdk.errors import HTTPError, WriteOutcomeUnknown, WriteResponseError


def consume(client: ToshlClient, day: date, entry_create: EntryCreate,
            entry_update: EntryUpdate, category_create: CategoryCreate,
            category_update: CategoryUpdate, tag_create: TagCreate,
            tag_update: TagUpdate, http_error: HTTPError,
            unknown: WriteOutcomeUnknown, response_error: WriteResponseError) -> None:
    assert_type(client.me.get(), Profile)
    assert_type(client.accounts.get("account"), Account)
    assert_type(client.categories.get("category"), Category)
    assert_type(client.tags.get("tag"), Tag)
    assert_type(client.entries.get("entry"), Entry)
    assert_type(client.budgets.get("budget"), Budget)
    assert_type(client.budget_history.list("budget", to_date=day), list[BudgetHistory])
    assert_type(client.currencies.list(), list[SupportedCurrency])
    assert_type(client.summary.get(from_date=day, to_date=day), Summary)
    assert_type(client.rate_limit, RateLimit | None)

    assert_type(client.accounts.list(), list[Account])
    page = client.categories.list_page()
    assert_type(page, Page[Category])
    assert_type(page.items, list[Category])
    assert_type(client.tags.iter_all(), Iterator[Tag])
    assert_type(client.entries.iter_pages(from_date=day, to_date=day), Iterator[Page[Entry]])
    run = client.budgets.sync(from_date=day, to_date=day)
    assert_type(run, SyncRun[Budget])
    assert_type(next(run), Budget)
    assert_type(run.checkpoint, SyncCheckpoint)

    assert_type(client.entries.create(entry_create), EntryCreated)
    assert_type(client.entries.update(entry_update), Entry | None)
    assert_type(client.entries.delete("entry"), None)
    assert_type(client.categories.create(category_create), CategoryCreated)
    assert_type(client.categories.update(category_update), Category | None)
    assert_type(client.categories.delete("category", confirm_linked_effects=True), None)
    assert_type(client.tags.create(tag_create), TagCreated)
    assert_type(client.tags.update(tag_update), Tag | None)
    assert_type(client.tags.delete("tag", confirm_linked_effects=True), None)

    assert_type(client.entries.get("entry").amount, Decimal | None)
    assert_type(client.entries.get("entry").date, date | None)
    assert_type(client.budgets.get("budget").from_, str | None)
    assert_type(client.accounts.get("account").extra, dict[str, object])
    assert_type(http_error.fields, list[dict[str, object]])
    assert_type(http_error.status_code, int)
    assert_type(http_error.retry_after, float | None)
    assert_type(unknown.resource_id, str | None)
    assert_type(unknown.entry_id, str | None)
    assert_type(response_error.entry_id, str | None)
    assert_type(response_error.resource_id, str | None)
"""


def test_downstream_resource_access_preserves_concrete_types():
    # Only checked, never executed: these are consumer calls, not SDK substitutes.
    with tempfile.TemporaryDirectory(prefix="toshl-consumer-types-") as temporary:
        directory = Path(temporary)
        (directory / "consumer.py").write_text(
            textwrap.dedent(DOWNSTREAM), encoding="utf-8"
        )
        configuration = directory / "pyrightconfig.json"
        configuration.write_text(
            json.dumps(
                {
                    "include": ["consumer.py"],
                    "typeCheckingMode": "strict",
                    "reportAny": "error",
                    "reportExplicitAny": "error",
                }
            ),
            encoding="utf-8",
        )
        result, report = run_checker(directory, "--project", str(configuration))
    assert report["summary"]["filesAnalyzed"] == 1, report
    assert report["summary"]["errorCount"] == 0, result.stdout + result.stderr
    assert result.returncode == 0, result.stdout + result.stderr
