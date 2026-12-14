import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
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


def test_the_mod_manifest_names_its_repository_and_docs():
    # Cartouche's manager links to both; the community list checks repo.
    manifest = json.loads((REPO / "bridge" / "mod.json").read_text(encoding="utf-8"))
    assert manifest["repo"] == "thekannen/worldmap-mcp"
    assert manifest["docs"] == "https://github.com/thekannen/worldmap-mcp#readme"


def test_release_manifest_downloads_from_the_repositorys_release_by_default(tmp_path):
    # The tag is v<version> and the ZIP is attached to that release.
    archive = release.build_mod_zip(REPO, tmp_path)
    version = release.check_versions(REPO)
    path, note = release.write_release_manifest(REPO, archive, None)
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["download"] == (
        f"https://github.com/thekannen/worldmap-mcp/releases/download/v{version}/{archive.name}"
    )
    assert written["sha256"] == release.sha256(archive) and note == ""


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
    bare = json.loads((tmp_path / "bare" / "mod.json").read_text(encoding="utf-8"))
    assert bare["download"].startswith("https://github.com/thekannen/worldmap-mcp/releases/")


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


def _make_icon():
    spec = importlib.util.spec_from_file_location("make_icon", REPO / "tools" / "make_icon.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def test_the_windows_icon_is_ours_and_in_step():
    # The companion's .ico: our own mark at every size Windows asks for, each
    # a PNG drawn by tools/make_icon.py.
    make_icon = _make_icon()
    data = (REPO / "packaging" / "icon.ico").read_bytes()
    assert data == make_icon.render_ico(), "run tools/make_icon.py"
    reserved, kind, count = int.from_bytes(data[0:2], "little"), data[2], data[4]
    assert (reserved, kind, count) == (0, 1, len(make_icon.ICO_SIZES))
    for index, size in enumerate(make_icon.ICO_SIZES):
        entry = data[6 + 16 * index : 22 + 16 * index]
        length = int.from_bytes(entry[8:12], "little")
        offset = int.from_bytes(entry[12:16], "little")
        assert entry[0] == size % 256 and entry[1] == size % 256
        assert _png_size(data[offset : offset + length]) == (size, size)


def test_the_bundle_icon_is_ours_and_in_step():
    make_icon = _make_icon()
    data = (REPO / "packaging" / "icon.png").read_bytes()
    assert data == make_icon.render(make_icon.BUNDLE_SIZE), "run tools/make_icon.py"
    assert _png_size(data) == (make_icon.BUNDLE_SIZE,) * 2


def test_the_package_texts_are_copies_of_the_repositorys():
    # License texts must sit beside pyproject.toml to be packaged.
    for name in ("LICENSE", "NOTICE.md"):
        assert (REPO / "server" / name).read_bytes() == (REPO / name).read_bytes(), name
    assert (REPO / "server" / "README.md").is_file()


def test_sdist_files_are_the_package_and_its_payload():
    files = release.sdist_files(REPO)
    assert {"PKG-INFO", "pyproject.toml", "hatch_build.py", "README.md", "LICENSE"} <= files
    assert "NOTICE.md" in files
    assert {f"worldmap_mcp/{n}" for n in release.SERVER_FILES} <= files
    assert {release.WHEEL_BRIDGE, release.WHEEL_MOD, release.WHEEL_ICON} <= files
    assert release.WHEEL_SKILLS + "skill-index.json" in files
    assert not any(n.startswith(("tests/", "tools/")) or n == "uv.lock" for n in files)


def _sdist(tmp_path: Path, names) -> Path:
    import io
    import tarfile

    archive = tmp_path / "worldmap_mcp-0.2.0.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name in sorted(names):
            info = tarfile.TarInfo(f"worldmap_mcp-0.2.0/{name}")
            info.size = 0
            tar.addfile(info, io.BytesIO(b""))
    return archive


def test_check_sdist_accepts_exactly_the_allowlist(tmp_path):
    release.check_sdist(REPO, _sdist(tmp_path, release.sdist_files(REPO)))


def test_check_sdist_refuses_a_stray_or_missing_file(tmp_path):
    names = release.sdist_files(REPO)
    with pytest.raises(ValueError, match="uv.lock"):
        release.check_sdist(REPO, _sdist(tmp_path, names | {"uv.lock"}))
    with pytest.raises(ValueError, match="hatch_build.py"):
        release.check_sdist(REPO, _sdist(tmp_path, names - {"hatch_build.py"}))


def test_the_sdist_is_limited_in_pyproject():
    import tomllib

    project = tomllib.loads((REPO / "server" / "pyproject.toml").read_text(encoding="utf-8"))
    hatch = project["tool"]["hatch"]["build"]
    assert hatch["targets"]["sdist"]["only-include"] == ["worldmap_mcp", "hatch_build.py"]
    assert hatch["hooks"]["custom"]["path"] == "hatch_build.py"
    assert project["project"]["license-files"] == ["LICENSE", "NOTICE.md"]
    assert project["project"]["readme"] == "README.md"


def _locked_versions(text: str) -> dict[str, str]:
    import re

    return dict(re.findall(r'(?m)^name = "([^"]+)"\nversion = "([^"]+)"', text))


def test_the_runtime_constraints_pin_the_tested_sdk():
    # The companion ships the mcp SDK the test suite runs (server/uv.lock).
    locked = _locked_versions((REPO / "server" / "uv.lock").read_text(encoding="utf-8"))
    pinned = release.version_constraints(REPO)
    for name in ("mcp", "mcp-types"):
        assert f"{name}=={locked[name]}\n" in pinned, name


def test_version_constraints_drop_hashes_and_comments():
    text = release.version_constraints(REPO)
    assert "--hash" not in text and "#" not in text and "\\" not in text
    assert all("==" in line for line in text.splitlines())


def test_runtime_install_args_hash_check_the_wheel(tmp_path):
    wheel = tmp_path / "worldmap_mcp-0.2.0-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    args = [str(a) for a in release.runtime_install_args(REPO, wheel, tmp_path)]
    assert args[0] == "install"
    assert {"--require-hashes", "--only-binary=:all:", "--force-reinstall"} <= set(args)
    assert args[args.index("-c") + 1] == str(REPO / "packaging" / "constraints.txt")
    requirement = Path(args[args.index("-r") + 1]).read_text(encoding="utf-8")
    assert requirement == f"{wheel.as_uri()} --hash=sha256:{release.sha256(wheel)}\n"


def test_build_tools_are_locked_with_hashes():
    args = [str(a) for a in release.build_tool_install_args(REPO)]
    assert "--require-hashes" in args
    assert args[-1] == str(REPO / "packaging" / "build-constraints.txt")
    locked = release.locked_requirement(REPO, "pyinstaller")
    assert locked.startswith("pyinstaller==6.16.0") and "--hash=sha256:" in locked
    with pytest.raises(ValueError, match="nothing-of-the-kind"):
        release.locked_requirement(REPO, "nothing-of-the-kind")


def _pin_repo(tmp_path: Path, **pin) -> Path:
    (tmp_path / "packaging").mkdir()
    (tmp_path / "packaging" / "build-requirements.txt").write_text(
        "build==1.3.0\npyinstaller==6.16.0\n", encoding="utf-8"
    )
    record = {
        "generation": 1,
        "pyinstaller": "6.16.0",
        "build_timestamp": 1790000000,
        "sha256": None,
        "url": None,
        **pin,
    }
    (tmp_path / "packaging" / "windows-launcher.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
    return tmp_path


def test_the_launcher_pin_is_generation_one_as_published():
    pin = release.load_launcher_pin(REPO)
    assert pin["generation"] == 1 and pin["url"] == release.launcher_url(1)
    assert pin["sha256"] == "8d3c424f42583730bebde31de9e185a4c1198b8df8f299e80437927d948e8d32"


def test_the_launcher_pin_must_match_the_pinned_pyinstaller(tmp_path):
    with pytest.raises(ValueError, match="PyInstaller"):
        release.load_launcher_pin(_pin_repo(tmp_path, pyinstaller="6.15.0"))


def test_the_launcher_pin_sets_hash_and_url_together(tmp_path):
    with pytest.raises(ValueError, match="together"):
        release.load_launcher_pin(_pin_repo(tmp_path, sha256="a" * 64))


def test_the_launcher_pin_url_is_its_generations_release(tmp_path):
    good = release.launcher_url(2)
    assert good == (
        "https://github.com/thekannen/worldmap-mcp/releases/download/"
        "windows-launcher-2/worldmap-mcp.exe"
    )
    pin = release.load_launcher_pin(_pin_repo(tmp_path, generation=2, sha256="a" * 64, url=good))
    assert pin["url"] == good
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ValueError, match="url"):
        release.load_launcher_pin(
            _pin_repo(other, generation=1, sha256="a" * 64, url=release.launcher_url(2))
        )


def test_windows_version_info_names_the_generation_not_the_release():
    info = release.windows_version_info({"generation": 3, "pyinstaller": "6.16.0"})
    assert "filevers=(3, 0, 0, 0)" in info
    assert "launcher 3 (PyInstaller 6.16.0)" in info
    assert "Worldmap MCP" in info and "Wonderdraft" in info
    # Named publisher and product, as battlemap-mcp's launcher: an exe with a
    # known publisher reads better to antivirus and EDR tools.
    assert "StringStruct('CompanyName', 'Knownframe')" in info
    assert f"StringStruct('OriginalFilename', '{release.COMPANION}.exe')" in info
    assert release.check_versions(REPO) not in info


def test_windows_spec_keeps_the_payload_beside_the_exe(tmp_path):
    spec = tmp_path / "x.spec"
    spec.write_text("exe = EXE(\n    pyz,\n    exclude_binaries=True,\n)\n", encoding="utf-8")
    release.windows_spec(spec)
    assert "    exclude_binaries=True,\n    append_pkg=False,\n" in spec.read_text()
    spec.write_text("exe = EXE(pyz)\n", encoding="utf-8")
    with pytest.raises(ValueError, match="exclude_binaries"):
        release.windows_spec(spec)


def _bundle(tmp_path: Path, exe: bytes = b"fresh launcher") -> Path:
    bundle = tmp_path / "bundle"
    bundle.mkdir(parents=True)
    (bundle / f"{release.COMPANION}.exe").write_bytes(exe)
    (bundle / f"{release.COMPANION}.pkg").write_bytes(b"payload")
    return bundle


def test_pin_windows_launcher_refuses_without_a_pkg(tmp_path):
    bundle = _bundle(tmp_path)
    (bundle / f"{release.COMPANION}.pkg").unlink()
    with pytest.raises(ValueError, match=".pkg"):
        release.pin_windows_launcher(bundle, {"sha256": None, "url": None})


def test_a_tagged_build_refuses_an_unpinned_launcher(tmp_path):
    with pytest.raises(ValueError, match="pins no launcher"):
        release.pin_windows_launcher(_bundle(tmp_path), {"sha256": None}, require=True)


def test_an_unpinned_build_ships_the_fresh_launcher_and_keeps_a_candidate(tmp_path):
    bundle = _bundle(tmp_path)
    candidate = tmp_path / "candidate"
    shipped = release.pin_windows_launcher(bundle, {"sha256": None}, candidate_dir=candidate)
    digest = release.sha256(bundle / f"{release.COMPANION}.exe")
    assert shipped == f"unpinned {digest}"
    assert (candidate / f"{release.COMPANION}.exe").read_bytes() == b"fresh launcher"
    assert (candidate / "SHA256").read_text() == f"{digest}  {release.COMPANION}.exe\n"


def test_a_pinned_launcher_replaces_the_fresh_one(tmp_path):
    import hashlib

    pinned = tmp_path / "pinned.exe"
    pinned.write_bytes(b"pinned launcher")
    digest = hashlib.sha256(b"pinned launcher").hexdigest()
    bundle = _bundle(tmp_path)
    pin = {"sha256": digest, "url": release.launcher_url(1)}
    assert release.pin_windows_launcher(bundle, pin, pinned) == f"pinned {digest}"
    assert (bundle / f"{release.COMPANION}.exe").read_bytes() == b"pinned launcher"
    with pytest.raises(ValueError, match="mismatch"):
        release.pinned_launcher_bytes({"sha256": "0" * 64}, pinned)


def test_check_windows_launcher_holds_the_shipped_exe_to_the_pin(tmp_path):
    import hashlib

    bundle = _bundle(tmp_path)
    exe = bundle / f"{release.COMPANION}.exe"
    release.check_windows_launcher(exe, {"sha256": None})
    release.check_windows_launcher(exe, {"sha256": hashlib.sha256(b"fresh launcher").hexdigest()})
    with pytest.raises(ValueError, match="pinned"):
        release.check_windows_launcher(exe, {"sha256": "0" * 64})
    (bundle / f"{release.COMPANION}.pkg").unlink()
    with pytest.raises(ValueError, match=".pkg"):
        release.check_windows_launcher(exe, {"sha256": None})


def test_the_companion_archive_name():
    assert release.companion_name("1.2.3") == "worldmap-mcp-companion-1.2.3-windows-x64.zip"
    name = release.companion_name("1.2.3", "macos-arm64")
    assert name == "worldmap-mcp-companion-1.2.3-macos-arm64.zip"
    assert release.companion_platform(Path(name)) == "macos-arm64"
    assert release.executable_name("windows-x64") == "worldmap-mcp.exe"
    assert release.executable_name("macos-arm64") == "worldmap-mcp"
    for bad in ("worldmap-mcp-companion-1.2.3-amiga.zip", "companion.zip"):
        with pytest.raises(ValueError, match="known platform"):
            release.companion_platform(Path(bad))


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("win32", "AMD64", "windows-x64"),
        ("darwin", "arm64", "macos-arm64"),
        ("darwin", "x86_64", "macos-x64"),
        ("linux", "x86_64", "linux-x64"),
    ],
)
def test_host_platform_is_cartouches_name(system, machine, expected):
    assert release.host_platform(system, machine) == expected
    assert expected in release.COMPANION_PLATFORMS


def test_host_platform_refuses_what_cartouche_cannot_offer():
    with pytest.raises(ValueError, match="no companion build"):
        release.host_platform("win32", "ARM64")


def test_mcp_tool_names_lists_the_servers_tools_over_stdio():
    # The smoke tests speak JSON-RPC themselves, so they need no MCP SDK in the
    # Python that runs them (a release runner's has none).
    import os
    import sys

    env = dict(os.environ, PYTHONPATH=str(REPO / "server"))
    tools = release.mcp_tool_names([sys.executable, "-m", "worldmap_mcp"], env=env)
    assert tools == set(release.EXPECTED_TOOLS)


def _fake_companion(tmp_path: Path, version: str | None = None) -> Path:
    """A companion folder laid out as PyInstaller's one-folder build lays it."""
    version = version or release.check_versions(REPO)
    bundle = _bundle(tmp_path)
    internal = bundle / "_internal"
    package = internal / "worldmap_mcp"
    for name, source in (
        ("bridge_payload/worldmap_mcp_bridge.gd", "bridge/worldmap_mcp_bridge.gd"),
        ("bridge_payload/mod.json", "bridge/mod.json"),
        ("bridge_payload/icon.png", "bridge/icon.png"),
    ):
        (package / name).parent.mkdir(parents=True, exist_ok=True)
        (package / name).write_bytes((REPO / source).read_bytes())
    for path in sorted((REPO / "skills").rglob("*")):
        if path.is_file():
            target = package / "skills_payload" / path.relative_to(REPO / "skills")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    meta = internal / f"worldmap_mcp-{version}.dist-info"
    meta.mkdir()
    (meta / "METADATA").write_text(
        f"Metadata-Version: 2.4\nName: worldmap-mcp\nVersion: {version}\n", encoding="utf-8"
    )
    return bundle


def test_check_companion_payload_accepts_this_versions_bridge_and_skills(tmp_path):
    release.check_companion_payload(_fake_companion(tmp_path), REPO)


def test_check_companion_payload_refuses_another_version(tmp_path):
    with pytest.raises(ValueError, match="version"):
        release.check_companion_payload(_fake_companion(tmp_path, "9.9.9"), REPO)


def test_check_companion_payload_refuses_a_stale_bridge_or_skill(tmp_path):
    bundle = _fake_companion(tmp_path)
    skill = next((bundle / "_internal/worldmap_mcp/skills_payload").rglob("SKILL.md"))
    skill.write_text("stale", encoding="utf-8")
    with pytest.raises(ValueError, match="SKILL.md"):
        release.check_companion_payload(bundle, REPO)
    other = _fake_companion(tmp_path / "x")
    (other / "_internal/worldmap_mcp/bridge_payload/mod.json").write_text("{}")
    with pytest.raises(ValueError, match="mod.json"):
        release.check_companion_payload(other, REPO)


def test_write_shortcuts_run_the_companion_beside_them(tmp_path):
    bundle = _bundle(tmp_path)
    release.write_shortcuts(bundle)
    shortcuts = sorted(p.name for p in bundle.glob("*.cmd"))
    assert shortcuts == [
        "Check connection.cmd",
        "Connect Claude Code.cmd",
        "Connect Claude Desktop.cmd",
        "Connect Codex.cmd",
        "Connect Cursor.cmd",
        "Connect VS Code.cmd",
        "Install the bridge.cmd",
    ]
    text = (bundle / "Connect Claude Code.cmd").read_bytes()
    assert (
        b"\r\n" in text and f'"%~dp0{release.COMPANION}.exe" register claude-code'.encode() in text
    )


def test_write_shortcuts_on_macos_are_executable_command_files(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    release.write_shortcuts(bundle, windows=False, system="darwin")
    names = sorted(p.name for p in bundle.iterdir())
    assert names == sorted(f"{name}.command" for name in release.SHORTCUTS)
    text = (bundle / "Connect Claude Code.command").read_bytes()
    assert text.startswith(b"#!/bin/sh\n") and b"\r" not in text
    assert f'"$here/{release.COMPANION}" register claude-code'.encode() in text
    assert b'exit "$status"' in text
    if os.name != "nt":
        assert all(os.access(bundle / name, os.X_OK) for name in names)


def test_linux_shortcuts_leave_out_claude_desktop(tmp_path):
    # register claude-desktop refuses on Linux, so no shortcut offers it.
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    release.write_shortcuts(bundle, windows=False, system="linux")
    names = sorted(p.name for p in bundle.iterdir())
    expected = [n for n in release.SHORTCUTS if n != "Connect Claude Desktop"]
    assert names == sorted(f"{name}.command" for name in expected)
    assert release.shortcuts("linux") == {n: release.SHORTCUTS[n] for n in expected}
    assert release.shortcuts("darwin") == release.SHORTCUTS


@pytest.mark.skipif(os.name == "nt", reason="executable bits need a POSIX file system")
def test_check_posix_bundle_on_linux_needs_no_claude_desktop_shortcut(tmp_path):
    bundle = tmp_path / release.COMPANION
    bundle.mkdir()
    program = bundle / release.COMPANION
    program.write_bytes(b"program")
    program.chmod(0o755)
    release.write_shortcuts(bundle, windows=False, system="linux")
    release.check_posix_bundle(bundle, system="linux")
    with pytest.raises(ValueError, match="Connect Claude Desktop"):
        release.check_posix_bundle(bundle, system="darwin")


@pytest.mark.skipif(os.name == "nt", reason="the shortcut is a POSIX shell script")
def test_a_macos_shortcut_runs_the_program_beside_it_and_keeps_its_status(tmp_path):
    bundle = tmp_path / "folder with spaces"
    bundle.mkdir()
    release.write_shortcuts(bundle, windows=False)
    program = bundle / release.COMPANION
    program.write_text('#!/bin/sh\necho "ran $0 $*"\nexit 3\n', encoding="utf-8")
    program.chmod(0o755)
    done = subprocess.run(
        [str(bundle / "Check connection.command")],
        input="\n",
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=30,
    )
    assert done.returncode == 3
    assert f"ran {program} ping" in done.stdout


def _posix_bundle(tmp_path: Path) -> Path:
    bundle = tmp_path / release.COMPANION
    (bundle / "_internal" / "lib").mkdir(parents=True)
    (bundle / "_internal" / "lib" / "libthing.1.dylib").write_bytes(b"library")
    program = bundle / release.COMPANION
    program.write_bytes(b"program")
    program.chmod(0o755)
    release.write_shortcuts(bundle, windows=False)
    return bundle


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need privileges on Windows")
def test_replace_symlinks_copies_what_links_point_to(tmp_path):
    bundle = _posix_bundle(tmp_path)
    internal = bundle / "_internal"
    # Python.framework's layout: a directory link, and file links through it.
    version = internal / "Python.framework" / "Versions" / "3.11"
    version.mkdir(parents=True)
    (version / "Python").write_bytes(b"libpython")
    (version.parent / "Current").symlink_to("3.11")
    (internal / "Python.framework" / "Python").symlink_to("Versions/Current/Python")
    (internal / "Python").symlink_to("Python.framework/Versions/3.11/Python")
    (internal / "lib" / "libthing.dylib").symlink_to("libthing.1.dylib")
    replaced = release.replace_symlinks(bundle)
    assert "_internal/Python" in replaced and "_internal/lib/libthing.dylib" in replaced
    assert not any(p.is_symlink() for p in bundle.rglob("*"))
    assert (internal / "Python").read_bytes() == b"libpython"
    assert (internal / "Python.framework" / "Versions" / "Current" / "Python").read_bytes() == (
        b"libpython"
    )
    assert (internal / "lib" / "libthing.dylib").read_bytes() == b"library"
    release.check_posix_bundle(bundle)


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need privileges on Windows")
def test_replace_symlinks_refuses_a_link_out_of_the_companion(tmp_path):
    bundle = _posix_bundle(tmp_path)
    (tmp_path / "outside").write_bytes(b"x")
    (bundle / "_internal" / "escape").symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError, match="outside"):
        release.replace_symlinks(bundle)
    with pytest.raises(ValueError, match="symbolic links"):
        release.check_posix_bundle(bundle)


@pytest.mark.skipif(os.name == "nt", reason="Unix modes")
def test_zip_folder_keeps_executable_bits_and_unpacks_as_cartouche_does(tmp_path):
    bundle = _posix_bundle(tmp_path / "src")
    archive = tmp_path / release.companion_name("1.2.3", "macos-arm64")
    release.zip_folder(bundle, archive)
    with zipfile.ZipFile(archive) as zipped:
        modes = {i.filename: i.external_attr >> 16 for i in zipped.infolist()}
    assert modes[f"{release.COMPANION}/{release.COMPANION}"] & 0o777 == 0o755
    assert modes[f"{release.COMPANION}/Check connection.command"] & 0o777 == 0o755
    assert modes[f"{release.COMPANION}/_internal/lib/libthing.1.dylib"] & 0o111 == 0
    unpacked = tmp_path / "unpacked" / release.COMPANION
    release._extract_single_folder(archive, unpacked)
    assert os.access(unpacked / release.COMPANION, os.X_OK)
    assert os.access(unpacked / "Install the bridge.command", os.X_OK)
    assert not os.access(unpacked / "_internal" / "lib" / "libthing.1.dylib", os.X_OK)
    release.check_posix_bundle(unpacked)


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need privileges on Windows")
def test_zip_folder_refuses_symbolic_links(tmp_path):
    bundle = _posix_bundle(tmp_path)
    (bundle / "link").symlink_to(release.COMPANION)
    with pytest.raises(ValueError, match="symbolic link"):
        release.zip_folder(bundle, tmp_path / "x.zip")


def test_unpacking_refuses_a_symbolic_link_entry(tmp_path):
    archive = tmp_path / "links.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        link = zipfile.ZipInfo(f"{release.COMPANION}/link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        zipped.writestr(link, "elsewhere")
    with pytest.raises(ValueError, match="symbolic link"):
        release._extract_single_folder(archive, tmp_path / "out" / release.COMPANION)


def test_the_mcpb_manifest_is_windows_only_and_ours():
    version = release.check_versions(REPO)
    manifest = release.mcpb_manifest(version)
    assert manifest["name"] == "worldmap-mcp"
    assert manifest["display_name"] == "Worldmap MCP"
    assert manifest["version"] == version
    assert manifest["description"] == (
        "Worldmap MCP, an MCP server for Wonderdraft: lets Claude and other AI assistants "
        "build fantasy world maps in Wonderdraft. Unofficial and free."
    )
    assert manifest["compatibility"]["platforms"] == ["win32"]
    assert manifest["icon"] == "icon.png" and manifest["license"] == "MIT"
    server = manifest["server"]
    assert server["type"] == "binary"
    assert server["entry_point"] == f"server/{release.COMPANION}.exe"
    assert server["mcp_config"]["command"] == f"${{__dirname}}/server/{release.COMPANION}.exe"
    assert release.mcpb_name(version) == f"worldmap-mcp-{version}.mcpb"
    assert "github.com/thekannen/worldmap-mcp" in manifest["homepage"]


def _companion_zip(tmp_path: Path) -> Path:
    bundle = _fake_companion(tmp_path)
    archive = tmp_path / release.companion_name(release.check_versions(REPO))
    with zipfile.ZipFile(archive, "w") as zipped:
        for path in sorted(bundle.rglob("*")):
            if path.is_file():
                zipped.write(path, f"{release.COMPANION}/{path.relative_to(bundle).as_posix()}")
    return archive


def test_build_mcpb_wraps_the_windows_companion(tmp_path):
    version = release.check_versions(REPO)
    bundle = release.build_mcpb(
        _companion_zip(tmp_path), tmp_path / "out", version, run_smoke=False
    )
    assert bundle.name == release.mcpb_name(version)
    with zipfile.ZipFile(bundle) as zipped:
        names = set(zipped.namelist())
        manifest = json.loads(zipped.read("manifest.json"))
        icon = zipped.read("icon.png")
    assert manifest == release.mcpb_manifest(version)
    assert icon == (REPO / "packaging" / "icon.png").read_bytes()
    assert f"server/{release.COMPANION}.exe" in names
    assert f"server/{release.COMPANION}.pkg" in names
    assert "server/_internal/worldmap_mcp/bridge_payload/mod.json" in names
    with pytest.raises(ValueError, match="exists"):
        release.build_mcpb(_companion_zip(tmp_path / "again"), tmp_path / "out", version, False)


def test_smoke_mcpb_refuses_another_version(tmp_path):
    bundle = tmp_path / "x.mcpb"
    with zipfile.ZipFile(bundle, "w") as zipped:
        zipped.writestr("manifest.json", json.dumps({"version": "9.9.9"}))
    with pytest.raises(ValueError, match="9.9.9"):
        release.smoke_mcpb(bundle)


def test_build_refuses_impossible_combinations(tmp_path):
    with pytest.raises(ValueError, match="--companion"):
        release.build(REPO, tmp_path, mcpb=True)
    with pytest.raises(ValueError, match="--companion"):
        release.build(REPO, tmp_path, require_pinned_launcher=True)
    # Off Windows the Windows-only options are refused with the companion.
    windows = sys.platform == "win32"
    with pytest.raises(ValueError, match="stock" if windows else "for Windows builds"):
        release.build(REPO, tmp_path, companion=True, stock_bootloader=True, tag="v0.0.0")
    if not windows:
        with pytest.raises(ValueError, match="for Windows builds"):
            release.build(REPO, tmp_path, companion=True, mcpb=True)


def test_release_manifest_declares_the_companion(tmp_path):
    # Cartouche offers the companion from the release mod.json: same tag URL
    # base as the mod ZIP, the file's hash, and the platform it runs on.
    archive = release.build_mod_zip(REPO, tmp_path)
    version = release.check_versions(REPO)
    companion = tmp_path / release.companion_name(version)
    companion.write_bytes(b"companion bytes")
    path, _ = release.write_release_manifest(REPO, archive, None, [companion])
    written = json.loads(path.read_text(encoding="utf-8"))
    build = {
        "download": (
            f"https://github.com/thekannen/worldmap-mcp/releases/download/v{version}/"
            f"{companion.name}"
        ),
        "sha256": release.sha256(companion),
        "platform": "windows-x64",
    }
    assert written["companion"] == build
    assert written["companions"] == [build]


def test_release_manifest_lists_every_build_and_keeps_windows_for_cartouche_1_2_0(tmp_path):
    archive = release.build_mod_zip(REPO, tmp_path)
    version = release.check_versions(REPO)
    base = f"https://github.com/thekannen/worldmap-mcp/releases/download/v{version}/"
    mac = tmp_path / release.companion_name(version, "macos-arm64")
    windows = tmp_path / release.companion_name(version, "windows-x64")
    mac.write_bytes(b"mac")
    windows.write_bytes(b"windows")
    path, _ = release.write_release_manifest(REPO, archive, None, [mac, windows])
    written = json.loads(path.read_text(encoding="utf-8"))
    assert [b["platform"] for b in written["companions"]] == ["windows-x64", "macos-arm64"]
    assert written["companions"][1] == {
        "download": base + mac.name,
        "sha256": release.sha256(mac),
        "platform": "macos-arm64",
    }
    assert written["companion"] == written["companions"][0]
    # Without a Windows build there is no single "companion": that field
    # carries the Windows build only.
    path, _ = release.write_release_manifest(REPO, archive, None, [mac])
    written = json.loads(path.read_text(encoding="utf-8"))
    assert "companion" not in written
    assert [b["platform"] for b in written["companions"]] == ["macos-arm64"]
    with pytest.raises(ValueError, match="two companion builds"):
        release.write_release_manifest(REPO, archive, None, [mac, mac])


def test_release_manifest_without_companion_has_none(tmp_path):
    archive = release.build_mod_zip(REPO, tmp_path)
    path, _ = release.write_release_manifest(REPO, archive, None)
    written = json.loads(path.read_text(encoding="utf-8"))
    assert "companion" not in written and "companions" not in written


@pytest.mark.parametrize(
    "suffix",
    ["?token=1", "#frag", ""],
)
def test_release_manifest_refuses_a_companion_url_off_the_repositorys_release(tmp_path, suffix):
    archive = release.build_mod_zip(REPO, tmp_path)
    companion = tmp_path / "companion.zip"
    companion.write_bytes(b"x")
    base = "https://github.com/thekannen/worldmap-mcp/releases/download/v0.0.1/"
    if suffix:
        url = base + archive.name + suffix
    else:
        url = "https://example.com/dl/" + archive.name
    with pytest.raises(ValueError, match="companion"):
        release.write_release_manifest(REPO, archive, url, [companion])


def test_intel_macs_get_the_last_cryptography_with_intel_mac_wheels():
    # cryptography 49.0.0 dropped Intel Macs, and builds install wheels only:
    # the lock gives Intel Macs 48.0.1 and every other system a newer one,
    # and the package asks for it so a uv install there finds a wheel.
    intel = "platform_machine == 'x86_64' and sys_platform == 'darwin'"
    lines = [
        line.removesuffix("\\").strip()
        for line in (REPO / release.CONSTRAINTS).read_text(encoding="utf-8").splitlines()
        if line.startswith("cryptography==")
    ]
    assert lines[0] == f"cryptography==48.0.1 ; {intel}"
    assert len(lines) == 2 and lines[1].endswith(
        "; platform_machine != 'x86_64' or sys_platform != 'darwin'"
    )
    pyproject = (REPO / "server" / "pyproject.toml").read_text(encoding="utf-8")
    assert "\"cryptography<49; sys_platform == 'darwin' and platform_machine == 'x86_64'\"" in (
        pyproject
    )
    # The development lock follows the same split: without a floor for the
    # other systems, uv locked 48.0.1 for all of them.
    newest = lines[1].split(" ;")[0].removeprefix("cryptography==")
    assert (
        f"\"cryptography>={newest}; sys_platform != 'darwin' or platform_machine != 'x86_64'\""
        in pyproject
    )
    lock = (REPO / "server" / "uv.lock").read_text(encoding="utf-8")
    locked = re.findall(r'name = "cryptography"\nversion = "([^"]+)"', lock)
    assert sorted(locked) == sorted(["48.0.1", newest]), locked
