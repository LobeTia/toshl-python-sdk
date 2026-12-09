#!/usr/bin/env bash
# Single validation entry point for CI and every agent role.
#   scripts/validate.sh [--python PATH] [--tests DIR] [--httpx VERSION] [--tests-only] [--verbose]
# Fails if acceptance-test branch coverage of toshl_sdk drops below 95%.
# Builds the wheel and sdist, installs the wheel into a fresh venv with the
# pinned tools, lints and type-checks for Python 3.11, runs the acceptance
# tests from a copy outside the checkout with sockets disabled, and runs any
# examples/*.py offline. Examples may import only the standard library,
# toshl_sdk and httpx (its runtime dependency, for mock transports).
#
# Silent on success: no output, exit 0. On failure it prints only the failing
# step and its output (test failures are capped), then exits non-zero.
# --verbose prints everything. --tests-only skips the lint, type and
# type-completeness steps, which target Python 3.11 and give the same result on
# every interpreter (the weekly matrix uses it).
set -euo pipefail

python=python3
tests=""
httpx_version=""
verbose=0
tests_only=0
coverage_floor=95
while [[ $# -gt 0 ]]; do
  case "$1" in
    --python) python="$2"; shift 2 ;;
    --tests) tests="$2"; shift 2 ;;
    --httpx) httpx_version="$2"; shift 2 ;;
    --tests-only) tests_only=1; shift ;;
    --verbose) verbose=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tests="$(cd "${tests:-$repo/tests}" && pwd)"
work="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$work"' EXIT

log="$work/step.log"
current="setup"
step() { current="$1"; [[ $verbose -eq 1 ]] && printf '\n== %s\n' "$1"; return 0; }
# Run a command; keep its output unless it fails or --verbose is set.
run() {
  if [[ $verbose -eq 1 ]]; then "$@"; return; fi
  if ! "$@" >"$log" 2>&1; then
    printf 'validate: FAILED at step "%s"\n' "$current" >&2
    if [[ "$current" == "acceptance tests" ]]; then
      grep -E '^(FAILED|ERROR) ' "$log" | head -n 40 >&2 || true
      total=$(grep -cE '^(FAILED|ERROR) ' "$log" || true)
      [[ "$total" -gt 40 ]] && printf '... %s failing tests in total\n' "$total" >&2
      tail -n 1 "$log" >&2
    else
      tail -n 60 "$log" >&2
    fi
    exit 1
  fi
}

step "environment"
run "$python" -m venv "$work/venv"
venv="$work/venv/bin"
run "$venv/python" -m pip install -q --disable-pip-version-check -r "$repo/.github/ci-requirements.txt"

step "build"
# The constraint pins the build backend inside build's isolated environment,
# as in docs/release-policy.md.
run env PIP_CONSTRAINT="$repo/.github/build-constraints.txt" \
  "$venv/python" -m build -q --outdir "$work/dist" "$repo"
run "$venv/python" -m twine check "$work"/dist/*
run bash -c 'tar -tzf "$1" | grep -q "/src/toshl_sdk/py.typed$"' _ "$work"/dist/*.tar.gz
run "$venv/python" -m pip install -q --disable-pip-version-check "$work"/dist/*.whl
if [[ -n "$httpx_version" ]]; then
  run "$venv/python" -m pip install -q --disable-pip-version-check "httpx==$httpx_version"
fi
run "$venv/python" -c 'import httpx, toshl_sdk'

if [[ $tests_only -eq 0 ]]; then
  step "lint and types (target Python 3.11)"
  cd "$repo"
  run "$venv/ruff" check --isolated --target-version py311 src
  run "$venv/ruff" format --check --isolated --target-version py311 src
  run "$venv/mypy" --strict --python-version 3.11 src/toshl_sdk

  step "public type completeness (100%)"
  cd "$work"
  run env PATH="$venv:$PATH" "$venv/basedpyright" --pythonpath "$venv/python" --pythonversion 3.11 --verifytypes toshl_sdk --ignoreexternal
fi

step "acceptance tests"
cp -R "$tests" "$work/tests"
cd "$work"
run env PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 COVERAGE_FILE="$work/.coverage" \
  "$venv/python" -m coverage run --branch --source=toshl_sdk -m pytest -q --tb=short -rfE \
  -p pytest_socket -c /dev/null --rootdir="$work" --confcutdir="$work/tests" --disable-socket "$work/tests"

step "coverage"
# Branch coverage of the installed package by the acceptance tests. The floor
# guards against losing coverage when tests are trimmed or code grows untested.
run env COVERAGE_FILE="$work/.coverage" "$venv/python" -m coverage report \
  --fail-under="$coverage_floor" --skip-covered --show-missing

shopt -s nullglob
examples=("$repo"/examples/*.py)
if [[ ${#examples[@]} -gt 0 ]]; then
  step "examples"
  import_check='import ast, sys
path = sys.argv[1]
tree = ast.parse(open(path, encoding="utf-8").read(), path)
allowed = set(sys.stdlib_module_names) | {"toshl_sdk", "httpx", "__future__"}
for node in ast.walk(tree):
    names = []
    if isinstance(node, ast.Import):
        names = [alias.name for alias in node.names]
    elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
        names = [node.module]
    for name in names:
        if name.split(".")[0] not in allowed:
            sys.exit(f"{path}: imports {name}, outside stdlib, toshl_sdk and httpx")
'
  for example in "${examples[@]}"; do
    run "$venv/python" -I -c "$import_check" "$example"
    run "$venv/python" -I "$example"
  done
fi

