"""Install the bridge as an ordinary Cartouche mod (Cartouche: the approved mod loader)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .state_paths import state_dir, token_path, write_token

MOD_ID = "worldmap-mcp"
BRIDGE_FILE = "worldmap_mcp_bridge.gd"
MANIFEST_FILE = "mod.json"
ICON_FILE = "icon.png"
# The standard mod: its manifest, its entry script and its icon, nothing else.
MOD_FILES = (MANIFEST_FILE, BRIDGE_FILE, ICON_FILE)
# The map-making skills ride in the mod as well, so when Cartouche updates the
# mod the skills update with it; get_skill reads them from there (skills_root).
MOD_SKILLS = "skills"
SKILL_INDEX = "skill-index.json"
# The Cartouche commands this module calls: generic ones any mod may use.
# tests/test_installer.py checks each against the real `cartouche --help`.
CARTOUCHE_COMMANDS = ("validate", "enable", "plan", "disable", "remove")
# The first line of the override.cfg that versions before 0.2.0 wrote. Cartouche
# treats such a file as foreign; we only ever point at it, never edit it.
OLD_OVERRIDE_MARKER = "; written by worldmap-mcp"
# Dev probes are on while this file exists in our state folder (it replaced
# override.cfg's [worldmap_mcp] dev_probes, which the bridge still honours).
DEV_FLAG_FILE = "dev_probes"
CARTOUCHE_STATE_ENV = "CARTOUCHE_STATE_DIR"
CARTOUCHE_EXE = "cartouche.exe" if sys.platform.startswith("win") else "cartouche"
# An installed wheel carries the bridge here (hatch_build.py packs it);
# a source checkout uses the repository's copy.
PACKAGED_BRIDGE = Path(__file__).resolve().parent / "bridge_payload" / BRIDGE_FILE
REPO_BRIDGE = Path(__file__).resolve().parents[2] / "bridge" / BRIDGE_FILE
GET_CARTOUCHE = (
    "Install Cartouche (the mod loader for Wonderdraft), run its Install once for "
    "your Wonderdraft folder and start Wonderdraft once, then run this again."
)


class InstallError(Exception):
    pass


PACKAGED_SKILLS = Path(__file__).resolve().parent / "skills_payload"
REPO_SKILLS = Path(__file__).resolve().parents[2] / "skills"


def skills_payload_root() -> Path:
    """The map-making skills: the packaged copy, else the repository's."""
    for candidate in (PACKAGED_SKILLS, REPO_SKILLS):
        if (candidate / SKILL_INDEX).is_file():
            return candidate
    raise InstallError(
        f"No skills found at {PACKAGED_SKILLS} or {REPO_SKILLS}; reinstall worldmap-mcp."
    )


def _version(text: object) -> tuple[int, ...] | None:
    try:
        return tuple(int(part) for part in str(text).split("."))
    except ValueError:
        return None


def skills_root() -> Path:
    """The skills to serve: the installed mod's copy when it is ours, at least
    as new as this server, and needs no newer server (its index's
    `min_server`); else the packaged copy. Cartouche updates the mod, not the
    server, so this is how an update reaches the skills."""
    from . import __version__

    packed = skills_payload_root()
    folder = _mod_folder()
    manifest = _read_json(folder / MANIFEST_FILE)
    index = _read_json(folder / MOD_SKILLS / SKILL_INDEX)
    server = _version(__version__)
    mod = _version(manifest.get("version"))
    needs = _version(index.get("min_server", "0"))
    if (
        manifest.get("id") != MOD_ID
        or not index
        or server is None
        or mod is None
        or needs is None
        or mod < server
        or needs > server
    ):
        return packed
    return folder / MOD_SKILLS


def bridge_source() -> Path:
    """The bridge script to install: the packaged copy, else the repository's."""
    for candidate in (PACKAGED_BRIDGE, REPO_BRIDGE):
        if candidate.is_file():
            return candidate
    raise InstallError(
        f"No bridge script found at {PACKAGED_BRIDGE} or {REPO_BRIDGE}; reinstall worldmap-mcp."
    )


def wonderdraft_running() -> bool:
    """True when Wonderdraft is running.

    Windows: tasklist, for Wonderdraft.exe. macOS and Linux: pgrep, for a
    process name starting with Wonderdraft (`Wonderdraft` on macOS,
    `Wonderdraft.x86_64` cut to 15 characters on Linux), as Cartouche asks;
    macOS's pgrep needs -a to see its own ancestors. False when it can't tell.
    """
    if not sys.platform.startswith("win"):
        args = ["pgrep", *(["-a"] if sys.platform == "darwin" else []), "-i", "^wonderdraft"]
        try:
            found = subprocess.run(args, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return False
        return found.returncode == 0
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Wonderdraft.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "wonderdraft.exe" in out.lower()


def wonderdraft_log_path() -> Path:
    """Where a dev setup has Godot write Wonderdraft's own log."""
    return state_dir() / "logs" / "wonderdraft.log"


def cartouche_state() -> Path:
    """Cartouche's state folder: CARTOUCHE_STATE_DIR, else .cartouche in the home folder."""
    override = os.environ.get(CARTOUCHE_STATE_ENV)
    return Path(override) if override else Path.home() / ".cartouche"


def find_cartouche(explicit: Path | None = None) -> Path:
    """Cartouche's CLI: the path given, else beside the manager Cartouche
    registered (manager-path.txt), else on PATH."""
    if explicit is not None:
        if not explicit.is_file():
            raise InstallError(f"{explicit} is not a file")
        return explicit
    registered = cartouche_state() / "manager-path.txt"
    if registered.is_file():
        beside = Path(registered.read_text(encoding="utf-8").strip()).parent / CARTOUCHE_EXE
        if beside.is_file():
            return beside
    from shutil import which

    found = which(CARTOUCHE_EXE)
    if found:
        return Path(found)
    raise InstallError(f"Cartouche not found. {GET_CARTOUCHE}")


def _run_cartouche(exe: Path, args: list[str]) -> str:
    try:
        out = subprocess.run(
            [str(exe), *args, "--state-dir", str(cartouche_state())],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        raise InstallError(f"cartouche {args[0]} failed: no answer in 120 seconds") from None
    except OSError as exc:
        raise InstallError(f"cartouche {args[0]} failed: cannot run {exe}: {exc}") from None
    if out.returncode != 0:
        raise InstallError(f"cartouche {args[0]} failed: {(out.stderr or out.stdout).strip()}")
    return out.stdout


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def mod_payload() -> dict[str, Path]:
    """The mod's files, keyed by their path in the mod folder: the packaged
    copies, else the repository's bridge/ folder, plus the packed skills."""
    bridge = bridge_source()
    files = {BRIDGE_FILE: bridge}
    for name in (MANIFEST_FILE, ICON_FILE):
        files[name] = bridge.parent / name
        if not files[name].is_file():
            raise InstallError(f"No {name} beside {bridge}; reinstall worldmap-mcp.")
    skills = skills_payload_root()
    for path in sorted(skills.rglob("*")):
        if path.is_file():
            files[f"{MOD_SKILLS}/{path.relative_to(skills).as_posix()}"] = path
    return files


def build_mod(parent: Path) -> Path:
    """Write the standard mod folder `worldmap-mcp` (mod.json and the entry
    script) under `parent` and return it."""
    folder = Path(parent) / MOD_ID
    folder.mkdir(parents=True, exist_ok=True)
    for name, source in mod_payload().items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, folder / name)
    return folder


def _mod_folder() -> Path:
    return cartouche_state() / "mods" / MOD_ID


def _ours(folder: Path) -> bool:
    """True when `folder` holds a worldmap-mcp mod (ours to replace)."""
    return _read_json(folder / MANIFEST_FILE).get("id") == MOD_ID


def old_override_cfg() -> str | None:
    """A warning when the Wonderdraft folder Cartouche knows still holds the
    override.cfg an older worldmap-mcp wrote; None otherwise."""
    install_dir = _read_json(cartouche_state() / "settings.json").get("install_dir")
    if not install_dir:
        return None
    cfg = Path(install_dir) / "override.cfg"
    try:
        with cfg.open(encoding="utf-8", errors="replace") as handle:
            first = handle.readline()
    except OSError:
        return None
    if not first.startswith(OLD_OVERRIDE_MARKER):
        return None
    return (
        f"{cfg} was written by an older worldmap-mcp. Cartouche treats it as foreign "
        "and will not load mods while it is there: remove it by hand (close Wonderdraft "
        "first), then run Cartouche's Install again."
    )


def _set_dev_flag(on: bool) -> None:
    flag = state_dir() / DEV_FLAG_FILE
    if on:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text("Dev probes on: exploration on a throwaway map only.\n", encoding="utf-8")
    else:
        flag.unlink(missing_ok=True)


def status() -> dict:
    """What Cartouche has of the bridge mod, read from Cartouche's own state files."""
    cart = cartouche_state()
    installed = (cart / "settings.json").is_file()
    settings = _read_json(cart / "settings.json")
    folder = _mod_folder()
    last = next(
        (m for m in _read_json(cart / "last_run.json").get("mods", []) if m.get("id") == MOD_ID),
        {},
    )
    try:
        current = all(
            (folder / name).is_file() and _digest(folder / name) == _digest(source)
            for name, source in mod_payload().items()
        )
    except InstallError:
        current = False
    return {
        "cartouche": installed,
        "cartouche_state": str(cart),
        "mod_installed": (folder / BRIDGE_FILE).is_file(),
        "enabled": bool(settings.get("enabled", {}).get(MOD_ID)),
        "mod_current": current,
        "mod_version": _read_json(folder / MANIFEST_FILE).get("version"),
        "last_run": last.get("outcome"),
        "dev_probes": (state_dir() / DEV_FLAG_FILE).is_file(),
        "token": str(token_path()),
        "token_present": token_path().is_file(),
        "old_override_cfg": old_override_cfg(),
    }


def install(*, dev_probes: bool = False, cartouche: Path | None = None) -> dict:
    """Install the bridge as an ordinary Cartouche mod, as a user would by hand:
    build the mod folder, `cartouche validate` it, copy it into Cartouche's mods
    folder (replacing only our own earlier copy), `cartouche enable` it, then
    `cartouche plan`. Writes the token if there is none and sets the dev flag."""
    if not (cartouche_state() / "settings.json").is_file():
        raise InstallError(f"Cartouche is not installed for Wonderdraft yet. {GET_CARTOUCHE}")
    exe = find_cartouche(cartouche)
    if wonderdraft_running():
        raise InstallError(
            "Wonderdraft is running; close Wonderdraft first. Cartouche loads mods only "
            "at startup, and the mod's files must not change under it."
        )
    target = _mod_folder()
    if target.exists() and not _ours(target):
        raise InstallError(
            f"{target} exists and is not a {MOD_ID} mod (its mod.json says otherwise); "
            "it was left alone. Move it away, then run this again."
        )
    if not token_path().is_file():
        write_token()
    with tempfile.TemporaryDirectory(prefix="worldmap-mcp-mod-") as temporary:
        built = build_mod(Path(temporary))
        _run_cartouche(exe, ["validate", str(built)])
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(built, target)
    _run_cartouche(exe, ["enable", MOD_ID])
    _run_cartouche(exe, ["plan"])
    _set_dev_flag(dev_probes)
    return {
        "cartouche": str(exe),
        "mod": str(target),
        "dev_probes": dev_probes,
        "token": str(token_path()),
        "old_override_cfg": old_override_cfg(),
    }


def uninstall(*, cartouche: Path | None = None, remove: bool = False) -> str:
    """Switch the bridge mod off in Cartouche and drop the dev flag; Cartouche
    and the mod folder stay. With remove, Cartouche's own `remove` takes the
    mod folder to the Recycle Bin instead and keeps its data folder; our state
    folder (token, log, captures, settings) stays either way."""
    exe = find_cartouche(cartouche)
    if remove:
        if wonderdraft_running():
            raise InstallError(
                "Wonderdraft is running; close Wonderdraft first, then remove the mod."
            )
        _run_cartouche(exe, ["remove", MOD_ID])
        _set_dev_flag(False)
        return (
            f"removed the {MOD_ID} mod with Cartouche (to the Recycle Bin; its data "
            f"folder and {state_dir()} were kept)"
        )
    _run_cartouche(exe, ["disable", MOD_ID])
    _set_dev_flag(False)
    return f"switched the {MOD_ID} mod off in Cartouche; restart Wonderdraft to unload the bridge"
