"""Version, build and smoke-test release packages.

One version kept in step across the package, the server and the bridge;
a tag check; an allowlisted payload; LF text; checksums; and a smoke test
that installs the built wheel into a fresh environment and lists its MCP
tools.

    python tools/release.py check [--tag vX.Y.Z]
    python tools/release.py set-version X.Y.Z
    python tools/release.py build --out DIR [--tag vX.Y.Z] [--no-smoke]"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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
EXPECTED_TOOLS = {
    "ping",
    "export_uvtt",
    "layer_presets",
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


def write_release_manifest(root: Path, archive: Path, download_url: str | None) -> tuple[Path, str]:
    """The release mod.json beside the mod ZIP (Cartouche's sharing guide): the
    manifest plus "download" and "sha256". Without a URL "download" is left
    out and the note says so: Cartouche needs it to install from a link."""
    manifest = json.loads((root / "bridge" / "mod.json").read_text(encoding="utf-8"))
    note = ""
    if download_url is None:
        note = (
            "the release mod.json has no download: pass --download-url with the ZIP's "
            "https:// release address once the public repository exists"
        )
    else:
        parts = urlsplit(download_url)
        plain = download_url == download_url.strip() and " " not in download_url
        if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc or not plain:
            raise ValueError(f"--download-url must be a plain https:// address: {download_url}")
        manifest["download"] = download_url
    manifest["sha256"] = sha256(archive)
    path = archive.parent / "mod.json"
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path, note


def _env_python(environment: Path) -> Path:
    return environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


async def _list_tools(python: Path) -> set[str]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=str(python), args=["-m", "worldmap_mcp"])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        return {tool.name for tool in (await session.list_tools()).tools}


def smoke(wheel: Path) -> set[str]:
    """Install the wheel into a fresh environment and list the server's tools."""
    with tempfile.TemporaryDirectory(prefix="wd-mcp-smoke-") as temporary:
        environment = Path(temporary) / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        python = _env_python(environment)
        subprocess.run([python, "-m", "pip", "install", "-q", str(wheel)], check=True)
        tools = asyncio.run(_list_tools(python))
    if tools != EXPECTED_TOOLS:
        raise ValueError(f"smoke test listed {sorted(tools)}, expected {sorted(EXPECTED_TOOLS)}")
    return tools


def build(
    root: Path,
    out: Path,
    tag: str | None = None,
    run_smoke: bool = True,
    download_url: str | None = None,
    cartouche: Path | None = None,
) -> list[Path]:
    version = check_versions(root, tag)
    unexpected = {p.name for p in (root / "server/worldmap_mcp").glob("*.py")} - set(SERVER_FILES)
    if unexpected:
        raise ValueError(f"unexpected server source files: {sorted(unexpected)}")
    text = [root / "packaging" / "INSTALL.txt", *(root / n for n in ARCHIVE_TEXT[1:])]
    require_lf([*text, root / "bridge" / "worldmap_mcp_bridge.gd"])
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="wd-mcp-build-") as temporary:
        # A fresh environment, never the developer's: what ships is built from
        # the staged sources alone, as battlemap-mcp's builder does.
        environment = Path(temporary) / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        wheels = Path(temporary) / "wheels"
        subprocess.run(
            [_env_python(environment), "-m", "pip", "wheel", "--no-deps", "-q", "-w", wheels, "."],
            cwd=root / "server",
            check=True,
        )
        built = list(wheels.glob("worldmap_mcp-*.whl"))
        if len(built) != 1:
            raise ValueError(f"expected one wheel, got {built}")
        wheel = out / built[0].name
        shutil.copy2(built[0], wheel)
    if wheel.name != f"worldmap_mcp-{version}-py3-none-any.whl":
        raise ValueError(f"unexpected wheel name {wheel.name}")
    validate_wheel(root, wheel)
    if run_smoke:
        print(f"smoke: {sorted(smoke(wheel))}")
    archive = out / f"worldmap-mcp-{version}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zipped:
        zipped.write(wheel, wheel.name)
        for path in text:
            zipped.write(path, path.name)
    mod_zip = build_mod_zip(root, out)
    checked = cartouche_validate(mod_zip, find_cartouche(cartouche))
    if checked:
        print(checked)
    manifest, note = write_release_manifest(root, mod_zip, download_url)
    if note:
        print(note)
    sums = out / "SHA256SUMS"
    sums.write_text(
        "".join(f"{sha256(p)}  {p.name}\n" for p in (wheel, archive, mod_zip, manifest)),
        encoding="utf-8",
        newline="\n",
    )
    return [wheel, archive, mod_zip, manifest, sums]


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
            )
            for path in built:
                print(path)
    except (ValueError, subprocess.CalledProcessError) as exc:
        print(f"release.py {args.command} failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
