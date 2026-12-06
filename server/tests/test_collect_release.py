"""The release workflow's assembly step: tools/collect_release.py."""

import hashlib
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "collect_release", REPO / "tools" / "collect_release.py"
)
collect_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect_release)

VERSION = "1.2.3"


def _source(tmp_path: Path, skip: str | None = None, extra: str | None = None) -> Path:
    source = tmp_path / "artifacts" / "windows-x64"
    source.mkdir(parents=True)
    for name in collect_release.asset_names(VERSION):
        if name != skip:
            (source / name).write_bytes(name.encode())
    if extra:
        (source / extra).write_bytes(b"extra")
    return source.parent


def test_asset_names_are_every_download_of_a_release():
    assert collect_release.asset_names(VERSION) == [
        "worldmap-mcp-1.2.3.mcpb",
        "worldmap-mcp-companion-1.2.3-windows-x64.zip",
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
        assert f"{hashlib.sha256(name.encode()).hexdigest()}  {name}\n" in sums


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


def test_summary_refuses_a_missing_or_undated_section():
    with pytest.raises(ValueError, match="no '## 9.9.9'"):
        collect_release.summary(CHANGELOG, "9.9.9")
    undated = CHANGELOG.replace("## 1.2.3 — 2026-12-10", "## 1.2.3 (unreleased)")
    with pytest.raises(ValueError, match="date"):
        collect_release.summary(undated, "1.2.3")
