"""The update notice: a daily check of the latest published release."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta

import pytest

from worldmap_mcp import server, updates

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("WORLDMAP_MCP_STATE_DIR", str(tmp_path))
    monkeypatch.delenv(updates.OPT_OUT, raising=False)
    return tmp_path


def test_parse_takes_plain_and_v_versions_only():
    assert updates.parse("0.2.0") == (0, 2, 0)
    assert updates.parse("v1.10.3") == (1, 10, 3)
    assert updates.parse("1.2") is None
    assert updates.parse("1.2.3-beta") is None


def test_no_notice_when_current_newer_or_unknown():
    assert updates.notice("0.2.0", "0.2.0", "uv-tool") is None
    assert updates.notice("0.3.0", "0.2.0", "uv-tool") is None
    assert updates.notice("0.2.0", None, "uv-tool") is None
    assert updates.notice("0.2.0", "garbage", "uv-tool") is None


def test_notice_for_a_uv_tool_says_how_to_upgrade_and_update_the_mod():
    found = updates.notice("0.2.0", "0.2.1", "uv-tool")
    assert found["installed"] == "0.2.0" and found["latest"] == "0.2.1"
    assert found["url"] == updates.RELEASES_URL
    message = found["message"]
    assert "0.2.1 is available (this is 0.2.0)" in message
    assert "uv tool upgrade worldmap-mcp" in message
    assert "worldmap-mcp install" in message


def test_notice_for_uvx_asks_for_the_latest_tag():
    assert "uvx worldmap-mcp@latest" in updates.notice("0.2.0", "0.2.1", "uvx")["message"]


def test_notice_for_the_desktop_extension_points_to_the_mcpb():
    message = updates.notice("0.2.0", "0.2.1", "claude-desktop-extension")["message"]
    assert "worldmap-mcp-0.2.1.mcpb" in message and updates.RELEASES_URL in message


@pytest.mark.parametrize("platform", ["windows-x64", "macos-arm64"])
def test_notice_for_the_program_links_this_computers_zip(monkeypatch, platform):
    monkeypatch.setattr(updates, "companion_platform", lambda: platform)
    found = updates.notice("0.2.0", "0.2.1", "download")
    zip_url = (
        f"{updates.PROJECT_URL}/releases/download/v0.2.1/"
        f"worldmap-mcp-companion-0.2.1-{platform}.zip"
    )
    assert zip_url in found["message"]
    assert "the program for this computer" in found["message"]
    assert found["downloads"]["checksums"].endswith("/v0.2.1/SHA256SUMS")


def test_companion_platform_names_cartouches_builds():
    assert updates.companion_platform("win32", "AMD64") == "windows-x64"
    assert updates.companion_platform("darwin", "arm64") == "macos-arm64"
    assert updates.companion_platform("darwin", "x86_64") == "macos-x64"
    assert updates.companion_platform("linux", "x86_64") == "linux-x64"


def test_latest_asks_github_at_most_once_a_day(state):
    asked = []

    def fetch():
        asked.append(1)
        return "0.2.1"

    assert updates.latest(NOW, fetch=fetch) == "0.2.1"
    assert updates.latest(NOW + timedelta(hours=23), fetch=fetch) == "0.2.1"
    assert len(asked) == 1
    assert updates.latest(NOW + timedelta(hours=25), fetch=fetch) == "0.2.1"
    assert len(asked) == 2
    cached = json.loads(updates.cache_path().read_text(encoding="utf-8"))
    assert cached["latest"] == "0.2.1"
    assert updates.cache_path().is_relative_to(state)


def test_a_failed_check_is_silent_and_not_cached():
    assert updates.latest(NOW, fetch=lambda: None) is None
    assert not updates.cache_path().exists()


def test_fetch_latest_never_raises(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(updates.urllib.request, "urlopen", boom)
    assert updates.fetch_latest() is None


def test_the_environment_variable_turns_it_off(monkeypatch):
    monkeypatch.setenv(updates.OPT_OUT, "0")
    assert updates.enabled() is False
    monkeypatch.setattr(updates, "_result", {"message": "x"})
    assert updates.available() is None
    monkeypatch.setenv(updates.OPT_OUT, "1")
    assert updates.enabled() is True


def test_install_channel_from_where_it_runs(tmp_path):
    site = tmp_path / "Lib" / "site-packages" / "worldmap_mcp" / "updates.py"
    ext = tmp_path / "Claude" / "Claude Extensions" / "x" / "python.exe"
    assert updates.install_channel(str(ext), package=site) == "claude-desktop-extension"
    (tmp_path / "uv-receipt.toml").write_text("")
    assert updates.install_channel("python", package=site, prefix=tmp_path) == "uv-tool"
    (tmp_path / "uv-receipt.toml").unlink()
    (tmp_path / "pipx_metadata.json").write_text("")
    assert updates.install_channel("python", package=site, prefix=tmp_path) == "pipx"
    (tmp_path / "pipx_metadata.json").unlink()
    uvx = tmp_path / "uv" / "cache" / "archive-v0" / "abc"
    assert updates.install_channel("python", package=site, prefix=uvx) == "uvx"
    assert updates.install_channel("python", package=site, prefix=tmp_path) == "pip"
    source = tmp_path / "repo" / "server" / "worldmap_mcp" / "updates.py"
    assert updates.install_channel("python", package=source, prefix=tmp_path) == "download"


def test_ping_and_get_status_carry_the_notice(monkeypatch):
    found = {"installed": "0.2.0", "latest": "0.2.1", "message": "newer", "url": "u"}
    monkeypatch.setattr(updates, "available", lambda: found)
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **p: {"ok": True})
    monkeypatch.setattr(server, "_probe", lambda cmd, **p: {"map_open": True})
    assert server.ping()["update_available"] == found
    assert server.get_status()["update_available"] == found


def test_ping_and_get_status_say_nothing_when_current(monkeypatch):
    monkeypatch.setattr(updates, "available", lambda: None)
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **p: {"ok": True})
    monkeypatch.setattr(server, "_probe", lambda cmd, **p: {"map_open": True})
    assert "update_available" not in server.ping()
    assert "update_available" not in server.get_status()


def test_the_instructions_ask_to_pass_the_notice_on():
    assert "update_available" in server.INSTRUCTIONS


def test_install_channel_detects_cartouche(tmp_path, monkeypatch):
    root = tmp_path / "companions"
    exe = root / "worldmap-mcp" / "worldmap-mcp.exe"
    exe.parent.mkdir(parents=True)
    monkeypatch.setenv("CARTOUCHE_COMPANION_DIR", str(root))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert updates.install_channel(str(exe)) == "cartouche"
    # Only the frozen program counts, and only inside the root.
    other = tmp_path / "Downloads" / "worldmap-mcp.exe"
    assert updates.install_channel(str(other)) == "download"
    monkeypatch.delattr(sys, "frozen")
    site = tmp_path / "Lib" / "site-packages" / "worldmap_mcp" / "updates.py"
    assert updates.install_channel(str(exe), package=site, prefix=tmp_path) == "pip"


def _default_root_env(tmp_path, monkeypatch):
    """Cartouche's default companion folder for this computer, under tmp_path."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    if sys.platform.startswith("win"):
        return tmp_path / "local" / "Cartouche" / "companions", "LOCALAPPDATA"
    return tmp_path / "home" / ".local" / "share" / "cartouche" / "companions", "HOME"


def test_cartouche_root_ignores_a_relative_or_empty_override(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    root, base = _default_root_env(tmp_path, monkeypatch)
    exe = root / "m" / "worldmap-mcp"
    for value in ("", "companions"):
        monkeypatch.setenv("CARTOUCHE_COMPANION_DIR", value)
        assert updates.install_channel(str(exe)) == "cartouche"
    monkeypatch.delenv("CARTOUCHE_COMPANION_DIR")
    assert updates.install_channel(str(exe)) == "cartouche"
    monkeypatch.delenv(base)
    assert updates.install_channel(str(exe)) == "download"


def test_cartouche_root_is_cartouches_choice_per_system(tmp_path, monkeypatch):
    # Cartouche's companion_root: LOCALAPPDATA on Windows; XDG_DATA_HOME, else
    # ~/.local/share, on macOS and Linux; never a relative path.
    monkeypatch.delenv("CARTOUCHE_COMPANION_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    windows = tmp_path / "local" / "Cartouche" / "companions"
    assert updates.cartouche_root("win32") == windows
    for system in ("darwin", "linux"):
        assert updates.cartouche_root(system) == tmp_path / "data" / "cartouche" / "companions"
    monkeypatch.setenv("XDG_DATA_HOME", "relative")
    home = tmp_path / "home" / ".local" / "share" / "cartouche" / "companions"
    assert updates.cartouche_root("darwin") == home
    monkeypatch.delenv("HOME")
    assert updates.cartouche_root("darwin") is None
    monkeypatch.setenv("CARTOUCHE_COMPANION_DIR", str(tmp_path / "chosen"))
    assert updates.cartouche_root("darwin") == tmp_path / "chosen"


def test_notice_for_cartouche_points_to_cartouche():
    found = updates.notice("0.2.0", "0.2.1", "cartouche")
    assert found["message"] == (
        "Worldmap MCP 0.2.1 is available (this is 0.2.0). Quit your AI app, then update "
        "the Worldmap MCP mod in Cartouche and accept its offer to install the new "
        "program. If Cartouche says the program is waiting for the list's check, it "
        "will offer it later. Then restart Wonderdraft and your AI app."
    )
    assert "downloads" not in found


def _cartouche_env(tmp_path, monkeypatch):
    root = tmp_path / "companions"
    root.mkdir()
    monkeypatch.setenv("CARTOUCHE_COMPANION_DIR", str(root))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    return root


def test_cartouche_is_not_a_sibling_prefix_of_the_root(tmp_path, monkeypatch):
    _cartouche_env(tmp_path, monkeypatch)
    sibling = tmp_path / "companions-old" / "worldmap-mcp" / "worldmap-mcp.exe"
    assert updates.install_channel(str(sibling)) == "download"


def test_cartouche_is_not_fooled_by_a_traversal(tmp_path, monkeypatch):
    root = _cartouche_env(tmp_path, monkeypatch)
    escaped = root / ".." / "elsewhere" / "worldmap-mcp.exe"
    assert updates.install_channel(str(escaped)) == "download"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows paths ignore case")
def test_cartouche_compares_paths_without_case(tmp_path, monkeypatch):
    root = _cartouche_env(tmp_path, monkeypatch)
    monkeypatch.setenv("CARTOUCHE_COMPANION_DIR", str(root).upper())
    exe = root / "worldmap-mcp" / "worldmap-mcp.exe"
    assert updates.install_channel(str(exe)) == "cartouche"


@pytest.mark.parametrize(
    ("channel", "step"),
    [
        ("claude-desktop-extension", "worldmap-mcp-0.6.0.mcpb"),
        ("cartouche", "reopen Cartouche"),
        ("uv-tool", "uv tool upgrade worldmap-mcp"),
        ("uvx", "worldmap-mcp@latest"),
        ("pipx", "pipx upgrade"),
        ("pip", "pip install --upgrade"),
        ("download", "replace the old program folder"),
    ],
)
def test_an_older_server_is_told_to_update_itself(channel, step):
    text = updates.mismatch("0.5.0", "0.6.0", channel)
    assert step in text and "(0.5.0) is older than the mod" in text
    assert "Do not run `worldmap-mcp install`" in text


def test_an_older_mod_is_updated_the_way_the_server_came():
    for channel in ("claude-desktop-extension", "cartouche"):
        text = updates.mismatch("0.6.0", "0.5.0", channel)
        assert "mod in Cartouche" in text and "install`" not in text
    assert "worldmap-mcp install" in updates.mismatch("0.6.0", "0.5.0", "uv-tool")


def test_no_mismatch_for_the_same_or_an_unknown_version():
    for other in ("0.5.0", None, "", "nonsense", 5):
        assert updates.mismatch("0.5.0", other) is None
