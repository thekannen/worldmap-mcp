"""Run every offline check and exit non-zero if any of them fails.

A shell loop over checks exits with its last check's status, so a red
check in the middle is lost. One list, one exit code.

    python tools/gate.py            # everything offline
    python tools/gate.py --quick    # skip the test suite while iterating

Checks against a running Wonderdraft are not part of this gate."""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

SERVER = pathlib.Path(__file__).resolve().parents[1]
REPO = SERVER.parent
PYTHON = sys.executable

CHECKS: list[tuple[str, list[str], bool]] = [
    ("release versions", [PYTHON, str(REPO / "tools" / "release.py"), "check"], False),
    ("ruff format", [PYTHON, "-m", "ruff", "format", "--check", "."], False),
    ("ruff lint", [PYTHON, "-m", "ruff", "check", "."], False),
    (
        "ruff release tools",
        [PYTHON, "-m", "ruff", "check", str(REPO / "tools")],
        False,
    ),
    ("gdscript", [PYTHON, "tools/check_gdscript.py"], False),
    ("agent docs", [PYTHON, str(REPO / "tools" / "check_agent_docs.py")], False),
    ("pytest", [PYTHON, "-m", "pytest", "-q"], True),
]


def run(name: str, argv: list[str]) -> bool:
    print(f"--- {name}", flush=True)
    ok = subprocess.run(argv, cwd=SERVER).returncode == 0
    print(f"--- {name}: {'ok' if ok else 'FAILED'}", flush=True)
    return ok


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true", help="skip the test suite")
    args = parser.parse_args()
    failed = [
        name for name, argv, slow in CHECKS if not (slow and args.quick) and not run(name, argv)
    ]
    if failed:
        print(f"GATE FAILED: {', '.join(failed)}")
        return 1
    print("gate passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
