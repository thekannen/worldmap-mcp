"""The release workflow's assembly step: tools/collect_release.py."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "collect_release", REPO / "tools" / "collect_release.py"
)
collect_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect_release)

VERSION = "1.2.3"


BASE = f"https://github.com/thekannen/worldmap-mcp/releases/download/v{VERSION}/"
MOD_ZIP = f"worldmap-mcp-{VERSION}.zip"


def _windows_manifest() -> bytes:
    """The Windows job's release mod.json: its own companion only."""
    windows = f"worldmap-mcp-companion-{VERSION}-windows-x64.zip"
    build = {
        "download": BASE + windows,
        "sha256": hashlib.sha256(windows.encode()).hexdigest(),
        "platform": "windows-x64",
    }
    manifest = {
        "id": "worldmap-mcp",
        "version": VERSION,
        "repo": "thekannen/worldmap-mcp",
        "download": BASE + MOD_ZIP,
        "sha256": hashlib.sha256(MOD_ZIP.encode()).hexdigest(),
        "companion": build,
        "companions": [build],
    }
    return json.dumps(manifest, indent=2).encode()


def _source(tmp_path: Path, skip: str | None = None, extra: str | None = None) -> Path:
    artifacts = tmp_path / "artifacts"
    for name in collect_release.asset_names(VERSION):
        if name == skip:
            continue
        path = collect_release.asset_source(artifacts, VERSION, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_windows_manifest() if name == "mod.json" else name.encode())
    if extra:
        (artifacts / "windows-x64" / extra).write_bytes(b"extra")
    return artifacts


def test_asset_names_are_every_download_of_a_release():
    assert collect_release.asset_names(VERSION) == [
        "worldmap-mcp-1.2.3.mcpb",
        "worldmap-mcp-companion-1.2.3-windows-x64.zip",
        "worldmap-mcp-companion-1.2.3-macos-arm64.zip",
        "worldmap-mcp-companion-1.2.3-macos-x64.zip",
        "worldmap-mcp-companion-1.2.3-linux-x64.zip",
        "worldmap_mcp-1.2.3-py3-none-any.whl",
        "worldmap_mcp-1.2.3.tar.gz",
        "worldmap-mcp-1.2.3.zip",
        "mod.json",
    ]


def test_collect_copies_the_assets_and_writes_their_checksums(tmp_path):
    out = tmp_path / "release"
    collect_release.collect(_source(tmp_path), out, VERSION)
    names = collect_release.asset_names(VERSION)
    assert sorted(p.name for p in out.iterdir()) == sorted([*names, "SHA256SUMS"])
    sums = (out / "SHA256SUMS").read_text(encoding="utf-8")
    for name in names:
        digest = hashlib.sha256((out / name).read_bytes()).hexdigest()
        assert f"{digest}  {name}\n" in sums
    for name in names[1:-1]:
        assert (out / name).read_bytes() == name.encode()


def test_collect_declares_every_companion_build_in_mod_json(tmp_path):
    out = tmp_path / "release"
    collect_release.collect(_source(tmp_path), out, VERSION)
    manifest = json.loads((out / "mod.json").read_text(encoding="utf-8"))
    builds = manifest["companions"]
    assert [b["platform"] for b in builds] == [
        "windows-x64",
        "linux-x64",
        "macos-arm64",
        "macos-x64",
    ]
    for build in builds:
        name = build["download"].removeprefix(BASE)
        assert (out / name).is_file()
        assert build["sha256"] == hashlib.sha256((out / name).read_bytes()).hexdigest()
    # The Windows build stays in "companion", the field Cartouche 1.2.0 reads.
    assert manifest["companion"] == builds[0]


@pytest.mark.parametrize("platform", ["macos-arm64", "macos-x64"])
def test_collect_refuses_a_mac_build_missing_from_its_folder(tmp_path, platform):
    with pytest.raises(ValueError, match=platform):
        collect_release.collect(
            _source(tmp_path, skip=f"worldmap-mcp-companion-{VERSION}-{platform}.zip"),
            tmp_path / "out",
            VERSION,
        )


def test_collect_refuses_a_linux_build_missing_from_its_folder(tmp_path):
    with pytest.raises(ValueError, match="linux-x64"):
        collect_release.collect(
            _source(tmp_path, skip=f"worldmap-mcp-companion-{VERSION}-linux-x64.zip"),
            tmp_path / "out",
            VERSION,
        )


def test_collect_refuses_a_mod_json_for_another_mod_zip(tmp_path):
    source = _source(tmp_path)
    (source / "windows-x64" / MOD_ZIP).write_bytes(b"other bytes")
    with pytest.raises(ValueError, match="sha256"):
        collect_release.collect(source, tmp_path / "out", VERSION)


def test_collect_refuses_a_missing_asset(tmp_path):
    with pytest.raises(ValueError, match="mcpb"):
        collect_release.collect(
            _source(tmp_path, skip="worldmap-mcp-1.2.3.mcpb"), tmp_path / "out", VERSION
        )


def test_collect_leaves_build_leftovers_behind(tmp_path):
    out = tmp_path / "release"
    collect_release.collect(_source(tmp_path, extra="SHA256SUMS"), out, VERSION)
    assert (out / "SHA256SUMS").read_text().count("\n") == len(collect_release.asset_names(VERSION))


def test_collect_refuses_an_existing_output_and_a_bad_version(tmp_path):
    source = _source(tmp_path)
    (tmp_path / "out").mkdir()
    with pytest.raises(ValueError, match="new directory"):
        collect_release.collect(source, tmp_path / "out", VERSION)
    with pytest.raises(ValueError, match="major.minor.patch"):
        collect_release.collect(source, tmp_path / "new", "1.2")


CHANGELOG = """# Changelog

## 1.2.3 — 2026-12-10

First line of the release.

- A change.
- Another change.

## 1.2.2 — 2026-12-01

- Old.
"""


def test_summary_is_this_versions_changelog_section():
    assert collect_release.summary(CHANGELOG, "1.2.3") == (
        "## What's new in 1.2.3\n\nFirst line of the release.\n\n- A change.\n- Another change.\n"
    )


def test_summary_joins_wrapped_lines():
    wrapped = CHANGELOG.replace("- A change.", "- A change\n  over `two`\n  lines.")
    assert "\n- A change over `two` lines.\n- Another change.\n" in collect_release.summary(
        wrapped, "1.2.3"
    )


def test_unwrap_keeps_what_needs_its_lines():
    kept = (
        "### Heading\nText.\n\n1. One.\n2. Two.\n   - Nested.\n\n"
        "| a | b |\n|---|---|\n| 1 | 2 |\n\n> Quote.\n> More.\n\n"
        "```text\nfirst\nsecond\n```\nAfter.\n\nHard  \nbreak."
    )
    assert collect_release.unwrap(kept) == kept


def test_summary_refuses_a_missing_or_undated_section():
    with pytest.raises(ValueError, match="no '## 9.9.9'"):
        collect_release.summary(CHANGELOG, "9.9.9")
    undated = CHANGELOG.replace("## 1.2.3 — 2026-12-10", "## 1.2.3 (unreleased)")
    with pytest.raises(ValueError, match="date"):
        collect_release.summary(undated, "1.2.3")
