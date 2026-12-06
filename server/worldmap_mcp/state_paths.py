"""Integration-owned state. Keep in step with the bridge's _state_directory."""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

STATE_DIRECTORY = "worldmap-mcp"
WINDOWS_STATE_DIRECTORY = ".worldmap-mcp"
STATE_DIR_ENV = "WORLDMAP_MCP_STATE_DIR"
TOKEN_FILE = "bridge_token"


def state_dir(*, _platform: str | None = None) -> Path:
    """Where the token, log and bridge copy live."""
    override = os.environ.get(STATE_DIR_ENV, "")
    if override and Path(override).is_absolute():
        return Path(override)
    platform = _platform if _platform is not None else sys.platform
    home = Path.home()
    if platform.startswith("win"):
        return home / WINDOWS_STATE_DIRECTORY
    if platform == "darwin":
        base = home / "Library" / "Application Support"
    else:
        value = os.environ.get("XDG_STATE_HOME", "")
        base = Path(value) if value and Path(value).is_absolute() else home / ".local" / "state"
    return base / STATE_DIRECTORY


def token_path() -> Path:
    override = os.environ.get("WORLDMAP_MCP_TOKEN_FILE")
    return Path(override) if override else state_dir() / TOKEN_FILE


def write_token(path: Path | None = None) -> Path:
    """Create a fresh 256-bit token, readable only by this user.

    The bridge cannot make secure random bytes on Godot 3.0 (no Crypto class),
    so the token is made here and the bridge only reads it. The old file is
    removed first so an open handle on it cannot see the new secret.
    """
    path = path or token_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        os.chmod(path.parent, 0o700)
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(secrets.token_hex(32) + "\n")
    return path
