import hashlib
import hmac
from pathlib import Path

import pytest

from worldmap_mcp import bridge_client, state_paths
from worldmap_mcp.bridge_client import BridgeClient, BridgeUnavailableError


@pytest.fixture(autouse=True)
def no_override(monkeypatch):
    monkeypatch.delenv("WORLDMAP_MCP_STATE_DIR", raising=False)
    monkeypatch.delenv("WORLDMAP_MCP_TOKEN_FILE", raising=False)


def test_windows_state_dir_is_in_profile():
    assert state_paths.state_dir(_platform="win32") == Path.home() / ".worldmap-mcp"


def test_state_dir_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("WORLDMAP_MCP_STATE_DIR", str(tmp_path))
    for platform in ("win32", "darwin", "linux"):
        assert state_paths.state_dir(_platform=platform) == tmp_path


def test_relative_override_ignored(monkeypatch):
    monkeypatch.setenv("WORLDMAP_MCP_STATE_DIR", "relative/dir")
    assert state_paths.state_dir(_platform="win32") == Path.home() / ".worldmap-mcp"


def test_missing_token_message_names_path(tmp_path, monkeypatch):
    monkeypatch.setenv("WORLDMAP_MCP_STATE_DIR", str(tmp_path))
    with pytest.raises(BridgeUnavailableError) as info:
        BridgeClient().token()
    message = str(info.value)
    assert str(tmp_path / "bridge_token") in message
    assert "WORLDMAP_MCP_STATE_DIR" in message


def test_proofs_use_protocol_2_domain():
    token, c, s = "ab" * 32, "0" * 32, "f" * 32
    expected = hmac.new(
        token.encode(), f"wd-mcp/2|server|{c}|{s}".encode(), hashlib.sha256
    ).hexdigest()
    assert bridge_client.PROTOCOL_VERSION == 2
    assert bridge_client.hello_proof(token, c, s) == expected
