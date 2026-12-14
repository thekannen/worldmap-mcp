"""The installer installs the bridge as an ordinary Cartouche mod."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest

from worldmap_mcp import __version__, installer


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setattr(installer, "state_dir", lambda: state)
    monkeypatch.setattr(installer, "wonderdraft_running", lambda: False)
    monkeypatch.setenv("WORLDMAP_MCP_TOKEN_FILE", str(state / "bridge_token"))
    return state


class FakeCartouche:
    """Cartouche's state folder plus a CLI that records what it was asked.

    It knows only the generic commands the real CLI has (no adopt-bridge)."""

    COMMANDS = {"validate", "enable", "disable", "plan", "remove"}

    def __init__(self, root, installed=True, wonderdraft=None):
        self.state = root / ".cartouche"
        self.calls = []
        self.validated = []
        self.state.mkdir()
        exe = root / installer.CARTOUCHE_EXE
        exe.write_bytes(b"")
        (self.state / "manager-path.txt").write_text(str(root / "cartouche-manager.exe"))
        if installed:
            (self.state / "settings.json").write_text(
                json.dumps({"install_dir": str(wonderdraft or root / "WD"), "enabled": {}})
            )

    def run(self, args):
        self.calls.append(args)
        if args[0] not in self.COMMANDS:
            raise installer.InstallError(f"cartouche {args[0]} failed: unrecognized subcommand")
        if args[0] == "validate":
            from pathlib import Path

            folder = Path(args[1])
            manifest = json.loads((folder / "mod.json").read_text())
            assert (folder / manifest["entry"]).is_file()
            self.validated.append(sorted(p.name for p in folder.iterdir()))
            return f"{manifest['id']} {manifest['version']}: package checks passed"
        if args[0] == "enable":
            assert (self.state / "mods" / args[1]).is_dir(), "enable needs the mod folder"
        if args[0] == "remove":
            import shutil

            shutil.rmtree(self.state / "mods" / args[1])
        if args[0] in ("enable", "disable"):
            settings = json.loads((self.state / "settings.json").read_text())
            settings["enabled"][args[1]] = args[0] == "enable"
            (self.state / "settings.json").write_text(json.dumps(settings))
        return "ok"


@pytest.fixture
def cartouche(tmp_path, monkeypatch):
    fake = FakeCartouche(tmp_path)
    monkeypatch.setenv("CARTOUCHE_STATE_DIR", str(fake.state))
    monkeypatch.setattr(installer, "_run_cartouche", lambda exe, args: fake.run(args))
    return fake


def _mod(cartouche):
    return cartouche.state / "mods" / installer.MOD_ID


def test_build_mod_makes_a_standard_mod_folder(tmp_path):
    folder = installer.build_mod(tmp_path)
    assert folder.name == installer.MOD_ID
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [*installer.MOD_FILES, installer.MOD_SKILLS]
    )
    manifest = json.loads((folder / "mod.json").read_text(encoding="utf-8"))
    assert manifest["id"] == installer.MOD_ID
    assert (folder / manifest["entry"]).read_bytes() == installer.bridge_source().read_bytes()


def test_install_unpacks_the_mod_like_a_user_would(cartouche, private_state):
    result = installer.install()
    verbs = [call[0] for call in cartouche.calls]
    # Cartouche's guide: after changing an installed mod by hand, `plan`.
    assert verbs == ["validate", "enable", "plan"]
    assert cartouche.calls[1] == ["enable", installer.MOD_ID]
    assert cartouche.calls[2] == ["plan"]
    assert cartouche.validated == [sorted([*installer.MOD_FILES, installer.MOD_SKILLS])]
    mod = _mod(cartouche)
    assert (mod / installer.BRIDGE_FILE).read_bytes() == installer.bridge_source().read_bytes()
    assert json.loads((mod / "mod.json").read_text())["id"] == installer.MOD_ID
    assert len((private_state / "bridge_token").read_text().strip()) == 64
    assert result["mod"] == str(mod) and result["dev_probes"] is False


def test_install_replaces_our_previous_copy(cartouche):
    installer.install()
    (_mod(cartouche) / "leftover.gd").write_text("old")
    (_mod(cartouche) / installer.BRIDGE_FILE).write_text("old")
    installer.install()
    assert sorted(p.name for p in _mod(cartouche).iterdir()) == sorted(
        [*installer.MOD_FILES, installer.MOD_SKILLS]
    )
    assert (_mod(cartouche) / installer.BRIDGE_FILE).read_bytes() == (
        installer.bridge_source().read_bytes()
    )


def test_install_leaves_other_mods_alone(cartouche):
    other = cartouche.state / "mods" / "uvtt-export"
    other.mkdir(parents=True)
    (other / "mod.json").write_text('{"id": "uvtt-export"}')
    installer.install()
    assert (other / "mod.json").read_text() == '{"id": "uvtt-export"}'


def test_install_refuses_a_folder_that_is_not_ours(cartouche):
    stranger = _mod(cartouche)
    stranger.mkdir(parents=True)
    (stranger / "mod.json").write_text('{"id": "someone-else"}')
    with pytest.raises(installer.InstallError, match="not"):
        installer.install()
    assert (stranger / "mod.json").read_text() == '{"id": "someone-else"}'


def test_install_stops_when_validate_refuses(cartouche, monkeypatch):
    def refuse(exe, args):
        cartouche.calls.append(args)
        raise installer.InstallError("cartouche validate failed: bad manifest")

    monkeypatch.setattr(installer, "_run_cartouche", refuse)
    with pytest.raises(installer.InstallError, match="validate"):
        installer.install()
    assert not _mod(cartouche).exists()


def test_install_writes_no_override_cfg(cartouche, tmp_path):
    folder = tmp_path / "Wonderdraft"
    folder.mkdir()
    installer.install()
    assert not (folder / "override.cfg").exists()
    assert not list(tmp_path.glob("**/override.cfg"))


def test_install_keeps_an_existing_token(cartouche, private_state):
    installer.install()
    token = (private_state / "bridge_token").read_text()
    installer.install()
    assert (private_state / "bridge_token").read_text() == token


def test_dev_probes_is_a_flag_file_in_our_state(cartouche, private_state):
    installer.install(dev_probes=True)
    assert (private_state / installer.DEV_FLAG_FILE).is_file()
    installer.install()
    assert not (private_state / installer.DEV_FLAG_FILE).exists()


def test_install_without_cartouche_refuses_and_says_how(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTOUCHE_STATE_DIR", str(tmp_path / "nowhere"))
    with pytest.raises(installer.InstallError, match="Cartouche"):
        installer.install()


def test_install_with_cartouche_not_installed_for_wonderdraft_refuses(tmp_path, monkeypatch):
    fake = FakeCartouche(tmp_path, installed=False)
    monkeypatch.setenv("CARTOUCHE_STATE_DIR", str(fake.state))
    monkeypatch.setattr(installer, "_run_cartouche", lambda exe, args: fake.run(args))
    with pytest.raises(installer.InstallError, match="Install"):
        installer.install()
    assert fake.calls == []


def test_install_refuses_while_wonderdraft_runs(cartouche, monkeypatch):
    monkeypatch.setattr(installer, "wonderdraft_running", lambda: True)
    with pytest.raises(installer.InstallError, match="close Wonderdraft"):
        installer.install()
    assert cartouche.calls == []


def test_an_explicit_cartouche_path_wins(cartouche, tmp_path, monkeypatch):
    other = tmp_path / "elsewhere" / "cartouche.exe"
    other.parent.mkdir()
    other.write_bytes(b"")
    seen = []
    monkeypatch.setattr(installer, "_run_cartouche", lambda exe, args: seen.append(exe) or "ok")
    installer.install(cartouche=other)
    assert seen and all(exe == other for exe in seen)


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError("no such file"),
        PermissionError("denied"),
        subprocess.TimeoutExpired(["cartouche"], 120),
    ],
)
def test_cli_failures_are_install_errors(tmp_path, monkeypatch, error):
    def boom(*args, **kwargs):
        raise error

    monkeypatch.setattr(installer.subprocess, "run", boom)
    with pytest.raises(installer.InstallError, match="cartouche validate"):
        installer._run_cartouche(tmp_path / "cartouche.exe", ["validate", "x"])


def test_uninstall_switches_the_mod_off_and_drops_the_dev_flag(cartouche, private_state):
    installer.install(dev_probes=True)
    out = installer.uninstall()
    assert ["disable", installer.MOD_ID] in cartouche.calls
    assert "off" in out
    assert not (private_state / installer.DEV_FLAG_FILE).exists()


def test_uninstall_remove_uses_cartouches_remove_and_keeps_data(cartouche, private_state):
    installer.install(dev_probes=True)
    out = installer.uninstall(remove=True)
    # Cartouche's own remove: to the Recycle Bin, its data folder kept (no
    # --data, no --permanent).
    assert cartouche.calls[-1] == ["remove", installer.MOD_ID]
    assert not _mod(cartouche).exists()
    assert "removed" in out and "Recycle Bin" in out
    assert not (private_state / installer.DEV_FLAG_FILE).exists()


def test_uninstall_remove_refuses_while_wonderdraft_runs(cartouche, monkeypatch):
    installer.install()
    monkeypatch.setattr(installer, "wonderdraft_running", lambda: True)
    with pytest.raises(installer.InstallError, match="close Wonderdraft"):
        installer.uninstall(remove=True)
    assert _mod(cartouche).is_dir()


def test_cli_uninstall_remove(cartouche, capsys):
    from worldmap_mcp import cli

    assert cli.main(["install"]) == 0
    assert cli.main(["uninstall", "--remove"]) == 0
    assert ["remove", installer.MOD_ID] in cartouche.calls
    assert not _mod(cartouche).exists()


def test_only_generic_cartouche_commands_are_used(cartouche):
    installer.install(dev_probes=True)
    installer.uninstall()
    installer.uninstall(remove=True)
    used = {call[0] for call in cartouche.calls}
    assert used <= set(installer.CARTOUCHE_COMMANDS)


def test_status_reports_cartouches_view(cartouche, private_state):
    before = installer.status()
    assert before["cartouche"] is True and before["mod_installed"] is False
    installer.install(dev_probes=True)
    (cartouche.state / "last_run.json").write_text(
        json.dumps({"mods": [{"id": "worldmap-mcp", "outcome": "started"}]})
    )
    after = installer.status()
    assert after["mod_installed"] is True and after["enabled"] is True
    assert after["mod_current"] is True and after["dev_probes"] is True
    assert after["last_run"] == "started" and after["token_present"] is True
    assert after["old_override_cfg"] is None


def test_status_notices_a_stale_mod(cartouche):
    installer.install()
    (_mod(cartouche) / installer.BRIDGE_FILE).write_text("old")
    assert installer.status()["mod_current"] is False


def test_status_notices_a_stale_manifest(cartouche):
    installer.install()
    (_mod(cartouche) / "mod.json").write_text('{"id": "worldmap-mcp", "version": "0.0.1"}')
    assert installer.status()["mod_current"] is False


def test_status_without_cartouche(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTOUCHE_STATE_DIR", str(tmp_path / "nowhere"))
    assert installer.status()["cartouche"] is False


def _old_override(cartouche, text):
    folder = cartouche.state.parent / "WD"
    folder.mkdir(exist_ok=True)
    (folder / "override.cfg").write_text(text)
    return folder / "override.cfg"


def test_install_and_status_notice_our_old_override_cfg(cartouche):
    old = _old_override(cartouche, "; written by worldmap-mcp. Delete this file\n[autoload]\n")
    result = installer.install()
    assert str(old) in result["old_override_cfg"] and "remove" in result["old_override_cfg"]
    assert str(old) in installer.status()["old_override_cfg"]
    assert old.read_text().startswith("; written by worldmap-mcp")  # never edited


def test_cartouches_own_override_cfg_is_not_flagged(cartouche):
    _old_override(cartouche, "; written by cartouche. Delete this file\n[autoload]\n")
    assert installer.install()["old_override_cfg"] is None
    assert installer.status()["old_override_cfg"] is None


def test_cli_install_and_status(cartouche, capsys):
    from worldmap_mcp import cli

    assert cli.main(["install", "--dev-probes"]) == 0
    assert "Restart Wonderdraft" in capsys.readouterr().out
    assert cli.main(["status"]) == 0
    assert json.loads(capsys.readouterr().out)["mod_installed"] is True


def test_cli_install_warns_about_an_old_override_cfg(cartouche, capsys):
    from worldmap_mcp import cli

    _old_override(cartouche, "; written by worldmap-mcp\n")
    assert cli.main(["install"]) == 0
    assert "override.cfg" in capsys.readouterr().err


def test_cli_still_takes_the_wonderdraft_folder(cartouche, tmp_path):
    # Old habit: `install "C:\\Program Files\\Wonderdraft"`; the folder is
    # accepted and ignored (Cartouche knows it).
    from worldmap_mcp import cli

    assert cli.main(["install", str(tmp_path)]) == 0


def test_bridge_source_prefers_packaged_copy(tmp_path, monkeypatch):
    packaged = tmp_path / installer.BRIDGE_FILE
    packaged.write_text("packaged")
    monkeypatch.setattr(installer, "PACKAGED_BRIDGE", packaged)
    assert installer.bridge_source() == packaged


def test_bridge_source_falls_back_to_repo(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "PACKAGED_BRIDGE", tmp_path / "missing.gd")
    assert installer.bridge_source() == installer.REPO_BRIDGE


def test_missing_bridge_source_is_an_install_error(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "PACKAGED_BRIDGE", tmp_path / "a.gd")
    monkeypatch.setattr(installer, "REPO_BRIDGE", tmp_path / "b.gd")
    with pytest.raises(installer.InstallError):
        installer.bridge_source()


def _real_cartouche():
    try:
        return installer.find_cartouche()
    except installer.InstallError:
        return None


def test_the_commands_we_call_exist_in_the_real_cartouche():
    exe = _real_cartouche()
    if exe is None:
        pytest.skip("no cartouche.exe findable")
    out = subprocess.run([str(exe), "--help"], capture_output=True, text=True, timeout=30)
    listed = {line.split()[0] for line in out.stdout.splitlines() if line.startswith("  ")}
    missing = set(installer.CARTOUCHE_COMMANDS) - listed
    assert not missing, f"cartouche --help lacks {sorted(missing)}"


def test_the_real_cartouche_validates_our_mod(tmp_path):
    exe = _real_cartouche()
    if exe is None:
        pytest.skip("no cartouche.exe findable")
    folder = installer.build_mod(tmp_path)
    out = subprocess.run(
        [str(exe), "validate", str(folder)], capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    assert "package checks passed" in out.stdout and "note:" not in out.stdout


# The skills ship in the mod too, so a Cartouche update of the mod updates them.


def _packed_skill_files():
    root = installer.skills_payload_root()
    return {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}


def test_build_mod_ships_the_skills(tmp_path):
    folder = installer.build_mod(tmp_path)
    packed = _packed_skill_files()
    assert "skill-index.json" in packed
    for rel, source in packed.items():
        assert (folder / "skills" / rel).read_bytes() == source.read_bytes(), rel


def test_status_sees_stale_skills_in_the_mod(cartouche):
    installer.install()
    assert installer.status()["mod_current"] is True
    (_mod(cartouche) / "skills" / "skill-index.json").write_text("{}", encoding="utf-8")
    assert installer.status()["mod_current"] is False


def _installed_mod(cartouche, version, index=None):
    folder = _mod(cartouche)
    (folder / "skills").mkdir(parents=True)
    (folder / "mod.json").write_text(
        json.dumps({"id": installer.MOD_ID, "version": version}), encoding="utf-8"
    )
    (folder / "skills" / "skill-index.json").write_text(
        json.dumps(index if index is not None else {"schema": 1, "skills": []}), encoding="utf-8"
    )
    return folder / "skills"


@pytest.mark.parametrize("version", ["9.0.0", __version__])
def test_skills_come_from_the_installed_mod_when_it_is_as_new(cartouche, version):
    skills = _installed_mod(cartouche, version)
    assert installer.skills_root() == skills


def test_skills_from_an_older_mod_are_not_used(cartouche):
    _installed_mod(cartouche, "0.0.1")
    assert installer.skills_root() == installer.skills_payload_root()


def test_skills_needing_a_newer_server_are_not_used(cartouche):
    _installed_mod(cartouche, "9.0.0", index={"schema": 1, "min_server": "9.0.0", "skills": []})
    assert installer.skills_root() == installer.skills_payload_root()


def test_skills_fall_back_without_a_usable_mod(cartouche):
    assert installer.skills_root() == installer.skills_payload_root()
    folder = _mod(cartouche)
    folder.mkdir(parents=True)
    (folder / "mod.json").write_text("{not json", encoding="utf-8")
    assert installer.skills_root() == installer.skills_payload_root()


def test_skills_need_the_mod_to_be_ours(cartouche):
    skills = _installed_mod(cartouche, "9.0.0")
    (skills.parent / "mod.json").write_text(
        json.dumps({"id": "someone-else", "version": "9.0.0"}), encoding="utf-8"
    )
    assert installer.skills_root() == installer.skills_payload_root()


def test_install_shortcut_under_cartouche_does_nothing(monkeypatch, capsys):
    from worldmap_mcp import cli, updates

    monkeypatch.setattr(updates, "install_channel", lambda *a, **k: "cartouche")

    def refuse(*args, **kwargs):
        raise AssertionError("the installer must not run")

    monkeypatch.setattr(installer, "install", refuse)
    assert cli.main(["install"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == (
        "Cartouche installed this program with the Worldmap MCP mod, so the bridge "
        "is already installed. Update both from Cartouche."
    )
    # The only thing it may do: write a missing token (no token, no bridge).
    assert out[1].startswith("wrote the bridge token: ")
    assert out[2:] == ["Restart Wonderdraft so the bridge reads it."]


def test_install_shortcut_under_cartouche_says_dev_probes_were_not_applied(monkeypatch, capsys):
    from worldmap_mcp import cli, updates

    monkeypatch.setattr(updates, "install_channel", lambda *a, **k: "cartouche")
    monkeypatch.setattr(installer, "install", lambda *a, **k: 1 / 0)
    assert cli.main(["install", "--dev-probes"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("Cartouche installed this program")
    assert "--dev-probes was not applied" in " ".join(lines[1:])


# The real check: the autouse fixture replaces it in every test.
WONDERDRAFT_RUNNING = installer.wonderdraft_running


@pytest.mark.parametrize(
    ("system", "args"),
    [
        ("darwin", ["pgrep", "-a", "-i", r"^wonderdraft(\.x86)?$"]),
        ("linux", ["pgrep", "-i", r"^wonderdraft(\.x86)?$"]),
    ],
)
def test_wonderdraft_running_asks_pgrep_off_windows(monkeypatch, system, args):
    # As Cartouche asks: macOS's pgrep needs -a to see its own ancestors.
    asked = []
    found = {"code": 0}

    def run(command, **kwargs):
        asked.append(command)
        return subprocess.CompletedProcess(command, found["code"], b"", b"")

    monkeypatch.setattr(installer.sys, "platform", system)
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert WONDERDRAFT_RUNNING() is True
    found["code"] = 1
    assert WONDERDRAFT_RUNNING() is False
    assert asked == [args, args]

    def missing(command, **kwargs):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(installer.subprocess, "run", missing)
    assert WONDERDRAFT_RUNNING() is False


@pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("pgrep") is None,
    reason="Linux's pgrep and process names",
)
@pytest.mark.parametrize(
    ("name", "running"),
    [("Wonderdraft.x86_64", True), ("worldmap-mcp", False), ("Wonderdrafter", False)],
)
def test_wonderdraft_running_matches_only_wonderdraft_on_linux(tmp_path, name, running):
    # A real process with that name: pgrep sees it cut to 15 characters.
    if WONDERDRAFT_RUNNING():
        pytest.skip("a Wonderdraft is running")
    program = tmp_path / name
    shutil.copy2(shutil.which("sleep"), program)
    process = subprocess.Popen([str(program), "30"])
    try:
        assert WONDERDRAFT_RUNNING() is running
    finally:
        process.kill()
        process.wait()
