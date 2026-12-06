"""Fail unless AGENTS.md and CLAUDE.md are byte-identical.

Different coding agents load different filenames. AGENTS.md is the
canonical copy: edit it, then copy it over CLAUDE.md."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    root = parser.parse_args(argv).root
    agents, claude = root / "AGENTS.md", root / "CLAUDE.md"
    for path in (agents, claude):
        if not path.is_file():
            print(f"{path} is missing")
            return 1
    if agents.read_bytes() != claude.read_bytes():
        print(f"CLAUDE.md differs from AGENTS.md; copy AGENTS.md over {claude}")
        return 1
    print("agent docs match")
    return 0


if __name__ == "__main__":
    sys.exit(main())
