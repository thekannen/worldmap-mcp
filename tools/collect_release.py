"""Assemble a release's exact downloads and their checksums, and its notes.

Ported from battlemap-mcp's tools/collect_release.py (same owner, MIT). The
release workflow's Windows job builds every download; this takes exactly the
named ones from its artifact folder (nothing else, and none missing) into a
new folder with a fresh SHA256SUMS.

`--changelog` with `--summary-out` also writes the release page's "What's
new" from this version's CHANGELOG.md section. The section must be dated
(`## X.Y.Z — YYYY-MM-DD`), so a release cannot go out with the notes of
"unreleased" work. The summary goes outside the asset folder, so it is never
uploaded as a download.

    python tools/collect_release.py ARTIFACTS OUTPUT --version X.Y.Z \
        [--changelog CHANGELOG.md --summary-out notes/summary.md]
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
from pathlib import Path

PLATFORM = "windows-x64"


def asset_names(version: str) -> list[str]:
    """Every download of a release, in the order the release page lists them."""
    return [
        f"worldmap-mcp-{version}.mcpb",
        f"worldmap-mcp-companion-{version}-{PLATFORM}.zip",
        f"worldmap_mcp-{version}-py3-none-any.whl",
        f"worldmap_mcp-{version}.tar.gz",
        f"worldmap-mcp-{version}.zip",
        "mod.json",
    ]


def collect(source: Path, output: Path, version: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("expected a numeric major.minor.patch version")
    if output.exists():
        raise ValueError("output must be a new directory, not an existing release")
    assets = [source / PLATFORM / name for name in asset_names(version)]
    for asset in assets:
        if not asset.is_file() or asset.is_symlink():
            raise ValueError(f"missing regular release asset: {asset}")
        if not asset.resolve().is_relative_to(source.resolve()):
            raise ValueError(f"release asset escapes the input folder: {asset}")
    output.mkdir(parents=True)
    checksums = []
    for asset in assets:
        target = output / asset.name
        shutil.copyfile(asset, target)
        checksums.append(f"{hashlib.sha256(target.read_bytes()).hexdigest()}  {target.name}\n")
    (output / "SHA256SUMS").write_text("".join(checksums), encoding="utf-8", newline="\n")


def summary(changelog: str, version: str) -> str:
    """The release page's "What's new" for `version`: its CHANGELOG section.

    Refuses a missing or undated section.
    """
    heading = re.compile(rf"^## {re.escape(version)}(?: .*)?$", re.MULTILINE)
    found = heading.search(changelog)
    if found is None:
        raise ValueError(f"CHANGELOG.md has no '## {version}' section")
    if not re.search(r" — \d{4}-\d{2}-\d{2}$", found.group(0)):
        raise ValueError(
            f"CHANGELOG.md's '## {version}' heading has no date; write "
            f"'## {version} — YYYY-MM-DD', the publication date"
        )
    body = changelog[found.end() :]
    following = re.search(r"^## ", body, re.MULTILINE)
    section = (body[: following.start()] if following else body).strip()
    if not section:
        raise ValueError(f"CHANGELOG.md's {version} section is empty")
    return f"## What's new in {version}\n\n{section}\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("source", type=Path, help="the downloaded artifacts folder")
    parser.add_argument("output", type=Path, help="a new folder for the release's downloads")
    parser.add_argument("--version", required=True)
    parser.add_argument("--changelog", type=Path, help="CHANGELOG.md to summarise")
    parser.add_argument("--summary-out", type=Path, help="where to write the summary")
    args = parser.parse_args()
    if (args.changelog is None) != (args.summary_out is None):
        parser.error("--changelog and --summary-out go together")
    if args.summary_out is not None and args.summary_out.resolve().is_relative_to(
        args.output.resolve()
    ):
        parser.error("--summary-out must be outside the asset folder")
    collect(args.source, args.output, args.version)
    if args.changelog is not None:
        args.summary_out.parent.mkdir(parents=True, exist_ok=True)
        args.summary_out.write_text(
            summary(args.changelog.read_text(encoding="utf-8"), args.version),
            encoding="utf-8",
            newline="\n",
        )
