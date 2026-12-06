"""Fail on GDScript that Godot 3.0 cannot run.

Wonderdraft runs a Godot 3.0 build. These rules are 3.1+ features that
break the bridge there. Only code is checked: strings and comments are
blanked first. A line whose comment contains `gd30-ok` is exempt from the
`.get(` rule, for Object.get, which 3.0 has.

    python tools/check_gdscript.py [files...]   # default: bridge/**/*.gd"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PRAGMA = "gd30-ok"

LINE_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r":="), ":= needs Godot 3.1"),
    (re.compile(r"->"), "-> return types need Godot 3.1"),
    (re.compile(r"\bvar\s+\w+\s*:(?!=)"), "typed var needs Godot 3.1"),
    (re.compile(r"\bvar\s+seed\b"), "seed is a built-in name in 3.0"),
    (re.compile(r"\bvar\s+tool\b"), "tool is a keyword in GDScript"),
    (re.compile(r"\bCrypto\b"), "Crypto needs Godot 3.2"),
    (re.compile(r"\bHashingContext\b"), "HashingContext needs Godot 3.2"),
    (re.compile(r"\bMETHOD_FLAG_VARARG\b"), "METHOD_FLAG_VARARG is not exposed in 3.0; use 128"),
    (re.compile(r"\.has_signal\("), "has_signal is not in 3.0; search get_signal_list()"),
    (re.compile(r"\.is_valid_hex_number\("), "is_valid_hex_number is not in 3.0"),
]
GET_RULE = (re.compile(r"\.get\("), ".get( : Dictionary.get needs Godot 3.1 (use _dget)")
FUNC = re.compile(r"\bfunc\s+\w+\s*\(([^)]*)\)")


def split_code_comment(line: str) -> tuple[str, str]:
    """The line with string contents blanked, and its comment text."""
    code = []
    quote = ""
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == "\\":
                code.append("  ")
                i += 2
                continue
            if ch == quote:
                quote = ""
                code.append(ch)
            else:
                code.append(" ")
        elif ch in "\"'":
            quote = ch
            code.append(ch)
        elif ch == "#":
            return "".join(code), line[i:]
        else:
            code.append(ch)
        i += 1
    return "".join(code), ""


VAR = re.compile(r"^(\t*)var\s+(\w+)")


def redeclared(source: str) -> list[tuple[int, str]]:
    found = []
    scopes: list[tuple[int, set[str]]] = []  # (indent, names) from the function down
    for number, line in enumerate(source.splitlines(), start=1):
        code, _ = split_code_comment(line)
        if not code.strip():
            continue
        indent = len(code) - len(code.lstrip("\t"))
        func = FUNC.search(code)
        if func and indent == 0:
            params = {p.split("=")[0].strip() for p in func.group(1).split(",") if p.strip()}
            scopes = [(1, params)]
            continue
        if indent == 0:
            scopes = []
            continue
        while scopes and scopes[-1][0] > indent:
            scopes.pop()
        declared = VAR.match(code)
        if not declared or not scopes:
            continue
        name = declared.group(2)
        if any(name in names for _, names in scopes):
            found.append(
                (number, f"var {name} is already declared in this scope (Godot 3.0 refuses it)")
            )
        if scopes[-1][0] < indent:
            scopes.append((indent, set()))
        scopes[-1][1].add(name)
    return found


def check_source(source: str) -> list[tuple[int, str]]:
    found = redeclared(source)
    for number, line in enumerate(source.splitlines(), start=1):
        code, comment = split_code_comment(line)
        for pattern, message in LINE_RULES:
            if pattern.search(code):
                found.append((number, message))
        if GET_RULE[0].search(code) and PRAGMA not in comment:
            found.append((number, GET_RULE[1]))
        func = FUNC.search(code)
        if func:
            params = [p.strip() for p in func.group(1).split(",") if p.strip()]
            if any(":" in p for p in params):
                found.append((number, "typed parameter needs Godot 3.1"))
            if any(re.match(r"seed\b", p) for p in params):
                found.append((number, "seed is a built-in name in 3.0"))
            if any(re.match(r"tool\b", p) for p in params):
                found.append((number, "tool is a keyword in GDScript"))
    return sorted(found)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    files = [Path(a) for a in args] or sorted((REPO / "bridge").rglob("*.gd"))
    failures = 0
    for path in files:
        for number, message in check_source(path.read_text(encoding="utf-8")):
            print(f"{path}:{number}: {message}")
            failures += 1
    if failures:
        return 1
    print(f"gdscript: {len(files)} file(s) clean for Godot 3.0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
