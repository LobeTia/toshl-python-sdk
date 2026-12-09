#!/usr/bin/env python3
"""Summarize a mutmut run for the weekly mutation workflow (stdlib only).

    scripts/mutation_summary.py RESULTS_TXT STATS_JSON DIFFS_OUT [MUTMUT]

RESULTS_TXT is `mutmut results --all true`, STATS_JSON is `mutmut export-cicd-stats`
output. Prints a Markdown summary on stdout and writes the diff of every surviving
mutant to DIFFS_OUT. Survivors are listed as `id (file:line)`; a human triages them
into test issues.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

MAX_LISTED = 800  # keeps the step summary well under GitHub's 1 MiB limit


def locate(mutant: str, diff: str) -> str:
    """Return src/<file>.py:<line> of the first changed line of a mutant."""
    module, _, key = mutant.rpartition(".")
    path = Path("src", *module.split(".")) .with_suffix(".py")
    match = re.search(r"^@@ -(\d+)", diff, re.M)
    if not match or not path.is_file():
        return str(path)
    name = key.rsplit("__mutmut_", 1)[0]
    parts = name.removeprefix("x").split("ǁ") if "ǁ" in name else None
    func = parts[-1] if parts else name.removeprefix("x_")
    cls = parts[1] if parts and len(parts) > 2 else None
    tree = ast.parse(path.read_text(encoding="utf-8"))
    scope = tree.body
    if cls:
        owner = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls), None)
        scope = owner.body if owner else []
    node = next(
        (n for n in scope if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == func),
        None,
    )
    if node is None:
        return str(path)
    body = diff.split("@@", 2)[2].split("\n")[1:]
    offset = next((i for i, line in enumerate(body) if line.startswith("-")), 0)
    return f"{path}:{node.lineno + int(match.group(1)) - 1 + offset}"


def main() -> int:
    results, stats_file, diffs_out = sys.argv[1:4]
    mutmut = sys.argv[4] if len(sys.argv) > 4 else "mutmut"
    stats = json.loads(Path(stats_file).read_text()) if Path(stats_file).is_file() else {}
    survivors = [
        line.split(":")[0].strip()
        for line in Path(results).read_text().splitlines()
        if line.rstrip().endswith(": survived")
    ]
    killed = stats.get("killed", 0) + stats.get("timeout", 0)
    judged = killed + stats.get("survived", len(survivors))
    score = f"{100 * killed / judged:.1f}%" if judged else "n/a"
    print("## Mutation testing (advisory)\n")
    print(f"- Score: **{score}** (killed or timed out / killed, timed out or survived)")
    for key in ("total", "killed", "survived", "timeout", "suspicious", "no_tests", "skipped", "segfault"):
        print(f"- {key}: {stats.get(key, 'n/a')}")
    print(f"\n### Surviving mutants ({len(survivors)})\n")
    print("Triage by hand into test issues. Full diffs are in the `mutation-results` artifact.\n")
    with open(diffs_out, "w", encoding="utf-8") as out:
        for index, mutant in enumerate(survivors):
            shown = subprocess.run([mutmut, "show", mutant], capture_output=True, text=True, check=False).stdout
            out.write(shown + "\n")
            if index < MAX_LISTED:
                print(f"- `{mutant}` ({locate(mutant, shown)})")
    if len(survivors) > MAX_LISTED:
        print(f"- ... {len(survivors) - MAX_LISTED} more in the artifact")
    return 0


if __name__ == "__main__":
    sys.exit(main())
