"""Version, build and smoke-test release packages.

One version kept in step across the package, the server and the bridge;
a tag check; allowlisted payloads; LF text; checksums; and smoke tests of
what ships: the wheel, the Windows companion and the Claude desktop
bundle. See docs/releases.md.

    python tools/release.py check [--tag vX.Y.Z]
    python tools/release.py set-version X.Y.Z
    python tools/release.py build --out DIR [--tag vX.Y.Z] [--no-smoke]
        [--companion [--mcpb] [--require-pinned-launcher] [--launcher FILE]
         [--launcher-candidate DIR] [--stock-bootloader]]
    python tools/release.py mod-zip --out DIR [--download-url URL]
    python tools/release.py smoke PATH
    python tools/release.py version-constraints --out FILE"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import queue
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import threading
import venv
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
VERSION_RE = r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
SERVER_FILES = (
    "__init__.py",
    "__main__.py",
    "bridge_client.py",
    "captures.py",
    "cli.py",
    "client_config.py",
    "client_files.py",
    "coast.py",
    "errors.py",
    "handshake.py",
    "installer.py",
    "landread.py",
    "layout.py",
    "forests.py",
    "lifecycle.py",
    "mapcheck.py",
    "maplayers.py",
    "ranges.py",
    "roads.py",
    "server.py",
    "skills.py",
    "state_paths.py",
    "terrain.py",
    "timing.py",
    "updates.py",
)
WHEEL_BRIDGE = "worldmap_mcp/bridge_payload/worldmap_mcp_bridge.gd"
WHEEL_MOD = "worldmap_mcp/bridge_payload/mod.json"
WHEEL_ICON = "worldmap_mcp/bridge_payload/icon.png"
# The map-making skills, packed from the repository's skills/ (pyproject.toml
# force-include): every file there, byte for byte, and nothing else.
WHEEL_SKILLS = "worldmap_mcp/skills_payload/"
# The Cartouche mod: folder name (= the manifest's id) and its files.
MOD_ID = "worldmap-mcp"
MOD_FILES = ("mod.json", "worldmap_mcp_bridge.gd", "icon.png")
ARCHIVE_TEXT = ("INSTALL.txt", "LICENSE", "NOTICE.md", "CHANGELOG.md")
# Beside pyproject.toml: the package index page and the license texts.
PACKAGE_TEXTS = ("README.md", "LICENSE", "NOTICE.md")
# The companion: its command, executable and archive names.
COMPANION = "worldmap-mcp"
# The platforms a companion may be built for: Cartouche's names, which a
# release mod.json's "companions" entries carry. Each build is made on its own
# platform; macos-universal is accepted in a manifest but not built here.
WINDOWS_PLATFORM = "windows-x64"
COMPANION_PLATFORMS = (WINDOWS_PLATFORM, "linux-x64", "macos-arm64", "macos-x64", "macos-universal")
# The public repository, where releases and pinned launchers are published.
PUBLIC_REPO = "thekannen/worldmap-mcp"
EXPECTED_TOOLS = {
    "ping",
    "export_uvtt",
    "layer_presets",
    "symbol_rules",
    "hex_crawl",
    "mark_cells",
    "export_player_map",
    "set_palettes",
    "get_status",
    "list_symbol_assets",
    "place_symbol",
    "list_symbols",
    "undo",
    "redo",
    "save_map",
    "open_map",
    "set_view",
    "screenshot",
    "add_label",
    "list_labels",
    "read_logs",
    "get_history",
    "fill_land",
    "draw_path",
    "list_paths",
    "list_path_styles",
    "place_symbols",
    "scatter_symbols",
    "generate_land",
    "carve_river",
    "brush_stroke",
    "roughen_coast",
    "add_lake",
    "import_land",
    "shade_shallows",
    "set_sea_level",
    "read_map_layers",
    "resample_symbols",
    "paint_area",
    "generate_names",
    "label_presets",
    "set_undo_limit",
    "dump_map",
    "place_image",
    "measure",
    "export_map",
    "list_styles",
    "add_region",
    "list_regions",
    "set_grid",
    "set_frame",
    "set_water_color",
    "delete_items",
    "add_windrose",
    "add_box",
    "tool_input",
    "list_panels",
    "tool_options",
    "set_tool_option",
    "edit_symbols",
    "get_overlays",
    "apply_theme",
    "new_map",
    "resize_map",
    "set_layers",
    "select_tool",
    "edit_labels",
    "set_scale_bar",
    "set_trace_image",
    "edit_paths",
    "set_map_style",
    "rest_of_the_owl",
    "edit_regions",
    "edit_land",
    "move_windrose",
    "clone_symbols",
    "merge_symbols",
    "list_recent_maps",
    "list_asset_packs",
    "set_verbose",
    "get_skill",
    "read_land",
    "check_layout",
    "check_map",
    "label_symbol",
    "set_symbol_layers",
    "create_detail_map",
    "invert_land",
    "randomize_water",
    "fill_color",
}

# (label, path relative to the repository, pattern with one version group)
VERSION_SOURCES = (
    ("pyproject", "server/pyproject.toml", r'(?m)^version = "([^"]+)"'),
    ("package", "server/worldmap_mcp/__init__.py", r'(?m)^__version__ = "([^"]+)"'),
    ("bridge", "bridge/worldmap_mcp_bridge.gd", r'(?m)^const BRIDGE_VERSION = "([^"]+)"'),
    # The Cartouche manifest that ships the bridge as a mod.
    ("mod", "bridge/mod.json", r'(?m)^  "version": "([^"]+)"'),
)


def versions(root: Path) -> dict[str, str]:
    found = {}
    for label, relative, pattern in VERSION_SOURCES:
        match = re.search(pattern, (root / relative).read_text(encoding="utf-8"))
        if not match:
            raise ValueError(f"no {label} version in {relative}")
        found[label] = match.group(1)
    return found


def check_versions(root: Path, tag: str | None = None) -> str:
    found = versions(root)
    if len(set(found.values())) != 1:
        raise ValueError(f"versions disagree: {found}")
    version = found["pyproject"]
    if not re.fullmatch(VERSION_RE, version):
        raise ValueError(f"version {version} is not major.minor.patch")
    if tag is not None and tag != f"v{version}":
        raise ValueError(f"tag {tag} does not match version v{version}")
    return version


def set_version(root: Path, version: str) -> None:
    if not re.fullmatch(VERSION_RE, version):
        raise ValueError(f"{version} is not major.minor.patch")
    for label, relative, pattern in VERSION_SOURCES:
        path = root / relative
        text = path.read_text(encoding="utf-8")
        match = re.search(pattern, text)
        if not match:
            raise ValueError(f"no {label} version in {relative}")
        start, end = match.span(1)
        path.write_text(text[:start] + version + text[end:], encoding="utf-8", newline="\n")


def require_lf(paths: list[Path]) -> None:
    for path in paths:
        if b"\r" in path.read_bytes():
            raise ValueError(f"{path} has CR line endings")


def validate_wheel(root: Path, wheel: Path) -> None:
    """The wheel holds exactly the allowlist, and the bridge and skills match
    the repository."""
    skills = {
        WHEEL_SKILLS + path.relative_to(root / "skills").as_posix(): path
        for path in sorted((root / "skills").rglob("*"))
        if path.is_file()
    }
    allowed = (
        {f"worldmap_mcp/{name}" for name in SERVER_FILES}
        | {WHEEL_BRIDGE, WHEEL_MOD, WHEEL_ICON}
        | set(skills)
    )
    with zipfile.ZipFile(wheel) as zipped:
        names = set(zipped.namelist())
        unexpected = sorted(
            n for n in names if n not in allowed and ".dist-info/" not in n and not n.endswith("/")
        )
        if unexpected:
            raise ValueError(f"unexpected files in {wheel.name}: {unexpected}")
        missing = sorted(allowed - names)
        if missing:
            raise ValueError(f"{wheel.name} is missing {missing} (the bridge mod must ship)")
        shipped = zipped.read(WHEEL_BRIDGE)
        manifest = zipped.read(WHEEL_MOD)
        icon = zipped.read(WHEEL_ICON)
        stale = sorted(
            name for name, path in skills.items() if zipped.read(name) != path.read_bytes()
        )
    if stale:
        raise ValueError(f"skills in {wheel.name} differ from skills/: {stale}")
    if shipped != (root / "bridge" / "worldmap_mcp_bridge.gd").read_bytes():
        raise ValueError(f"the bridge in {wheel.name} differs from bridge/")
    if manifest != (root / "bridge" / "mod.json").read_bytes():
        raise ValueError(f"the mod.json in {wheel.name} differs from bridge/")
    if icon != (root / "bridge" / "icon.png").read_bytes():
        raise ValueError(f"the icon.png in {wheel.name} differs from bridge/")


def build_mod_zip(root: Path, out: Path) -> Path:
    """The bridge as a standard Cartouche mod ZIP: one folder `worldmap-mcp`
    holding mod.json, the entry script, the icon and the skills (mod.json one
    folder down)."""
    version = check_versions(root)
    sources = [root / "bridge" / name for name in MOD_FILES]
    require_lf([path for path in sources if path.suffix != ".png"])
    out.mkdir(parents=True, exist_ok=True)
    archive = out / f"{MOD_ID}-{version}.zip"
    skills = sorted(path for path in (root / "skills").rglob("*") if path.is_file())
    require_lf(skills)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zipped:
        for path in sources:
            zipped.write(path, f"{MOD_ID}/{path.name}")
        # The skills too: Cartouche updates the mod, and the server serves the
        # installed mod's skills when they are as new as it is.
        for path in skills:
            zipped.write(path, f"{MOD_ID}/skills/{path.relative_to(root / 'skills').as_posix()}")
    return archive


def find_cartouche(explicit: Path | None = None) -> Path | None:
    """Cartouche's command-line tool: the one given, the one its manager
    registered (manager-path.txt in its state folder), else on PATH; None when
    there is none."""
    if explicit is not None:
        return explicit
    state = os.environ.get("CARTOUCHE_STATE_DIR") or str(Path.home() / ".cartouche")
    registered = Path(state) / "manager-path.txt"
    exe = "cartouche.exe" if sys.platform.startswith("win") else "cartouche"
    try:
        found = Path(registered.read_text(encoding="utf-8").strip())
    except OSError:
        found = None
    if found is not None:
        candidate = found if found.name.lower() == exe else found.parent / exe
        if candidate.is_file():
            return candidate
    on_path = shutil.which(exe)
    return Path(on_path) if on_path else None


def cartouche_validate(archive: Path, cartouche: Path | None) -> str:
    """Cartouche's own package checks (the community list runs them on a
    listed mod's ZIP) on the mod folder inside the ZIP. Raises ValueError when
    they fail; returns a note when there is no Cartouche to run."""
    if cartouche is None:
        return "Cartouche not found: its package checks were skipped (pass --cartouche)"
    with tempfile.TemporaryDirectory(prefix="worldmap-mod-") as tmp:
        with zipfile.ZipFile(archive) as zipped:
            zipped.extractall(tmp)
        out = subprocess.run(
            [str(cartouche), "validate", str(Path(tmp) / MOD_ID)],
            capture_output=True,
            text=True,
            timeout=120,
        )
    if out.returncode != 0:
        detail = (out.stderr or out.stdout).strip()
        raise ValueError(f"cartouche validate refused the mod: {detail}")
    return ""


def check_listing(repo: str, cartouche: Path | None) -> str:
    """The community list's checks on the published release (Cartouche's
    check-listing): run after the GitHub release exists. Raises ValueError
    with Cartouche's problems when it fails."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError(f"repo must be owner/name: {repo}")
    if cartouche is None:
        raise ValueError("Cartouche not found: pass --cartouche")
    out = subprocess.run(
        [str(cartouche), "check-listing", repo, "--id", MOD_ID],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if out.returncode != 0:
        problems = (out.stdout + out.stderr).strip()
        raise ValueError(f"check-listing failed: {problems}")
    return out.stdout.strip()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def companion_platform(archive: Path) -> str:
    """The platform a companion ZIP's name says it is for."""
    match = re.fullmatch(
        rf"{re.escape(COMPANION)}-companion-{VERSION_RE}-([a-z0-9-]+)\.zip", archive.name
    )
    if match is None or match.group(1) not in COMPANION_PLATFORMS:
        raise ValueError(f"{archive.name} is not a companion ZIP for a known platform")
    return match.group(1)


def declare_companions(manifest: dict, archives: list[Path]) -> None:
    """Declare companion builds in a release manifest whose "download" is set.

    "companions" lists every build, one per platform (Cartouche 1.2.1 offers
    the one for the computer it runs on). The Windows build also goes in the
    single "companion" field, the only one Cartouche 1.2.0 reads. Each comes
    from the mod ZIP's own release: Cartouche refuses a companion from any
    other repository.
    """
    download_url = manifest["download"]
    parts = urlsplit(download_url)
    base = download_url.rpartition("/")[0] + "/"
    release_base = f"https://github.com/{manifest['repo']}/releases/download/"
    if not base.startswith(release_base) or parts.query or parts.fragment:
        raise ValueError(
            f"The companion is offered from the mod ZIP's own release, so "
            f"--download-url must be {release_base}<tag>/<file> with no query or "
            f"fragment: {download_url}"
        )
    builds = []
    for archive in archives:
        build = {
            "download": base + archive.name,
            "sha256": sha256(archive),
            "platform": companion_platform(archive),
        }
        if any(other["platform"] == build["platform"] for other in builds):
            raise ValueError(f"two companion builds for {build['platform']}")
        builds.append(build)
    builds.sort(key=lambda build: COMPANION_PLATFORMS.index(build["platform"]))
    manifest.pop("companion", None)
    manifest.pop("companions", None)
    windows = [build for build in builds if build["platform"] == WINDOWS_PLATFORM]
    if windows:
        manifest["companion"] = windows[0]
    if builds:
        manifest["companions"] = builds


def write_release_manifest(
    root: Path, archive: Path, download_url: str | None, companions: list[Path] | None = None
) -> tuple[Path, str]:
    """The release mod.json beside the mod ZIP (Cartouche's sharing guide): the
    manifest plus "download" and "sha256". Without a URL, "download" is the
    ZIP on the repository's own release (mod.json `repo`, tag v<version>):
    Cartouche needs it to install from a link. With companion archives, the
    manifest also declares them (declare_companions)."""
    manifest = json.loads((root / "bridge" / "mod.json").read_text(encoding="utf-8"))
    note = ""
    if download_url is None:
        download_url = (
            f"https://github.com/{manifest['repo']}/releases/download/"
            f"v{manifest['version']}/{archive.name}"
        )
    parts = urlsplit(download_url)
    plain = download_url == download_url.strip() and " " not in download_url
    if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc or not plain:
        raise ValueError(f"--download-url must be a plain https:// address: {download_url}")
    manifest["download"] = download_url
    manifest["sha256"] = sha256(archive)
    if companions:
        declare_companions(manifest, companions)
    path = archive.parent / "mod.json"
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path, note


def fresh_venv(environment: Path) -> None:
    """A new environment with pip. It links to the interpreter on macOS and
    Linux, as `python -m venv` does: a copied interpreter of a relocatable
    Python (uv's, for one) cannot find its own library."""
    venv.EnvBuilder(with_pip=True, symlinks=os.name != "nt").create(environment)


def _env_python(environment: Path) -> Path:
    return environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*args, **kwargs) -> None:
    subprocess.run([str(a) for a in args], check=True, **kwargs)


def _skill_files(root: Path) -> list[str]:
    return sorted(
        path.relative_to(root / "skills").as_posix()
        for path in (root / "skills").rglob("*")
        if path.is_file()
    )


# The source archive (sdist), published to PyPI beside the wheel.


def sdist_files(root: Path) -> set[str]:
    """Everything the source archive may hold, as paths inside its top folder."""
    return {
        "PKG-INFO",
        "pyproject.toml",
        "hatch_build.py",
        *PACKAGE_TEXTS,
        *(f"worldmap_mcp/{name}" for name in SERVER_FILES),
        WHEEL_BRIDGE,
        WHEEL_MOD,
        WHEEL_ICON,
        *(WHEEL_SKILLS + name for name in _skill_files(root)),
    }


def sdist_members(archive: Path) -> set[str]:
    """The files inside a source archive, without its top folder."""
    with tarfile.open(archive) as tar:
        return {m.name.split("/", 1)[1] for m in tar.getmembers() if not m.isdir()}


def check_sdist(root: Path, archive: Path) -> None:
    """The source archive is published, so it holds exactly sdist_files()."""
    names = sdist_members(archive)
    expected = sdist_files(root)
    if names != expected:
        raise ValueError(
            f"{archive.name} has unexpected {sorted(names - expected)} "
            f"or lacks {sorted(expected - names)}"
        )


# Pinned, hash-checked dependencies.
#
# The companion's whole runtime closure, with hashes; its header says how to
# regenerate it. The wheel's smoke test installs from it too, so what is
# tested is what ships.
CONSTRAINTS = "packaging/constraints.txt"
# The build tools' closure, with hashes, resolved from build-requirements.txt.
BUILD_CONSTRAINTS = "packaging/build-constraints.txt"


def runtime_install_args(root: Path, wheel: Path, work: Path) -> list:
    """pip arguments that install the built wheel and its locked dependencies.

    A hash anywhere puts pip in hash-checking mode, where every requirement
    needs one, so the wheel built a moment ago is listed with its own.
    --force-reinstall hash-checks even a package the build tools already
    brought in, and --only-binary refuses a source archive, whose own build
    requirements nothing pins.
    """
    requirement = work / "companion-requirement.txt"
    requirement.write_text(f"{wheel.as_uri()} --hash=sha256:{sha256(wheel)}\n", encoding="utf-8")
    return [
        "install",
        "--require-hashes",
        "--only-binary=:all:",
        "--force-reinstall",
        "-c",
        root / CONSTRAINTS,
        "-r",
        requirement,
    ]


def version_constraints(root: Path) -> str:
    """The constraints file without its hashes, for installs that add dev tools.

    pip cannot hash-check those: an editable install and unlisted tools have
    no hash. They still get the versions a release ships.
    """
    lines = (root / CONSTRAINTS).read_text(encoding="utf-8").splitlines()
    return "".join(
        line.removesuffix("\\").rstrip() + "\n"
        for line in lines
        if line and not line[0].isspace() and not line.startswith("#")
    )


def build_tool_install_args(root: Path) -> list:
    """pip arguments that install the build tools and all they pull in."""
    return ["install", "--require-hashes", "--only-binary=:all:", "-r", root / BUILD_CONSTRAINTS]


def locked_requirement(root: Path, name: str) -> str:
    """One package's pin and hashes from BUILD_CONSTRAINTS, as requirement text."""
    entry: list[str] = []
    for line in (root / BUILD_CONSTRAINTS).read_text(encoding="utf-8").splitlines():
        hashed = bool(entry) and line.lstrip().startswith("--hash=")
        if hashed or line.startswith(f"{name}=="):
            entry.append(line)
        elif entry:
            break
    if not entry:
        raise ValueError(f"{name} is not locked in {BUILD_CONSTRAINTS}")
    return "\n".join(entry) + "\n"


def python_runtime_license() -> Path:
    for directory in (Path(sys.base_prefix), Path(sysconfig.get_path("stdlib"))):
        for name in ("LICENSE.txt", "LICENSE"):
            candidate = directory / name
            if candidate.is_file():
                return candidate
    raise ValueError("Python runtime license not found")


# Windows antivirus false positives.
#
# PyInstaller's prebuilt Windows bootloader is the same file in every
# PyInstaller app, malware included, so heuristic engines score it on sight
# (battlemap-mcp's first Windows companion drew 2/70 on VirusTotal for it).
# A companion build therefore compiles its own bootloader and refuses to
# package the stock one, and the executable carries a version resource naming
# what it is. This is the prebuilt run.exe of the pinned pyinstaller wheel.
STOCK_WINDOWS_BOOTLOADER = "c384e3d8007a0117ec61c8ff5c0e9032e398de1a25c3103978e9f02b43ab7145"


def compile_windows_bootloader(root: Path, python: Path, work: Path) -> str:
    """Reinstall the pinned PyInstaller from source with a freshly built bootloader.

    Needs a C compiler (MSVC; GitHub's Windows runners have it). The source
    archive is hash-checked like every other build tool, and builds with the
    locked setuptools already installed: an isolated build environment would
    fetch unpinned, unhashed ones.
    """
    requirement = work / "pyinstaller-requirement.txt"
    requirement.write_text(locked_requirement(root, "pyinstaller"), encoding="utf-8")
    run(
        python,
        "-m",
        "pip",
        "install",
        "--require-hashes",
        "--force-reinstall",
        "--no-deps",
        "--no-binary",
        "pyinstaller",
        "--no-build-isolation",
        "-r",
        requirement,
        env={**os.environ, "PYINSTALLER_COMPILE_BOOTLOADER": "1"},
    )
    package = subprocess.run(
        [str(python), "-c", "import os, PyInstaller; print(os.path.dirname(PyInstaller.__file__))"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    digest = sha256(Path(package) / "bootloader/Windows-64bit-intel/run.exe")
    if digest == STOCK_WINDOWS_BOOTLOADER:
        raise ValueError("PyInstaller kept its prebuilt Windows bootloader")
    print(f"compiled Windows bootloader: {digest}")
    return digest


def windows_pyinstaller_args(root: Path, work: Path, launcher: dict) -> list:
    """What makes the executable identify itself instead of looking like every
    other PyInstaller build: a version resource, our icon in place of
    PyInstaller's default (which unsigned malware shares), and no UPX packing,
    another antivirus heuristic."""
    icon = root / "packaging/icon.ico"
    if not icon.is_file():
        raise ValueError(f"Windows icon missing: {icon}")
    version_file = work / "version_info.txt"
    version_file.write_text(windows_version_info(launcher), encoding="utf-8")
    return ["--version-file", version_file, "--icon", icon, "--noupx"]


def windows_version_info(launcher: dict) -> str:
    """PyInstaller --version-file text: an unlabelled executable scores worse.

    It names the launcher generation, never the release: the launcher is
    reused across releases, so nothing in it may change per release.
    """
    generation = launcher["generation"]
    numbers = (generation, 0, 0, 0)
    label = f"launcher {generation} (PyInstaller {launcher['pyinstaller']})"
    strings = {
        "CompanyName": "Knownframe",
        "FileDescription": "Worldmap MCP: unofficial MCP server for Wonderdraft",
        "FileVersion": label,
        "Comments": (
            "Connects AI assistants to a running Wonderdraft. Runs "
            f"{COMPANION}.pkg from its own folder. https://github.com/{PUBLIC_REPO}"
        ),
        "InternalName": COMPANION,
        "LegalCopyright": "Copyright (c) 2026 thekannen. MIT License.",
        "OriginalFilename": f"{COMPANION}.exe",
        "ProductName": "Worldmap MCP",
        "ProductVersion": label,
    }
    table = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
    return (
        "VSVersionInfo(\n"
        f"  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3F,"
        " flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),\n"
        f"  kids=[StringFileInfo([StringTable('040904B0', [{table}])]),"
        " VarFileInfo([VarStruct('Translation', [1033, 1200])])],\n"
        ")\n"
    )


# The pinned Windows launcher.
#
# A PyInstaller exe is the bootloader with the whole Python payload appended,
# so every release would have a new hash, and the antivirus reputation the
# last one had earned, Microsoft's clearance included, would start again from
# zero (battlemap-mcp saw Microsoft's verdict flip between builds that
# differed only in the PE timestamp). The build therefore keeps the payload
# OUT of the exe (append_pkg=False: worldmap-mcp.pkg beside it) and ships
# the same launcher bytes every release, recorded in
# packaging/windows-launcher.json. A launcher only changes on a PyInstaller
# upgrade (or an icon change), which bumps its generation; the bootloader and
# the .pkg format must come from the same PyInstaller, which load_launcher_pin
# enforces.
LAUNCHER_PIN = "packaging/windows-launcher.json"
SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def launcher_url(generation: int) -> str:
    """Where a generation's launcher is published: a prerelease of its own."""
    return (
        f"https://github.com/{PUBLIC_REPO}/releases/download/"
        f"windows-launcher-{generation}/worldmap-mcp.exe"
    )


def load_launcher_pin(root: Path) -> dict:
    """Read and check the pinned launcher record. sha256 and url are null until
    the first launcher of a generation is published."""
    pin = json.loads((root / LAUNCHER_PIN).read_text(encoding="utf-8"))
    generation = pin.get("generation")
    if not isinstance(generation, int) or isinstance(generation, bool) or generation < 1:
        raise ValueError(f"{LAUNCHER_PIN}: generation must be a positive integer")
    stamp = pin.get("build_timestamp")
    if not isinstance(stamp, int) or stamp <= 0:
        raise ValueError(f"{LAUNCHER_PIN}: build_timestamp must be a positive integer")
    requirements = (root / "packaging/build-requirements.txt").read_text(encoding="utf-8")
    pinned = [
        line.strip().split("==", 1)[1]
        for line in requirements.splitlines()
        if line.strip().lower().startswith("pyinstaller==")
    ]
    if pinned != [pin.get("pyinstaller")]:
        raise ValueError(
            f"{LAUNCHER_PIN} is for PyInstaller {pin.get('pyinstaller')}, but the build "
            f"pins {pinned}. A launcher only runs the .pkg format of its own PyInstaller: "
            "bump the generation, clear sha256 and url, and publish a new launcher."
        )
    digest, url = pin.get("sha256"), pin.get("url")
    if (digest is None) != (url is None):
        raise ValueError(f"{LAUNCHER_PIN}: set sha256 and url together")
    if digest is not None and not SHA256_HEX.fullmatch(digest):
        raise ValueError(f"{LAUNCHER_PIN}: sha256 must be 64 lowercase hex digits")
    if url is not None and url != launcher_url(generation):
        raise ValueError(f"{LAUNCHER_PIN}: url must be {launcher_url(generation)}")
    return pin


def windows_spec(spec: Path) -> None:
    """Rewrite a generated spec so the payload ships beside the exe."""
    text = spec.read_text(encoding="utf-8")
    anchor = "    exclude_binaries=True,\n"
    if text.count(anchor) != 1:
        raise ValueError("generated spec has no single EXE(exclude_binaries=True)")
    spec.write_text(text.replace(anchor, anchor + "    append_pkg=False,\n"), encoding="utf-8")


def pinned_launcher_bytes(pin: dict, launcher_file: Path | None = None) -> bytes:
    """The pinned launcher, from a local copy or its release URL, by hash."""
    if launcher_file is not None:
        data = Path(launcher_file).read_bytes()
    else:
        import urllib.request

        with urllib.request.urlopen(pin["url"], timeout=60) as response:
            data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != pin["sha256"]:
        raise ValueError(
            f"pinned launcher hash mismatch: got {digest}, {LAUNCHER_PIN} says {pin['sha256']}"
        )
    return data


def pin_windows_launcher(
    bundle: Path,
    pin: dict,
    launcher_file: Path | None = None,
    require: bool = False,
    candidate_dir: Path | None = None,
) -> str:
    """Swap the freshly built launcher for the pinned one.

    The fresh one is kept in candidate_dir when given: a new generation is
    published from it. Returns a short description of what shipped.
    """
    executable = bundle / f"{COMPANION}.exe"
    if not (bundle / f"{COMPANION}.pkg").is_file():
        raise ValueError(f"the Windows build has no {COMPANION}.pkg beside the exe")
    built = executable.read_bytes()
    built_digest = hashlib.sha256(built).hexdigest()
    print(f"built Windows launcher: {built_digest} ({len(built)} bytes)")
    if candidate_dir is not None:
        candidate_dir = Path(candidate_dir)
        candidate_dir.mkdir(parents=True, exist_ok=True)
        (candidate_dir / f"{COMPANION}.exe").write_bytes(built)
        (candidate_dir / "SHA256").write_text(
            f"{built_digest}  {COMPANION}.exe\n", encoding="utf-8", newline="\n"
        )
    if pin["sha256"] is None:
        if require:
            raise ValueError(
                f"{LAUNCHER_PIN} pins no launcher, and this build requires one. "
                "Publish a launcher first; see docs/releases.md."
            )
        print("WARNING: no pinned launcher; shipping the freshly built one")
        return f"unpinned {built_digest}"
    executable.write_bytes(pinned_launcher_bytes(pin, launcher_file))
    same = "identical to" if built_digest == pin["sha256"] else "replacing"
    print(f"pinned Windows launcher {pin['sha256']} ({same} the fresh build)")
    return f"pinned {pin['sha256']}"


def check_windows_launcher(executable: Path, pin: dict) -> None:
    """A Windows companion is the launcher plus its .pkg, and when a launcher is
    pinned the shipped exe must be exactly it. The smoke test runs this on the
    extracted archive, so it also gates what users download."""
    package = executable.with_suffix(".pkg")
    if not package.is_file():
        raise ValueError(f"{package.name} missing beside the exe")
    if pin["sha256"] is not None:
        digest = sha256(executable)
        if digest != pin["sha256"]:
            raise ValueError(f"shipped launcher {digest} is not the pinned {pin['sha256']}")


def host_platform(system: str | None = None, machine: str | None = None) -> str:
    """The companion platform this computer builds: Cartouche's name for it."""
    system = system if system is not None else sys.platform
    machine = (machine if machine is not None else platform.machine()).lower()
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
    if system.startswith("win") and arch == "x64":
        return WINDOWS_PLATFORM
    if system == "darwin" and arch is not None:
        return f"macos-{arch}"
    if system.startswith("linux") and arch == "x64":
        return "linux-x64"
    raise ValueError(f"no companion build for {system} on {machine}")


def companion_name(version: str, platform_name: str = WINDOWS_PLATFORM) -> str:
    return f"{COMPANION}-companion-{version}-{platform_name}.zip"


def executable_name(platform_name: str) -> str:
    """The companion's program file: an .exe on Windows only."""
    return f"{COMPANION}.exe" if platform_name == WINDOWS_PLATFORM else COMPANION


# Smoke tests. They speak MCP's JSON-RPC over stdio themselves, so the Python
# that runs them needs no MCP SDK (a release runner's has none).


def mcp_tool_names(
    command: list, env: dict | None = None, cwd: Path | None = None, timeout: float = 60
) -> set[str]:
    """Start an MCP server over stdio, initialize it and list its tools."""
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "release-smoke", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    tools: set[str] | None = None
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as errors:
        process = subprocess.Popen(
            [str(part) for part in command],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            text=True,
            encoding="utf-8",
            cwd=cwd,
            env=env,
        )
        responses: queue.Queue = queue.Queue()

        def read_responses() -> None:
            for line in process.stdout:
                responses.put(line)
            responses.put(None)

        reader = threading.Thread(target=read_responses, daemon=True)
        reader.start()

        def stderr_tail() -> str:
            errors.seek(0)
            return errors.read()[-2000:]

        try:
            for message in messages:
                process.stdin.write(json.dumps(message) + "\n")
                process.stdin.flush()
                if "id" not in message:
                    continue
                method = message["method"]
                while True:
                    try:
                        line = responses.get(timeout=timeout)
                    except queue.Empty:
                        raise ValueError(f"no MCP answer to {method} in {timeout} s") from None
                    if line is None:
                        raise ValueError(f"MCP server exited before {method}: {stderr_tail()}")
                    response = json.loads(line)
                    if response.get("id") == message["id"]:
                        break
                if "result" not in response:
                    raise ValueError(f"MCP {method} failed: {response}")
                if method == "tools/list":
                    if response["result"].get("nextCursor"):
                        raise ValueError("tools/list is paginated; the smoke test lists one page")
                    tools = {tool["name"] for tool in response["result"]["tools"]}
            process.stdin.close()
            if process.wait(timeout=30) != 0:
                raise ValueError(f"MCP server exited unsuccessfully: {stderr_tail()}")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=30)
            process.stdout.close()
            reader.join(timeout=5)
    if tools is None:
        raise ValueError("the MCP server listed no tools")
    return tools


def _scratch_env(scratch: str) -> dict:
    """The environment without Python overrides, its home in a scratch folder:
    a smoke test never touches the user's state or client settings."""
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        env.pop(key, None)
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        env[key] = scratch
    return env


def _check_tools(tools: set[str], what: str) -> set[str]:
    if tools != EXPECTED_TOOLS:
        raise ValueError(
            f"{what} listed unexpected {sorted(tools - EXPECTED_TOOLS)} "
            f"and lacks {sorted(EXPECTED_TOOLS - tools)}"
        )
    return tools


def smoke(wheel: Path, root: Path = ROOT) -> set[str]:
    """Install the wheel and its locked dependencies into a fresh environment
    and list the server's tools."""
    with tempfile.TemporaryDirectory(prefix="wd-mcp-smoke-") as temporary:
        environment = Path(temporary) / "venv"
        fresh_venv(environment)
        python = _env_python(environment)
        # The locked pip first: an older one refuses a hash-checked wheel URL.
        locked_pip = Path(temporary) / "pip-requirement.txt"
        locked_pip.write_text(locked_requirement(root, "pip"), encoding="utf-8")
        run(python, "-m", "pip", "-q", "install", "--require-hashes", "-r", locked_pip)
        run(python, "-m", "pip", "-q", *runtime_install_args(root, wheel, Path(temporary)))
        scratch = Path(temporary) / "home"
        scratch.mkdir()
        tools = mcp_tool_names(
            [python, "-m", "worldmap_mcp"], env=_scratch_env(str(scratch)), cwd=scratch
        )
    return _check_tools(tools, wheel.name)


def check_companion_payload(bundle: Path, root: Path = ROOT) -> None:
    """The frozen companion carries this release: its package metadata, the
    bridge mod and the skills, byte for byte."""
    version = check_versions(root)
    metadata = list(bundle.rglob("worldmap_mcp-*.dist-info/METADATA"))
    if len(metadata) != 1:
        raise ValueError(f"expected one package metadata in the companion, found {len(metadata)}")
    found = re.search(r"(?m)^Version: (\S+)$", metadata[0].read_text(encoding="utf-8"))
    if found is None or found.group(1) != version:
        shipped = found.group(1) if found else None
        raise ValueError(f"companion version {shipped} is not this release's {version}")
    payloads = [p for p in bundle.rglob("bridge_payload") if p.is_dir()]
    if len(payloads) != 1:
        raise ValueError("frozen bridge payload missing or duplicated")
    payload = payloads[0]
    for name in MOD_FILES:
        shipped = payload / name
        if not shipped.is_file() or shipped.read_bytes() != (root / "bridge" / name).read_bytes():
            raise ValueError(f"frozen bridge payload mismatch: {name}")
    skills = payload.parent / "skills_payload"
    packed = sorted(
        path.relative_to(skills).as_posix() for path in skills.rglob("*") if path.is_file()
    )
    if packed != _skill_files(root):
        raise ValueError(f"frozen skills differ from skills/: {packed}")
    for name in packed:
        if (skills / name).read_bytes() != (root / "skills" / name).read_bytes():
            raise ValueError(f"frozen skills payload mismatch: {name}")


def smoke_companion(executable: Path, root: Path = ROOT) -> set[str]:
    """Check a frozen companion's launcher, payload, CLI and MCP startup."""
    executable = executable.resolve()
    if executable.suffix == ".exe":
        check_windows_launcher(executable, load_launcher_pin(root))
    else:
        check_posix_bundle(executable.parent)
    check_companion_payload(executable.parent, root)
    with tempfile.TemporaryDirectory(prefix="wd-mcp-companion-smoke-") as scratch:
        env = _scratch_env(scratch)
        invalid = subprocess.run(
            [str(executable), "invalid-release-smoke-command"],
            cwd=scratch,
            env=env,
            capture_output=True,
            timeout=60,
            check=False,
        )
        if invalid.returncode == 0:
            raise ValueError("the companion accepted an invalid command")
        tools = mcp_tool_names([executable], env=env, cwd=Path(scratch))
    return _check_tools(tools, executable.name)


def check_posix_bundle(bundle: Path, system: str | None = None) -> None:
    """A macOS or Linux companion: no symbolic links (Cartouche refuses them),
    and its program and shortcuts executable."""
    links = sorted(p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_symlink())
    if links:
        raise ValueError(f"the companion holds symbolic links: {links[:5]}")
    for name in (COMPANION, *(shortcut_file(n, False) for n in shortcuts(system))):
        path = bundle / name
        if not path.is_file() or not os.access(path, os.X_OK):
            raise ValueError(f"{name} is missing or not executable in the companion")


# Clickable entry points beside the companion: no PATH change, no installer.
SHORTCUTS = {
    "Install the bridge": "install",
    "Connect Claude Code": "register claude-code",
    "Connect Codex": "register codex",
    "Connect Claude Desktop": "register claude-desktop",
    "Connect Cursor": "register cursor",
    "Connect VS Code": "register vscode",
    "Check connection": "ping",
}


# Linux has no Claude Desktop shortcut: `register claude-desktop` handles its
# config file on Windows and macOS only.
LINUX_SKIPPED_SHORTCUTS = ("Connect Claude Desktop",)


def shortcuts(system: str | None = None) -> dict[str, str]:
    """The shortcuts a companion for this system (sys.platform's name) carries."""
    system = system if system is not None else sys.platform
    if system.startswith("linux"):
        return {k: v for k, v in SHORTCUTS.items() if k not in LINUX_SKIPPED_SHORTCUTS}
    return dict(SHORTCUTS)


def shortcut_file(name: str, windows: bool) -> str:
    """A shortcut's file name: .cmd on Windows, .command on macOS and Linux
    (Finder opens it in Terminal; a Linux file manager runs it as a program
    once allowed, or it runs from a terminal)."""
    return f"{name}.cmd" if windows else f"{name}.command"


def write_shortcuts(bundle: Path, windows: bool = True, system: str | None = None) -> None:
    for name, arguments in (SHORTCUTS if windows else shortcuts(system)).items():
        target = bundle / shortcut_file(name, windows)
        if windows:
            content = (
                "@echo off\nsetlocal DisableDelayedExpansion\n"
                f'"%~dp0{COMPANION}.exe" {arguments}\n'
                'set "wd_result=%errorlevel%"\n'
                "echo.\npause\nexit /b %wd_result%\n"
            )
            target.write_text(content, encoding="utf-8", newline="\r\n")
            continue
        # Run from the shortcut's own folder, by absolute path: `register`
        # records the program's path in the AI app's settings.
        content = (
            "#!/bin/sh\n"
            'here="$(cd "$(dirname "$0")" && pwd)" || exit 1\n'
            f'"$here/{COMPANION}" {arguments}\n'
            "status=$?\n"
            "echo\n"
            "printf 'Press Return to close this window. '\n"
            "read -r _\n"
            'exit "$status"\n'
        )
        target.write_text(content, encoding="utf-8", newline="\n")
        target.chmod(0o755)


def replace_symlinks(bundle: Path) -> list[str]:
    """Replace every symbolic link in the bundle with a copy of what it points
    to. Cartouche refuses a companion ZIP with links, and PyInstaller's macOS
    output has them (Python.framework's layout, a library's versioned names).
    A link that leaves the bundle, or dangles, is refused. Returns the links
    replaced, relative to the bundle."""
    root = bundle.resolve()
    replaced = []
    while True:
        links = sorted((p for p in bundle.rglob("*") if p.is_symlink()), key=lambda p: len(p.parts))
        if not links:
            return replaced
        link = links[0]
        target = link.resolve()
        if not target.is_relative_to(root) or not target.exists():
            raise ValueError(f"{link.relative_to(bundle)} links outside the companion")
        link.unlink()
        if target.is_dir():
            # Links inside the copy are copies too, by the loop's next rounds.
            shutil.copytree(target, link, symlinks=True)
        else:
            shutil.copy2(target, link)
        replaced.append(link.relative_to(bundle).as_posix())


def zip_folder(folder: Path, archive: Path) -> None:
    """ZIP one folder as the archive's single top folder, keeping each file's
    Unix mode (so programs stay executable once unpacked) and refusing
    symbolic links."""
    partial = archive.with_name(archive.name + ".partial")
    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as zipped:
        for path in [folder, *sorted(folder.rglob("*"))]:
            if path.is_symlink():
                raise ValueError(f"{path} is a symbolic link; the companion ZIP refuses them")
            name = Path(folder.name, path.relative_to(folder)).as_posix()
            zipped.write(path, name)
    partial.replace(archive)


def freeze_companion(
    root: Path,
    python: Path,
    wheel: Path,
    work: Path,
    launcher: dict,
    launcher_file: Path | None,
    require_pinned_launcher: bool,
    launcher_candidate: Path | None,
) -> Path:
    """The one-folder companion for this computer, built from the installed
    wheel. On Windows its launcher is the pinned one."""
    windows = os.name == "nt"
    run(python, "-m", "pip", *runtime_install_args(root, wheel, work))
    # Python 3.11 environments include setuptools. PyInstaller then bundles
    # its pkg_resources runtime hook, which fails to import in the frozen
    # companion; nothing at runtime needs setuptools.
    run(python, "-m", "pip", "uninstall", "--yes", "setuptools")
    entry = work / "launcher.py"
    entry.write_text(
        "from worldmap_mcp.cli import main\n"
        "if __name__ == '__main__':\n    raise SystemExit(main())\n",
        encoding="utf-8",
    )
    run(
        python,
        "-m",
        "PyInstaller.utils.cliutils.makespec",
        "--onedir",
        "--name",
        COMPANION,
        "--collect-all",
        "worldmap_mcp",
        "--collect-data",
        "mcp",
        "--copy-metadata",
        "worldmap-mcp",
        "--specpath",
        work,
        *(windows_pyinstaller_args(root, work, launcher) if windows else []),
        entry,
        cwd=work,
    )
    spec = work / f"{COMPANION}.spec"
    env = dict(os.environ)
    if windows:
        windows_spec(spec)
        # A fixed PE timestamp, so a rebuild with an unchanged toolchain makes a
        # byte-identical launcher.
        env["SOURCE_DATE_EPOCH"] = str(launcher["build_timestamp"])
    run(
        python,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        work / "dist",
        "--workpath",
        work / "pyinstaller",
        spec,
        cwd=work,
        env=env,
    )
    bundle = work / "dist" / COMPANION
    for provenance in bundle.rglob("direct_url.json"):
        # pip records the temporary wheel path; it is not runtime metadata.
        provenance.unlink()
    if windows:
        pin_windows_launcher(
            bundle, launcher, launcher_file, require_pinned_launcher, launcher_candidate
        )
    else:
        replaced = replace_symlinks(bundle)
        if replaced:
            print(f"replaced {len(replaced)} symbolic links with copies: {replaced[:5]}")
    shutil.copy2(root / "LICENSE", bundle / "LICENSE")
    # MIT asks each upstream notice to travel with its derived code.
    shutil.copy2(root / "NOTICE.md", bundle / "NOTICE.md")
    shutil.copy2(python_runtime_license(), bundle / "PYTHON-LICENSE.txt")
    shutil.copy2(root / "packaging/INSTALL.txt", bundle / "INSTALL.txt")
    write_shortcuts(bundle, windows)
    # Every dependency's own licence and notice files, and their versions.
    run(python, root / "packaging/collect_notices.py", bundle)
    return bundle


def _extract_keeping_modes(zipped: zipfile.ZipFile, target: Path) -> None:
    """Unpack as Cartouche does: refuse symbolic links, and keep a file's
    executable bits (zipfile's extractall drops them)."""
    for info in zipped.infolist():
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise ValueError(f"{info.filename} is a symbolic link; Cartouche refuses those")
        path = Path(zipped.extract(info, target))
        if not info.is_dir() and mode & 0o111 and os.name != "nt":
            path.chmod(0o755)


def _extract_single_folder(archive: Path, destination: Path) -> None:
    """Unpack a ZIP holding one top folder as `destination`."""
    staging = destination.parent / (destination.name + "-staging")
    staging.mkdir(parents=True)
    with zipfile.ZipFile(archive) as zipped:
        _extract_keeping_modes(zipped, staging)
    folders = [p for p in staging.iterdir()]
    if len(folders) != 1 or not folders[0].is_dir():
        raise ValueError(f"{archive.name} must hold exactly one top folder")
    folders[0].rename(destination)
    staging.rmdir()


def smoke_companion_archive(archive: Path, root: Path = ROOT) -> set[str]:
    """Extract the companion archive as a user would, and smoke-test it."""
    with tempfile.TemporaryDirectory(prefix="wd-mcp-extracted-") as temporary:
        folder = Path(temporary) / COMPANION
        _extract_single_folder(archive, folder)
        return smoke_companion(folder / executable_name(companion_platform(archive)), root)


# The Claude desktop extension (.mcpb): the Windows companion in a bundle the
# Claude desktop app installs with a click, and starts itself.
MCPB_DESCRIPTION = (
    "Worldmap MCP, an MCP server for Wonderdraft: lets Claude and other AI assistants "
    "build fantasy world maps in Wonderdraft. Unofficial and free."
)


def mcpb_name(version: str) -> str:
    return f"{COMPANION}-{version}.mcpb"


def mcpb_manifest(version: str) -> dict:
    executable = f"server/{COMPANION}.exe"
    site = f"https://github.com/{PUBLIC_REPO}"
    return {
        "manifest_version": "0.3",
        "name": COMPANION,
        "display_name": "Worldmap MCP",
        "version": version,
        "description": MCPB_DESCRIPTION,
        "long_description": (
            "Needs your own copy of Wonderdraft 1.1.8.2 on Windows, with Cartouche (the "
            "mod loader for Wonderdraft) and the Worldmap MCP mod installed, and a map "
            "open. Install the mod with Cartouche's Install Mod..., from the mod ZIP or "
            "the mod.json link on the release page. Worldmap MCP is not made or endorsed "
            "by Megasploot or Tailwind Games, LLC, and includes no Wonderdraft software "
            "or art."
        ),
        "author": {"name": "thekannen", "url": site},
        "homepage": site,
        "documentation": "https://knownframe.com/worldmap-mcp/docs/",
        "support": "https://knownframe.com/worldmap-mcp/docs/troubleshooting/",
        "privacy_policies": ["https://knownframe.com/worldmap-mcp/docs/privacy/"],
        "repository": {"type": "git", "url": site},
        "license": "MIT",
        "icon": "icon.png",
        "keywords": ["wonderdraft", "fantasy map", "world map", "worldbuilding", "map"],
        "server": {
            "type": "binary",
            "entry_point": executable,
            "mcp_config": {"command": "${__dirname}/" + executable, "args": [], "env": {}},
        },
        "tools_generated": True,
        "compatibility": {"platforms": ["win32"]},
    }


def build_mcpb(companion: Path, out: Path, version: str, run_smoke: bool = True) -> Path:
    """Wrap the companion archive as a Claude desktop extension."""
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    target = out / mcpb_name(version)
    if target.exists():
        raise ValueError(f"{target.name} already exists")
    icon = ROOT / "packaging" / "icon.png"
    with tempfile.TemporaryDirectory(prefix="wd-mcp-mcpb-") as temporary:
        work = Path(temporary)
        stage = work / "bundle"
        stage.mkdir()
        _extract_single_folder(companion, stage / "server")
        if any(p.is_symlink() for p in stage.rglob("*")):
            raise ValueError("the companion holds symlinks; a bundle must not")
        shutil.copy2(icon, stage / "icon.png")
        (stage / "manifest.json").write_text(
            json.dumps(mcpb_manifest(version), indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        partial = work / target.name
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted(stage.rglob("*")):
                if path.is_file():
                    bundle.write(path, path.relative_to(stage).as_posix())
        shutil.move(str(partial), target)
    if run_smoke:
        smoke_mcpb(target)
    return target


def smoke_mcpb(bundle_path: Path, root: Path = ROOT) -> set[str] | None:
    """Unpack a bundle the way the Claude desktop app does and start its companion."""
    version = check_versions(root)
    with tempfile.TemporaryDirectory(prefix="wd-mcp-mcpb-smoke-") as temporary:
        unpacked = Path(temporary)
        with zipfile.ZipFile(bundle_path) as bundle:
            bundle.extractall(unpacked)
        manifest = json.loads((unpacked / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("version") != version:
            raise ValueError(f"bundle version {manifest.get('version')} is not this release's")
        if manifest != mcpb_manifest(version):
            raise ValueError("the bundle's manifest.json is not this release's")
        if (unpacked / "icon.png").read_bytes() != (root / "packaging/icon.png").read_bytes():
            raise ValueError("the bundle's icon is not packaging/icon.png")
        if os.name != "nt":
            print("the bundle's companion is for Windows; not started here")
            return None
        return smoke_companion(unpacked / "server" / f"{COMPANION}.exe", root)


def _stage_sources(root: Path, stage: Path) -> Path:
    """Copy exactly what a build needs into a fresh tree: never build from the
    developer's checkout, with its caches and stray files."""
    unexpected = {p.name for p in (root / "server/worldmap_mcp").glob("*.py")} - set(SERVER_FILES)
    if unexpected:
        raise ValueError(f"unexpected server source files: {sorted(unexpected)}")
    package = stage / "server" / "worldmap_mcp"
    package.mkdir(parents=True)
    for name in SERVER_FILES:
        shutil.copy2(root / "server/worldmap_mcp" / name, package / name)
    for name in ("pyproject.toml", "hatch_build.py", *PACKAGE_TEXTS):
        shutil.copy2(root / "server" / name, stage / "server" / name)
    (stage / "bridge").mkdir()
    for name in MOD_FILES:
        shutil.copy2(root / "bridge" / name, stage / "bridge" / name)
    for name in _skill_files(root):
        target = stage / "skills" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / "skills" / name, target)
    return stage


def build(
    root: Path,
    out: Path,
    tag: str | None = None,
    run_smoke: bool = True,
    download_url: str | None = None,
    cartouche: Path | None = None,
    companion: bool = False,
    mcpb: bool = False,
    launcher_file: Path | None = None,
    require_pinned_launcher: bool = False,
    launcher_candidate: Path | None = None,
    stock_bootloader: bool = False,
) -> list[Path]:
    # Refuse a combination that cannot work before a multi-minute build.
    needs_companion = mcpb or launcher_file or require_pinned_launcher or launcher_candidate
    if needs_companion and not companion:
        raise ValueError("--mcpb and the launcher options need --companion")
    windows = os.name == "nt"
    if companion and not windows and (needs_companion or stock_bootloader):
        raise ValueError("--mcpb and the launcher and bootloader options are for Windows builds")
    build_platform = host_platform() if companion else None
    if stock_bootloader and (tag or launcher_candidate or require_pinned_launcher):
        raise ValueError(
            "--stock-bootloader is for local test builds: a tagged build and a launcher "
            "candidate compile their own bootloader"
        )
    version = check_versions(root, tag)
    # Read the pin before the build, so a stale one fails first.
    launcher = load_launcher_pin(root) if companion and windows else None
    text = [root / "packaging" / "INSTALL.txt", *(root / n for n in ARCHIVE_TEXT[1:])]
    require_lf([*text, root / "bridge" / "worldmap_mcp_bridge.gd"])
    require_lf([root / "skills" / name for name in _skill_files(root)])
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    artifacts: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="wd-mcp-build-") as temporary:
        work = Path(temporary)
        stage = _stage_sources(root, work / "source")
        # A fresh environment with the locked build tools, never the
        # developer's: what ships is built from the staged sources alone.
        environment = work / "venv"
        fresh_venv(environment)
        python = _env_python(environment)
        run(python, "-m", "pip", "-q", *build_tool_install_args(root))
        if companion and windows and not stock_bootloader:
            compile_windows_bootloader(root, python, work)
        # With neither --sdist nor --wheel, build makes the source archive and
        # then the wheel from it, which proves the archive is complete.
        built = work / "packages"
        run(python, "-m", "build", "--no-isolation", "--outdir", built, stage / "server")
        stem = f"worldmap_mcp-{version}"
        for name in (f"{stem}-py3-none-any.whl", f"{stem}.tar.gz"):
            if not (built / name).is_file():
                raise ValueError(f"expected package missing: {name}")
            shutil.copy2(built / name, out / name)
        wheel, sdist = out / f"{stem}-py3-none-any.whl", out / f"{stem}.tar.gz"
        validate_wheel(root, wheel)
        check_sdist(root, sdist)
        if run_smoke:
            print(f"smoke: {len(smoke(wheel, root))} tools")
        artifacts += [wheel, sdist]
        mod_zip = build_mod_zip(root, out)
        checked = cartouche_validate(mod_zip, find_cartouche(cartouche))
        if checked:
            print(checked)
        artifacts.append(mod_zip)
        companion_archive: Path | None = None
        if companion:
            bundle = freeze_companion(
                root,
                python,
                wheel,
                work,
                launcher,
                launcher_file,
                require_pinned_launcher,
                launcher_candidate,
            )
            archive = out / companion_name(version, build_platform)
            archive.unlink(missing_ok=True)
            zip_folder(bundle, archive)
            if run_smoke:
                print(f"companion smoke: {len(smoke_companion_archive(archive, root))} tools")
            artifacts.append(archive)
            companion_archive = archive
            if mcpb:
                target = out / mcpb_name(version)
                target.unlink(missing_ok=True)
                artifacts.append(build_mcpb(archive, out, version, run_smoke))
        # After the companion exists: the manifest declares its hash.
        manifest, note = write_release_manifest(
            root, mod_zip, download_url, [companion_archive] if companion_archive else None
        )
        if note:
            print(note)
        artifacts.append(manifest)
    sums = out / "SHA256SUMS"
    sums.write_text(
        "".join(f"{sha256(p)}  {p.name}\n" for p in artifacts), encoding="utf-8", newline="\n"
    )
    return [*artifacts, sums]


def smoke_path(path: Path) -> set[str]:
    """Smoke-test a built file by kind: wheel, companion (exe or archive), bundle."""
    if path.suffix == ".whl":
        return smoke(path)
    if path.suffix == ".mcpb":
        tools = smoke_mcpb(path)
        if tools is None:
            raise ValueError("the bundle's companion cannot start on this computer")
        return tools
    if path.suffix == ".zip":
        return smoke_companion_archive(path)
    if path.suffix == ".exe" or path.name == COMPANION:
        return smoke_companion(path)
    raise ValueError(f"cannot smoke-test {path.name}: expected .whl, .exe, .zip or .mcpb")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release.py")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check")
    check.add_argument("--tag")
    sub.add_parser("set-version").add_argument("version")
    build_parser = sub.add_parser("build")
    build_parser.add_argument("--out", type=Path, required=True)
    build_parser.add_argument("--tag")
    build_parser.add_argument("--no-smoke", action="store_true")
    build_parser.add_argument("--download-url", help="the mod ZIP's https:// release address")
    build_parser.add_argument("--cartouche", type=Path, help="Cartouche's cartouche.exe")
    build_parser.add_argument(
        "--companion", action="store_true", help="also build the companion for this computer"
    )
    build_parser.add_argument(
        "--mcpb", action="store_true", help="also wrap the companion as a Claude desktop .mcpb"
    )
    build_parser.add_argument(
        "--launcher",
        type=Path,
        help="a local copy of the pinned launcher, used instead of downloading it (hash-checked)",
    )
    build_parser.add_argument(
        "--require-pinned-launcher",
        action="store_true",
        help="fail unless packaging/windows-launcher.json pins a launcher (tagged builds)",
    )
    build_parser.add_argument(
        "--launcher-candidate", type=Path, help="keep the freshly built launcher and its hash here"
    )
    build_parser.add_argument(
        "--stock-bootloader",
        action="store_true",
        help="local test builds only: skip compiling PyInstaller's bootloader (needs MSVC)",
    )
    smoke_parser = sub.add_parser("smoke", help="smoke-test a built .whl, companion or .mcpb")
    smoke_parser.add_argument("path", type=Path)
    constraints = sub.add_parser(
        "version-constraints", help="write the runtime constraints without hashes"
    )
    constraints.add_argument("--out", type=Path, required=True)
    mod_parser = sub.add_parser("mod-zip")
    mod_parser.add_argument("--out", type=Path, required=True)
    mod_parser.add_argument("--download-url", help="the mod ZIP's https:// release address")
    mod_parser.add_argument("--cartouche", type=Path, help="Cartouche's cartouche.exe")
    listing = sub.add_parser("check-listing", help="the community list's checks, after release")
    listing.add_argument("repo", help="the public repository, owner/name")
    listing.add_argument("--cartouche", type=Path, help="Cartouche's cartouche.exe")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            print(f"version {check_versions(ROOT, args.tag)}")
        elif args.command == "set-version":
            set_version(ROOT, args.version)
            print(f"set version {args.version}")
        elif args.command == "smoke":
            print(f"smoke passed: {len(smoke_path(args.path.resolve()))} tools")
        elif args.command == "version-constraints":
            args.out.write_text(version_constraints(ROOT), encoding="utf-8", newline="\n")
        elif args.command == "check-listing":
            problem = check_listing(args.repo, find_cartouche(args.cartouche))
            print(problem or "check-listing passed")
        elif args.command == "mod-zip":
            archive = build_mod_zip(ROOT, args.out.resolve())
            checked = cartouche_validate(archive, find_cartouche(args.cartouche))
            if checked:
                print(checked)
            manifest, note = write_release_manifest(ROOT, archive, args.download_url)
            print(archive)
            print(manifest)
            if note:
                print(note)
        else:
            built = build(
                ROOT,
                args.out,
                args.tag,
                run_smoke=not args.no_smoke,
                download_url=args.download_url,
                cartouche=args.cartouche,
                companion=args.companion,
                mcpb=args.mcpb,
                launcher_file=args.launcher,
                require_pinned_launcher=args.require_pinned_launcher,
                launcher_candidate=args.launcher_candidate,
                stock_bootloader=args.stock_bootloader,
            )
            for path in built:
                print(path)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"release.py {args.command} failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
