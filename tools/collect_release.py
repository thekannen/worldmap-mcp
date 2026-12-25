"""Assemble a release's exact downloads and their checksums, and its notes.

Ported from battlemap-mcp's tools/collect_release.py (same owner, MIT). The
release workflow's Windows job builds every download but the other
platforms' companions, which each platform's own job builds; this takes
exactly the named ones from their artifact folders (ARTIFACTS/<platform>/:
nothing else, and none missing) into a new folder with a fresh SHA256SUMS. It
rewrites the release mod.json to declare every companion build ("companions",
one per platform, and the Windows one in "companion" for Cartouche 1.2.0).

`--changelog` with `--summary-out` also writes the release page's "What's
new" from this version's CHANGELOG.md section. The section must be dated
(`## X.Y.Z — YYYY-MM-DD`), so a release cannot go out with the notes of
"unreleased" work. Its wrapped lines are joined, because a release page shows
every line break. The summary goes outside the asset folder, so it is never
uploaded as a download.

    python tools/collect_release.py ARTIFACTS OUTPUT --version X.Y.Z \
        [--changelog CHANGELOG.md --summary-out notes/summary.md]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release import declare_companions  # noqa: E402

PLATFORM = "windows-x64"
# Every companion build a release carries, one job each; the Windows job
# builds the rest of the downloads too. No Linux ARM build.
COMPANION_BUILDS = (PLATFORM, "macos-arm64", "macos-x64", "linux-x64")


def companion_asset(version: str, platform: str) -> str:
    return f"worldmap-mcp-companion-{version}-{platform}.zip"


def asset_names(version: str) -> list[str]:
    """Every download of a release, in the order the release page lists them."""
    return [
        f"worldmap-mcp-{version}.mcpb",
        *(companion_asset(version, platform) for platform in COMPANION_BUILDS),
        f"worldmap_mcp-{version}-py3-none-any.whl",
        f"worldmap_mcp-{version}.tar.gz",
        f"worldmap-mcp-{version}.zip",
        "mod.json",
    ]


def asset_source(source: Path, version: str, name: str) -> Path:
    """Where the build jobs left a download: each companion in its platform's
    folder, everything else in the Windows one."""
    for platform in COMPANION_BUILDS:
        if name == companion_asset(version, platform):
            return source / platform / name
    return source / PLATFORM / name


def declare_every_companion(output: Path, version: str) -> None:
    """Rewrite the collected mod.json to declare every companion build. The
    Windows job's mod.json declares its own build only."""
    manifest_path = output / "mod.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mod_zip = output / f"worldmap-mcp-{version}.zip"
    if manifest.get("version") != version:
        raise ValueError(f"mod.json is for {manifest.get('version')}, not {version}")
    if manifest.get("sha256") != hashlib.sha256(mod_zip.read_bytes()).hexdigest():
        raise ValueError("mod.json's sha256 is not the collected mod ZIP's")
    declare_companions(
        manifest, [output / companion_asset(version, platform) for platform in COMPANION_BUILDS]
    )
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")


def collect(source: Path, output: Path, version: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("expected a numeric major.minor.patch version")
    if output.exists():
        raise ValueError("output must be a new directory, not an existing release")
    assets = [asset_source(source, version, name) for name in asset_names(version)]
    for asset in assets:
        if not asset.is_file() or asset.is_symlink():
            raise ValueError(f"missing regular release asset: {asset}")
        if not asset.resolve().is_relative_to(source.resolve()):
            raise ValueError(f"release asset escapes the input folder: {asset}")
    output.mkdir(parents=True)
    for asset in assets:
        shutil.copyfile(asset, output / asset.name)
    declare_every_companion(output, version)
    checksums = []
    for asset in assets:
        target = output / asset.name
        checksums.append(f"{hashlib.sha256(target.read_bytes()).hexdigest()}  {target.name}\n")
    (output / "SHA256SUMS").write_text("".join(checksums), encoding="utf-8", newline="\n")


# A line that starts its own block: a heading, list item, table row or quote.
BLOCK_START = re.compile(r"\s*(#{1,6} |[-*+] |\d+[.)] |\||>)")


def unwrap(text: str) -> str:
    """Join each paragraph's and list item's wrapped lines into one.

    GitHub shows a line break in a release's notes as a break, unlike in a
    file. Code blocks, tables, quotes and hard breaks keep their lines.
    """
    lines: list[str] = []
    fenced = False
    joinable = False  # whether the next line may continue the last one
    for line in text.split("\n"):
        fence = line.lstrip().startswith(("```", "~~~"))
        if fenced or fence:
            lines.append(line)
            fenced = fenced != fence
            joinable = False
            continue
        start = BLOCK_START.match(line)
        if joinable and line.strip() and not start:
            lines[-1] += " " + line.strip()
        else:
            lines.append(line)
        whole = start is not None and start.group(1)[0] in "#|>"
        joinable = bool(line.strip()) and not whole and not line.endswith(("  ", "\\"))
    return "\n".join(lines)


def summary(changelog: str, version: str) -> str:
    """The release page's "What's new" for `version`: its CHANGELOG section,
    unwrapped.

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
    return f"## What's new in {version}\n\n{unwrap(section)}\n"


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
