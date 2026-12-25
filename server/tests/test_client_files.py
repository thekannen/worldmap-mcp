"""Writing another app's MCP config file: ask, back up, change only our entry."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from worldmap_mcp import cli, client_config, client_files

ENTRY = {"command": "C:\\Programs\\worldmap-mcp.exe", "args": []}


def _backups(path: Path) -> list[Path]:
    return sorted(p for p in path.parent.iterdir() if p.name.startswith(path.name + "."))


def test_add_server_creates_a_missing_file(tmp_path):
    path = tmp_path / "sub" / "mcp.json"
    assert client_files.add_server(path, "mcpServers", "worldmap", ENTRY) is None
    assert json.loads(path.read_text(encoding="utf-8")) == {"mcpServers": {"worldmap": ENTRY}}
    assert [p.name for p in path.parent.iterdir()] == ["mcp.json"]


def test_add_server_keeps_other_entries(tmp_path):
    path = tmp_path / "mcp.json"
    path.write_text(
        json.dumps({"theme": "dark", "mcpServers": {"other": {"command": "x", "args": ["1"]}}}),
        encoding="utf-8",
    )
    client_files.add_server(path, "mcpServers", "worldmap", ENTRY)
    found = json.loads(path.read_text(encoding="utf-8"))
    assert found["theme"] == "dark"
    assert found["mcpServers"]["other"] == {"command": "x", "args": ["1"]}
    assert found["mcpServers"]["worldmap"] == ENTRY


def test_add_server_backs_up_first(tmp_path):
    path = tmp_path / "mcp.json"
    original = '{"mcpServers": {}}\n'
    path.write_text(original, encoding="utf-8")
    backup = client_files.add_server(path, "mcpServers", "worldmap", ENTRY)
    assert backup is not None and backup.parent == path.parent
    assert backup.read_text(encoding="utf-8") == original
    assert _backups(path) == [backup]
    again = client_files.add_server(path, "mcpServers", "worldmap", ENTRY)
    assert again != backup and again.exists() and backup.exists()


def test_add_server_refuses_malformed_json(tmp_path):
    for text in (
        "{not json",
        "",
        "[1, 2]",
        '{"mcpServers": []}',
        '{\n // note\n "mcpServers": {}}',
    ):
        path = tmp_path / "mcp.json"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(client_files.ClientFileError):
            client_files.add_server(path, "mcpServers", "worldmap", ENTRY)
        assert path.read_text(encoding="utf-8") == text
        assert _backups(path) == []
        assert [p.name for p in tmp_path.iterdir()] == ["mcp.json"]
        path.unlink()


def test_add_server_replaces_only_its_own_entry(tmp_path):
    path = tmp_path / "mcp.json"
    path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "worldmap": {"command": "old", "args": ["a"]},
                    "b": {"command": "b"},
                }
            }
        ),
        encoding="utf-8",
    )
    client_files.add_server(path, "mcpServers", "worldmap", ENTRY)
    servers = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers == {"worldmap": ENTRY, "b": {"command": "b"}}


def _fake_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    appdata = home / "AppData" / "Roaming"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setattr(client_config.sys, "platform", "win32")
    return home, appdata


def _launcher(tmp_path):
    launcher = tmp_path / "worldmap-mcp.exe"
    launcher.write_bytes(b"")
    return launcher.resolve()


def test_register_asks_before_writing(monkeypatch, tmp_path):
    _, appdata = _fake_home(monkeypatch, tmp_path)
    target = appdata / "Claude" / "claude_desktop_config.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"mcpServers": {}}', encoding="utf-8")
    before = target.read_bytes()
    launcher = _launcher(tmp_path)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    asked = []

    def answer(prompt=""):
        asked.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", answer)
    code = cli.main(["register", "claude-desktop", "--executable", str(launcher)])
    assert code == 1
    assert target.read_bytes() == before
    assert asked == [f"Change {target}? [y/N] "]
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert cli.main(["register", "claude-desktop", "--executable", str(launcher)]) == 0
    entry = json.loads(target.read_text(encoding="utf-8"))["mcpServers"]["worldmap"]
    assert entry == {"command": str(launcher), "args": []}


@pytest.mark.parametrize("chosen", [None, "relative/folder", "absolute"])
def test_register_claude_desktop_on_linux(monkeypatch, tmp_path, chosen):
    home, _ = _fake_home(monkeypatch, tmp_path)
    monkeypatch.setattr(client_config.sys, "platform", "linux")
    folder = home / ".config"
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    if chosen == "absolute":
        folder = tmp_path / "xdg"
        monkeypatch.setenv("XDG_CONFIG_HOME", str(folder))
    elif chosen:
        monkeypatch.setenv("XDG_CONFIG_HOME", chosen)
    launcher = _launcher(tmp_path)
    assert cli.main(["register", "claude-desktop", "--yes", "--executable", str(launcher)]) == 0
    target = folder / "Claude" / "claude_desktop_config.json"
    entry = json.loads(target.read_text(encoding="utf-8"))["mcpServers"]["worldmap"]
    assert entry == {"command": str(launcher), "args": []}
    assert client_config.claude_registry_paths()["Claude Desktop (chat)"] == target


def test_register_without_a_terminal_counts_as_no(monkeypatch, tmp_path, capsys):
    home, _ = _fake_home(monkeypatch, tmp_path)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert cli.main(["register", "cursor", "--executable", str(_launcher(tmp_path))]) == 1
    assert not (home / ".cursor").exists()
    assert "--yes" in capsys.readouterr().out


def test_register_yes_writes_cursor_with_type_and_a_backup(monkeypatch, tmp_path):
    home, _ = _fake_home(monkeypatch, tmp_path)
    target = home / ".cursor" / "mcp.json"
    target.parent.mkdir(parents=True)
    target.write_text("{}", encoding="utf-8")
    launcher = _launcher(tmp_path)
    assert cli.main(["register", "cursor", "--yes", "--executable", str(launcher)]) == 0
    entry = json.loads(target.read_text(encoding="utf-8"))["mcpServers"]["worldmap"]
    assert entry == {"type": "stdio", "command": str(launcher), "args": []}
    assert len(_backups(target)) == 1


def test_register_refuses_a_malformed_app_file(monkeypatch, tmp_path):
    _, appdata = _fake_home(monkeypatch, tmp_path)
    target = appdata / "Claude" / "claude_desktop_config.json"
    target.parent.mkdir(parents=True)
    target.write_text("{oops", encoding="utf-8")
    code = cli.main(
        ["register", "claude-desktop", "--yes", "--executable", str(_launcher(tmp_path))]
    )
    assert code == 1 and target.read_text(encoding="utf-8") == "{oops"


def test_registration_argv_for_vscode(tmp_path):
    launcher = _launcher(tmp_path)
    argv = client_config.registration_argv("vscode", launcher)
    assert argv[:2] == ["code", "--add-mcp"] and len(argv) == 3
    assert json.loads(argv[2]) == {
        "name": "worldmap",
        "type": "stdio",
        "command": str(launcher),
        "args": [],
    }


def test_vscode_without_code_on_path_names_the_command(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(client_config.shutil, "which", lambda _: None)
    assert cli.main(["register", "vscode", "--executable", str(_launcher(tmp_path))]) == 1
    assert "code" in capsys.readouterr().err


def test_shortcuts_include_the_new_apps(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools"))
    import release

    for name, arguments in (
        ("Connect Claude Desktop", "register claude-desktop"),
        ("Connect Cursor", "register cursor"),
        ("Connect VS Code", "register vscode"),
    ):
        assert release.SHORTCUTS[name] == arguments
    assert not any("--yes" in v for v in release.SHORTCUTS.values())


def test_a_failed_replace_leaves_the_file_and_no_temp(monkeypatch, tmp_path, capsys):
    _, appdata = _fake_home(monkeypatch, tmp_path)
    target = appdata / "Claude" / "claude_desktop_config.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"mcpServers": {}}', encoding="utf-8")
    before = target.read_bytes()

    def deny(*_):
        raise PermissionError("denied")

    monkeypatch.setattr(client_files.os, "replace", deny)
    code = cli.main(
        ["register", "claude-desktop", "--yes", "--executable", str(_launcher(tmp_path))]
    )
    out = capsys.readouterr()
    assert code == 1 and target.read_bytes() == before
    assert "left unchanged" in out.err and "denied" in out.err and ".bak" in out.err
    assert not [p for p in target.parent.iterdir() if p.name.endswith(".tmp")]


def test_a_missing_file_is_not_called_backed_up(monkeypatch, tmp_path, capsys):
    _fake_home(monkeypatch, tmp_path)
    cli.main(["register", "cursor", "--yes", "--executable", str(_launcher(tmp_path))])
    assert "backed up first" not in capsys.readouterr().out


def test_the_original_file_mode_is_kept(monkeypatch, tmp_path):
    path = tmp_path / "mcp.json"
    path.write_text("{}", encoding="utf-8")
    copied = []
    real = client_files.shutil.copymode
    monkeypatch.setattr(
        client_files.shutil, "copymode", lambda a, b: (copied.append(a), real(a, b))
    )
    client_files.add_server(path, "mcpServers", "worldmap", ENTRY)
    assert copied == [path]


def _cmd_runner(monkeypatch, shim):
    calls = []
    monkeypatch.setattr(client_config.shutil, "which", lambda _: shim)

    def runner(argv, **_):
        calls.append(argv)
        return SimpleNamespace(returncode=0)

    return calls, runner


@pytest.mark.parametrize("client", ["vscode", "claude-code", "codex"])
@pytest.mark.parametrize("bad", ["&", "^", "%", "|", "<", ">"])
def test_a_cmd_shim_is_not_run_with_shell_characters(monkeypatch, tmp_path, client, bad):
    calls, runner = _cmd_runner(monkeypatch, "C:/bin/code.CMD")
    launcher = tmp_path / f"a{bad}b.exe"
    result = client_config.register_client(client, launcher, runner)
    assert calls == [] and not result.registered
    assert result.refused_reason and bad in result.refused_reason
    assert result.client_cli_available


def test_a_cmd_shim_runs_with_a_safe_path(monkeypatch, tmp_path):
    calls, runner = _cmd_runner(monkeypatch, "C:/bin/code.cmd")
    result = client_config.register_client(
        "vscode", tmp_path / "Program Files (x86)" / "a!b.exe", runner
    )
    assert result.registered and len(calls) == 1 and calls[0][0].endswith("code.cmd")


def test_an_exe_launcher_runs_with_shell_characters(monkeypatch, tmp_path):
    calls, runner = _cmd_runner(monkeypatch, "C:/bin/code.exe")
    result = client_config.register_client("vscode", tmp_path / "a&b.exe", runner)
    assert result.registered and len(calls) == 1


def test_cli_prints_the_manual_route_for_a_refused_shim(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(client_config.shutil, "which", lambda _: "C:/bin/code.cmd")
    exe = tmp_path / "a&b.exe"
    assert cli.main(["register", "vscode", "--executable", str(exe)]) == 1
    assert "MCP: Add Server" in capsys.readouterr().err
    assert cli.main(["register", "codex", "--executable", str(exe)]) == 1
    seen = capsys.readouterr()
    text = seen.out + seen.err
    assert f"Name: {client_config.SERVER_NAME}" in text
    assert f"Command: {exe.resolve()}" in text
    # Nothing to paste into a terminal: a cmd shim would misread it.
    assert "codex mcp add" not in text and "terminal" not in text


def test_the_fallback_after_code_add_mcp_fails_names_the_app_route(monkeypatch, tmp_path, capsys):
    exe = tmp_path / "worldmap-mcp.exe"
    argv = ["code", "--add-mcp", '{"name": "worldmap", "command": "x"}']
    monkeypatch.setattr(
        client_config,
        "register_client",
        lambda client, executable: client_config.ClientRegistrationResult(
            registered=False, manual_command=argv, client_cli_available=True
        ),
    )
    assert cli.main(["register", "vscode", "--executable", str(exe)]) == 1
    seen = capsys.readouterr()
    text = seen.out + seen.err
    assert "MCP: Add Server" in text
    assert f"Name: {client_config.SERVER_NAME}" in text and f"Command: {exe.resolve()}" in text
    assert "--add-mcp" not in text and '"name"' not in text


def _msix_config(monkeypatch, tmp_path):
    local = tmp_path / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    target = (
        local
        / "Packages"
        / "Claude_pzs8sxrjxfjjc"
        / "LocalCache"
        / "Roaming"
        / "Claude"
        / "claude_desktop_config.json"
    )
    target.parent.mkdir(parents=True)
    target.write_text("{}", encoding="utf-8")
    return target


def test_a_claude_desktop_msix_config_is_named_in_a_warning(monkeypatch, tmp_path, capsys):
    _, appdata = _fake_home(monkeypatch, tmp_path)
    msix = _msix_config(monkeypatch, tmp_path)
    launcher = _launcher(tmp_path)
    assert cli.main(["register", "claude-desktop", "--yes", "--executable", str(launcher)]) == 0
    err = capsys.readouterr().err
    assert str(msix) in err and "Claude Desktop may read this file instead" in err
    # The documented %APPDATA% file is still the one written; the other is not.
    assert (appdata / "Claude" / "claude_desktop_config.json").exists()
    assert msix.read_text(encoding="utf-8") == "{}"


def test_no_msix_warning_without_that_file(monkeypatch, tmp_path, capsys):
    _fake_home(monkeypatch, tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    launcher = _launcher(tmp_path)
    assert cli.main(["register", "claude-desktop", "--yes", "--executable", str(launcher)]) == 0
    assert "may read this file instead" not in capsys.readouterr().err


def test_an_installed_desktop_extension_is_warned_about(monkeypatch, tmp_path, capsys):
    _, appdata = _fake_home(monkeypatch, tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    app = appdata / "Claude"
    app.mkdir(parents=True)
    (app / "extensions-installations.json").write_text(
        json.dumps({"extensions": {"x": {"version": "0.2.0", "manifest": {"name": "worldmap"}}}}),
        encoding="utf-8",
    )
    launcher = _launcher(tmp_path)
    assert cli.main(["register", "claude-desktop", "--yes", "--executable", str(launcher)]) == 0
    err = capsys.readouterr().err
    assert "desktop extension" in err and "two Worldmap MCP servers" in err
    assert "remove one" in err
