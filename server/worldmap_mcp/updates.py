"""Tell the user when a newer release has been published.

Ported from battlemap-mcp (MIT), without its self-updater and Linux package.

At most once a day, this asks GitHub's API for the latest published release:
drafts and prereleases never count, and a version number is the only thing
read from the reply. GitHub sees the request's IP address; no version,
identifier or map data is sent. It downloads and runs nothing.

Set WORLDMAP_MCP_UPDATE_CHECK=0 to turn it off. Every failure is silent:
offline, rate-limited or blocked, the server behaves as if no update exists.
"""

from __future__ import annotations

import json
import os
import platform
import re
import sys
import threading
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import __version__, state_paths

REPOSITORY = "thekannen/worldmap-mcp"
PROJECT_URL = f"https://github.com/{REPOSITORY}"
RELEASES_URL = f"{PROJECT_URL}/releases/latest"
API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
OPT_OUT = "WORLDMAP_MCP_UPDATE_CHECK"
CHECK_INTERVAL = timedelta(hours=24)
TIMEOUT = 3.0
CACHE_FILE = "update-check.json"
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
# After the server is upgraded, the Cartouche mod is replaced to match it.
MOD_STEP = (
    "Then close Wonderdraft, run `worldmap-mcp install`, which updates the "
    "Worldmap MCP mod in Cartouche, and start Wonderdraft again."
)

_lock = threading.Lock()
_result: dict | None = None
_started = False


def enabled() -> bool:
    """On unless the environment variable is 0, false, no or off."""
    return os.environ.get(OPT_OUT, "").strip().lower() not in {"0", "false", "no", "off"}


def cache_path() -> Path:
    return state_paths.state_dir() / CACHE_FILE


def parse(version: str) -> tuple[int, int, int] | None:
    match = _VERSION.fullmatch(version.strip())
    return tuple(int(part) for part in match.groups()) if match else None  # type: ignore[return-value]


def fetch_latest(timeout: float = TIMEOUT) -> str | None:
    """The latest published version, or None when GitHub cannot say."""
    request = urllib.request.Request(
        API_URL,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "worldmap-mcp"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            tag = json.load(response).get("tag_name", "")
    except Exception:  # noqa: BLE001 - any failure means "no news", never an error
        return None
    version = str(tag).removeprefix("v")
    return version if parse(version) else None


def latest(now: datetime | None = None, *, fetch=fetch_latest) -> str | None:
    """The latest version, from a cache younger than a day or from GitHub."""
    now = now or datetime.now(UTC)
    path = cache_path()
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if now - datetime.fromisoformat(cached["checked"]) < CHECK_INTERVAL:
            return cached.get("latest")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    version = fetch()
    if version is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"checked": now.isoformat(), "latest": version}) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass
    return version


def companion_platform(system: str | None = None, machine: str | None = None) -> str:
    """The release's program build for this computer (Cartouche's platform
    names): windows-x64, macos-arm64, macos-x64 or linux-x64."""
    system = system if system is not None else sys.platform
    machine = (machine if machine is not None else platform.machine()).lower()
    arm = machine in {"arm64", "aarch64"}
    if system.startswith("win"):
        return "windows-x64"
    if system == "darwin":
        return "macos-arm64" if arm else "macos-x64"
    return "linux-x64"


def downloads(version: str, platform_name: str | None = None) -> dict:
    """Direct links to one release's program for this computer and its checksums."""
    base = f"{PROJECT_URL}/releases/download/v{version}"
    build = platform_name or companion_platform()
    return {
        "companion": f"{base}/worldmap-mcp-companion-{version}-{build}.zip",
        "checksums": f"{base}/SHA256SUMS",
    }


def _absolute_env(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value) if value and Path(value).is_absolute() else None


def cartouche_root(system: str | None = None) -> Path | None:
    """The folder Cartouche keeps companion programs in, as it chooses it.

    CARTOUCHE_COMPANION_DIR when set to an absolute path; else, on Windows,
    %LOCALAPPDATA%/Cartouche/companions, and on macOS and Linux
    $XDG_DATA_HOME/cartouche/companions or ~/.local/share/cartouche/companions
    ($HOME). A relative or empty value is ignored.
    """
    chosen = _absolute_env("CARTOUCHE_COMPANION_DIR")
    if chosen is not None:
        return chosen
    system = system if system is not None else sys.platform
    if system.startswith("win"):
        local = _absolute_env("LOCALAPPDATA")
        return local / "Cartouche" / "companions" if local else None
    data = _absolute_env("XDG_DATA_HOME")
    if data is not None:
        return data / "cartouche" / "companions"
    home = _absolute_env("HOME")
    return home / ".local" / "share" / "cartouche" / "companions" if home else None


def _inside_cartouche(executable: str) -> bool:
    root = cartouche_root()
    if root is None:
        return False
    try:
        # Windows paths compare without case.
        program = Path(os.path.normcase(Path(executable).resolve()))
        return program.is_relative_to(os.path.normcase(root.resolve()))
    except (OSError, ValueError):
        return False


def install_channel(
    executable: str | None = None, *, package: Path | None = None, prefix: Path | None = None
) -> str:
    """How this server was installed, from where it runs.

    Claude Desktop keeps extensions under `Claude Extensions`; the program
    (Windows, macOS, Linux) is a frozen executable; a Python package is upgraded by the tool
    that installed it. `package` is this module's file and `prefix` its Python
    environment; a source checkout, outside site-packages, counts as a download.
    """
    if "Claude Extensions" in Path(executable or sys.executable).parts:
        return "claude-desktop-extension"
    if getattr(sys, "frozen", False):
        # Cartouche keeps (and updates) the program when it put it there.
        if _inside_cartouche(str(executable or sys.executable)):
            return "cartouche"
        return "download"
    if not {"site-packages", "dist-packages"} & set(Path(package or __file__).parts):
        return "download"
    prefix = Path(prefix or sys.prefix)
    if (prefix / "uv-receipt.toml").is_file():
        return "uv-tool"
    if (prefix / "pipx_metadata.json").is_file():
        return "pipx"
    # uvx runs from an environment inside uv's cache.
    if "archive-v0" in prefix.parts:
        return "uvx"
    return "pip"


def notice(installed: str, newest: str | None, channel: str | None = None) -> dict | None:
    """What to tell the user, or None when the installed version is current."""
    current, available_version = parse(installed), parse(newest or "")
    if current is None or available_version is None or available_version <= current:
        return None
    channel = channel or install_channel()
    result: dict = {"installed": installed, "latest": newest, "url": RELEASES_URL}
    upgrade = {
        # Plain `uvx worldmap-mcp` goes on running the version it cached.
        "uvx": "make sure its server command is `uvx worldmap-mcp@latest`",
        "uv-tool": "run `uv tool upgrade worldmap-mcp`",
        "pipx": "run `pipx upgrade worldmap-mcp`",
        "pip": f'run `"{sys.executable}" -m pip install --upgrade worldmap-mcp`',
    }.get(channel)
    if channel == "cartouche":
        how = (
            "Quit your AI app, then update the Worldmap MCP mod in Cartouche and accept "
            "its offer to install the new program. If Cartouche says the program is "
            "waiting for the list's check, it will offer it later. Then restart "
            "Wonderdraft and your AI app."
        )
    elif channel == "claude-desktop-extension":
        how = (
            f"Download worldmap-mcp-{newest}.mcpb from {RELEASES_URL} and open it "
            "to update the extension in Claude Desktop. Then update the Worldmap MCP "
            "mod in Cartouche, which offers mod updates, and restart Wonderdraft."
        )
    elif upgrade:
        how = f"Quit your AI client, {upgrade}, and reopen the client. {MOD_STEP}"
    else:
        files = result["downloads"] = downloads(str(newest))
        how = (
            f"Download the program for this computer, {files['companion']} (checksums: "
            f"{files['checksums']}) and replace the old program folder with it. Then "
            "close Wonderdraft, run its Install the bridge shortcut, which updates the "
            "Worldmap MCP mod in Cartouche, and start Wonderdraft again."
        )
    result["message"] = f"Worldmap MCP {newest} is available (this is {installed}). {how}"
    return result


def mismatch(installed: str, bridge_version: object, channel: str | None = None) -> str | None:
    """How to update the older side when this server and the running mod differ.

    None when the versions match or the mod's is unknown. An older server never
    gets `install` as the answer: that would put its older mod back.
    """
    mine = parse(installed)
    mod = parse(bridge_version) if isinstance(bridge_version, str) else None
    if mine is None or mod is None or mine == mod:
        return None
    channel = channel or install_channel()
    if mine > mod:
        if channel in {"cartouche", "claude-desktop-extension"}:
            how = "Close Wonderdraft, update the Worldmap MCP mod in Cartouche and start it again."
        else:
            how = (
                "Close Wonderdraft, run `worldmap-mcp install`, which updates the "
                "Worldmap MCP mod in Cartouche, and start Wonderdraft again."
            )
        return (
            f"The Worldmap MCP mod in Wonderdraft ({bridge_version}) is older than your "
            f"AI app's side ({installed}). {how}"
        )
    release = f"{PROJECT_URL}/releases/tag/v{bridge_version}"
    how = {
        "cartouche": (
            "Quit the AI app, reopen Cartouche and accept its offer to install the new "
            "Worldmap MCP program. If it is waiting for the list's check, try again later."
        ),
        "claude-desktop-extension": (
            f"Download worldmap-mcp-{bridge_version}.mcpb from {release}, open it to "
            "update the extension in Claude Desktop, then quit and reopen Claude."
        ),
        "uvx": ("Make sure its server command is `uvx worldmap-mcp@latest`, then restart the app."),
        "uv-tool": "Quit the AI app, run `uv tool upgrade worldmap-mcp` and reopen the app.",
        "pipx": "Quit the AI app, run `pipx upgrade worldmap-mcp` and reopen the app.",
        "pip": (
            f'Quit the AI app, run `"{sys.executable}" -m pip install --upgrade '
            "worldmap-mcp` and reopen the app."
        ),
    }.get(
        channel,
        f"Quit the AI app, download this computer's program from {release}, replace the old "
        "program folder with it and reopen the app.",
    )
    return (
        f"Your AI app's side of Worldmap MCP ({installed}) is older than the mod in "
        f"Wonderdraft ({bridge_version}). {how} Do not run `worldmap-mcp install` from "
        "the older version: it would put the older mod back."
    )


def start_background_check() -> None:
    """Check once per process without delaying startup or any tool call."""
    global _started
    with _lock:
        if _started or not enabled():
            return
        _started = True

    def run() -> None:
        global _result
        found = notice(__version__, latest())
        with _lock:
            _result = found

    threading.Thread(target=run, name="update-check", daemon=True).start()


def available() -> dict | None:
    """The background check's notice, once it has finished; never blocks."""
    if not enabled():
        return None
    with _lock:
        return _result
