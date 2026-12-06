import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("release", REPO / "tools" / "release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def fake_repo(tmp_path: Path, pyproject="0.2.0", package="0.2.0", bridge="0.2.0") -> Path:
    (tmp_path / "server" / "worldmap_mcp").mkdir(parents=True)
    (tmp_path / "bridge").mkdir()
    (tmp_path / "server" / "pyproject.toml").write_text(
        f'[project]\nname = "worldmap-mcp"\nversion = "{pyproject}"\n', encoding="utf-8"
    )
    (tmp_path / "server" / "worldmap_mcp" / "__init__.py").write_text(
        f'"""x"""\n\n__version__ = "{package}"\n', encoding="utf-8"
    )
    (tmp_path / "bridge" / "worldmap_mcp_bridge.gd").write_text(
        f'extends Node\n\nconst BRIDGE_VERSION = "{bridge}"\n', encoding="utf-8"
    )
    (tmp_path / "bridge" / "mod.json").write_text(
        f'{{\n  "id": "worldmap-mcp",\n  "version": "{bridge}"\n}}\n', encoding="utf-8"
    )
    return tmp_path


def test_versions_reads_all_three(tmp_path):
    root = fake_repo(tmp_path, bridge="0.2.1")
    assert release.versions(root) == {
        "pyproject": "0.2.0",
        "package": "0.2.0",
        "bridge": "0.2.1",
        "mod": "0.2.1",
    }


def test_check_versions_mismatch_fails(tmp_path):
    with pytest.raises(ValueError, match="bridge"):
        release.check_versions(fake_repo(tmp_path, bridge="0.2.1"))


def test_check_versions_tag(tmp_path):
    root = fake_repo(tmp_path)
    assert release.check_versions(root, "v0.2.0") == "0.2.0"
    with pytest.raises(ValueError, match="tag"):
        release.check_versions(root, "v0.2.1")


def test_set_version_updates_all(tmp_path):
    root = fake_repo(tmp_path)
    release.set_version(root, "0.3.0")
    assert set(release.versions(root).values()) == {"0.3.0"}


def test_set_version_rejects_non_numeric(tmp_path):
    with pytest.raises(ValueError, match="major.minor.patch"):
        release.set_version(fake_repo(tmp_path), "0.3.0-rc1")


def test_repo_versions_agree():
    assert release.check_versions(REPO) == release.versions(REPO)["pyproject"]


def _wheel(tmp_path: Path, names: dict[str, bytes]) -> Path:
    wheel = tmp_path / "worldmap_mcp-0.2.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zipped:
        for name, data in names.items():
            zipped.writestr(name, data)
    return wheel


def _good_names() -> dict[str, bytes]:
    names = {f"worldmap_mcp/{n}": b"" for n in release.SERVER_FILES}
    names[release.WHEEL_BRIDGE] = (REPO / "bridge" / "worldmap_mcp_bridge.gd").read_bytes()
    names[release.WHEEL_MOD] = (REPO / "bridge" / "mod.json").read_bytes()
    names[release.WHEEL_ICON] = (REPO / "bridge" / "icon.png").read_bytes()
    for path in sorted((REPO / "skills").rglob("*")):
        if path.is_file():
            names[release.WHEEL_SKILLS + path.relative_to(REPO / "skills").as_posix()] = (
                path.read_bytes()
            )
    names["worldmap_mcp-0.2.0.dist-info/METADATA"] = b""
    return names


def test_validate_wheel_accepts_the_packed_skills(tmp_path):
    names = _good_names()
    assert any(n.startswith(release.WHEEL_SKILLS) for n in names)
    release.validate_wheel(REPO, _wheel(tmp_path, names))


def test_validate_wheel_requires_every_skill(tmp_path):
    names = _good_names()
    del names[release.WHEEL_SKILLS + "skill-index.json"]
    with pytest.raises(ValueError, match="skill-index.json"):
        release.validate_wheel(REPO, _wheel(tmp_path, names))


def test_validate_wheel_rejects_a_stale_skill(tmp_path):
    names = _good_names()
    names[release.WHEEL_SKILLS + "skill-index.json"] = b"{}"
    with pytest.raises(ValueError, match="skill-index.json"):
        release.validate_wheel(REPO, _wheel(tmp_path, names))


def test_validate_wheel_rejects_a_stray_file_among_the_skills(tmp_path):
    names = _good_names()
    names[release.WHEEL_SKILLS + "notes.md"] = b"private"
    with pytest.raises(ValueError, match="notes.md"):
        release.validate_wheel(REPO, _wheel(tmp_path, names))


def test_validate_wheel_accepts_the_allowlist(tmp_path):
    release.validate_wheel(REPO, _wheel(tmp_path, _good_names()))


def test_validate_wheel_rejects_unexpected_files(tmp_path):
    names = _good_names()
    names["worldmap_mcp/notes_about_internals.md"] = b"secret"
    with pytest.raises(ValueError, match="notes_about_internals"):
        release.validate_wheel(REPO, _wheel(tmp_path, names))


def test_validate_wheel_rejects_a_stale_bridge(tmp_path):
    names = _good_names()
    names[release.WHEEL_BRIDGE] = b"extends Node\n"
    with pytest.raises(ValueError, match="bridge"):
        release.validate_wheel(REPO, _wheel(tmp_path, names))


def test_validate_wheel_requires_the_bridge(tmp_path):
    names = _good_names()
    del names[release.WHEEL_BRIDGE]
    with pytest.raises(ValueError, match="bridge"):
        release.validate_wheel(REPO, _wheel(tmp_path, names))


def test_server_files_match_the_package():
    shipped = {p.name for p in (REPO / "server" / "worldmap_mcp").glob("*.py")}
    assert shipped == set(release.SERVER_FILES)


def test_the_cartouche_manifest_is_kept_in_step():
    labels = [label for label, *_ in release.VERSION_SOURCES]
    assert "mod" in labels
    found = release.versions(REPO)
    assert found["mod"] == found["bridge"]


def test_validate_wheel_requires_the_mod_manifest(tmp_path):
    names = _good_names()
    del names[release.WHEEL_MOD]
    with pytest.raises(ValueError, match="mod.json"):
        release.validate_wheel(REPO, _wheel(tmp_path, names))


def test_mod_zip_is_a_standard_cartouche_package(tmp_path):
    # Cartouche's Install Mod... takes a ZIP with mod.json at the root or one
    # folder down; ours holds the worldmap-mcp folder and nothing else.
    archive = release.build_mod_zip(REPO, tmp_path)
    assert archive.name == f"worldmap-mcp-{release.check_versions(REPO)}.zip"
    with zipfile.ZipFile(archive) as zipped:
        names = sorted(zipped.namelist())
        skills = sorted(
            "worldmap-mcp/skills/" + path.relative_to(REPO / "skills").as_posix()
            for path in (REPO / "skills").rglob("*")
            if path.is_file()
        )
        assert names == sorted(
            [
                "worldmap-mcp/icon.png",
                "worldmap-mcp/mod.json",
                "worldmap-mcp/worldmap_mcp_bridge.gd",
            ]
            + skills
        )
        for name in skills:
            source = REPO / "skills" / name[len("worldmap-mcp/skills/") :]
            assert zipped.read(name) == source.read_bytes(), name
        assert zipped.read("worldmap-mcp/mod.json") == (REPO / "bridge" / "mod.json").read_bytes()
        assert (
            zipped.read("worldmap-mcp/worldmap_mcp_bridge.gd")
            == (REPO / "bridge" / "worldmap_mcp_bridge.gd").read_bytes()
        )


def test_the_mod_manifest_names_its_app():
    # Cartouche's mod.json: "app" says which program the mod is for.
    manifest = json.loads((REPO / "bridge" / "mod.json").read_text(encoding="utf-8"))
    assert manifest["app"] == "wonderdraft"
    assert manifest["id"] == release.MOD_ID


def test_release_manifest_is_the_manifest_plus_download_and_sha256(tmp_path):
    # Cartouche's sharing guide: a release mod.json beside the ZIP, with the
    # ZIP's address and SHA-256, so Install Mod... can check what it fetched.
    archive = release.build_mod_zip(REPO, tmp_path)
    url = "https://example.com/releases/download/v0.2.0/" + archive.name
    path, note = release.write_release_manifest(REPO, archive, url)
    assert path == tmp_path / "mod.json" and note == ""
    written = json.loads(path.read_text(encoding="utf-8"))
    manifest = json.loads((REPO / "bridge" / "mod.json").read_text(encoding="utf-8"))
    assert written == {**manifest, "download": url, "sha256": release.sha256(archive)}
    assert b"\r" not in path.read_bytes()


def test_release_manifest_without_a_download_url_says_so(tmp_path):
    archive = release.build_mod_zip(REPO, tmp_path)
    path, note = release.write_release_manifest(REPO, archive, None)
    written = json.loads(path.read_text(encoding="utf-8"))
    assert "download" not in written and written["sha256"] == release.sha256(archive)
    assert "--download-url" in note


@pytest.mark.parametrize(
    "url", ["http://example.com/x.zip", "example.com/x.zip", "https://u:p@example.com/x.zip"]
)
def test_release_manifest_refuses_a_download_that_is_not_plain_https(tmp_path, url):
    archive = release.build_mod_zip(REPO, tmp_path)
    with pytest.raises(ValueError, match="https"):
        release.write_release_manifest(REPO, archive, url)


def test_mod_zip_command_writes_the_release_manifest(tmp_path, capsys):
    url = "https://example.com/worldmap-mcp.zip"
    assert release.main(["mod-zip", "--out", str(tmp_path), "--download-url", url]) == 0
    written = json.loads((tmp_path / "mod.json").read_text(encoding="utf-8"))
    assert written["download"] == url
    assert release.main(["mod-zip", "--out", str(tmp_path / "bare")]) == 0
    assert "--download-url" in capsys.readouterr().out


def test_expected_tools_match_the_server():
    import asyncio

    from worldmap_mcp import server

    served = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert set(release.EXPECTED_TOOLS) == served


def test_the_mod_icon_is_ours_and_in_step():
    # A 64x64 PNG of our own (tools/make_icon.py draws it); the manifest names it.
    manifest = json.loads((REPO / "bridge" / "mod.json").read_text(encoding="utf-8"))
    assert manifest["icon"] == "icon.png"
    icon = (REPO / "bridge" / "icon.png").read_bytes()
    assert icon[:8] == b"\x89PNG\r\n\x1a\n" and icon[16:24] == (64).to_bytes(4, "big") * 2
    spec = importlib.util.spec_from_file_location("make_icon", REPO / "tools" / "make_icon.py")
    make_icon = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make_icon)
    assert make_icon.render() == icon, "run tools/make_icon.py"


def test_validate_wheel_requires_the_icon(tmp_path):
    names = _good_names()
    del names[release.WHEEL_ICON]
    with pytest.raises(ValueError, match="icon.png"):
        release.validate_wheel(REPO, _wheel(tmp_path, names))


class FakeRun:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.calls = []
        self.result = (returncode, stdout, stderr)

    def __call__(self, args, **kwargs):
        self.calls.append([str(a) for a in args])
        code, out, err = self.result
        return type("Done", (), {"returncode": code, "stdout": out, "stderr": err})()


def test_mod_zip_is_validated_by_cartouche(tmp_path, monkeypatch):
    run = FakeRun()
    monkeypatch.setattr(release.subprocess, "run", run)
    archive = release.build_mod_zip(REPO, tmp_path)
    assert release.cartouche_validate(archive, Path("cartouche.exe")) == ""
    assert run.calls[0][1] == "validate" and run.calls[0][2].endswith(release.MOD_ID)


def test_a_refused_mod_zip_fails_the_build(tmp_path, monkeypatch):
    monkeypatch.setattr(release.subprocess, "run", FakeRun(1, stderr="bad icon"))
    archive = release.build_mod_zip(REPO, tmp_path)
    with pytest.raises(ValueError, match="bad icon"):
        release.cartouche_validate(archive, Path("cartouche.exe"))


def test_without_cartouche_the_check_says_it_was_skipped(tmp_path):
    archive = release.build_mod_zip(REPO, tmp_path)
    assert "skipped" in release.cartouche_validate(archive, None)


def test_check_listing_runs_cartouche_with_our_id(monkeypatch):
    run = FakeRun(stdout="ok")
    monkeypatch.setattr(release.subprocess, "run", run)
    assert release.check_listing("someone/worldmap-mcp", Path("cartouche.exe")) == "ok"
    assert run.calls[0][1:] == ["check-listing", "someone/worldmap-mcp", "--id", "worldmap-mcp"]
    monkeypatch.setattr(release.subprocess, "run", FakeRun(1, stdout="no LICENSE"))
    with pytest.raises(ValueError, match="no LICENSE"):
        release.check_listing("someone/worldmap-mcp", Path("cartouche.exe"))
    with pytest.raises(ValueError, match="owner/name"):
        release.check_listing("https://github.com/x/y", Path("cartouche.exe"))
