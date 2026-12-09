"""Fail if an example imports anything outside the allowed set.

Usage: python -I scripts/check_example_imports.py examples/*.py

Examples may import only the standard library, toshl_sdk and httpx (its
runtime dependency, used for mock transports), so they run offline from a
plain install of the wheel. Relative imports are not checked: examples are
standalone scripts.
"""

import ast
import sys

ALLOWED = set(sys.stdlib_module_names) | {"toshl_sdk", "httpx", "__future__"}


def disallowed_imports(path: str) -> list[str]:
    with open(path, encoding="utf-8") as source:
        tree = ast.parse(source.read(), path)
    found = []
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        found += [name for name in names if name.split(".")[0] not in ALLOWED]
    return found


def main(paths: list[str]) -> int:
    failed = False
    for path in paths:
        for name in disallowed_imports(path):
            print(f"{path}: imports {name}, outside stdlib, toshl_sdk and httpx")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
