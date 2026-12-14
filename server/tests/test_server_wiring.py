"""The server's tool wrapper, lifecycle start-up and the register command."""

import asyncio
import json
from pathlib import Path

import pytest
from test_bridge_client import TOKEN, FakeBridge

from worldmap_mcp import cli, client_config, server, timing
from worldmap_mcp.bridge_client import BridgeClient


@pytest.fixture
def fake(monkeypatch):
    bridge = FakeBridge()
    monkeypatch.setattr(server, "bridge", BridgeClient(port=bridge.port, token=TOKEN))
    yield bridge
    bridge.close()


def test_timing_records_the_tool_but_no_content(fake, monkeypatch, tmp_path):
    log = tmp_path / "timing.jsonl"
    monkeypatch.setenv(timing.ENV_VAR, str(log))
    asyncio.run(server.mcp.call_tool("ping", {}))
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["tool"] == "ping"
    assert rows[0]["bridge_requests"] == 1
    assert rows[0]["bridge_response_bytes"] > 0
    assert TOKEN not in log.read_text()
    assert "3.0.6" not in log.read_text()


def test_an_unwritable_timing_file_never_fails_a_tool(fake, monkeypatch, tmp_path):
    monkeypatch.setenv(timing.ENV_VAR, str(tmp_path / "missing" / "timing.jsonl"))
    assert server.ping()["pong"] is True


def test_main_starts_the_lifecycle_watchdog(monkeypatch):
    started = []
    monkeypatch.setattr(server.lifecycle, "start", lambda: started.append("lifecycle"))
    monkeypatch.setattr(server.handshake, "install", lambda: started.append("handshake"))
    monkeypatch.setattr(server.mcp, "run", lambda: started.append("run"))
    server.main()
    assert started == ["handshake", "lifecycle", "run"]


def test_cli_register_claude_code(monkeypatch, tmp_path, capsys):
    seen = {}

    def fake_register(client, executable):
        seen["args"] = (client, executable)
        return client_config.ClientRegistrationResult(registered=True, manual_command=None)

    monkeypatch.setattr(client_config, "register_client", fake_register)
    launcher = tmp_path / "worldmap-mcp.exe"
    assert cli.main(["register", "claude-code", "--executable", str(launcher)]) == 0
    assert seen["args"] == ("claude-code", launcher.resolve())
    assert "registered" in capsys.readouterr().out


def test_cli_register_prints_manual_command_when_client_missing(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(
        client_config,
        "register_client",
        lambda client, executable: client_config.ClientRegistrationResult(
            registered=False, manual_command=["claude", "mcp", "add", "worldmap"]
        ),
    )
    assert cli.main(["register", "claude-code", "--executable", str(tmp_path / "x")]) == 1
    assert "claude mcp add worldmap" in capsys.readouterr().out


def test_registration_uses_the_wonderdraft_name(tmp_path):
    argv = client_config.registration_argv("claude-code", Path(tmp_path / "w.exe"))
    assert argv[:6] == ["claude", "mcp", "add", "--scope", "user", "worldmap"]


def _registered(client, executable):
    return client_config.ClientRegistrationResult(registered=True, manual_command=None)


def test_connect_writes_a_missing_bridge_token(monkeypatch, tmp_path, capsys):
    # Installed from Cartouche, nothing else writes the token; the bridge stays off without it.
    monkeypatch.setattr(client_config, "register_client", _registered)
    token = tmp_path / "bridge_token"
    assert cli.main(["register", "claude-code", "--executable", str(tmp_path / "x")]) == 0
    value = token.read_text(encoding="utf-8").strip()
    assert len(value) == 64 and all(c in "0123456789abcdef" for c in value)
    out = capsys.readouterr().out
    assert f"wrote the bridge token: {token}" in out
    assert "Restart Wonderdraft" in out


def test_connect_keeps_an_existing_bridge_token(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(client_config, "register_client", _registered)
    token = tmp_path / "bridge_token"
    token.write_text("a" * 64 + "\n", encoding="utf-8")
    assert cli.main(["register", "claude-code", "--executable", str(tmp_path / "x")]) == 0
    assert token.read_text(encoding="utf-8") == "a" * 64 + "\n"
    assert "bridge token" not in capsys.readouterr().out


def test_connect_by_hand_still_writes_the_token(monkeypatch, tmp_path):
    monkeypatch.setattr(
        client_config,
        "register_client",
        lambda client, executable: client_config.ClientRegistrationResult(
            registered=False, manual_command=["claude", "mcp", "add", "worldmap"]
        ),
    )
    assert cli.main(["register", "claude-code", "--executable", str(tmp_path / "x")]) == 1
    assert (tmp_path / "bridge_token").is_file()


def test_declined_connect_writes_no_token(monkeypatch, tmp_path):
    monkeypatch.setattr(
        client_config,
        "register_client",
        lambda client, executable: client_config.ClientRegistrationResult(
            registered=False, manual_command=None, declined=True
        ),
    )
    assert cli.main(["register", "claude-code", "--executable", str(tmp_path / "x")]) == 1
    assert not (tmp_path / "bridge_token").exists()


def test_install_from_cartouche_writes_a_missing_token(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli.updates, "install_channel", lambda: "cartouche")
    assert cli.main(["install"]) == 0
    assert (tmp_path / "bridge_token").is_file()
    assert "already installed" in capsys.readouterr().out
