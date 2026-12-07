#!/usr/bin/env bash
# Single validation entry point for CI and every agent role.
#   scripts/validate.sh [--python PATH] [--tests DIR] [--httpx VERSION]
# Builds the wheel and sdist, installs the wheel into a fresh venv with the
# pinned tools, lints and type-checks for Python 3.11, runs the acceptance
# tests from a copy outside the checkout with sockets disabled, and runs any
# examples/*.py offline.
set -euo pipefail

python=python3
tests=""
httpx_version=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --python) python="$2"; shift 2 ;;
    --tests) tests="$2"; shift 2 ;;
    --httpx) httpx_version="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tests="$(cd "${tests:-$repo/tests}" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

step() { printf '\n== %s\n' "$1"; }

step "environment"
"$python" -m venv "$work/venv"
venv="$work/venv/bin"
"$venv/python" -m pip install -q --disable-pip-version-check -r "$repo/.github/ci-requirements.txt"
"$venv/python" --version

step "build"
(cd "$repo" && "$venv/python" -m build -q --outdir "$work/dist" >/dev/null)
"$venv/python" -m twine check "$work"/dist/*
tar -tzf "$work"/dist/*.tar.gz | grep -q '/src/toshl_sdk/py.typed$'
"$venv/python" -m pip install -q --disable-pip-version-check "$work"/dist/*.whl
if [[ -n "$httpx_version" ]]; then
  "$venv/python" -m pip install -q --disable-pip-version-check "httpx==$httpx_version"
fi
"$venv/python" -c 'import httpx, toshl_sdk; print("httpx", httpx.__version__)'

step "lint and types (target Python 3.11)"
(cd "$repo" && "$venv/ruff" check --isolated --target-version py311 src)
(cd "$repo" && "$venv/ruff" format --check --isolated --target-version py311 src)
(cd "$repo" && "$venv/mypy" --strict --python-version 3.11 src/toshl_sdk)

step "acceptance tests"
cp -R "$tests" "$work/tests"
(cd "$work" && PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$venv/python" -m pytest -q --tb=short \
  -p pytest_socket -c /dev/null --confcutdir="$work/tests" --disable-socket "$work/tests")

shopt -s nullglob
examples=("$repo"/examples/*.py)
if [[ ${#examples[@]} -gt 0 ]]; then
  step "examples (offline, stdlib and toshl_sdk imports only)"
  for example in "${examples[@]}"; do
    "$venv/python" -I - "$example" <<'PY'
import ast, sys
path = sys.argv[1]
tree = ast.parse(open(path, encoding="utf-8").read(), path)
allowed = set(sys.stdlib_module_names) | {"toshl_sdk", "__future__"}
for node in ast.walk(tree):
    names = []
    if isinstance(node, ast.Import):
        names = [alias.name for alias in node.names]
    elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
        names = [node.module]
    for name in names:
        if name.split(".")[0] not in allowed:
            sys.exit(f"{path}: imports {name}, outside stdlib and toshl_sdk")
PY
    (cd "$work" && "$venv/python" -I "$example" >/dev/null)
    echo "ok $(basename "$example")"
  done
fi

step "done"
