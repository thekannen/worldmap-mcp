"""Connect this server to AI apps: through an app's own CLI where it has one,
and by writing its config file (client_files.py) where it does not.

None of the Claude Desktop, Cursor or VS Code routes has been tried in the
app itself: they follow the documentation only."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import client_files


@dataclass(frozen=True)
class ClientRegistrationResult:
    """The outcome of an optional, user-scoped client setup command."""

    registered: bool
    manual_command: list[str] | None
    client_cli_available: bool = False
    # The command of a Claude Code user entry that already holds this name,
    # which `claude mcp add` refuses to replace.
    existing_command: str | None = None
    # For apps connected by editing a config file.
    changed_file: Path | None = None
    backup: Path | None = None
    declined: bool = False
    # Why a CLI was not run (it would have gone through cmd.exe).
    refused_reason: str | None = None


def registration_argv(client: str, executable: Path) -> list[str]:
    """Return the supported user-scoped registration command for a client."""
    validate_launcher(executable)
    command = str(executable)
    if client == "claude-code":
        return ["claude", "mcp", "add", "--scope", "user", "worldmap", "--", command]
    if client == "codex":
        return ["codex", "mcp", "add", "worldmap", "--", command]
    if client == "vscode":
        entry = {"name": SERVER_NAME, "type": "stdio", "command": command, "args": []}
        return ["code", "--add-mcp", json.dumps(entry)]
    raise ValueError(f"Unsupported MCP client: {client}")


FILE_CLIENTS = ("claude-desktop", "cursor")
CLIENTS = ("claude-code", "codex", "claude-desktop", "cursor", "vscode")


def client_file_target(client: str, executable: Path) -> tuple[Path, str, dict[str, Any]]:
    """The config file, its servers key and our entry, for an app with no CLI."""
    validate_launcher(executable)
    command = str(executable)
    if not executable.is_absolute():
        raise ValueError(f"The launcher must be an absolute path: {command}")
    if client == "claude-desktop":
        app_dir = _claude_app_dir()
        if app_dir is None:
            raise ValueError("Claude Desktop's config file is only handled on Windows and macOS.")
        return (
            app_dir / "claude_desktop_config.json",
            "mcpServers",
            {"command": command, "args": []},
        )
    if client == "cursor":
        entry = {"type": "stdio", "command": command, "args": []}
        return Path.home() / ".cursor" / "mcp.json", "mcpServers", entry
    raise ValueError(f"Unsupported MCP client: {client}")


def validate_launcher(executable: Path) -> None:
    """Refuse uv cache launchers that can disappear on cache cleanup."""
    candidates = (executable.absolute(), executable.resolve())
    cache = os.environ.get("UV_CACHE_DIR")
    for candidate in candidates:
        if any(
            re.fullmatch(r"(?:archive|tools)-v\d+", part.lower()) for part in candidate.parts
        ) or (cache and candidate.is_relative_to(Path(cache).expanduser().resolve())):
            raise ValueError(
                "Cannot register a disposable uv cache launcher. Use uv tool install "
                "worldmap-mcp, then run its persistent worldmap-mcp launcher; "
                "or supply --server-executable with a durable launcher."
            )


def register_client(
    client: str,
    executable: Path,
    runner: Callable[..., Any] = subprocess.run,
    confirm: Callable[[Path], bool] | None = None,
) -> ClientRegistrationResult:
    """Register a local stdio server through the client's CLI or its config file.

    A config file is changed only if `confirm(path)` says yes; with no
    `confirm` the answer is no.
    """
    if client == "none":
        return ClientRegistrationResult(registered=False, manual_command=None)
    if client in FILE_CLIENTS:
        path, key, entry = client_file_target(client, executable)
        if confirm is None or not confirm(path):
            return ClientRegistrationResult(registered=False, manual_command=None, declined=True)
        backup = client_files.add_server(path, key, SERVER_NAME, entry)
        return ClientRegistrationResult(
            registered=True, manual_command=None, changed_file=path, backup=backup
        )

    command = registration_argv(client, executable)
    if client == "claude-code" and _claude_launcher_matches(executable):
        return ClientRegistrationResult(registered=True, manual_command=None)
    launcher = shutil.which(command[0])
    if launcher is None:
        return ClientRegistrationResult(
            registered=False, manual_command=command, client_cli_available=False
        )

    invocation = command.copy()
    invocation[0] = launcher
    risky = _shell_risk(launcher, invocation)
    if risky:
        return ClientRegistrationResult(
            registered=False,
            manual_command=command if client != "vscode" else None,
            client_cli_available=True,
            refused_reason=risky,
        )

    try:
        completed = runner(
            invocation,
            capture_output=True,
            check=False,
            shell=False,
            text=True,
        )
    except OSError:
        return ClientRegistrationResult(
            registered=False, manual_command=command, client_cli_available=False
        )
    if completed.returncode == 0:
        return ClientRegistrationResult(
            registered=True, manual_command=None, client_cli_available=True
        )
    return ClientRegistrationResult(
        registered=False,
        manual_command=command,
        client_cli_available=True,
        existing_command=_claude_registered_command() if client == "claude-code" else None,
    )


_CMD_SPECIALS = "&|<>^%"


def _shell_risk(launcher: str, argv: list[str]) -> str | None:
    """A .cmd or .bat launcher runs through cmd.exe even without a shell, which
    would reinterpret these characters in the arguments."""
    if not launcher.lower().endswith((".cmd", ".bat")):
        return None
    for arg in argv:
        found = [ch for ch in _CMD_SPECIALS if ch in arg]
        if found:
            return (
                f"{launcher} runs through cmd.exe, which would misread "
                f"{' '.join(found)} in the command, so it was not run"
            )
    return None


def _claude_user_entry() -> Any:
    config = json.loads(
        claude_registry_paths()["Claude Code (user scope)"].read_text(encoding="utf-8")
    )
    return config["mcpServers"]["worldmap"]


def _claude_registered_command() -> str | None:
    """The command an existing Claude Code user entry runs, if there is one."""
    try:
        command = _claude_user_entry().get("command")
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return command if isinstance(command, str) and command else None


def _claude_launcher_matches(executable: Path) -> bool:
    """A repeated setup need not remove an already-correct user entry."""
    try:
        entry = _claude_user_entry()
        return (
            entry.get("type", "stdio") == "stdio"
            and entry.get("args", []) == []
            and isinstance(entry.get("command"), str)
            and Path(entry["command"]).is_absolute()
            and Path(entry["command"]) == executable.absolute()
        )
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError):
        return False


def claude_registry_paths() -> dict[str, Path]:
    """Name each Claude user registry separately; Code is not Desktop chat."""
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    code = Path(config_dir) / ".claude.json" if config_dir else Path.home() / ".claude.json"
    paths = {"Claude Code (user scope)": code}
    if sys.platform == "darwin":
        paths["Claude Desktop (chat)"] = (
            Path.home()
            / "Library"
            / "Application Support"
            / "Claude"
            / "claude_desktop_config.json"
        )
    elif sys.platform == "win32":
        paths["Claude Desktop (chat)"] = (
            Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
            / "Claude"
            / "claude_desktop_config.json"
        )
    return paths


def inspect_registration(path: Path) -> str:
    """Report presence, not connection health, without exposing config values."""
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "not registered (config missing)"
    except (OSError, UnicodeError, json.JSONDecodeError):
        return "cannot inspect config"
    if not isinstance(config, dict):
        return "invalid config"
    servers = config.get("mcpServers", {})
    if not isinstance(servers, dict):
        return "invalid mcpServers config"
    if "worldmap" not in servers:
        return "not registered"
    entry = servers["worldmap"]
    if not isinstance(entry, dict) or not isinstance(entry.get("command"), str):
        return "invalid worldmap registration"
    if not entry["command"].strip():
        return "invalid worldmap registration"
    return "registered (connection not tested)"


SERVER_NAME = "worldmap"
PLUGIN_NAME = "worldmap-mcp"


def _claude_app_dir() -> Path | None:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Claude"
    return None


def claude_desktop_warnings() -> list[str]:
    """Why a Claude Desktop connection made now may not be the one that runs."""
    warnings = []
    local = os.environ.get("LOCALAPPDATA")
    if sys.platform == "win32" and local:
        pattern = "Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json"
        for found in sorted((Path(local) / "Packages").glob(pattern)):
            warnings.append(
                f"{found} exists (a Microsoft Store install of Claude Desktop). "
                "Claude Desktop may read this file instead of the one this command changes."
            )
    app_dir = _claude_app_dir()
    if app_dir is not None and _desktop_extensions(app_dir):
        warnings.append(
            "The Worldmap MCP desktop extension is already installed in Claude Desktop, "
            "so it would have two Worldmap MCP servers. You may want to remove one: "
            "the extension in Claude Desktop's settings, or this connection afterwards."
        )
    return warnings


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None


def _desktop_extensions(app_dir: Path) -> list[dict[str, Any]]:
    data = _read_json(app_dir / "extensions-installations.json")
    found = []
    extensions = data.get("extensions") if isinstance(data, dict) else None
    for ident, entry in (extensions or {}).items() if isinstance(extensions, dict) else []:
        manifest = entry.get("manifest") if isinstance(entry, dict) else None
        if not isinstance(manifest, dict) or manifest.get("name") != SERVER_NAME:
            continue
        settings = _read_json(app_dir / "Claude Extensions Settings" / f"{ident}.json")
        if isinstance(settings, dict) and settings.get("isEnabled") is False:
            continue
        found.append({"route": "Claude desktop extension", "version": entry.get("version")})
    return found


def _code_plugins() -> list[dict[str, Any]]:
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(config_dir) if config_dir else Path.home() / ".claude"
    data = _read_json(base / "plugins" / "installed_plugins.json")
    plugins = data.get("plugins") if isinstance(data, dict) else None
    found = []
    for key, entries in plugins.items() if isinstance(plugins, dict) else []:
        if str(key).split("@", 1)[0] != PLUGIN_NAME or not isinstance(entries, list):
            continue
        version = entries[0].get("version") if entries and isinstance(entries[0], dict) else None
        found.append({"route": "Claude Code plugin", "version": version})
    return found


def claude_installs() -> list[dict[str, Any]]:
    """Every route by which a Claude app on this computer loads this server."""
    installs: list[dict[str, Any]] = []
    if _claude_registered_command():
        installs.append({"route": "Claude Code connection", "version": None})
    installs.extend(_code_plugins())
    app_dir = _claude_app_dir()
    if app_dir is not None:
        installs.extend(_desktop_extensions(app_dir))
        desktop_config = claude_registry_paths().get("Claude Desktop (chat)")
        if desktop_config and inspect_registration(desktop_config).startswith("registered"):
            installs.append({"route": "Claude desktop config file", "version": None})
    return installs


def duplicate_note(installs: list[dict[str, Any]], running: str) -> dict[str, Any] | None:
    """What to tell the user when more than one route is installed."""
    if len(installs) < 2:
        return None
    named = ", ".join(
        f"{item['route']} ({item['version']})" if item.get("version") else item["route"]
        for item in installs
    )
    return {
        "installs": installs,
        "this_one": running,
        "message": (
            f"This Wonderdraft server is installed for Claude {len(installs)} ways: "
            f"{named}. Where two load in the same app (Claude Code with a plugin "
            "and a connection, or the Claude desktop app's Code tab), every tool "
            "appears twice, possibly from different versions. Tell the user and "
            "suggest keeping one: Settings > Extensions in the desktop app, /plugin "
            f"in Claude Code, or `claude mcp remove {SERVER_NAME}` for a connection."
        ),
    }
