# Release policy

How versions are numbered, how changes are announced and deprecated, and the checklist every release must pass. The owner decides when to release; no agent publishes to PyPI without the owner's explicit authorization for that release.

## Versioning

The project follows [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html). The version lives in `pyproject.toml` only, and each release is tagged `vX.Y.Z` on main.

The public API is everything exported from `toshl_sdk` (its `__all__`) and `toshl_sdk.errors`: names, signatures, return types, exception classes and the behaviour the contracts in `docs/contracts/` promise. Modules whose names start with an underscore, behaviour a contract lists as unspecified, and the exact text of exception messages are not public.

While the version is 0.x:

- A minor bump (0.1 to 0.2) may contain breaking changes. Each one is listed in the changelog with a migration note.
- A patch bump (0.1.0 to 0.1.1) contains only fixes and documentation, never a breaking change and never a new public name.
- Supporting a new Python or HTTPX version is a minor bump; dropping one is a breaking change.

From 1.0.0, breaking changes need a major bump, new features a minor bump and fixes a patch bump.

What counts as breaking: removing or renaming a public name or parameter, changing a default, narrowing accepted input, widening the exceptions a call raises, changing a return type, sending different requests for the same call, or relaxing a write safety rule (explicit scope, `confirm_linked_effects`, single-send writes). Tightening a safety rule is breaking too and is still allowed in a minor 0.x release when the old behaviour could lose data.

## Supported versions

- Python: every CPython version from 3.11 to 3.14. `requires-python` has no upper bound. A Python version is dropped only after its upstream end of life, in a minor release (0.x) or major release (1.0 and later).
- HTTPX: the `dependencies` range in `pyproject.toml`, currently `>=0.27,<1`. The weekly workflow tests its minimum. The upper bound moves only after the test suite passes on the new major version, and the switch to another HTTP library follows the revisit triggers in [research.md](research.md#httpx-versus-forks-issue-37-2026-12-09).
- Only the latest release gets fixes.

## Deprecation

- A public name or parameter that is going away is first deprecated in a release: it keeps working, emits `DeprecationWarning` when used, and its docstring and the changelog's "Deprecated" section name the replacement and the earliest release that removes it.
- During 0.x it stays for at least one minor release after the one that deprecated it. From 1.0.0 it stays until the next major release.
- A safety fix that cannot wait (a write that could lose data) may skip the deprecation period. The changelog says so explicitly.

The "no warnings" rule in the contracts covers the SDK's normal operation; a deprecation warning for a deprecated call is the one exception.

## Changelog and migration notes

`CHANGELOG.md` follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Every PR that changes public behaviour adds a line under "Unreleased" in one of: Added, Changed, Deprecated, Removed, Fixed, Security. At release time that section becomes the version's section, with the date.

Every breaking change gets a "Migration notes" entry in its version's section: what changed, who is affected, and the code to write instead, with a before and after snippet when the change is not a plain rename.

## Deterministic builds

Release artifacts must be reproducible from the tagged commit. The build tool is pinned in `.github/ci-requirements.txt` (`build`) and the backend in `.github/build-constraints.txt` (`hatchling`). `SOURCE_DATE_EPOCH` fixes file timestamps to the commit time.

```sh
git switch --detach vX.Y.Z
python3.14 -m venv /tmp/release-venv
/tmp/release-venv/bin/python -m pip install -r .github/ci-requirements.txt
export SOURCE_DATE_EPOCH="$(git log -1 --format=%ct)"
PIP_CONSTRAINT="$PWD/.github/build-constraints.txt" \
  /tmp/release-venv/bin/python -m build --outdir /tmp/release-dist .
shasum -a 256 /tmp/release-dist/*
```

Two builds of the same commit with these steps give byte-identical wheel and sdist files. Build outside the repository (`--outdir`) so `dist/` never holds stale artifacts; `dist/` and `build/` are gitignored.

## Release checklist

Copy this into the release PR and tick every item. An item that was not run is not ticked.

1. [ ] `scripts/validate.sh` passes on the release commit, and the Validate and Contribution boundaries checks are green.
2. [ ] The weekly compatibility workflow is green on that commit for Python 3.11, 3.12, 3.13 and 3.14 and for the minimum HTTPX (run it with `workflow_dispatch`).
3. [ ] `pyproject.toml` has the new version, and `CHANGELOG.md` moves "Unreleased" into a dated section for it, with migration notes for every breaking change.
4. [ ] README describes the released behaviour: install command, supported Python and HTTPX range, scope limitations.
5. [ ] The wheel and sdist are built with the deterministic steps above, twice, and their SHA-256 hashes match.
6. [ ] `twine check` passes on both files.
7. [ ] Artifact contents are listed (`tar -tzf`, `python -m zipfile -l`) and contain only `toshl_sdk/*.py`, `py.typed`, `LICENSE`, the metadata and, in the sdist, `pyproject.toml`, `README.md`, `CHANGELOG.md` and `.gitignore`. No tests, examples, `__pycache__`, `.env`, data or `dist/` leftovers.
8. [ ] Secrets scan of the unpacked artifacts finds nothing: no tokens, client secrets, private keys, email addresses or real financial records (for example with `gitleaks dir` or a `grep` for token and key patterns). The repository history scan is clean as well.
9. [ ] The wheel and the sdist each install into a fresh venv on Python 3.11 and 3.14, and `import toshl_sdk` works there. `importlib.metadata` shows `License-Expression: AGPL-3.0-only` and the `LICENSE` file.
10. [ ] Downstream typing: a small consumer script outside the repository that uses the sync and async clients, a write and a sync checkpoint passes `mypy --strict` against the installed wheel.
11. [ ] The distribution name is still free on PyPI or owned by the project: `https://pypi.org/pypi/toshl-python-sdk/json` returns 404 before the first upload.
12. [ ] The release commit is tagged `vX.Y.Z` (signed if possible) and the tag is pushed.
13. [ ] The owner explicitly authorizes the upload of these exact files, by version and SHA-256. Only then are they uploaded: TestPyPI first, a test install from TestPyPI, then PyPI, preferably through a trusted-publishing workflow rather than a stored token.
14. [ ] A GitHub release for the tag carries the changelog section and the same files.
