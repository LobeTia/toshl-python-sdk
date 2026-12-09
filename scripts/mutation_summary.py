#!/usr/bin/env python3
"""Summarize a mutmut run for the weekly mutation workflow (stdlib only).

    scripts/mutation_summary.py RESULTS_TXT STATS_JSON DIFFS_OUT [MUTMUT]

RESULTS_TXT is `mutmut results --all true`, STATS_JSON is `mutmut export-cicd-stats`
output. Prints a Markdown summary on stdout and writes the diff of every surviving
mutant to DIFFS_OUT. Survivors are listed as `id (file:line)`, split into actionable
ones and likely-equivalent ones (a change no test can or should observe: exception
message text (prose, not one-word codes), the case of an HTTP header name or codec name, or
the type argument of `cast()`). A human triages the actionable ones into test
issues and spot-checks the rest.
"""

from __future__ import annotations

import ast
import io
import json
import re
import subprocess
import sys
import tokenize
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


# Strings whose case does not matter at run time: HTTP header names (HTTPX headers
# are case-insensitive) and codec names.
HEADER_NAMES = {
    "accept", "authorization", "content-type", "content-length", "link",
    "location", "retry-after", "toshl-modified", "x-ratelimit-limit",
    "x-ratelimit-remaining", "x-toshl-otp", "user-agent",
}
CODECS = {"ascii", "utf-8", "utf8", "latin-1", "latin1"}
LABEL_CALL = re.compile(r"\b(raise|[A-Z]\w*(Error|Exception|Unknown|Warning)\(|fail\()")


def changed_lines(diff: str) -> tuple[list[str], list[str]]:
    """Removed and added source lines of a unified diff."""
    removed, added = [], []
    for line in diff.splitlines():
        if line.startswith(("---", "+++")):
            continue
        if line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
    return removed, added


def tokens(line: str) -> list[tuple[int, str]] | None:
    try:
        return [
            (tok.type, tok.string)
            for tok in tokenize.generate_tokens(io.StringIO(line.strip() + "\n").readline)
            if tok.type not in (tokenize.NEWLINE, tokenize.NL, tokenize.ENDMARKER)
        ]
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None


def literal(text: str) -> str | None:
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return None
    return value if isinstance(value, str) else None


def equivalence(diff: str) -> str | None:
    """Why a mutant is likely equivalent, or None if it looks actionable."""
    removed, added = changed_lines(diff)
    if len(removed) != 1 or len(added) != 1:
        return None
    before, after = tokens(removed[0]), tokens(added[0])
    if before is None or after is None:
        return None
    if "cast" in removed[0] and len(before) == len(after):
        start = next((i for i, tok in enumerate(before) if tok[1] == "cast"), None)
        if start is not None:
            depth, end = 0, len(before)
            for i in range(start + 1, len(before)):
                if before[i][1] == "(":
                    depth += 1
                elif before[i][1] == ")":
                    depth -= 1
                elif before[i][1] == "," and depth == 1:
                    end = i
                    break
            outside = [j for j, (a, b) in enumerate(zip(before, after)) if a != b]
            if outside and all(start < j < end for j in outside):
                return "cast() type argument"
    if len(before) != len(after):
        return None
    pairs = [(a, b) for a, b in zip(before, after) if a != b]
    if not pairs or any(a[0] != tokenize.STRING or b[0] != tokenize.STRING for a, b in pairs):
        return None
    reasons = set()
    for old_token, new_token in pairs:
        old, new = literal(old_token[1]), literal(new_token[1])
        if old is None or new is None:
            return None
        if old.lower() == new.lower() and old.lower() in HEADER_NAMES:
            reasons.add("header name case")
        elif old.lower() == new.lower() and old.lower() in CODECS:
            reasons.add("codec name case")
        elif LABEL_CALL.search(removed[0]) and " " in old.strip():
            # Prose only: one-word strings in a raise (PaginationError
            # reasons, for example) are values a caller can observe.
            reasons.add("message or label text")
        else:
            return None
    return ", ".join(sorted(reasons))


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
    actionable: list[str] = []
    equivalent: list[str] = []
    with open(diffs_out, "w", encoding="utf-8") as out:
        for mutant in survivors:
            shown = subprocess.run([mutmut, "show", mutant], capture_output=True, text=True, check=False).stdout
            out.write(shown + "\n")
            reason = equivalence(shown)
            entry = f"- `{mutant}` ({locate(mutant, shown)})"
            if reason is None:
                actionable.append(entry)
            else:
                equivalent.append(f"{entry}: {reason}")
    print(f"\n### Surviving mutants ({len(survivors)})\n")
    print("Full diffs are in the `mutation-results` artifact.\n")
    for title, entries, advice in (
        ("Actionable", actionable, "Triage by hand into test issues."),
        ("Likely equivalent", equivalent, "Spot-check; no test should pin these."),
    ):
        print(f"#### {title} ({len(entries)})\n")
        print(advice + "\n")
        for entry in entries[:MAX_LISTED]:
            print(entry)
        if len(entries) > MAX_LISTED:
            print(f"- ... {len(entries) - MAX_LISTED} more in the artifact")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
