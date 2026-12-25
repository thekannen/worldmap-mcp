"""MCP server that drives a running Wonderdraft through the bridge."""

from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import random
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import pydantic_core
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import (
    __version__,
    captures,
    coast,
    forests,
    handshake,
    installer,
    landread,
    layout,
    lifecycle,
    mapcheck,
    maplayers,
    ranges,
    roads,
    skills,
    terrain,
    timing,
    updates,
)
from .bridge_client import BridgeClient
from .errors import (
    BridgeCommandError,
    BridgeProtocolError,
    BridgeUnavailableError,
    ValidationError,
    WorldmapMCPError,
    redact_secrets_deep,
)
from .state_paths import state_dir

INSTRUCTIONS = """This server drives a running Wonderdraft that has the worldmap-mcp bridge
loaded. Call ping first.

The map is shared: the user (and other clients) change it between turns.
Re-read it (list_symbols, list_labels, export_map) before saying what's on it.

Map tools: get_status first; they need an open map. Coordinates are map pixels,
origin top-left, y grows down. Find textures with list_symbol_assets and pass
one back verbatim. place_symbol is one undo step. save_map won't replace another
file unless overwrite=true; ask the user first. Map paths are full local paths
(with a drive letter on Windows).

{skills}Building a map: new_map or generate_land / import_land -> fill_land /
brush_stroke / edit_land -> roughen_coast -> carve_river, add_lake ->
shade_shallows -> draw_path -> place_symbols / scatter_symbols ->
add_region -> add_label, add_box, add_windrose -> set_map_style / apply_theme
-> set_grid / set_frame -> export_map. Quick start: new_map(owl=true), sketch
the land, rest_of_the_owl. delete_items and edit_symbols / edit_labels /
edit_paths / edit_regions / clone_symbols / merge_symbols / move_windrose
change what is there. Otherwise
list_panels, tool_options and set_tool_option set any control;
tool_input drives any tool by mouse. Look with screenshot (black? export_map).
read_land and read_map_layers read the map as text.

If ping or get_status has update_available, tell the user its message once a
session."""

# Evals only (evals/runner.py): a baseline run without the skills. The shipped
# server always serves them.
SKILLS_ON = os.environ.get("WORLDMAP_MCP_NO_SKILLS", "") != "1"
SKILLS_LINE = (
    "Map-making procedures: get_skill(). Before building a map, read\n"
    'get_skill(name="worldmap-art-direction") first, then the build loop it links\n'
    "to, and each stage's skill before that stage: worldmap-labels before the\n"
    "first label, worldmap-finishing before colour, title and export. A map is\n"
    "finished only when check_map returns ok and it has a frame, title and\n"
    "scale bar. Part of an existing map: worldmap-region first.\n\n"
)
INSTRUCTIONS = INSTRUCTIONS.replace("{skills}", SKILLS_LINE if SKILLS_ON else "")


mcp = MCPServer("worldmap", instructions=INSTRUCTIONS)
bridge = BridgeClient()


def _model_text(result: Any) -> Any:
    """What a tool result looks like to the model: JSON sent compact.

    Ported from battlemap-mcp: the SDK serialises a returned dict with
    indent=2, which put every number of a nested array on its own line there
    (15,900 characters where 2,857 carried the same data). Images (and their
    captions) pass through as content blocks; strings untouched.
    """
    if isinstance(result, list) and any(isinstance(item, Image) for item in result):
        return result
    if isinstance(result, dict | list):
        return pydantic_core.to_json(result, fallback=str).decode()
    return result


_UNEXPECTED_DETAIL_CHARS = 300


def _unexpected(name: str, exc: Exception) -> WorldmapMCPError:
    """A ToolError naming an exception this package did not anticipate."""
    detail = str(exc).strip() or "no message"
    if len(detail) > _UNEXPECTED_DETAIL_CHARS:
        detail = detail[:_UNEXPECTED_DETAIL_CHARS] + "..."
    return WorldmapMCPError(
        f"{name} failed unexpectedly: {type(exc).__name__}: {detail}. This is a bug in "
        "worldmap-mcp, not in your request; retrying the same call is unlikely to help."
    )


def _after_send(name: str, exc: BridgeUnavailableError) -> BridgeUnavailableError:
    """The same failure, plus how to find out whether the command ran."""
    told = BridgeUnavailableError(
        f"{exc} Do not repeat it blind: Wonderdraft may have done it, or may still be "
        f"busy. Call get_status and get_history (the newest step) to see whether it took "
        f"effect before calling {name} again."
    )
    told.last_command = exc.last_command
    return told


# MCP tool annotations (readOnlyHint, destructiveHint, idempotentHint,
# openWorldHint). Clients and directories read them: Glama's tool scores
# marked every tool down for having none. Every tool is in exactly one group;
# registering an unlisted tool fails at import. A tool that never ships declares
# itself at its own decorator, `@tool(read_only=True)` or `@tool(destructive=True)`,
# so the public export, which removes it, has no name left to strip here.
# Nothing here reaches beyond this computer: openWorldHint is false for all.
# Read-only: changes nothing in Wonderdraft, the map or the user's files (log
# lines, temporary renders and the server's own caches aside).
READ_ONLY_TOOLS = frozenset(
    {
        "check_layout",
        "check_map",
        "get_history",
        "get_overlays",
        "get_skill",
        "get_status",
        "list_asset_packs",
        "list_labels",
        "list_panels",
        "list_path_styles",
        "list_paths",
        "list_recent_maps",
        "list_regions",
        "list_styles",
        "list_symbol_assets",
        "list_symbols",
        "ping",
        "read_land",
        "read_logs",
        "read_map_layers",
        "tool_options",
        "generate_names",
        "measure",
        "dump_map",
    }
)
# Destructive: can remove or replace existing work or files (land, symbols, the
# map's look, a map file, saved presets), or open another map in place of this one.
DESTRUCTIVE_TOOLS = frozenset(
    {
        "apply_theme",
        "create_detail_map",
        "delete_items",
        "edit_land",
        "fill_color",
        "generate_land",
        "import_land",
        "invert_land",
        "merge_symbols",
        "new_map",
        "open_map",
        "randomize_water",
        "label_presets",
        "layer_presets",
        "mark_cells",
        "resize_map",
        "rest_of_the_owl",
        "save_map",
    }
)
# Setters: change state, but the same call twice leaves it as the first did.
IDEMPOTENT_TOOLS = frozenset(
    {
        "edit_labels",
        "edit_paths",
        "edit_regions",
        "move_windrose",
        "select_tool",
        "set_frame",
        "set_grid",
        "set_layers",
        "set_map_style",
        "set_scale_bar",
        "set_sea_level",
        "set_symbol_layers",
        "set_tool_option",
        "set_trace_image",
        "set_verbose",
        "set_view",
        "set_water_color",
        "resample_symbols",
        "set_undo_limit",
        "set_palettes",
        "symbol_rules",
        "hex_crawl",
    }
)
# Everything else adds to the map or writes new files without replacing work:
# placing, drawing, painting, undo/redo, exports and captures.
ADDITIVE_TOOLS = frozenset(
    {
        "add_box",
        "add_label",
        "add_lake",
        "label_symbol",
        "add_region",
        "add_windrose",
        "brush_stroke",
        "carve_river",
        "clone_symbols",
        "draw_path",
        "edit_symbols",
        "export_map",
        "fill_land",
        "place_symbol",
        "place_symbols",
        "redo",
        "roughen_coast",
        "scatter_symbols",
        "screenshot",
        "shade_shallows",
        "tool_input",
        "undo",
        "paint_area",
        "place_image",
        "export_uvtt",
        "export_player_map",
    }
)


def _annotations(name: str) -> ToolAnnotations:
    """The MCP hints for one tool, from the groups above."""
    groups = [
        group
        for group in (READ_ONLY_TOOLS, DESTRUCTIVE_TOOLS, IDEMPOTENT_TOOLS, ADDITIVE_TOOLS)
        if name in group
    ]
    if len(groups) != 1:
        raise RuntimeError(f"tool {name!r} must be in exactly one annotation group")
    read_only = name in READ_ONLY_TOOLS
    return ToolAnnotations(
        read_only_hint=read_only,
        destructive_hint=None if read_only else name in DESTRUCTIVE_TOOLS,
        idempotent_hint=read_only or name in IDEMPOTENT_TOOLS,
        open_world_hint=False,
    )


# Tools that declared their hints at their decorator.
_DECLARED_READ_ONLY: set[str] = set()
_DECLARED_DESTRUCTIVE: set[str] = set()


def tool(
    description: str | None = None, *, read_only: bool = False, destructive: bool = False
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a tool, returning the function unchanged for Python callers.

    Python callers and tests keep getting dicts; only the MCP boundary sees the
    compact text. structured_output=False pins the wire format: one text block,
    no structuredContent sent twice (battlemap-mcp). Every MCP call is timed
    when WORLDMAP_MCP_TIMING_FILE is set (content-free; see timing.py).
    Annotations come from the groups above, unless read_only or destructive
    declares them here.
    """

    def register(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def for_the_model(*args: Any, **kwargs: Any) -> Any:
            with timing.tool_call(fn.__name__):
                try:
                    return _model_text(fn(*args, **kwargs))
                except BridgeUnavailableError as exc:
                    if exc.last_command is None:
                        raise
                    raise _after_send(fn.__name__, exc) from exc
                except ToolError:
                    raise
                except Exception as exc:
                    raise _unexpected(fn.__name__, exc) from exc

        if read_only:
            _DECLARED_READ_ONLY.add(fn.__name__)
            hints = ToolAnnotations(
                read_only_hint=True, idempotent_hint=True, open_world_hint=False
            )
        elif destructive:
            _DECLARED_DESTRUCTIVE.add(fn.__name__)
            hints = ToolAnnotations(
                read_only_hint=False,
                destructive_hint=True,
                idempotent_hint=False,
                open_world_hint=False,
            )
        else:
            hints = _annotations(fn.__name__)
        mcp.add_tool(
            for_the_model, description=description, annotations=hints, structured_output=False
        )
        return fn

    return register


def _probe(cmd: str, **params: Any) -> dict:
    return redact_secrets_deep(bridge.request(cmd, **params))


@tool()
def ping() -> dict:
    """Check the bridge is up. Reports bridge, protocol, dev_probes, Godot version,
    and bridge_current: whether the running bridge is this version's script.
    warning, when the mod and this server differ, says which is older and how to
    update it: tell the user. update_available: a newer release is out, and how
    to update."""
    result = bridge.request("ping")
    result["companion_version"] = __version__
    running = result.get("bridge_sha256")
    if running:
        try:
            expected = hashlib.sha256(installer.bridge_source().read_bytes()).hexdigest()
        except (OSError, installer.InstallError):
            expected = None
        result["bridge_current"] = expected is not None and running.lower() == expected
        if not result["bridge_current"]:
            result["warning"] = updates.mismatch(__version__, result.get("bridge_version")) or (
                "The bridge Wonderdraft is running is not this version's: close "
                "Wonderdraft, run `worldmap-mcp install` (it updates the Cartouche mod) "
                "and start Wonderdraft again."
            )
    return _with_update_notice(result)


def _with_update_notice(result: dict) -> dict:
    found = updates.available()
    if found is not None and isinstance(result, dict):
        result["update_available"] = found
    return result


# --- map tools ---------------------------------------------------------------


def get_skill(
    name: Annotated[
        str,
        Field(
            description=(
                "A skill name from the listing get_skill() returns. Leave name "
                "and file empty (default) to list the skills."
            )
        ),
    ] = "",
    file: Annotated[
        str,
        Field(
            description=(
                "A file a skill links to at its end (shared references such as "
                "the style bible), instead of a skill. Empty (default) for none."
            )
        ),
    ] = "",
) -> dict | str:
    """Map-making procedures, step by step: planning and art direction, land and
    coasts, terrain (ranges, rivers, forests), settlements and regions, labels,
    finishing, and looking the map over. Call with no arguments to list them
    with when to use each; before building or judging a map, read the one that
    fits: get_skill(name="..."). Each ends with the files it links to (shared
    references such as the style bible and the scoring rubric); read those
    with get_skill(file="..."). Plain markdown comes back."""
    if not name and not file:
        return skills.listing()
    return skills.read(name=name, file=file)


if SKILLS_ON:
    tool()(get_skill)


@tool()
def set_verbose(
    on: Annotated[
        bool,
        Field(
            description=(
                "True logs each request's name, outcome and time (no content) to "
                "the bridge log; false stops it."
            )
        ),
    ],
) -> dict:
    """Switch the bridge's verbose log for this Wonderdraft session: each request's
    name, outcome and time (no content) goes to the bridge log, for a bug report.
    The user sees it in Wonderdraft's Worldmap MCP panel (Mods menu) and can
    switch it off; read it with read_logs. Works while AI edits are paused."""
    return _probe("set_verbose", on=on)


@tool()
def get_status() -> dict:
    """Whether a map is open, its file, size in pixels, unsaved changes, symbol count,
    busy, drawing, `dialog` (an open Wonderdraft dialog that blocks commands,
    e.g. the welcome or an error dialog at start-up: ask the user to close it),
    `last_save` (how the last save_map went), and the user's settings from
    the Worldmap MCP panel in Wonderdraft's Mods menu:
    paused (AI edits paused: edits are refused, looking works; ask the user to
    resume, never work around it), keep_captures and verbose. Only the user changes
    them, except verbose (set_verbose). `mods`: the optional Cartouche mods the
    tools can use (uvtt-export for export_uvtt, advanced-layers for path layers'
    eyes and layer_presets, thin-rivers for 1 px rivers, symbols for
    symbol_rules, hex-crawl for hex_crawl, mark_cells and export_player_map),
    each null when it is off. `player_export`: how the last export_player_map
    went. `river_width`: carve_river's width range {min, max}, read live from the
    river tool: min is 2, or 1 when a mod such as Thin Rivers allows thinner
    rivers. update_available, when a
    newer release is out, says how to update."""
    return _with_update_notice(_probe("status"))


@tool()
def list_symbol_assets(
    search: Annotated[
        str,
        Field(
            description=(
                "Text matched against the texture path or set name, e.g. "
                '"castle", "oak"; empty (default) matches every texture.'
            )
        ),
    ] = "",
    limit: Annotated[int, Field(description="Most rows returned, 1-1000 (default 100).")] = 100,
    offset: Annotated[
        int, Field(description="Items to skip, for paging when `truncated` (default 0).")
    ] = 0,
    sets: Annotated[
        bool,
        Field(
            description=(
                "True lists one row per set (name, type, count, an example) "
                "instead of one per texture (default false)."
            )
        ),
    ] = False,
) -> dict:
    """Symbol, mountain and tree textures Wonderdraft has loaded, matched by path or
    set name (search "castle", "town", "oak", "mountain", "compass"...). Each has
    `size` [w, h]: map pixels at scale 1 (a castle is about 250 px wide, so on a
    1920 px map 0.2-0.4 suits a city). Start with sets=true, and pass a set
    name to scatter_symbols. Pass a returned `texture` to place_symbol verbatim; never
    guess one."""
    params: dict[str, Any] = {"search": search, "limit": limit, "offset": offset}
    if sets:
        params["sets"] = True
    return _probe("list_symbol_assets", **params)


@tool()
def place_symbol(
    texture: Annotated[
        str,
        Field(description=("A `texture` path from list_symbol_assets, verbatim; never guessed.")),
    ],
    x: Annotated[float, Field(description="X of the symbol in map pixels, origin top-left.")],
    y: Annotated[
        float, Field(description="Y of the symbol in map pixels, origin top-left, y grows down.")
    ],
    rotation: Annotated[float, Field(description="Rotation in degrees (default 0).")] = 0,
    scale: Annotated[
        float,
        Field(
            description=("Size multiplier, 0.05 to 20; 1 is the texture's own size (default 1.0).")
        ),
    ] = 1.0,
    mirror: Annotated[bool, Field(description="Flip it left-right (default false).")] = False,
    layer: Annotated[
        int | None,
        Field(
            description=(
                "Symbol layer, a whole number from -5 to 5; higher draws on top. Omit "
                "for Wonderdraft's own choice: 4 inside a box, else 0."
            )
        ),
    ] = None,
    colors: Annotated[
        list[str] | None,
        Field(
            description=(
                'Three "#rrggbb" for a colourable symbol (list_symbol_assets says '
                "colorable). Omit to use the symbol brush's current colours."
            )
        ),
    ] = None,
    mod_rules: Annotated[
        bool,
        Field(
            description=(
                "Follow the user's rules in the Symbols mod, if it is on (see "
                "symbol_rules); false places exactly what you ask for (default true)."
            )
        ),
    ] = True,
) -> dict:
    """Place one symbol at map pixel (x, y). Scale 1 is the texture's own size
    (list_symbol_assets' `size`); layer 1 or more keeps a town visible among
    trees. One undo step. For many, use place_symbols or scatter_symbols.
    With the Symbols mod on, its rules may move the symbol to the middle of its
    grid cell or take it back (placed: 0, taken_back: 1): off the land or on a
    path."""
    return _place(
        "place_symbol",
        mod_rules,
        texture=texture,
        x=x,
        y=y,
        rotation=rotation,
        scale=scale,
        mirror=mirror,
        **_given(layer=layer, colors=colors),
    )


MAX_BATCH = 300


def _rounded(item: dict[str, Any], key: str, default: float, places: int) -> Any:
    """item[key] rounded, or left as is for the bridge to refuse if not a number."""
    value = item.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return value
    return round(value, places)


def _round_points(points: list[list[float]]) -> list[list[float]]:
    """A tenth of a pixel is plenty, and it keeps requests under the bridge's limit."""
    return [[round(float(v), 1) for v in point] for point in points]


@tool()
def place_symbols(
    symbols: Annotated[
        list[dict[str, Any]],
        Field(
            description=(
                "Up to 300 entries {texture, x, y} (map pixels), each with "
                "optional rotation (degrees), scale (0.05-20), mirror and layer "
                "(-5 to 5)."
            )
        ),
    ],
    colors: Annotated[
        list[str] | None,
        Field(
            description=(
                'Three "#rrggbb" for every colourable symbol in the batch. Omit '
                "to use the symbol brush's current colours."
            )
        ),
    ] = None,
    mod_rules: Annotated[
        bool,
        Field(
            description=(
                "Follow the user's rules in the Symbols mod, if it is on (see "
                "symbol_rules); false places exactly what you ask for (default true)."
            )
        ),
    ] = True,
) -> dict:
    """Place up to 300 symbols as ONE undo step. All or nothing: one bad entry
    places none. Higher layers draw on top: put settlements on layer 1 or more
    so forests around them don't hide them. colors go to every colourable
    symbol in the batch (others refuse them). Prefer scatter_symbols for
    forests and mountain ranges. With the Symbols mod on, its rules apply as
    to the user's own brush (symbol_rules): `placed` counts what stayed,
    `taken_back` those in water, on a path, or second in a grid cell, and
    `moved` those snapped to their cell."""
    if len(symbols) > MAX_BATCH:
        raise ValidationError(f"at most {MAX_BATCH} symbols per call; split them up")
    textures: list[str] = []
    rows = []
    for item in symbols:
        texture = item.get("texture")
        if texture not in textures:
            textures.append(texture)
        mirror = item.get("mirror", False)
        if not isinstance(mirror, bool):
            raise ValidationError("mirror must be true or false")

        rows.append(
            [
                textures.index(texture),
                _rounded(item, "x", -1, 1),
                _rounded(item, "y", -1, 1),
                _rounded(item, "rotation", 0, 1),
                _rounded(item, "scale", 1, 3),
                mirror,
                item.get("layer"),
            ]
        )
    return _place(
        "place_symbols", mod_rules, textures=textures, symbols=rows, **_given(colors=colors)
    )


# The Symbols mod colours symbols on the sea from a picture it draws of the
# water; after asking for one, the frames it needs.
SEA_PICTURE_SECONDS = 0.3


def _place(cmd: str, mod_rules: bool, **params: Any) -> dict:
    """place_symbol(s), by the Symbols mod's rules unless told not to."""
    if not isinstance(mod_rules, bool):
        raise ValidationError("mod_rules must be true or false")
    if not mod_rules:
        return _probe(cmd, **params)
    out = _probe(cmd, mod_rules=True, **params)
    if out.get("needs_water"):
        time.sleep(SEA_PICTURE_SECONDS)
        out = _probe(cmd, mod_rules=True, water_ready=True, **params)
    if out.get("sea_tint") is False:
        out["note"] = (
            "symbols on the sea kept the land's tint: the Symbols mod had no picture of "
            "the water, which it draws only while Wonderdraft's window shows"
        )
    return out


def _place_scattered(symbols: list[dict[str, Any]], mod_rules: bool, out: dict[str, Any]) -> None:
    """Place a scatter's symbols and put the count, and what the Symbols mod
    did, into its reply."""
    done = place_symbols(symbols, mod_rules=mod_rules)
    out["placed"] = done["placed"]
    for key in ("taken_back", "moved"):
        if done.get(key):
            out[key] = done[key]
    if done.get("taken_back"):
        out["symbol_rules"] = done["symbol_rules"]
    if done.get("note"):
        _add_note(out, done["note"])


def _add_note(out: dict[str, Any], text: str) -> None:
    out["note"] = f"{out['note']}; {text}" if out.get("note") else text


def _inside(x: float, y: float, polygon: list[list[float]]) -> bool:
    """Even-odd ray cast."""
    inside = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _set_assets(set_name: str) -> list[dict]:
    found = _probe("list_symbol_assets", search=set_name, limit=1000)["assets"]
    assets = [a for a in found if a["set"] == set_name]
    if not assets:
        raise ValidationError(f"no symbols in set {set_name!r}; see list_symbol_assets(sets=true)")
    return assets


def _set_textures(set_name: str) -> list[str]:
    return [a["texture"] for a in _set_assets(set_name)]


SCALE_LIMITS = (0.1, 1.0)


def _texture_assets(textures: list[str]) -> tuple[dict[str, dict], tuple[float, float]]:
    """Each texture's asset row (size, type, radius), looked up through its own
    set (the folder above it): the unfiltered listing is truncated (live: 410
    of 1390). Also Wonderdraft's scale limits."""
    known: dict[str, dict] = {}
    limits = SCALE_LIMITS
    for set_name in sorted({t.rstrip("/").split("/")[-2] for t in textures if "/" in t}):
        found = _probe("list_symbol_assets", search=set_name, limit=1000)
        if found.get("scale_limits"):
            limits = (float(found["scale_limits"][0]), float(found["scale_limits"][1]))
        for a in found["assets"]:
            known[a["texture"]] = a
    return known, limits


def _textures_width(textures: list[str]) -> float:
    """Mean texture width at scale 1; 0 when no size is known."""
    known, _ = _texture_assets(textures)
    return _mean_width([known[t] for t in textures if t in known])


def _mean_width(assets: list[dict]) -> float:
    widths = [a["size"][0] for a in assets if a.get("size")]
    return sum(widths) / len(widths) if widths else 0.0


def _mean_radius(assets: list[dict]) -> float:
    radii = [a["radius"] for a in assets if a.get("radius")]
    return sum(radii) / len(radii) if radii else 0.0


def _mirrorable(texture: str, known: dict[str, dict]) -> bool:
    """Wonderdraft's brush mirrors symbols only: trees and mountains are drawn
    with light from one side and are never flipped."""
    kind = known.get(texture, {}).get("type")
    if kind is None:
        kind = "tree" if "/trees/" in texture else "mountain" if "/mountains/" in texture else ""
    return kind == "symbol"


def _clamp_scale(value: float, limits: tuple[float, float]) -> float:
    return round(min(max(value, limits[0]), limits[1]), 3)


def _limits_text(limits: tuple[float, float]) -> str:
    text = f"Wonderdraft's symbol scale is {limits[0]:g} to {limits[1]:g}"
    if limits[1] < 4:
        text += " (0.05 to 4 with its Unlock Symbol Scale Limits preference)"
    return text


def _occupied(x0: float, y0: float, x1: float, y1: float):
    """A test blocked(x, y) for the symbols already on the map near the box
    [x0, x1] x [y0, y1], as Wonderdraft's brush keeps a new stamp out of
    radius * scale of each shown one, and how many there are; (None, 0) when none."""
    spots = []
    for s in _all_symbols():
        if s.get("hidden"):
            continue
        r = float(s.get("radius") or 0) * abs(float(s.get("scale") or 1))
        if r > 0 and x0 - r <= s["x"] <= x1 + r and y0 - r <= s["y"] <= y1 + r:
            spots.append((float(s["x"]), float(s["y"]), r))
    if not spots:
        return None, 0

    def blocked(x: float, y: float) -> bool:
        return any(math.hypot(x - sx, y - sy) < r for sx, sy, r in spots)

    return blocked, len(spots)


@tool()
def scatter_symbols(
    area: Annotated[
        list[list[float]] | None,
        Field(
            description=(
                "Polygon [[x, y], ...] in map pixels, at least 3 points, to "
                "scatter inside. Give area or spine, not both."
            )
        ),
    ] = None,
    textures: Annotated[
        list[str] | None,
        Field(
            description=(
                "Texture paths from list_symbol_assets, mixed at random. Give textures or set."
            )
        ),
    ] = None,
    set: Annotated[
        str | None,
        Field(
            description=(
                'A set name from list_symbol_assets(sets=true), e.g. "hatch_oak", '
                "used when textures is omitted."
            )
        ),
    ] = None,
    count: Annotated[
        int,
        Field(
            description=(
                "How many to place, 1 to 300 (default 30); fewer fit when spacing leaves no room."
            )
        ),
    ] = 30,
    spacing: Annotated[
        float | None,
        Field(
            description=(
                "Minimum distance between symbols in map pixels; omit for the "
                "textures' own radius times the scale, the gap Wonderdraft's brush keeps."
            )
        ),
    ] = None,
    scale: Annotated[
        float,
        Field(
            description=(
                "Base size multiplier inside Wonderdraft's limits (0.1 to 1 unless "
                "its Unlock Symbol Scale Limits preference is on); each symbol "
                "varies around it (default 1.0)."
            )
        ),
    ] = 1.0,
    seed: Annotated[int | None, Field(description="Repeats a layout; random if omitted.")] = None,
    spine: Annotated[
        list[list[float]] | None,
        Field(
            description=(
                "Range mode, instead of area: the range's centre line [[x, y], "
                "...] in map pixels, at least 2 points."
            )
        ),
    ] = None,
    width: Annotated[
        float,
        Field(
            description=(
                "Range mode: the range's half-width in map pixels, 20 to 2000 (default 200)."
            )
        ),
    ] = 200,
    foothills: Annotated[
        str | None,
        Field(
            description=(
                "Range mode: a set name (e.g. hills) for the outer band; omit to "
                "use the main textures there."
            )
        ),
    ] = None,
    symbol_width: Annotated[
        float | None,
        Field(
            description=(
                "The drawn width each symbol should have, in map pixels (4 to 600); "
                "sets the scale from the textures' real sizes, overriding scale. Texture "
                "sizes vary tenfold between sets, so prefer this to guessing a scale. "
                "Kept inside Wonderdraft's scale limits; the reply says when a width "
                "can't be reached."
            )
        ),
    ] = None,
    forest: Annotated[
        bool,
        Field(
            description=(
                "Area mode: lay the trees as a forest patch, dense in the core, thinning "
                "to a ragged edge, with a few outliers just outside and a clearing or two "
                "in a big wood (default false: even spacing). Range mode (with spine): "
                "foothill woods instead, in stretches beside the range from 0.8 to 1.6 "
                "times width off the spine, on land and clear of its mountains: pass the "
                "range's own spine and width and a tree set."
            )
        ),
    ] = False,
    taper: Annotated[
        bool,
        Field(
            description=(
                "Range mode: the range narrows and its peaks shrink to half size over "
                "the first and last quarter of the spine, as Wonderdraft's own generator "
                "draws ridges (default true). False for a range that runs off the map."
            )
        ),
    ] = True,
    coast_inset: Annotated[
        float | None,
        Field(
            description=(
                "Range mode: lay the spine parallel to the nearest coast, this many map "
                "pixels inland (40 to 600; 120-200 is Wonderdraft's own choice), along "
                "the stretch your spine runs beside, keeping its symbols on land; the "
                "reply gives the spine used. Omit to use your spine as given."
            )
        ),
    ] = None,
    cover: Annotated[
        float | None,
        Field(
            description=(
                "Area mode: scatter in noise clumps covering about this share of the "
                "area, 0.1 to 0.9, with open land between (as Wonderdraft's generator "
                "lays hills and woods); not with forest. Omit to fill the whole area."
            )
        ),
    ] = None,
    mod_rules: Annotated[
        bool,
        Field(
            description=(
                "Follow the user's rules in the Symbols mod, if it is on (see "
                "symbol_rules); false places exactly what you ask for (default true)."
            )
        ),
    ] = True,
) -> dict:
    """Scatter symbols inside a polygon area, as ONE undo step: forests, hills,
    mountain ranges, villages. Give `textures` or `set`; textures are mixed.
    Scattered symbols go on layer 0 (4 inside a box), so a town placed on
    layer 1 stays visible among them. Scale varies +-15% around `scale`,
    inside Wonderdraft's scale limits; symbols (not trees or mountains, as in
    Wonderdraft) are mirrored at random. Symbols already on the map are kept
    clear, as Wonderdraft's brush does. Returns how many fit: fewer than count
    when spacing leaves no room (dense ranges: spacing about half the
    symbols' width).
    Range mode: a spine and width instead of area lay a mountain range in three
    bands, densest and largest on the spine, smaller on the flanks, then
    foothills (the `foothills` set, if given), tapering at its ends; coast_inset
    runs it parallel to a coast, inland. Forests: pass forest=true, which avoids
    the slab and dot-grid look of even spacing; with the range's spine and
    width, forest=true lines the range with foothill woods. cover lays hills
    or woods in clumps with open land between."""
    if not textures and not set:
        raise ValidationError("give textures or set")
    if (area is None) == (spine is None):
        raise ValidationError("give either area (a polygon) or spine (a range line), not both")
    count = max(1, min(int(count), MAX_BATCH))
    if not textures:
        textures = _set_textures(set)
    if coast_inset is not None:
        if spine is None:
            raise ValidationError("coast_inset applies to a range spine, not an area")
        if not 40 <= coast_inset <= 600:
            raise ValidationError("coast_inset must be from 40 to 600 pixels")
    if cover is not None:
        if spine is not None or forest:
            raise ValidationError("cover applies to an area, without forest: pick one layout")
        if not 0.1 <= cover <= 0.9:
            raise ValidationError("cover must be from 0.1 to 0.9")
    if symbol_width is not None and not 4 <= symbol_width <= 600:
        raise ValidationError("symbol_width must be from 4 to 600 pixels")
    known, limits = _texture_assets(textures)
    assets = [known[t] for t in textures if t in known]
    mean = _mean_width(assets)
    notes: list[str] = []
    if symbol_width is not None:
        if not mean:
            raise ValidationError(
                "no sizes known for these textures; pass scale instead of symbol_width"
            )
        scale = symbol_width / mean
    if not limits[0] - 1e-9 <= scale <= limits[1] + 1e-9:
        wanted = scale
        scale = min(max(scale, limits[0]), limits[1])
        if symbol_width is not None:
            notes.append(
                f"symbol_width {symbol_width:g} px can't be reached: these textures are "
                f"{mean:.0f} px wide at scale 1 and {_limits_text(limits)}, so they are "
                f"drawn about {mean * scale:.0f} px wide"
            )
        else:
            notes.append(f"scale {wanted:g} can't be used: {_limits_text(limits)}; used {scale:g}")
    drawn = mean * scale if (symbol_width is not None or forest) else 0.0
    if spacing is None:
        # The brush's own gap: no stamp within radius * scale of another.
        spacing = round(_mean_radius(assets) * scale, 1) or 40.0
    if forest and drawn and spacing < 0.5 * drawn:
        notes.append(
            f"spacing raised from {spacing:g} to {0.5 * drawn:.0f} (half a tree's "
            f"{drawn:.0f} px width) so the trees read as a canopy, not a solid mass"
        )
        spacing = round(0.5 * drawn, 1)
    if spine is not None and forest:
        out = _scatter_woods(
            spine, width, textures, count, spacing, scale, seed, known, limits, mod_rules
        )
        if notes:
            out["note"] = "; ".join(notes + ([out["note"]] if "note" in out else []))
        return out
    if spine is not None:
        land = None
        if coast_inset is not None:
            spine, land = _coast_spine(spine, coast_inset)
        out = _scatter_range(
            spine,
            width,
            textures,
            foothills,
            count,
            spacing,
            scale,
            seed,
            known,
            limits,
            taper,
            land,
            mod_rules,
        )
        if coast_inset is not None:
            out["spine"] = spine
        if notes:
            out["note"] = "; ".join(notes + ([out["note"]] if "note" in out else []))
        return out
    if len(area) < 3:
        raise ValidationError("area needs at least 3 points")
    rng = random.Random(seed)
    xs = [p[0] for p in area]
    ys = [p[1] for p in area]
    reach = 3 * spacing if forest else 0
    blocked, nearby = _occupied(min(xs) - reach, min(ys) - reach, max(xs) + reach, max(ys) + reach)
    points: list[tuple[float, float]] = []
    attempts = 0
    patches = None
    if forest:
        patch = forests.sample(
            _round_points(area), count, spacing, rng.randrange(1_000_000), blocked
        )
        points = list(patch["points"])
        attempts = count * 60  # skip the even scatter below
    elif cover is not None:
        clumps = forests.clustered(
            _round_points(area), count, spacing, cover, rng.randrange(1_000_000), blocked
        )
        points = list(clumps["points"])
        patches = clumps["patches"]
        attempts = count * 60
    while len(points) < count and attempts < count * 60:
        attempts += 1
        # Rounded as they will be placed, so the spacing holds after rounding.
        x = round(rng.uniform(min(xs), max(xs)), 1)
        y = round(rng.uniform(min(ys), max(ys)), 1)
        if not _inside(x, y, area):
            continue
        if blocked is not None and blocked(x, y):
            continue
        if any(math.dist((x, y), q) < spacing for q in points):
            continue
        points.append((x, y))
    # Draw order: lower on the map in front, as hand-placed symbols would be.
    points.sort(key=lambda q: q[1])
    symbols = []
    for x, y in points:
        texture = rng.choice(textures)
        symbols.append(
            {
                "texture": texture,
                "x": round(x, 1),
                "y": round(y, 1),
                "scale": _clamp_scale(scale * rng.uniform(0.85, 1.15), limits),
                "mirror": _mirrorable(texture, known) and rng.random() < 0.5,
            }
        )
    out: dict[str, Any] = {"requested": count, "placed": 0}
    if symbols:
        _place_scattered(symbols, mod_rules, out)
    if len(points) < count:
        why = f"only {len(points)} fit at spacing {spacing:g}"
        if nearby:
            why += f", keeping clear of {nearby} symbols already there"
        notes.append(why + "; lower spacing or widen the area")
    if notes:
        _add_note(out, "; ".join(notes))
    if drawn:
        out["drawn_width"] = round(drawn, 1)
    if patches is not None:
        out["patches"] = patches
    return out


def _coast_spine(
    spine: list[list[float]], inset: float
) -> tuple[list[list[float]], landread.LandMask]:
    """The spine moved to run parallel to the nearest coast, inset px inland,
    and the land grid it was found on."""
    if len(spine) < 2:
        raise ValidationError("spine needs at least 2 points")
    mask = _land_mask()
    try:
        return ranges.coast_spine(mask, _round_points(spine), inset), mask
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


ROUTE_CELLS = 240


def _lift(textures: list[str], known: dict[str, dict], scale: float) -> float:
    """How far above its foot a symbol is drawn centred, at most, in map px:
    its texture's offset (Wonderdraft draws a tree's middle above the point)."""
    offsets = [-float((known[t].get("offset") or [0, 0])[1]) for t in textures if t in known]
    return max([0.0, *offsets]) * scale


def _on_land(
    blocked: Callable[[float, float], bool] | None,
    land: landread.LandMask | None,
    lift: float = 0.0,
) -> Callable[[float, float], bool] | None:
    """blocked, widened to every spot in the sea (or a lake) on `land`: a
    symbol's foot and the point `lift` px above it (its drawn middle, which
    check_map judges) must both be on land."""
    if land is None:
        return blocked
    land = land.dry()

    def test(x: float, y: float) -> bool:
        if not land.is_land(int(x), int(y)) or not land.is_land(int(x), int(y - lift)):
            return True
        return blocked is not None and blocked(x, y)

    return test


# Foothill woods' band, as shares of the range's half-width: from inside its
# foothills (the mountains there keep their spots) to well beyond them, as
# Wonderdraft's generator puts trees 30-90 px off a ridge whose peaks spread
# about 32 px.
WOODS_NEAR = 0.8
WOODS_FAR = 1.6


def _scatter_woods(
    spine: list[list[float]],
    width: float,
    textures: list[str],
    count: int,
    spacing: float,
    scale: float,
    seed: int | None,
    known: dict[str, dict],
    limits: tuple[float, float],
    mod_rules: bool = True,
) -> dict:
    """Foothill woods along a range: trees WOODS_NEAR-WOODS_FAR x width off
    the spine, in stretches, on land and clear of the symbols there (the
    range's mountains)."""
    if len(spine) < 2:
        raise ValidationError("spine needs at least 2 points")
    if not 20 <= width <= 2000:
        raise ValidationError("width must be from 20 to 2000 pixels")
    rng = random.Random(seed)
    far = WOODS_FAR * width
    xs = [p[0] for p in spine]
    ys = [p[1] for p in spine]
    blocked, nearby = _occupied(min(xs) - far, min(ys) - far, max(xs) + far, max(ys) + far)
    size = _probe("status")["map_size"]
    land = _land_mask()
    lift = _lift(textures, known, scale)
    woods = forests.foothill_woods(
        _round_points(spine),
        WOODS_NEAR * width,
        far,
        count,
        spacing,
        rng.randrange(1_000_000),
        _on_land(blocked, land, lift),
    )
    points = [(x, y) for x, y in woods["points"] if 0 <= x <= size["w"] and 0 <= y <= size["h"]]
    symbols = []
    for x, y in points:
        texture = rng.choice(textures)
        symbols.append(
            {
                "texture": texture,
                "x": x,
                "y": y,
                "scale": _clamp_scale(scale * rng.uniform(0.85, 1.15), limits),
                "mirror": _mirrorable(texture, known) and rng.random() < 0.5,
            }
        )
    out: dict[str, Any] = {"requested": count, "placed": 0, "woods": "foothills"}
    if symbols:
        _place_scattered(symbols, mod_rules, out)
    if len(points) < count:
        why = f"only {len(points)} fit beside the range"
        if nearby:
            why += f", keeping clear of {nearby} symbols already there"
        _add_note(out, why + "; lower spacing or count")
    return out


def _scatter_range(
    spine: list[list[float]],
    width: float,
    textures: list[str],
    foothills: str | None,
    count: int,
    spacing: float,
    scale: float,
    seed: int | None,
    known: dict[str, dict],
    limits: tuple[float, float],
    taper: bool = True,
    land: landread.LandMask | None = None,
    mod_rules: bool = True,
) -> dict:
    if len(spine) < 2:
        raise ValidationError("spine needs at least 2 points")
    if not 20 <= width <= 2000:
        raise ValidationError("width must be from 20 to 2000 pixels")
    outer = textures
    outer_scale = ranges.BAND_SCALE["foothills"]
    if foothills:
        outer_assets = _set_assets(foothills)
        outer = [a["texture"] for a in outer_assets]
        for a in outer_assets:
            known.setdefault(a["texture"], a)
        main_width = _mean_width([known[t] for t in textures if t in known])
        outer_width = _mean_width(outer_assets)
        if main_width and outer_width:
            outer_scale = ranges.BAND_SCALE["foothills"] * main_width / outer_width
    size = _probe("status")["map_size"]
    rng = random.Random(seed)
    xs = [p[0] for p in spine]
    ys = [p[1] for p in spine]
    blocked, nearby = _occupied(min(xs) - width, min(ys) - width, max(xs) + width, max(ys) + width)
    points = ranges.sample(
        _round_points(spine),
        width,
        count,
        spacing,
        rng.randrange(1_000_000),
        size["w"],
        size["h"],
        _on_land(blocked, land, _lift(textures, known, scale)),
        tapered=taper,
    )
    symbols = []
    for x, y, band in points:
        texture = rng.choice(outer if band == "foothills" else textures)
        band_scale = outer_scale if band == "foothills" else ranges.BAND_SCALE[band]
        if taper:
            band_scale *= ranges.size_factor(x, y, spine)
        symbols.append(
            {
                "texture": texture,
                "x": x,
                "y": y,
                "scale": _clamp_scale(scale * band_scale * rng.uniform(0.9, 1.1), limits),
                "mirror": _mirrorable(texture, known) and rng.random() < 0.5,
            }
        )
    bands = {name: sum(1 for *_, b in points if b == name) for name in ranges.BAND_SCALE}
    out: dict[str, Any] = {"requested": count, "placed": 0, "bands": bands}
    if symbols:
        _place_scattered(symbols, mod_rules, out)
    if len(points) < count:
        why = f"only {len(points)} fit"
        if nearby:
            why += f", keeping clear of {nearby} symbols already there"
        _add_note(out, why + "; widen the range or lower spacing")
    return out


GENERATE_POLL_SECONDS = 0.25
GENERATE_TIMEOUT_SECONDS = 60


@tool()
def generate_land(
    pattern: Annotated[
        str,
        Field(
            description=(
                "Uniform, Continent, Archipelago, Atoll, World or Equirectangular "
                "(default Continent)."
            )
        ),
    ] = "Continent",
    seed: Annotated[
        int | None,
        Field(
            description=(
                "Whole number 0 to 999999 that repeats a result; random if "
                "omitted (the reply says which)."
            )
        ),
    ] = None,
    roughness: Annotated[
        float | None,
        Field(description=("Coast roughness, 0 to 1; omit for the Wizard panel's current value.")),
    ] = None,
    detail: Annotated[
        int | None,
        Field(description="Whole number 1 to 5; omit for the Wizard panel's current value."),
    ] = None,
    water_level: Annotated[
        float | None,
        Field(
            description=(
                "0 to 1, higher means less land (0.35-0.45 fills most of the map "
                "with Continent); omit for the panel's current value."
            )
        ),
    ] = None,
    octaves: Annotated[
        int | None,
        Field(
            description=(
                "Noise layers, whole number 1 to 10: few give smooth rounded blobs "
                "(4), more add finer coast detail (9). The Wizard uses detail + 3 "
                "(4 to 8); give detail or octaves, not both. Omit for the Wizard's."
            )
        ),
    ] = None,
    persistence: Annotated[
        float | None,
        Field(
            description=(
                "The noise's persistence, 0.1 to 0.9 (the Wizard always uses 0.5). "
                "Seen at 9 octaves: 0.3-0.65 ragged coasts with islets, 0.85 a smooth "
                "rounded coast. Omit for 0.5."
            )
        ),
    ] = None,
) -> dict:
    """Generate land with Wonderdraft's own generator (its Wizard panel). REPLACES all
    existing land (one undo step, and one more first when water_level changes
    it); symbols, labels and paths stay. water_level 0.5 leaves a small
    Continent. octaves and persistence go beyond the Wizard's controls: with
    either, the generator is called directly with the Wizard's other settings
    (same undo step; the Wizard's seed box is left alone). Follow with
    screenshot(fit_map=True). For a coastline you draw yourself, use fill_land
    or import_land; to move the coast without regenerating, set_sea_level."""
    params: dict[str, Any] = {"pattern": pattern}
    for key, value in (
        ("seed", seed),
        ("roughness", roughness),
        ("detail", detail),
        ("water_level", water_level),
        ("octaves", octaves),
        ("persistence", persistence),
    ):
        if value is not None:
            params[key] = value
    out = _probe("generate_land", **params)
    deadline = time.monotonic() + GENERATE_TIMEOUT_SECONDS
    done = False
    while time.monotonic() < deadline:
        if not _probe("status")["busy"]:
            done = True
            break
        time.sleep(GENERATE_POLL_SECONDS)
    out["done"] = done
    out["note"] = "generating replaces all land; undo restores the previous land"
    return out


def _frame(points: list[list[float]], pad: float = 0) -> None:
    """Frame the points (plus pad, and 15%) in the map view, and let it draw."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    w = max(xs) - min(xs) + 2 * pad
    h = max(ys) - min(ys) + 2 * pad
    margin = max(w, h, 100) * 0.15
    _probe(
        "view",
        x=min(xs) - pad - margin,
        y=min(ys) - pad - margin,
        w=w + 2 * margin,
        h=h + 2 * margin,
    )
    time.sleep(captures.SETTLE_SECONDS)


def _status_while_busy() -> dict:
    """The status while waiting for long work. Wonderdraft does that work on
    the thread the bridge answers on, so on a big map (seconds at 8000 px) a
    poll can go unanswered: that is busy, not broken."""
    try:
        return _probe("status")
    except BridgeProtocolError:
        return {"map_open": False, "busy": "not answering"}


def _wait_idle(what: str, seconds: float = 120) -> None:
    """Wait while Wonderdraft is busy (saving, exporting, generating, a queued
    edit), so a call right after another doesn't fail with "Wonderdraft is
    saving"; raise if it stays busy."""
    deadline = time.monotonic() + seconds
    busy = _status_while_busy()["busy"]
    while busy and time.monotonic() < deadline:
        time.sleep(GENERATE_POLL_SECONDS)
        busy = _status_while_busy()["busy"]
    if busy:
        raise BridgeCommandError(
            f"Wonderdraft is still {busy} after {seconds:.0f}s; can't {what} yet"
        )


def _wait_one_step(steps_before: int, what: str) -> None:
    deadline = time.monotonic() + GENERATE_TIMEOUT_SECONDS
    while time.monotonic() < deadline and _probe("status")["busy"]:
        time.sleep(GENERATE_POLL_SECONDS)
    outcome = _probe("input_status")
    if not outcome.get("done"):
        raise BridgeCommandError(
            f"still working on it after {GENERATE_TIMEOUT_SECONDS}s; check get_status and "
            "get_history before trying again"
        )
    if not outcome.get("ok"):
        raise BridgeCommandError(f"Wonderdraft did not {what}: {outcome.get('reason')}")


@tool()
def carve_river(
    points: Annotated[
        list[list[float]],
        Field(description="[[x, y], ...] in map pixels, 2 to 200, from source to mouth."),
    ],
    width: Annotated[
        float | None,
        Field(
            description=(
                "River width, from get_status river_width.min (2, or 1 with a mod that "
                "allows thinner rivers) to 16; omit to keep the River panel's setting."
            )
        ),
    ] = None,
    roughness: Annotated[
        int | None,
        Field(
            description=(
                "Whole number 1 to 3 (the river's noise passes); omit to keep the "
                "River panel's setting."
            )
        ),
    ] = None,
    meander: Annotated[
        float | None,
        Field(description=("How far it wanders, 0 to 1; omit to keep the River panel's setting.")),
    ] = None,
    fade_in: Annotated[
        bool | None,
        Field(description=("True starts the source thin; omit to keep the River panel's setting.")),
    ] = None,
    widths: Annotated[
        list[float] | None,
        Field(
            description=(
                "One width per point, each in get_status river_width (2 to 16, or 1 "
                "to 16 with a mod that allows thinner rivers), instead of width: each stretch "
                "tapers from the width at its start to the width at its end (the first "
                "is used only without fade_in). Thin at the source, wide at the mouth. "
                "The River panel keeps its own width."
            )
        ),
    ] = None,
    seed: Annotated[
        int | None,
        Field(
            description=(
                "Whole number 0 to 2147483647: the shape of the meander. The same seed, "
                "points and settings carve the same river; another seed, another "
                "wiggle. Omit for a random one."
            )
        ),
    ] = None,
) -> dict:
    """Carve a river from source to mouth with Wonderdraft's river tool: it
    meanders on its own and is drawn as freshwater on land. Run it across land,
    ending at a coast or lake. width, roughness, meander and fade_in are set on
    the River panel first, as a user would (they stay). Main rivers wider than
    tributaries. The view is framed on the river first (the tool works by clicks
    in the view). A point within 4 px of the one before is left out, as the
    tool ignores such a click. One undo step."""
    if len(points) < 2:
        raise ValidationError("a river needs at least 2 points")
    if width is not None and widths is not None:
        raise ValidationError("give width or widths, not both")
    if widths is not None and len(widths) != len(points):
        raise ValidationError(
            f"widths needs one width per point: {len(points)} points, {len(widths)} widths"
        )
    points = _round_points(points)
    _frame(points)
    settings = _given(width=width, roughness=roughness, meander=meander, fade_in=fade_in)
    extra = _given(widths=widths, seed=seed)
    out = _probe("carve_river", points=points, **settings, **extra)
    _wait_one_step(out.get("steps_before", -2), "carve the river")
    done = {"points": out["points"], "carved": True, **settings}
    if widths is not None:
        done["widths"] = out.get("widths", widths)
    if seed is not None:
        done["seed"] = out.get("seed", seed)
    return done


@tool()
def brush_stroke(
    tool: Annotated[
        str,
        Field(
            description=(
                "land, erase_land, raise, lower, ground, freshwater, "
                "erase_freshwater, lake or water."
            )
        ),
    ],
    points: Annotated[
        list[list[float]],
        Field(
            description=(
                "[[x, y], ...] in map pixels, at least 1: press at the first, "
                "drag through the rest, release."
            )
        ),
    ],
    size: Annotated[
        float | None,
        Field(
            description=(
                "Brush diameter in map pixels, within that brush's own range; "
                "omit for the tool's current size."
            )
        ),
    ] = None,
    color: Annotated[
        str | None,
        Field(
            description=(
                '"#rrggbb", for ground and water only; omit for the tool\'s current colour.'
            )
        ),
    ] = None,
    opacity: Annotated[
        float | None,
        Field(
            description=(
                "ground and water only: how strongly each stamp paints, 0.1 to 1 (the "
                "panel's Opacity); omit for 1. Stamps overlap, so a stroke builds up "
                "past it where it lingers."
            )
        ),
    ] = None,
    brush: Annotated[
        str | None,
        Field(
            description=(
                "ground and water only: the brush tip by name: soft_circle, "
                "hard_circle, cloud_circle, or one of the user's own brushes (a wrong "
                "name lists them); omit for the tip the brush has now."
            )
        ),
    ] = None,
    filter: Annotated[
        list[str] | None,
        Field(
            description=(
                "ground only: what the stroke paints, any of ground, symbols, trees, "
                "mountains (the panel's filters). ground paints the land's colour and "
                "re-reads the colour of the kinds listed under it; without ground, only "
                "those symbols are tinted towards color (by opacity squared). Omit for "
                "all four."
            )
        ),
    ] = None,
) -> dict:
    """Paint one stroke with a Wonderdraft brush along points. One undo step.
    tool: land (add land), erase_land (make water), raise / lower (grow or
    erode the land near the coast with a rough, noisy edge; not height
    shading), ground (ground colour), freshwater / erase_freshwater (rivers and
    narrow water on land; wide strokes look murky), lake (one lake centred on
    each point, as wide as size, 4-512), water (water colour). Ground and water
    paint in the given colour, never erasing, at full strength unless opacity
    says otherwise, whatever the panel holds; brush picks the tip and filter
    what a ground stroke paints. A soft-edged area of colour in one go:
    paint_area. For a lake of your own shape, use fill_land(erase=True)
    inside the land: it gets a real shore. Your tool and its settings are put
    back; the view doesn't move."""
    points = _round_points(points)
    params: dict[str, Any] = {"tool": tool, "points": points}
    params.update(_given(size=size, color=color, opacity=opacity, brush=brush, filter=filter))
    if not points:
        raise ValidationError("a stroke needs at least 1 point")
    out = _probe("brush_stroke", **params)
    done: dict[str, Any] = {"tool": out["tool"], "points": out["points"], "done": True}
    if "symbols_recolored" in out:
        done["symbols_recolored"] = out["symbols_recolored"]
    if not out.get("recorded", True):
        if filter is not None and "ground" not in filter and out.get("symbols_recolored") == 0:
            # Symbols only, and none under the stroke: nothing to change.
            done["note"] = out.get("reason", "no symbols were under the stroke")
            return done
        raise BridgeCommandError(
            f"the {tool} stroke was painted but {out.get('reason', 'no undo step was recorded')}"
        )
    return done


def _hex_rgb(color: str) -> tuple[int, int, int]:
    """(r, g, b) 0-255 from "#rrggbb"."""
    text = color.strip()
    if len(text) != 7 or text[0] != "#":
        raise ValidationError('color must be "#rrggbb"')
    try:
        return int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16)
    except ValueError as exc:
        raise ValidationError('color must be "#rrggbb"') from exc


def _write_layer(width: int, height: int, pixels: bytes, channels: int) -> tuple[str, Path]:
    """A layer image for the bridge, in the captures folder: (name, path)."""
    name = terrain.layer_name()
    folder = captures.capture_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(terrain.encode_png(width, height, pixels, channels))
    return name, path


def _grid_cells(cell_px: float, low: int = 16, high: int = 600) -> int:
    """land_grid's cells (cells along the long side) for cells about cell_px wide."""
    size = _probe("status")["map_size"]
    long_side = max(int(size["w"]), int(size["h"]))
    return max(low, min(high, round(long_side / max(cell_px, 1.0))))


@tool()
def roughen_coast(
    roughness: Annotated[
        float,
        Field(
            description=(
                "The noise's grain, 0.1 to 2 (the Raise/Lower brush's Roughness): low "
                "(0.2-0.5) cuts bays and capes tens of pixels across, high (1.5-2) a "
                "fine crumbly edge. Default 0.4."
            )
        ),
    ] = 0.4,
    size: Annotated[
        float,
        Field(
            description=(
                "Brush diameter in map pixels, 8 to 128: how far in and out the coast "
                "can move (about a third of it). Default 128."
            )
        ),
    ] = 128,
    direction: Annotated[
        str,
        Field(
            description=(
                "out (default: the coast grows outwards by noise, a crisp natural "
                "edge, a few % more land), in (erodes inwards: bays, a few % less "
                "land) or both (grow then erode: a crumbling coast with rocks, "
                "islets and pools; much less land on gentle generated slopes)."
            )
        ),
    ] = "out",
    rect: Annotated[
        list[float] | None,
        Field(description="[x, y, w, h] in map pixels: only the coast inside it; omit for all."),
    ] = None,
) -> dict:
    """Make blob-like coasts natural: Wonderdraft's Raise/Lower brush (its noisy
    coast brush) stamped all along the coast, lakes' shores included, in ONE
    undo step. The coast moves by noise near the water level only; inland and
    open sea are untouched. Run it after fill_land, import_land or
    brush_stroke land, then look (screenshot); undo if it is too much and try
    a smaller size. Your Raise brush settings are put back. For one stretch
    by hand, use brush_stroke raise/lower; to limit it, rect."""
    if not 0.1 <= roughness <= 2:
        raise ValidationError("roughness must be from 0.1 to 2")
    if not 8 <= size <= 128:
        raise ValidationError("size must be from 8 to 128")
    if direction not in ("both", "out", "in"):
        raise ValidationError("direction must be both, out or in")
    if rect is not None and (len(rect) != 4 or rect[2] <= 0 or rect[3] <= 0):
        raise ValidationError("rect must be [x, y, w, h] with a positive width and height")
    _wait_idle("roughen the coast")
    cells = _grid_cells(size / 3)
    limit = terrain.MAX_STAMPS // (2 if direction == "both" else 1)
    mask = landread.grid_mask(_probe("land_grid", cells=cells))
    points = terrain.coast_stamps(mask, rect=rect, limit=limit)
    if not points:
        raise ValidationError(
            "no coast found" + (" inside rect" if rect is not None else "") + "; add land first"
        )
    out = _probe(
        "brush_stroke",
        tool="lower" if direction == "in" else "raise",
        points=points,
        size=size,
        roughness=roughness,
        stamps=True,
        both=direction == "both",
    )
    if not out.get("recorded", True):
        raise BridgeCommandError(
            f"the coast was roughened but {out.get('reason', 'no undo step was recorded')}"
        )
    return {
        "stamps": len(points),
        "direction": direction,
        "roughness": roughness,
        "size": size,
        "undo_steps": 1,
    }


@tool()
def add_lake(
    points: Annotated[
        list[list[float]],
        Field(description="[[x, y], ...] lake centres in map pixels, 1 to 50, on land."),
    ],
    size: Annotated[
        float | None,
        Field(description="Lake width in map pixels, 4 to 512; omit for the Lake tool's size."),
    ] = None,
    roughness: Annotated[
        float | None,
        Field(
            description=(
                "Shore roughness, 0 (round) to 1 (ragged, inlets); omit for the Lake "
                "tool's setting (1 when untouched)."
            )
        ),
    ] = None,
    detail: Annotated[
        int | None,
        Field(description="Shore detail, whole number 1 to 3; omit for the Lake tool's (2)."),
    ] = None,
    seed: Annotated[
        int | None,
        Field(
            description=(
                "Whole number 0 to 2147483647 that fixes the lake's shape (lake n gets "
                "seed + n); omit for random shapes."
            )
        ),
    ] = None,
) -> dict:
    """Freshwater lakes with Wonderdraft's Lake tool, one centred on each point,
    shaped by its own lake generator; all in ONE undo step. Lakes are drawn in
    the freshwater colour with their own outline. roughness, detail and seed
    apply to these lakes only; the Lake tool's settings are put back. For a
    lake of exactly your outline, use fill_land(erase=True) (sea-level water
    with a real shore); to join one to the sea, carve_river."""
    if not 1 <= len(points) <= 50:
        raise ValidationError("give 1 to 50 lake centres")
    params: dict[str, Any] = {"tool": "lake", "points": _round_points(points)}
    params.update(_given(size=size, roughness=roughness, detail=detail, seed=seed))
    out = _probe("brush_stroke", **params)
    if not out.get("recorded", True):
        raise BridgeCommandError(
            f"the lakes were painted but {out.get('reason', 'no undo step was recorded')}"
        )
    return {
        "lakes": len(points),
        "size": out.get("size"),
        **_given(roughness=roughness, detail=detail, seed=seed),
    }


@tool()
def import_land(
    outlines: Annotated[
        list[list[list[float]]] | None,
        Field(
            description=(
                "Land sketch: [[[x, y], ...], ...] closed outlines in map pixels (3+ "
                "points each, at most 40 outlines). An outline inside another is a "
                "lake or inland sea. Give this or path."
            )
        ),
    ] = None,
    path: Annotated[
        str | None,
        Field(
            description=(
                "The user's own heightmap image instead: a full local path to a .png or "
                ".jpg; its red channel is the height (bright = land), stretched "
                "to the map."
            )
        ),
    ] = None,
    roughness: Annotated[
        float,
        Field(
            description=(
                "For outlines: how far noise moves the coast off the sketch, 0 (smooth, "
                "on the sketch) to 1 (bays, capes and islets up to ~6% of the map "
                "across). Default 0.5."
            )
        ),
    ] = 0.5,
    seed: Annotated[
        int | None,
        Field(description="Whole number for outlines' noise, repeats a result; random if omitted."),
    ] = None,
) -> dict:
    """REPLACE all land with Wonderdraft's Import Heightmap: from a sketch
    (outlines, turned into a fractal heightfield whose coast follows it, with
    natural bays and islets) or from the user's own heightmap image (path).
    Rivers and lakes are removed too; symbols, labels and paths stay. ONE undo
    step restores the old land. The cut is at the map's water level
    (set_sea_level moves it afterwards). Follow with roughen_coast for fine
    coast detail, then screenshot(fit_map=True). To add land to what is
    there, use fill_land instead."""
    if (outlines is None) == (path is None):
        raise ValidationError("give outlines (a sketch) or path (an image), not both")
    if not 0 <= roughness <= 1:
        raise ValidationError("roughness must be from 0 to 1")
    _wait_idle("import land")
    if path is not None:
        path = _user_file(path)
        out = _probe("import_land", path=path)
        result: dict[str, Any] = {"source": "image", "path": path}
    else:
        if not 1 <= len(outlines) <= 40 or any(len(o) < 3 for o in outlines):
            raise ValidationError("outlines must be 1 to 40 outlines of at least 3 points each")
        size = _probe("status")["map_size"]
        level = float(_probe("land_grid", cells=16)["water_level"])
        used_seed = random.randrange(1_000_000) if seed is None else seed
        w, h, pixels = terrain.heightfield(
            outlines, float(size["w"]), float(size["h"]), level, roughness, used_seed
        )
        name, file = _write_layer(w, h, pixels, 3)
        try:
            out = _probe("import_land", name=name)
        finally:
            file.unlink(missing_ok=True)
        result = {"source": "sketch", "seed": used_seed, "roughness": roughness}
    if not out.get("recorded", True):
        raise BridgeCommandError(
            f"the land was imported but {out.get('reason', 'no undo step was recorded')}"
        )
    land = _land_mask()
    result.update(
        {
            "water_level": out.get("water_level"),
            "land_fraction": round(land.land_fraction(), 3),
            "note": "all land, rivers and lakes were replaced; undo restores them",
        }
    )
    return result


@tool()
def shade_shallows(
    color: Annotated[
        str,
        Field(
            description=(
                '"#rrggbb" tint for the shallows: usually lighter or greener than the '
                'sea (default "#cfe6dc").'
            )
        ),
    ] = "#cfe6dc",
    width: Annotated[
        float,
        Field(
            description=(
                "How far out to sea the band reaches, in map pixels, 10 to 800 (default "
                "120); it fades smoothly to nothing there."
            )
        ),
    ] = 120,
    strength: Annotated[
        float,
        Field(description="Tint strength at the coast, 0.05 to 1 (default 0.5)."),
    ] = 0.5,
) -> dict:
    """Shade shallow water: a band of colour along every coast (lakes' shores
    too) fading out to sea, painted with the Water Color brush over the sea's
    tint, in ONE undo step. Existing tint stays underneath. Run it
    after the land is final: it follows the coast as it is now. For one spot,
    brush_stroke water; for the whole sea's colour, set_water_color."""
    _hex_rgb(color)
    if not 10 <= width <= 800:
        raise ValidationError("width must be from 10 to 800")
    if not 0.05 <= strength <= 1:
        raise ValidationError("strength must be from 0.05 to 1")
    _wait_idle("shade the shallows")
    cells = _grid_cells(max(width / 6, 6), low=64, high=400)
    mask = landread.grid_mask(_probe("land_grid", cells=cells))
    w, h, pixels = terrain.shallows(mask, width, strength)
    name, file = _write_layer(w, h, pixels, 4)
    try:
        out = _probe("tint_water", name=name, color=color.strip().lower())
    finally:
        file.unlink(missing_ok=True)
    if not out.get("recorded", True):
        raise BridgeCommandError(
            f"the shallows were shaded but {out.get('reason', 'no undo step was recorded')}"
        )
    return {"color": color, "width": width, "strength": strength, "grid": [w, h], "undo_steps": 1}


@tool()
def set_sea_level(
    level: Annotated[
        float,
        Field(
            description=(
                "Water level 0 to 1, in steps of 0.01 (the Wizard's Water Level): land "
                "is where the land's height is above it. Higher drowns low land; lower "
                "raises shallows into land."
            )
        ),
    ],
) -> dict:
    """Move the sea level, as the Wizard's Water Level slider does: the coast
    moves to a new height on the same land, nothing is repainted. ONE undo
    step. Generated and imported land has gentle slopes, so small changes
    (0.02-0.05) move the coast a lot; land drawn with fill_land or brushes is
    a sharp step and barely moves. Returns the land fraction before and
    after."""
    if not 0 <= level <= 1:
        raise ValidationError("level must be from 0 to 1")
    _wait_idle("set the sea level")
    before = _land_mask().land_fraction()
    out = _probe("set_sea_level", level=level)
    after = _land_mask().land_fraction()
    if out["water_level"] != out["previous"] and not out.get("recorded", True):
        raise BridgeCommandError(
            f"the sea level was set but {out.get('reason', 'no undo step was recorded')}"
        )
    return {
        "water_level": out["water_level"],
        "previous": out["previous"],
        "land_fraction": round(after, 3),
        "land_fraction_before": round(before, 3),
    }


def _file_stamp(path: str) -> tuple[int, int, int] | None:
    """What tells one writing of a file from the next; None with no file."""
    try:
        found = Path(path).stat()
    except (OSError, ValueError):
        return None
    return found.st_mtime_ns, found.st_size, found.st_ino


def _written_file(path: str, before: tuple[int, int, int] | None) -> Path:
    """The file an export wrote. Wonderdraft can finish without writing one, and
    a file that was there already must not pass for it: in place of a player
    map it may show every hidden cell."""
    now = _file_stamp(path)
    if now is None or not Path(path).is_file():
        raise BridgeCommandError(f"Wonderdraft did not write {path}; its window may show why")
    if now == before:
        raise BridgeCommandError(
            f"Wonderdraft did not write {path}: the file there is the one from before this "
            "export, so do not use or share it as the result"
        )
    return Path(path)


@tool()
def export_map(
    path: Annotated[
        str,
        Field(description=("Full local path ending .png, .jpg/.jpeg or .webp, matching format.")),
    ],
    format: Annotated[str, Field(description="png, jpeg or webp (default png).")] = "png",
    upscale: Annotated[bool, Field(description="Render at 2x (default false).")] = False,
    quality: Annotated[
        int, Field(description="Whole number 1 to 100, for jpeg and webp (default 90).")
    ] = 90,
    overwrite: Annotated[
        bool, Field(description="Replace an existing file (default false); ask the user first.")
    ] = False,
    kind: Annotated[
        str | None,
        Field(
            description=(
                "normal, upscale (as upscale=true) or heightmap (a greyscale "
                "land-height image, png or jpeg; it deselects the user's tool, as "
                "Wonderdraft's own does); omit to follow upscale."
            )
        ),
    ] = None,
) -> dict:
    """Render the whole map to an image file, as Wonderdraft's Export does: full
    resolution, no editor UI. Won't replace an existing file unless
    overwrite=true; ask the user first. Waits for a save in progress first.
    Returns the path and size."""
    _wait_idle("export the map")
    before = _file_stamp(path)
    out = _probe(
        "export_map",
        path=path,
        format=format,
        upscale=upscale,
        quality=quality,
        overwrite=overwrite,
        **_given(kind=kind),
    )
    deadline = time.monotonic() + GENERATE_TIMEOUT_SECONDS * 5
    while time.monotonic() < deadline and _status_while_busy()["busy"]:
        time.sleep(GENERATE_POLL_SECONDS)
    written = _written_file(out["path"], before)
    return {"path": out["path"], "format": out["format"], "bytes": written.stat().st_size}


@tool()
def export_uvtt(
    path: Annotated[str, Field(description="Full local path ending .dd2vtt.")],
    ppi: Annotated[
        int,
        Field(
            description=(
                "Pixels per grid cell in the image, 50 to 400: Roll20 70, Foundry VTT "
                "100, Fantasy Grounds 50 (default 100)."
            )
        ),
    ] = 100,
    grid_lines: Annotated[
        bool,
        Field(
            description=(
                "Keep the map's grid lines in the image (default false: the tabletop "
                "draws its own)."
            )
        ),
    ] = False,
    cell: Annotated[
        int,
        Field(
            description=(
                "Map pixels per cell, 16 to 512, used only when the map has no grid "
                "(default 100); with a grid, its cell size is used."
            )
        ),
    ] = 100,
    overwrite: Annotated[
        bool, Field(description="Replace an existing file (default false); ask the user first.")
    ] = False,
) -> dict:
    """Export the map as a Universal VTT file (.dd2vtt) for virtual tabletops
    (Roll20, Foundry VTT and others), through the UVTT Export mod: the map image
    and its grid scale, no walls or lights. Needs that mod on in Cartouche
    (get_status mods shows it). A square grid lines up cell for cell; a hex grid
    exports as square cells one hex across. Large maps take a while. Won't
    replace an existing file unless overwrite=true. Returns the path, image size
    and grid cells. For a map that hides what the players have not explored,
    export_player_map."""
    _wait_idle("export the map")
    before = _file_stamp(path)
    out = _probe(
        "export_uvtt", path=path, ppi=ppi, grid_lines=grid_lines, cell=cell, overwrite=overwrite
    )
    pixels = out["size"][0] * out["size"][1]
    deadline = time.monotonic() + 90 + pixels / 1_000_000
    while time.monotonic() < deadline and _status_while_busy()["busy"]:
        time.sleep(GENERATE_POLL_SECONDS)
    written = _written_file(out["path"], before)
    result = dict(out)
    result.pop("exporting", None)
    result["bytes"] = written.stat().st_size
    return result


@tool()
def layer_presets(
    action: Annotated[
        str,
        Field(description="list (default), apply, save (the layers shown now), rename or delete."),
    ] = "list",
    name: Annotated[
        str | None, Field(description="The preset's name, 1 to 40 characters; not for list.")
    ] = None,
    new_name: Annotated[str | None, Field(description="For rename: the new name.")] = None,
    overwrite: Annotated[
        bool, Field(description="For save: replace a preset of that name (default false).")
    ] = False,
) -> dict:
    """Visibility presets of the Advanced Layers mod: named sets of shown
    symbol layers (a player map, a GM map), each one click to apply before an
    export. save stores the layers shown now (set them with set_symbol_layers);
    apply shows and hides the layers as saved, paths on those layers included.
    Presets are kept beside the map file and written when the map is saved.
    Needs that mod on in Cartouche (get_status mods shows it). No undo step.
    Returns the presets, each with the layers it shows."""
    if action not in ("list", "apply", "save", "rename", "delete"):
        raise ValidationError("action must be list, apply, save, rename or delete")
    if action == "list":
        if name is not None or new_name is not None:
            raise ValidationError("list takes no name")
        return _probe("layer_presets")
    if not name:
        raise ValidationError(f"{action} needs a preset name")
    if action == "rename" and not new_name:
        raise ValidationError("rename needs new_name")
    params: dict[str, Any] = {"action": action, "name": name}
    if action == "rename":
        params["new_name"] = new_name
    if action == "save" and overwrite:
        params["overwrite"] = True
    return _probe("edit_layer_presets", **params)


@tool()
def symbol_rules(
    land_trees: Annotated[
        bool | None, Field(description="Trees and mountains must stand on land.")
    ] = None,
    land_symbols: Annotated[
        bool | None, Field(description="Other symbols must stand on land.")
    ] = None,
    land_inland: Annotated[
        bool | None, Field(description="Rivers and lakes count as water too.")
    ] = None,
    path_trees: Annotated[
        bool | None, Field(description="Trees and mountains keep off paths.")
    ] = None,
    path_symbols: Annotated[bool | None, Field(description="Other symbols keep off paths.")] = None,
    path_margin: Annotated[
        int | None,
        Field(description="Space beside paths in map pixels, 0 to 200 in steps of 5."),
    ] = None,
    grid_snap: Annotated[
        bool | None,
        Field(description="Symbols go to the middle of their grid cell, one to a cell per stroke."),
    ] = None,
    grid_preview: Annotated[
        bool | None, Field(description="The brush's preview snaps too.")
    ] = None,
    sea_color: Annotated[
        bool | None,
        Field(description="Symbols that take the ground's colour take the sea's on the sea."),
    ] = None,
    invert_list: Annotated[
        bool | None,
        Field(description="Show the pictures in the symbol list inverted (the map is unchanged)."),
    ] = None,
) -> dict:
    """The Symbols mod's rules for where symbols may stand; with nothing given,
    just read them. They apply to the user's own brush and, unless
    mod_rules=false, to place_symbol, place_symbols and scatter_symbols.
    These are the user's settings and stay for every map: change them only
    when asked, and say what they were (`previous`). Needs that mod on in
    Cartouche (get_status mods shows it). No undo step; symbols already on the
    map are left alone."""
    given = _given(
        land_trees=land_trees,
        land_symbols=land_symbols,
        land_inland=land_inland,
        path_trees=path_trees,
        path_symbols=path_symbols,
        path_margin=path_margin,
        grid_snap=grid_snap,
        grid_preview=grid_preview,
        sea_color=sea_color,
        invert_list=invert_list,
    )
    return _probe("set_symbol_rules", **given) if given else _probe("symbol_rules")


@tool()
def hex_crawl(
    show: Annotated[bool | None, Field(description="Number the grid's cells on the map.")] = None,
    style: Annotated[
        str | None,
        Field(description='How: "0101" (column, row), "01.01", "A1" or "1, 2, 3" (row by row).'),
    ] = None,
    corner: Annotated[
        str | None,
        Field(description="Where counting starts: top left, top right, bottom left, bottom right."),
    ] = None,
    first_column: Annotated[
        int | None,
        Field(description='First column, 0 to 9999 (the first number for "1, 2, 3").'),
    ] = None,
    first_row: Annotated[int | None, Field(description="First row, 0 to 9999.")] = None,
    place: Annotated[
        str | None, Field(description="Where in the cell: top, middle or bottom.")
    ] = None,
    size: Annotated[
        int | None, Field(description="Height of the numbers, 10 to 40 percent of a cell.")
    ] = None,
    color: Annotated[str | None, Field(description='The numbers\' colour, "#rrggbb".')] = None,
    outline: Annotated[bool | None, Field(description="Outline the numbers.")] = None,
    track: Annotated[
        bool | None,
        Field(description="Track which cells the players have explored, for player maps."),
    ] = None,
    fog_color: Annotated[
        str | None,
        Field(description='What covers unexplored cells in a player map, "#rrggbb".'),
    ] = None,
    list: Annotated[
        str | None,
        Field(description="Also list the numbers of the explored or the hidden cells."),
    ] = None,
) -> dict:
    """The Hex Crawl mod: numbers on the hexes or squares of the map's grid, and
    which cells the players have explored; with nothing given, just read them.
    Needs a grid (set_grid) and that mod on in Cartouche (get_status mods shows
    it). The settings belong to the map: they are kept in a file beside it,
    written when the map is saved. No undo steps: `previous` has what they were.
    Returns the numbering, the grid, how many cells are explored, and the mod's
    own notes. Mark cells with mark_cells; export_player_map hides the rest."""
    if list is not None and list not in ("explored", "hidden"):
        raise ValidationError("list must be explored or hidden")
    given = _given(
        show=show,
        style=style,
        corner=corner,
        first_column=first_column,
        first_row=first_row,
        place=place,
        size=size,
        color=color,
        outline=outline,
        track=track,
        fog_color=fog_color,
    )
    if not given:
        return _probe("hex_crawl", **_given(list=list))
    before = _probe("hex_crawl")
    out = _probe("set_hex_crawl", **given)
    if list is not None:
        out = _probe("hex_crawl", list=list)
    out["previous"] = {
        **before["numbers"],
        "track": before["player_map"]["tracking"],
        "fog_color": before["player_map"]["fog_color"],
    }
    return out


@tool()
def mark_cells(
    reveal: Annotated[
        bool, Field(description="True marks cells explored, false hides them again.")
    ] = True,
    numbers: Annotated[
        list[str] | None,
        Field(description='Cell numbers as on the map, e.g. ["0304", "0305"], up to 2000.'),
    ] = None,
    points: Annotated[
        list[list[float]] | None,
        Field(description="[[x, y], ...] in map pixels: the cells they are in."),
    ] = None,
    rect: Annotated[
        list[float] | None,
        Field(description="[x, y, w, h] in map pixels: cells with their middle in it."),
    ] = None,
    polygon: Annotated[
        list[list[float]] | None,
        Field(description="[[x, y], ...] outline: cells with their middle in it."),
    ] = None,
    all: Annotated[bool, Field(description="Every cell of the map.")] = False,
) -> dict:
    """Mark grid cells as explored by the players, or hide them again (Hex Crawl
    mod). Say which in one way: numbers, points, rect, polygon or all. Needs
    tracking on (hex_crawl(track=true)) and a grid. There is NO undo step: before
    all=true or hiding many, list the explored cells with
    hex_crawl(list="explored"), so they can be put back. Only player maps
    show the difference; the map itself is unchanged. If the grid changed since
    cells were marked, marking starts anew. Returns explored and total cells."""
    if (
        sum([numbers is not None, points is not None, rect is not None, polygon is not None, all])
        != 1
    ):
        raise ValidationError(
            "say which cells in one way: numbers, points, rect, polygon or all=true"
        )
    if points is not None:
        points = _round_points(points)
    if polygon is not None:
        polygon = _round_points(polygon)
    params = _given(numbers=numbers, points=points, rect=rect, polygon=polygon)
    if all:
        params["all"] = True
    return _probe("mark_cells", reveal=reveal, **params)


@tool()
def export_player_map(
    path: Annotated[
        str,
        Field(description="Full local path ending .png, .jpg/.jpeg or .webp, or .dd2vtt for uvtt."),
    ],
    kind: Annotated[
        str,
        Field(
            description=(
                "normal, upscale (2x) or uvtt (a Universal VTT file; needs the UVTT "
                "Export mod too) (default normal)."
            )
        ),
    ] = "normal",
    quality: Annotated[
        int, Field(description="Whole number 1 to 100, for jpeg and webp (default 90).")
    ] = 90,
    ppi: Annotated[
        int, Field(description="uvtt: pixels per grid cell, 50 to 400 (default 100).")
    ] = 100,
    grid_lines: Annotated[
        bool, Field(description="uvtt: keep the grid lines in the image (default false).")
    ] = False,
    overwrite: Annotated[
        bool, Field(description="Replace an existing file (default false); ask the user first.")
    ] = False,
) -> dict:
    """Export the map for the players: every cell not marked explored is covered
    with the fog colour (Hex Crawl mod). Mark cells with mark_cells first.
    Wonderdraft's window must stay in view until it is done: if it was hidden,
    this fails and the file must NOT be shared, as hidden cells may show in it.
    Look at the picture before saying it is safe to share. The map itself is
    unchanged. For the whole map, export_map or export_uvtt."""
    if kind not in ("normal", "upscale", "uvtt"):
        raise ValidationError("kind must be normal, upscale or uvtt")
    params: dict[str, Any] = {"path": path, "kind": kind, "overwrite": overwrite}
    if kind == "uvtt":
        params.update(ppi=ppi, grid_lines=grid_lines)
    else:
        suffix = Path(path).suffix.lower()
        formats = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}
        if suffix not in formats:
            raise ValidationError("path must end .png, .jpg, .jpeg or .webp")
        params.update(format=formats[suffix], quality=quality)
    _wait_idle("export the player map")
    before = _file_stamp(path)
    out = _probe("export_player_map", **params)
    deadline = time.monotonic() + GENERATE_TIMEOUT_SECONDS * 5
    status = _status_while_busy()
    while time.monotonic() < deadline and status["busy"]:
        time.sleep(GENERATE_POLL_SECONDS)
        status = _status_while_busy()
    outcome = status.get("player_export") or {}
    if outcome.get("window_hidden"):
        raise BridgeCommandError(
            f"Wonderdraft's window was hidden during the export, so {out['path']} may show "
            "hidden cells: do not share it. Export again with the window in view"
        )
    if outcome.get("state") != "done":
        raise BridgeCommandError(
            f"the player map was not exported: {outcome.get('error') or 'it did not finish'}"
        )
    written = _written_file(out["path"], before)
    return {
        "path": out["path"],
        "kind": kind,
        "explored": out["explored"],
        "cells": out["cells"],
        "bytes": written.stat().st_size,
    }


def _all_symbols() -> list[dict]:
    """Every symbol on the map, paging through list_symbols."""
    out: list[dict] = []
    offset = 0
    while True:
        page = _probe("list_symbols", limit=1000, offset=offset)
        out.extend(page["symbols"])
        if not page.get("truncated") or not page["symbols"]:
            return out
        offset += len(page["symbols"])


@tool()
def read_land(
    columns: Annotated[
        int, Field(description="Grid width in characters, 16 to 120 (default 48).")
    ] = 48,
) -> dict:
    """Where the land is: a coarse grid of the map (rows of '.' water, '#' land,
    '^' land with mountain symbols; each character is `cell` map pixels square),
    the land fraction, and each landmass, largest first (area in pixels, bbox
    [x, y, w, h], centroid, and its coast as a short outline [[x, y], ...]). Use
    it to see which sides are open sea, where there is room for forests and
    towns, and where rivers can reach the coast. Read-only: it reads the land
    mask in place, against the map's water level."""
    if not 16 <= columns <= 120:
        raise ValidationError("columns must be from 16 to 120")
    mask = _land_mask()
    peaks = [(s["x"], s["y"]) for s in _all_symbols() if s.get("type") == "mountain"]
    return landread.summarise(mask, columns=columns, mountains=peaks)


MAP_LAYERS_MAX_CELLS = 480  # the bridge's LAYERS_MAX
# check_map's read of the rivers: 8 px cells on a 1920 px map, and a reply that
# stays under the client's 1 MiB line even if every cell's colour differs.
CHECK_RIVER_CELLS = 240


@tool()
def read_map_layers(
    columns: Annotated[int, Field(description="Grid width in cells, 16 to 120 (default 48).")] = 48,
) -> dict:
    """What is painted where, read in place from Wonderdraft's own layers, on a
    coarse grid (each cell is the average of its pixels, so thin rivers show):
    land (. sea, # land, ~ river, o lake), the ground colour painted on land and
    the sea's tint, each as letter rows with a small palette (#rrggbb, cells,
    coverage 0-1). Use it before painting ground or water colour, placing
    towns by rivers, or to check shade_shallows and brush strokes took.
    Read-only. For landmasses and coast outlines, read_land."""
    if not 16 <= columns <= 120:
        raise ValidationError("columns must be from 16 to 120")
    _wait_idle("read the map")
    size = _probe("status")["map_size"]
    w, h = int(size["w"]), int(size["h"])
    cells = columns if w >= h else round(columns * h / w)
    cells = max(8, min(MAP_LAYERS_MAX_CELLS, cells))
    return maplayers.summarise(_probe("map_layers", cells=cells))


def _land_mask() -> landread.LandMask:
    """The land as Wonderdraft draws it: its land mask, read in place by the
    bridge (no export: an export unsets the user's tool) and compared with
    the map's water level."""
    _wait_idle("read the land")
    return landread.grid_mask(_probe("land_grid"))


def _all_labels() -> list[dict]:
    labels: list[dict] = []
    offset = 0
    while True:
        page = _probe("list_labels", limit=200, offset=offset)
        labels.extend(page["labels"])
        if not page.get("truncated") or not page["labels"]:
            break
        offset += len(page["labels"])
    return labels


@tool()
def check_layout() -> dict:
    """Find labels that collide: label on label, label on a symbol (castle, tree,
    mountain...), and labels running off the map. Each overlap names both,
    how deep it is in pixels, and `move` [dx, dy] that would clear it (pass to
    edit_labels(move_to=...) from the label's x, y, or rearrange). Symbols
    overlapping each other (a forest) are not reported. Run it after placing
    labels and again until `clean` is true. Read-only."""
    size = _probe("status")["map_size"]
    return layout.check(_all_labels(), _all_symbols(), size["w"], size["h"])


@tool()
def check_map() -> dict:
    """Check a world or regional map for what a viewer sees as wrong: blob-shaped
    land (against real coasts), smooth drawn-looking coasts, equal-sized
    islands, too little land, land symbols in the sea, oversized trees or
    mountains, a flat label size ladder, colliding labels, sea names on land,
    a dark sea, a heavy vignette, no frame, no scale bar, things under the
    frame, more than one compass, rivers that end short of any water,
    settlement names across a river, settlements mostly away from water. Also
    lists each settlement's distance to the nearest sea, lake or river
    (`water_px`) and to the next settlement (`nearest_px`), the driest first
    when there are over 40. `ok` is true only with no findings; each finding
    says what to fix and which skill covers it: read that skill before fixing.
    Run it after the terrain and before calling a map finished, and quote what
    it returned. It cannot see the title or ground colour: look at the map for
    those. Read-only: it reads the land mask in place and renders the map once
    to a temporary file."""
    mask = _land_mask()
    symbols = _all_symbols()
    labels = _all_labels()
    size = _probe("status")["map_size"]
    peaks = [(s["x"], s["y"]) for s in symbols if s.get("type") == "mountain"]
    land = landread.summarise(mask, mountains=peaks)
    render = captures.capture_dir() / f"sea-{captures.new_name()}"
    try:
        export_map(str(render).replace("\\", "/"), overwrite=True)
        sea = landread.sea_brightness(render.read_bytes(), mask)
    finally:
        render.unlink(missing_ok=True)
    overlays = _probe("get_overlays")
    style = set_map_style().get("style", {})
    # Last: the slowest read, and the rest of the check stands without it.
    try:
        layers = _probe("map_layers", cells=CHECK_RIVER_CELLS)
        rivers = maplayers.decode_land(layers["land"], int(layers["grid"]["w"]))
    except (BridgeCommandError, BridgeUnavailableError, BridgeProtocolError):
        rivers = None
    return mapcheck.check(
        land,
        lambda x, y: mask.is_land(int(x), int(y)),
        symbols,
        labels,
        layout.check(labels, symbols, size["w"], size["h"]),
        overlays,
        size["w"],
        size["h"],
        sea_brightness=sea,
        style=style,
        is_fresh=lambda x, y: mask.is_fresh(int(x), int(y)),
        rivers=rivers,
    )


@tool()
def list_symbols(
    limit: Annotated[int, Field(description="Most symbols returned, 1-1000 (default 200).")] = 200,
    offset: Annotated[
        int, Field(description="Items to skip, for paging when `truncated` (default 0).")
    ] = 0,
) -> dict:
    """Symbols on the map: texture, type, position, rotation (degrees), scale, layer,
    mirror, and the box it draws (w, h around cx, cy, before rotation). Page with
    offset when `truncated`."""
    return _probe("list_symbols", limit=limit, offset=offset)


@tool()
def fill_land(
    points: Annotated[
        list[list[float]],
        Field(
            description=(
                "Outline [[x, y], ...] in map pixels, 3 to 2000, in order around "
                "the shape, edges not crossing; up to 10% past the map edge."
            )
        ),
    ],
    erase: Annotated[
        bool,
        Field(
            description=("True turns the inside to water: lakes, bays, channels (default false).")
        ),
    ] = False,
    roughness: Annotated[
        float,
        Field(
            description=(
                "0 to 1: breaks every edge into a natural coast; 0 keeps your "
                "edges exactly (default 0.5)."
            )
        ),
    ] = 0.5,
    seed: Annotated[
        int | None, Field(description="Repeats a coast; random if omitted (the reply says which).")
    ] = None,
) -> dict:
    """Make land inside an outline, as Wonderdraft's landmass lasso does: coastline,
    ground and shading come with it. Sketch the shape with 8-40 points (bays,
    capes, peninsulas); roughness makes the coast natural, 0 keeps straight
    cuts and precise channels. erase=true makes lakes inside land with a real
    shore. One undo step. Check the result with screenshot. A sketched coast
    reads as a smooth blob at full size: once the land is drawn, run
    roughen_coast to break every coast (import_land sketches with natural
    bays and islets from the start)."""
    if not 0 <= roughness <= 1:
        raise ValidationError("roughness must be from 0 to 1")
    if seed is None:
        seed = random.randrange(1_000_000)
    outline = coast.natural_outline(_round_points(points), roughness, seed)
    if roughness > 0:
        # Keep the wiggle inside what the bridge allows (10% past the map edge).
        size = _probe("status")["map_size"]
        mx, my = size["w"] * 0.1 - 1, size["h"] * 0.1 - 1
        outline = [
            [min(max(x, -mx), size["w"] + mx), min(max(y, -my), size["h"] + my)] for x, y in outline
        ]
    first = _probe("history")
    before = (first.get("top_id"), first.get("live_records"))
    out = _probe("fill_land", points=outline, erase=erase)
    out = {**out, "roughness": roughness, "seed": seed, "sent_points": len(outline)}
    if before[0] is None:
        return out  # an older bridge: it can't tell, so don't claim failure
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        after = _probe("history")
        changed = (after.get("top_id"), after.get("live_records")) != before
        if changed and after.get("undone") == 0:
            return out
        time.sleep(0.1)
    raise BridgeCommandError(
        "Wonderdraft changed no land: the outline may already be all "
        + ("water" if erase else "land")
        + ", or Wonderdraft's window is not drawing (minimised or a hidden remote "
        "desktop; screenshot shows black then)"
    )


def _lasso(action: str, **params: Any) -> dict:
    """One lasso action; waits while the lasso reads its outline back from a
    render (copy, cut, mirror, lift) and while a turned piece is put down."""
    out = _probe("lasso_land", action=action, **params)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and (
        out["lasso"].get("is_capturing") or (action == "confirm" and out["lasso"].get("holding"))
    ):
        time.sleep(0.2)
        out = _probe("lasso_land", action="state")
    if out["lasso"].get("is_capturing") or (action == "confirm" and out["lasso"].get("holding")):
        raise BridgeCommandError(f"the lasso's {action} did not finish in time")
    return out


@tool()
def edit_land(
    points: Annotated[
        list[list[float]],
        Field(
            description=(
                "Outline [[x, y], ...] in map pixels, edges not crossing, around "
                "the land to act on."
            )
        ),
    ],
    action: Annotated[
        str,
        Field(
            description=(
                "mirror (flip it left-right in place), copy (paste a copy at "
                "offset) or move (cut it and paste it at offset)."
            )
        ),
    ],
    offset: Annotated[
        list[float] | None, Field(description="[dx, dy] in map pixels; required for copy and move.")
    ] = None,
    scale: Annotated[
        float | list[float] | None,
        Field(
            description=(
                "copy and move only: a factor, or [x, y] factors, 0.05 to 20, of "
                "the outline's bounding box; the piece must stay 8-16384 pixels a "
                "side."
            )
        ),
    ] = None,
    rotation: Annotated[
        float | None,
        Field(description=("copy and move only: degrees clockwise about its centre, -360 to 360.")),
    ] = None,
) -> dict:
    """Wonderdraft's land lasso on the land inside an outline: mirror it, copy
    it or move it (rivers and lakes inside move with it). scale and rotation
    are applied before the offset, as dragging the piece's handles sets them.
    Undo steps: mirror 3, copy 2, move 3 (lifting the land is one, putting it
    down two). Your tool and your copied land come back afterwards. To add or
    erase land, use fill_land."""
    if action not in ("mirror", "copy", "move"):
        raise ValidationError("action must be mirror, copy or move")
    if action != "mirror" and (offset is None or len(offset) != 2):
        raise ValidationError("copy and move need offset [dx, dy]")
    if action == "mirror" and (scale is not None or rotation is not None):
        raise ValidationError("scale and rotation go with copy or move")
    factors = None
    if scale is not None:
        if isinstance(scale, (int, float)):
            factors = [float(scale), float(scale)]
        else:
            factors = [float(v) for v in scale]
        if len(factors) != 2 or not all(0.05 <= f <= 20 for f in factors):
            raise ValidationError("scale must be a factor (or [x, y] factors) from 0.05 to 20")
    if rotation is not None and not -360 <= float(rotation) <= 360:
        raise ValidationError("rotation must be degrees from -360 to 360")
    if factors is not None and points:
        # The bridge scales to 8-16384 pixels a side: check before lifting.
        xs = [float(pt[0]) for pt in points]
        ys = [float(pt[1]) for pt in points]
        w, h = (max(xs) - min(xs)) * factors[0], (max(ys) - min(ys)) * factors[1]
        if not (8 <= w <= 16384 and 8 <= h <= 16384):
            raise ValidationError(
                f"scaled, the piece would be {w:.0f} x {h:.0f} pixels; keep it 8 to 16384 a side"
            )
    turned = None
    try:
        _lasso("select", points=points)
        held = True
        if action == "mirror":
            held = bool(_lasso("mirror")["lasso"].get("holding"))
        else:
            if action == "copy":
                _lasso("copy")
                _lasso("paste")
            else:
                _lasso("lift")
            try:
                if factors is not None:
                    rect = _lasso("state")["lasso"]["rect"]
                    _lasso(
                        "scale",
                        size=[round(rect["w"] * factors[0], 2), round(rect["h"] * factors[1], 2)],
                    )
                if rotation:
                    turned = _lasso("rotate", degrees=float(rotation))["lasso"].get("angle")
                _lasso("move", offset=offset)
            except BridgeCommandError as exc:
                # The lifted land goes back where it was; a copy is dropped.
                _lasso("cancel")
                raise BridgeCommandError(f"{exc}. Nothing was moved or copied") from exc
        if held:
            _lasso("confirm")
    finally:
        try:
            _probe("lasso_land", action="done")
        except BridgeCommandError:
            pass  # keep the original error; the lasso stays selected
    out: dict[str, Any] = {"action": action, "points": len(points), "offset": offset}
    if factors is not None:
        out["scale"] = factors
    if turned is not None:
        out["angle"] = turned
    return out


@tool()
def list_path_styles() -> dict:
    """Just the path style names (the same as list_styles' path list), for
    draw_path and edit_paths."""
    return _probe("list_path_styles")


@tool()
def draw_path(
    points: Annotated[
        list[list[float]], Field(description="[[x, y], ...] in map pixels, 2 to 1000.")
    ],
    style: Annotated[
        str,
        Field(description=("A style name or path from list_path_styles (default path_blended).")),
    ] = "path_blended",
    width: Annotated[
        float | None, Field(description="1.5 to 64; omit for the path tool's current width.")
    ] = None,
    color: Annotated[
        str | None, Field(description='"#rrggbb"; omit for the path tool\'s current colour.')
    ] = None,
    roughness: Annotated[
        float | None,
        Field(description="0 (smooth) to 1; omit for the path tool's current setting."),
    ] = None,
    straight: Annotated[
        bool, Field(description="Join the points with straight lines (default false).")
    ] = False,
    over_symbols: Annotated[
        bool,
        Field(
            description=("Draw it over symbols, the path tool's Draw Over Symbols (default false).")
        ),
    ] = False,
    layer: Annotated[
        int | None,
        Field(
            description=(
                "Symbol layer -5 to 5: the path draws above lower layers' symbols and "
                "under its own and higher ones. With the Advanced Layers mod on, that "
                "layer's eye hides it too. Omit for Wonderdraft's own under/over."
            )
        ),
    ] = None,
    route: Annotated[
        bool,
        Field(
            description=(
                "Roads: treat points as stops (2 to 50: towns, a pass) and find the "
                "way between each pair over the land, round the sea, lakes and "
                "mountains (a range is crossed only where there is no way round), as "
                "Wonderdraft's own generator routes its roads. Default false: through "
                "the points as given."
            )
        ),
    ] = False,
) -> dict:
    """Draw a path (road, trail, border line) through points, as Wonderdraft's
    path tool draws them: a smooth curve with its own wobble. One undo step.
    For a road between towns, route=true finds the way over land and round
    mountains instead of a straight line over a range or across a bay."""
    if route:
        points = _route_road(points)
    params: dict[str, Any] = {"points": _round_points(points), "style": style, "straight": straight}
    if over_symbols:
        params["over_symbols"] = True
    if layer is not None:
        params["layer"] = layer
    if width is not None:
        params["width"] = width
    if color is not None:
        params["color"] = color
    if roughness is not None:
        params["roughness"] = roughness
    out = _probe("draw_path", **params)
    if route:
        out = dict(out)
        out["routed"] = True
        out["route"] = params["points"]
    return out


def _route_road(stops: list[list[float]]) -> list[list[float]]:
    """A road through `stops` found over the land (roads.route per leg)."""
    if not 2 <= len(stops) <= 50:
        raise ValidationError("route takes 2 to 50 stops")
    _wait_idle("find the road")
    mask = landread.grid_mask(_probe("land_grid", cells=ROUTE_CELLS))
    mountains, trees = [], []
    for s in _all_symbols():
        if s.get("hidden") or s.get("type") not in ("mountain", "tree"):
            continue
        r = float(s.get("radius") or 0) * abs(float(s.get("scale") or 1)) or 10.0
        (mountains if s["type"] == "mountain" else trees).append((s["x"], s["y"], r))
    path: list[list[float]] = []
    for a, b in zip(stops, stops[1:], strict=False):
        try:
            leg = roads.route(mask, a, b, mountains=mountains, trees=trees)
        except ValueError as exc:
            raise ValidationError(f"{exc}: from {a} to {b}") from exc
        path.extend(leg if not path else leg[1:])
    if len(path) > 1000:
        try:
            path = roads.thin(mask, path, 1000, mountains=mountains, trees=trees)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
    return path


@tool()
def edit_paths(
    rect: Annotated[
        list[float],
        Field(
            description=(
                "[x, y, w, h] in map pixels; paths with all their points inside are edited."
            )
        ),
    ],
    points: Annotated[
        list[list[float]] | None,
        Field(description=("New [[x, y], ...] for ONE path (narrow rect to it); omit to keep it.")),
    ] = None,
    color: Annotated[str | None, Field(description='"#rrggbb"; omit to keep it.')] = None,
    width: Annotated[float | None, Field(description="1.5 to 64; omit to keep it.")] = None,
    roughness: Annotated[float | None, Field(description="0 to 1; omit to keep it.")] = None,
    style: Annotated[
        str | None, Field(description="A style from list_path_styles; omit to keep it.")
    ] = None,
    straight: Annotated[
        bool | None,
        Field(description=("Straight lines (true) or a smooth curve (false); omit to keep it.")),
    ] = None,
    over_symbols: Annotated[
        bool | None,
        Field(description="Draw over symbols (true) or under (false); omit to keep it."),
    ] = None,
    layer: Annotated[
        int | None,
        Field(
            description=(
                "Symbol layer -5 to 5: the path draws above lower layers' symbols and "
                "under its own and higher ones. With the Advanced Layers mod on, that "
                "layer's eye hides it too. Omit to keep it."
            )
        ),
    ] = None,
) -> dict:
    """Restyle the paths lying wholly inside rect, or with points reshape ONE
    path (narrow rect to it; list_paths gives its points). A rect often catches
    short paths nearby. One undo step for all. Returns how many changed. To
    remove paths use delete_items(kind="paths"); to add one, draw_path."""
    return _probe(
        "edit_paths",
        rect=rect,
        **_given(
            points=points,
            color=color,
            width=width,
            roughness=roughness,
            style=style,
            straight=straight,
            over_symbols=over_symbols,
            layer=layer,
        ),
    )


@tool()
def list_paths(
    limit: Annotated[int, Field(description="Most paths returned, 1-1000 (default 50).")] = 50,
    offset: Annotated[
        int, Field(description="Items to skip, for paging when `truncated` (default 0).")
    ] = 0,
) -> dict:
    """Paths on the map: their points, color, width, style, roughness, whether
    straight, whether drawn over symbols, and their symbol layer (null when on
    none)."""
    return _probe("list_paths", limit=limit, offset=offset)


def _given(**params: Any) -> dict[str, Any]:
    """The params the caller set (None means: leave Wonderdraft's setting)."""
    return {key: value for key, value in params.items() if value is not None}


@tool()
def list_styles() -> dict:
    """Wonderdraft's style names: path and border textures (for draw_path and
    add_region), frame styles (set_frame), box styles (add_box) and fonts."""
    return _probe("list_styles")


def _coast_polygons(spacing: float = 8, seconds: float = 90) -> dict:
    """The coast as polygons, traced by the bridge on a thread as Wonderdraft's
    region tool traces its snapping outlines (seconds on a big map)."""
    _wait_idle("trace the coast")
    out = _probe("coast_polygons", spacing=spacing)
    deadline = time.monotonic() + seconds
    while out.get("tracing"):
        if time.monotonic() > deadline:
            raise BridgeCommandError("tracing the coast did not finish in time")
        time.sleep(0.2)
        out = _probe("coast_polygons", fetch=True)
    return out


@tool()
def add_region(
    points: Annotated[
        list[list[float]],
        Field(
            description=(
                "Outline [[x, y], ...] in map pixels, 3 to 1000 points in order around it."
            )
        ),
    ],
    color: Annotated[str | None, Field(description='"#rrggbb"; omit for blue.')] = None,
    opacity: Annotated[
        float | None,
        Field(
            description=(
                "Fill opacity, 0 to 1; omit for 0.25 (0.1-0.15 tints without "
                "washing out the symbols under it)."
            )
        ),
    ] = None,
    style: Annotated[
        str,
        Field(
            description=(
                "A border style from list_styles: border_dash, border_solid, "
                "border_dark_dot, border_gradient (default border_dash)."
            )
        ),
    ] = "border_dash",
    width: Annotated[
        float | None, Field(description="Border width, 2 to 20; omit for the default.")
    ] = None,
    smoothing: Annotated[
        float | None, Field(description="0 to 1, rounds the corners; omit for the default.")
    ] = None,
    snap_to_coast: Annotated[
        bool,
        Field(
            description=(
                "True: where two points in a row both lie within reach of the same "
                "coast (a lake's shore too), the outline follows the coast between "
                "them, the shorter way round, as Shift does with Wonderdraft's region "
                "tool. Sketch the inland border; put points on the coast where the "
                "region meets the sea. Default false."
            )
        ),
    ] = False,
    reach: Annotated[
        float,
        Field(
            description=(
                "With snap_to_coast: how near the coast a point must be, 4 to 100 px (default 20)."
            )
        ),
    ] = 20,
) -> dict:
    """Add a region (a territory: a tinted area with a border, for kingdoms,
    provinces, zones) inside an outline. One undo step. snap_to_coast makes
    its seaward edges follow the coastline."""
    outline = _round_points(points)
    out: dict[str, Any] = {}
    if snap_to_coast:
        if not 4 <= reach <= 100:
            raise ValidationError("reach must be from 4 to 100 pixels")
        found = _coast_polygons()
        outline = coast.snap_to_coast(outline, found["polygons"], reach=reach)
        out["snapped_points"] = len(outline)
        if found.get("truncated"):
            out["note"] = (
                "the coast had more points than the bridge sends; some coasts were left out"
            )
    done = _probe(
        "add_territory",
        points=outline,
        style=style,
        **_given(color=color, opacity=opacity, width=width, smoothing=smoothing),
    )
    return {**done, **out}


@tool()
def edit_regions(
    rect: Annotated[
        list[float],
        Field(
            description=(
                "[x, y, w, h] in map pixels; regions with all their points "
                "inside, at most 20, are edited."
            )
        ),
    ],
    color: Annotated[str | None, Field(description='"#rrggbb"; omit to keep it.')] = None,
    opacity: Annotated[
        float | None, Field(description="Fill opacity, 0 to 1; omit to keep it.")
    ] = None,
    width: Annotated[
        float | None, Field(description="Border width, 2 to 20; omit to keep it.")
    ] = None,
    smoothing: Annotated[
        float | None, Field(description="0 to 1, rounds the corners; omit to keep it.")
    ] = None,
    style: Annotated[
        str | None, Field(description="A border style from list_styles; omit to keep it.")
    ] = None,
    points: Annotated[
        list[list[float]] | None,
        Field(
            description=(
                "A new outline [[x, y], ...] for ONE region (narrow rect to it); omit to keep it."
            )
        ),
    ] = None,
) -> dict:
    """Restyle or reshape the regions lying inside rect (all their points
    inside), as Wonderdraft's Edit Territories tool does. One undo step per
    region."""
    return _probe(
        "edit_regions",
        rect=rect,
        **_given(
            color=color,
            opacity=opacity,
            width=width,
            smoothing=smoothing,
            style=style,
            points=points,
        ),
    )


@tool()
def list_regions(
    limit: Annotated[int, Field(description="Most regions returned, 1-1000 (default 50).")] = 50,
    offset: Annotated[
        int, Field(description="Items to skip, for paging when `truncated` (default 0).")
    ] = 0,
) -> dict:
    """List the regions (territories made with add_region): each one's outline
    points, colour and fill opacity. Use it before edit_regions or
    delete_items(kind="regions"): both pick regions by a rect holding all their
    points."""
    return _probe("list_territories", limit=limit, offset=offset)


@tool()
def set_grid(
    pattern: Annotated[
        str | None, Field(description="none, square, flat_hex or pointed_hex; omit to keep it.")
    ] = None,
    size: Annotated[
        float | None, Field(description="Cell size in map pixels, 16 to 512; omit to keep it.")
    ] = None,
    line_width: Annotated[float | None, Field(description="2 to 10; omit to keep it.")] = None,
    color: Annotated[
        str | None, Field(description='"#rrggbb" of the lines; omit to keep it.')
    ] = None,
    opacity: Annotated[
        float | None, Field(description="Opacity of the lines, 0 to 1; omit to keep it.")
    ] = None,
    layer: Annotated[
        str | None, Field(description="default, below_symbols or water_only; omit to keep it.")
    ] = None,
) -> dict:
    """Set the map's grid overlay. Leave a setting out to keep it. Not undoable
    (Wonderdraft records no step for the grid): the previous settings are
    returned."""
    return _probe(
        "set_grid",
        **_given(
            pattern=pattern,
            size=size,
            line_width=line_width,
            color=color,
            opacity=opacity,
            layer=layer,
        ),
    )


@tool()
def set_frame(
    enabled: Annotated[
        bool | None, Field(description="Show (true) or hide (false) the frame; omit to keep it.")
    ] = None,
    style: Annotated[
        str | None,
        Field(
            description=(
                "A frame name from list_styles (celtic_leaves, "
                "double_pen_vignette...); omit to keep it."
            )
        ),
    ] = None,
    scale: Annotated[float | None, Field(description="0.25 to 2; omit to keep it.")] = None,
    tint: Annotated[str | None, Field(description='"#rrggbb"; omit to keep it.')] = None,
) -> dict:
    """Show, hide or restyle the decorative frame around the map edge (style
    names: list_styles). The frame covers the map's outer band: keep labels and
    symbols clear of it (check_map reports what lies under it). Not undoable:
    the previous settings are returned; pass them back to revert."""
    return _probe("set_frame", **_given(enabled=enabled, style=style, scale=scale, tint=tint))


@tool()
def set_water_color(
    hue: Annotated[
        float | None,
        Field(
            description=("Hue shift from the theme's base colour, -0.5 to 0.5; omit to keep it.")
        ),
    ] = None,
    saturation: Annotated[
        float | None, Field(description="Saturation shift, -0.24 to 0.24; omit to keep it.")
    ] = None,
    value: Annotated[
        float | None, Field(description="Brightness shift, -0.5 to 0.5; omit to keep it.")
    ] = None,
    stain: Annotated[
        float | None, Field(description="Paper staining, 0 to 1; omit to keep it.")
    ] = None,
) -> dict:
    """Recolour the sea as Wonderdraft's Water Appearance panel does: shifts from
    the theme's base colour. Most maps want a pale sea, close to the paper: on
    the default Worn water, hue -0.2, saturation -0.2, value 0.25, stain 0.15
    renders at about 156 of 255 (check_map reports a dark sea). Look at the
    result: hue shifts differ by water texture. Undoable as in Wonderdraft: one
    step for hue, saturation and value together, one for the stain. The previous
    values are returned too. For the pale band of shallow water along the
    coasts that old charts show, shade_shallows once the land is final."""
    return _probe(
        "set_water",
        **_given(hue=hue, saturation=saturation, value=value, stain=stain),
    )


@tool()
def delete_items(
    kind: Annotated[
        str,
        Field(
            description=(
                "symbols (by position), labels (by centre), paths and regions "
                "(all their points inside), windroses or boxes (by centre)."
            )
        ),
    ],
    rect: Annotated[
        list[float] | None,
        Field(description="[x, y, w, h] in map pixels; or give polygon (or, for symbols, ids)."),
    ] = None,
    texture: Annotated[
        str | None,
        Field(
            description=(
                "symbols only: an exact texture path from list_symbols; omit for "
                "every symbol in rect."
            )
        ),
    ] = None,
    text: Annotated[
        str | None,
        Field(description="labels only: the exact label text; omit for every label in rect."),
    ] = None,
    polygon: Annotated[
        list[list[float]] | None,
        Field(
            description=(
                "An outline [[x, y], ...] (3 or more points, edges not crossing) to "
                "delete inside, instead of rect: e.g. the trees in a clearing."
            )
        ),
    ] = None,
    ids: Annotated[
        list[int] | None,
        Field(
            description=(
                "symbols only: their ids from list_symbols, up to 300; with rect or "
                "polygon, only those of them inside it."
            )
        ),
    ] = None,
) -> dict:
    """Delete map items inside rect (or polygon) with the editor's own
    delete, or symbols by id. Symbols, labels and paths go as one undo step;
    regions, windroses and boxes one step each. Hidden or locked symbol layers
    are left alone. Returns how many."""
    if rect is None and polygon is None and ids is None:
        raise ValidationError("give rect, polygon or ids (symbols) for what to delete")
    return _probe(
        "delete_items",
        kind=kind,
        **_given(rect=rect, polygon=polygon, ids=ids, texture=texture, text=text),
    )


@tool()
def edit_symbols(
    rect: Annotated[
        list[float],
        Field(description="[x, y, w, h] in map pixels; symbols with their centre inside."),
    ],
    texture: Annotated[
        str | None,
        Field(
            description=(
                "Only symbols with this exact texture path; omit for every symbol in rect."
            )
        ),
    ] = None,
    rotate_by: Annotated[
        float | None,
        Field(description=("Degrees added to each one's rotation, -360 to 360; omit for none.")),
    ] = None,
    reset_rotation: Annotated[
        bool, Field(description="Reset each one's rotation (default false).")
    ] = False,
    mirror: Annotated[bool, Field(description="Flip each one (default false).")] = False,
    scale: Annotated[
        float | None, Field(description="Set each one's scale, 0.05 to 20; omit to keep it.")
    ] = None,
    layer_by: Annotated[
        int | None,
        Field(description="Whole number added to each one's layer, -5 to 5; omit for none."),
    ] = None,
    move_by: Annotated[
        list[float] | None,
        Field(description="[dx, dy] in map pixels; omit to leave them in place."),
    ] = None,
    colors: Annotated[
        list[str] | None,
        Field(
            description=(
                'Three "#rrggbb" for the colourable ones; others are left alone. '
                "Omit to keep their colours."
            )
        ),
    ] = None,
) -> dict:
    """Edit the symbols inside rect with Wonderdraft's symbol move tool. Pass
    texture to touch only that symbol, since a rect often catches nearby trees:
    check with list_symbols first. Each change is one undo step. Returns how
    many symbols, steps and recolored."""
    return _probe(
        "edit_symbols",
        rect=rect,
        reset_rotation=reset_rotation,
        mirror=mirror,
        **_given(
            texture=texture,
            rotate_by=rotate_by,
            scale=scale,
            layer_by=layer_by,
            move_by=move_by,
            colors=colors,
        ),
    )


@tool()
def set_layers(
    water: Annotated[
        bool | None,
        Field(description="Show (true) or hide (false) the water layer; omit to keep it."),
    ] = None,
    land: Annotated[
        bool | None,
        Field(description="Show (true) or hide (false) the land layer; omit to keep it."),
    ] = None,
    paths: Annotated[
        bool | None,
        Field(description="Show (true) or hide (false) the paths layer; omit to keep it."),
    ] = None,
    symbols: Annotated[
        bool | None,
        Field(description="Show (true) or hide (false) the symbols layer; omit to keep it."),
    ] = None,
    regions: Annotated[
        bool | None,
        Field(description="Show (true) or hide (false) the regions layer; omit to keep it."),
    ] = None,
    labels: Annotated[
        bool | None,
        Field(
            description=(
                "Show (true) or hide (false) the labels layer, boxes included "
                "(Wonderdraft's labels eye hides both); omit to keep it."
            )
        ),
    ] = None,
    overlay: Annotated[
        bool | None,
        Field(
            description=(
                "Show (true) or hide (false) the overlay layer: the grid, frame, "
                "scale bar and trace image together (one eye in Wonderdraft); "
                "omit to keep it."
            )
        ),
    ] = None,
) -> dict:
    """Show (true) or hide (false) whole layers, as the eye checkboxes beside
    Wonderdraft's tool groups do; hidden layers are left out of exports too.
    For symbol layers -5 to 5 (cities, forests), use set_symbol_layers.
    Leave a layer out to keep it. Returns every layer's visibility."""
    return _probe(
        "set_layers",
        layers=_given(
            water=water,
            land=land,
            paths=paths,
            symbols=symbols,
            regions=regions,
            labels=labels,
            overlay=overlay,
        ),
    )


@tool()
def set_scale_bar(
    x: Annotated[
        float | None,
        Field(description="Its centre's x in map pixels, inside the map; omit to keep it."),
    ] = None,
    y: Annotated[
        float | None,
        Field(description="Its centre's y in map pixels, inside the map; omit to keep it."),
    ] = None,
    width: Annotated[
        float | None, Field(description="Bar width in map pixels, 64 to 2048; omit to keep it.")
    ] = None,
    height: Annotated[
        float | None, Field(description="Bar height in map pixels, 4 to 256; omit to keep it.")
    ] = None,
    segments: Annotated[
        int | None, Field(description="Whole number of segments, 1 to 32; omit to keep it.")
    ] = None,
    segment_distance: Annotated[
        float | None,
        Field(description=("How many units each segment is worth, 0.1 to 10000; omit to keep it.")),
    ] = None,
    units: Annotated[
        str | None,
        Field(
            description=('Unit name up to 40 characters, e.g. "Miles", "Leagues"; omit to keep it.')
        ),
    ] = None,
    numbers: Annotated[
        str | None,
        Field(
            description=(
                "Which segments are numbered: none, ends, every_other or all; omit to keep it."
            )
        ),
    ] = None,
    font: Annotated[
        str | None, Field(description="A font name from the Scale Creator panel; omit to keep it.")
    ] = None,
    font_size: Annotated[
        int | None, Field(description="Whole number 8 to 256; omit to keep it.")
    ] = None,
    font_color: Annotated[
        str | None, Field(description='"#rrggbb" of the numbers; omit to keep it.')
    ] = None,
    colors: Annotated[
        list[str] | None,
        Field(
            description=('Three "#rrggbb": the alternating segments and the edge; omit to keep it.')
        ),
    ] = None,
    line_width: Annotated[
        int | None, Field(description="Whole number 2 to 8; omit to keep it.")
    ] = None,
    outline_color: Annotated[
        str | None, Field(description='"#rrggbb" outline of the numbers; omit to keep it.')
    ] = None,
    outline_width: Annotated[
        int | None,
        Field(description=("Outline width of the numbers, whole number 0 to 32; omit to keep it.")),
    ] = None,
    remove: Annotated[bool, Field(description="Delete the scale bar (default false).")] = False,
) -> dict:
    """Add, move or restyle the map's scale bar (one per map), as Wonderdraft's
    Scale Creator does. Leave a setting out to keep it. Not undoable: the
    previous settings are returned."""
    return _probe(
        "set_scale_bar",
        remove=remove,
        **_given(
            x=x,
            y=y,
            width=width,
            height=height,
            segments=segments,
            segment_distance=segment_distance,
            units=units,
            numbers=numbers,
            font=font,
            font_size=font_size,
            font_color=font_color,
            colors=colors,
            line_width=line_width,
            outline_color=outline_color,
            outline_width=outline_width,
        ),
    )


@tool()
def set_trace_image(
    path: Annotated[
        str | None,
        Field(
            description=("A local .png, .jpg/.jpeg or .webp image; omit to keep the current one.")
        ),
    ] = None,
    opacity: Annotated[float | None, Field(description="0 to 1; omit to keep it.")] = None,
    scale: Annotated[float | None, Field(description="0.1 to 4; omit to keep it.")] = None,
    rotation: Annotated[
        float | None, Field(description="Degrees, -180 to 180; omit to keep it.")
    ] = None,
    blend: Annotated[str | None, Field(description="normal or additive; omit to keep it.")] = None,
    sorting: Annotated[
        str | None, Field(description="below_land, above_land or top; omit to keep it.")
    ] = None,
    clear: Annotated[
        bool, Field(description="Remove the trace image (default false); not with path.")
    ] = False,
    x: Annotated[
        float | None,
        Field(
            description=(
                "Where its centre goes, x in map pixels (it starts centred on the "
                "map); omit to keep it."
            )
        ),
    ] = None,
    y: Annotated[
        float | None,
        Field(
            description=(
                "Where its centre goes, y in map pixels (it starts centred on the "
                "map); omit to keep it."
            )
        ),
    ] = None,
) -> dict:
    """Show a reference image (the user's sketch, a real map) over the map to
    trace from, as Wonderdraft's Trace tool does, then draw the land over it
    with fill_land or import_land. Left out of exports. Leave a setting out to
    keep it; clear=true removes the image. Not undoable."""
    return _probe(
        "set_trace_image",
        clear=clear,
        **_given(
            path=path,
            opacity=opacity,
            scale=scale,
            rotation=rotation,
            blend=blend,
            sorting=sorting,
            x=x,
            y=y,
        ),
    )


@tool()
def set_map_style(
    water_texture: Annotated[
        str | None,
        Field(
            description=("A water texture name (call with nothing to see them); omit to keep it.")
        ),
    ] = None,
    ground_texture: Annotated[
        str | None,
        Field(
            description=("A ground texture name (call with nothing to see them); omit to keep it.")
        ),
    ] = None,
    coastline_style: Annotated[
        str | None,
        Field(
            description=("A coastline style name (call with nothing to see them); omit to keep it.")
        ),
    ] = None,
    coastline_color: Annotated[
        str | None, Field(description='"#rrggbb" or "#rrggbbaa"; omit to keep it.')
    ] = None,
    land_outline_color: Annotated[
        str | None, Field(description='"#rrggbb" or "#rrggbbaa"; omit to keep it.')
    ] = None,
    freshwater_color: Annotated[
        str | None, Field(description='"#rrggbb" or "#rrggbbaa"; omit to keep it.')
    ] = None,
    freshwater_outline_color: Annotated[
        str | None, Field(description='"#rrggbb" or "#rrggbbaa"; omit to keep it.')
    ] = None,
    coastal_fx_distance: Annotated[
        float | None, Field(description="0 to 32; one undo step; omit to keep it.")
    ] = None,
    land_outline_blend: Annotated[
        float | None, Field(description="0.01 to 2; one undo step; omit to keep it.")
    ] = None,
    vignette: Annotated[
        float | None, Field(description="0 to 1; one undo step; omit to keep it.")
    ] = None,
    color_filter: Annotated[
        float | None,
        Field(description="0 to 1; no undo step (none in Wonderdraft); omit to keep it."),
    ] = None,
    sharpen_labels: Annotated[
        bool | None,
        Field(
            description=(
                "Sharpen every label's text (the label panel's Sharpen Fonts, "
                "which applies to the whole map); no undo step (none in "
                "Wonderdraft); omit to keep it."
            )
        ),
    ] = None,
    color_grading: Annotated[
        list[list[Any]] | None,
        Field(
            description=(
                'The colour-grading ramp: 2 to 8 stops [offset 0-1, "#rrggbb"], offsets '
                "rising; the map's darks are mapped towards the colour at 0 and its "
                "lights towards the colour at 1 (the Map Effects panel's gradient). It "
                "shows as strongly as color_filter says (0 hides it). No undo step "
                "(none in Wonderdraft); omit to keep it."
            )
        ),
    ] = None,
) -> dict:
    """Wonderdraft's Map Effects panel, and the map-wide Sharpen Fonts for
    labels. Call with nothing to see the options and current values. Each
    setting is one undo step, as in Wonderdraft, except color_filter,
    color_grading and sharpen_labels (Wonderdraft records none). Returns the
    style and the previous one."""
    return _probe(
        "set_map_style",
        **_given(
            water_texture=water_texture,
            ground_texture=ground_texture,
            coastline_style=coastline_style,
            coastline_color=coastline_color,
            land_outline_color=land_outline_color,
            freshwater_color=freshwater_color,
            freshwater_outline_color=freshwater_outline_color,
            coastal_fx_distance=coastal_fx_distance,
            land_outline_blend=land_outline_blend,
            vignette=vignette,
            color_filter=color_filter,
            sharpen_labels=sharpen_labels,
            color_grading=color_grading,
        ),
    )


OWL_TIMEOUT_SECONDS = 180


def _wait_owl(deadline: float) -> None:
    """Wait while Rest of the Owl works. It blocks Wonderdraft, so the bridge
    may not answer for a while: a timed-out poll is retried."""
    while time.monotonic() < deadline:
        time.sleep(GENERATE_POLL_SECONDS)
        try:
            if not _probe("status")["busy"]:
                return
        except BridgeProtocolError:
            continue
    raise BridgeCommandError("Rest of the Owl did not finish in time; check get_status")


@tool()
def rest_of_the_owl(
    coastlines: Annotated[
        bool | None, Field(description="Roughen the coastlines; on unless false.")
    ] = None,
    ground: Annotated[bool | None, Field(description="Paint the ground; on unless false.")] = None,
    mountains: Annotated[
        bool | None, Field(description="Draw mountain ranges; on unless false.")
    ] = None,
    forests: Annotated[bool | None, Field(description="Draw forests; on unless false.")] = None,
    settlements: Annotated[
        bool | None, Field(description="Add settlements with roads; on unless false.")
    ] = None,
    mountain_amount: Annotated[
        float | None, Field(description="0 to 1; omit for the Owl panel's current value.")
    ] = None,
    tree_amount: Annotated[
        float | None, Field(description="0 to 1; omit for the Owl panel's current value.")
    ] = None,
    run: Annotated[
        bool,
        Field(description=("Press Run after Ready (default true); false only sets the options.")),
    ] = True,
    close: Annotated[
        bool, Field(description="Only leave the Owl panel, ignoring the rest (default false).")
    ] = False,
) -> dict:
    """Finish a map with Wonderdraft's "Rest of the Owl" (beta). First
    new_map(owl=true) and sketch the land (fill_land, brush_stroke). Then this
    presses Ready and, with run=true, Run: it roughens coastlines, paints the
    ground, draws mountain ranges and forests and adds settlements with roads.
    Only the roads can be undone: save first to keep a way back. Run once per
    map (a second Run is refused); the first needs coastlines on; settlements
    are refused while the map has paths (Run deletes them all)."""
    params = _given(
        coastlines=coastlines,
        ground=ground,
        mountains=mountains,
        forests=forests,
        settlements=settlements,
        mountain_amount=mountain_amount,
        tree_amount=tree_amount,
    )
    if close:
        return _probe("rest_of_the_owl", close=True)
    deadline = time.monotonic() + OWL_TIMEOUT_SECONDS
    out = _probe("rest_of_the_owl", run=run, **params)
    if out.get("stage") == "preparing":
        _wait_owl(deadline)
        out = _probe("rest_of_the_owl", run=run, **params)
        if out.get("stage") == "preparing":
            raise BridgeCommandError("Rest of the Owl is still preparing; call again shortly")
    if out.get("ran"):
        _wait_owl(deadline)
    status = _probe("status")
    return {**out, "symbols": status.get("symbols")}


@tool()
def set_symbol_layers(
    layers: Annotated[
        list[dict[str, Any]] | None,
        Field(
            description=(
                'Changes, up to 11: [{"layer": -5 to 5, "visible", "locked", '
                '"name" (up to 40 characters)}]. Omit to read the layers.'
            )
        ),
    ] = None,
    enabled: Annotated[
        bool | None,
        Field(description=("Switch Layer Management on (true) or off (false); omit to keep it.")),
    ] = None,
) -> dict:
    """Wonderdraft's Symbol Layers tab: per symbol layer (symbols, trees and
    mountains sit on these) set visible, locked or name, e.g.
    [{"layer": 2, "name": "Cities", "locked": true}]. Call with nothing to read
    them. Not undoable."""
    return _probe("symbol_layers", **_given(layers=layers, enabled=enabled))


@tool()
def invert_land() -> dict:
    """Swap land and water over the whole map, as the Wizard panel's Invert
    does: all land becomes sea and all sea land. Undoable. For one lake or bay,
    use fill_land(erase=true) instead."""
    return _probe("invert_land")


@tool()
def randomize_water(
    mirrors: Annotated[
        bool | None, Field(description="Set the Randomize Mirrors switch first; omit to keep it.")
    ] = None,
    offsets: Annotated[
        bool | None, Field(description="Set the Randomize Offsets switch first; omit to keep it.")
    ] = None,
    keep_stain: Annotated[
        bool,
        Field(
            description=(
                "Keep the sea's stain (default true); false lets Randomize pick a "
                "random stain too, as Wonderdraft's button does, which can darken a pale sea."
            )
        ),
    ] = True,
) -> dict:
    """Give the sea a new random water pattern, as the Water Appearance panel's
    Randomize does. One undo step. To recolour the sea use set_water_color; for
    another water texture, set_map_style."""
    return _probe(
        "randomize_water", **_given(mirrors=mirrors, offsets=offsets), keep_stain=keep_stain
    )


@tool()
def fill_color(
    color: Annotated[str, Field(description='"#rrggbb" for the whole map\'s ground or sea.')],
    tool: Annotated[str, Field(description="ground or water (default ground).")] = "ground",
) -> dict:
    """Colour all of the map's ground (or all of its sea) one colour, as the
    ground or water colour brush's Fill does. Undoable. Trees and mountains
    keep their old colour: run resample_symbols afterwards. For part of the
    map, use paint_area (an area) or brush_stroke (a line) with the same tool."""
    return _probe("fill_color", tool=tool, color=color)


@tool()
def clone_symbols(
    rect: Annotated[
        list[float], Field(description="[x, y, w, h] in map pixels around the symbols to copy.")
    ],
    offset: Annotated[
        list[float], Field(description="[dx, dy] in map pixels from the originals to the copies.")
    ],
    texture: Annotated[
        str | None,
        Field(
            description=("Only symbols with this texture path (from list_symbols); omit for all.")
        ),
    ] = None,
) -> dict:
    """Copy the symbols inside rect and put the copies offset away, keeping their
    colours, size, rotation and layer, as Wonderdraft's symbol move tool clones
    a selection (no mouse input; your tool and view are kept). One undo step."""
    if len(rect) != 4 or len(offset) != 2:
        raise ValidationError("rect must be [x, y, w, h] and offset [dx, dy]")
    x, y, w, h = (float(v) for v in rect)
    dx, dy = float(offset[0]), float(offset[1])
    before = _probe("status")["symbols"]
    out = _probe(
        "symbol_group",
        action="clone",
        rect=[x, y, w, h],
        offset=[dx, dy],
        **_given(texture=texture),
    )
    after = _probe("status")["symbols"]
    if after != before + out["cloned"]:
        raise BridgeCommandError(
            f"expected {out['cloned']} copies but the map has {after - before} more "
            "symbols; check get_history"
        )
    if out.get("steps") != 1:
        raise BridgeCommandError(
            "the copies were made but no undo step was recorded; check get_history"
        )
    result = {"cloned": out["cloned"], "offset": [dx, dy]}
    if "skipped" in out:
        result["skipped"] = out["skipped"]
    return result


@tool()
def merge_symbols(
    rect: Annotated[
        list[float],
        Field(description=("[x, y, w, h] in map pixels around the symbols to merge (at least 2).")),
    ],
    texture: Annotated[
        str | None,
        Field(
            description=("Only symbols with this texture path (from list_symbols); omit for all.")
        ),
    ] = None,
) -> dict:
    """Merge the symbols inside rect into one symbol image, as the symbol move
    tool's Merge does. The merged symbol has no texture path; undo splits it again. It
    takes the symbol brush's current layer and type, not those of the symbols merged:
    check its layer with list_symbols. Symbols on hidden or locked layers are left out.
    One undo step."""
    if len(rect) != 4:
        raise ValidationError("rect must be [x, y, w, h]")
    before = _probe("status")["symbols"]
    out = _probe(
        "symbol_group", action="merge", rect=[float(v) for v in rect], **_given(texture=texture)
    )
    deadline = time.monotonic() + GENERATE_TIMEOUT_SECONDS
    while time.monotonic() < deadline and not _probe("symbol_group", action="state")["recorded"]:
        time.sleep(GENERATE_POLL_SECONDS)
    if not _probe("symbol_group", action="state")["recorded"]:
        # Still running: leave it (Wonderdraft reports "merging"; the bridge
        # finishes it on its own after 30 s).
        raise BridgeCommandError("the merge is still running; check get_status, then list_symbols")
    _probe("symbol_group", action="done")
    after = _probe("status")["symbols"]
    if after != before - out["merging"] + 1:
        raise BridgeCommandError(
            f"the merge did not finish: {before} symbols before, {after} now; check get_history"
        )
    return {"merged": out["merging"], "symbols": after}


@tool()
def get_overlays() -> dict:
    """What is on the map besides symbols, labels, paths and regions: windroses
    (centres), boxes (rects), the grid, the frame and the water colour."""
    return _probe("get_overlays")


@tool()
def list_recent_maps() -> dict:
    """The maps in Wonderdraft's Menu > Open Recent, newest first (open one
    with open_map)."""
    return {"maps": _probe("app_lists")["recently_opened"]}


@tool()
def list_asset_packs() -> dict:
    """The asset packs Wonderdraft knows: its own default packs and installed
    custom packs (the Assets dialog). Read only; choosing which packs load is
    Wonderdraft's own setting."""
    out = _probe("app_lists")
    return {"default_packs": out["default_packs"], "custom_packs": out["custom_packs"]}


@tool()
def apply_theme(
    theme: Annotated[
        str,
        Field(
            description=(
                "Adventure, Black & White, Eastward, Feudal, Imagination, Paper, "
                "Pastel, Terra, Worn, or a theme the user added."
            )
        ),
    ],
    parts: Annotated[
        list[str] | None,
        Field(
            description=(
                "Only these parts of the Theme dialog's checklist, e.g. [\"Water "
                'Texture", "Water HSV"]; omit for all. An unknown name lists '
                "them."
            )
        ),
    ] = None,
) -> dict:
    """Apply one of Wonderdraft's map themes as its Theme dialog does: water and
    ground textures, colours, vignette, coast effects. Not undoable: save first
    if the current look matters."""
    return _probe("apply_theme", theme=theme, **_given(parts=parts))


@tool()
def new_map(
    width: Annotated[
        int, Field(description="Map width in map pixels, 512 to 8192 (default 1920).")
    ] = 1920,
    height: Annotated[
        int, Field(description="Map height in map pixels, 512 to 8192 (default 1080).")
    ] = 1080,
    theme: Annotated[
        str | None,
        Field(description=("A theme name, as apply_theme takes; omit for New Map's own choice.")),
    ] = None,
    owl: Annotated[
        bool, Field(description="Start in Rest of the Owl mode (default false).")
    ] = False,
) -> dict:
    """Start a new, empty map through Wonderdraft's New Map. With owl=true,
    sketch the land (fill_land, brush_stroke), then call rest_of_the_owl to
    finish the map. Refused while the open map has unsaved changes, and for a
    never-saved map unless new_map made it and nothing changed since: save it
    first. The user's New Map defaults (size, theme) are left as they were.
    Returns once the map is open."""
    out = _probe("new_map", width=width, height=height, owl=owl, **_given(theme=theme))
    deadline = time.monotonic() + GENERATE_TIMEOUT_SECONDS
    status: dict = {}
    while time.monotonic() < deadline:
        status = _probe("status")
        if (
            status["map_open"]
            and not status["busy"]
            and status.get("history_id") != out.get("old_history")
            and status["map_size"] == {"w": width, "h": height}
        ):
            break
        time.sleep(GENERATE_POLL_SECONDS)
    else:
        raise BridgeCommandError(
            f"the new map did not open in {GENERATE_TIMEOUT_SECONDS}s: {status}"
        )
    return {"width": width, "height": height, "theme": out.get("theme"), "owl": owl}


@tool()
def create_detail_map(
    rect: Annotated[
        list[float],
        Field(description="[x, y, w, h] in map pixels: the area of this map to enlarge."),
    ],
    zoom: Annotated[
        float,
        Field(
            description=(
                "How many times larger, 1 to 10, at most 8192 pixels each way (default 4)."
            )
        ),
    ] = 4,
    symbols: Annotated[bool, Field(description="Keep its symbols (default true).")] = True,
    trees: Annotated[bool, Field(description="Keep its trees (default true).")] = True,
    mountains: Annotated[bool, Field(description="Keep its mountains (default true).")] = True,
    paths: Annotated[bool, Field(description="Keep its paths (default true).")] = True,
    labels: Annotated[bool, Field(description="Keep its labels (default true).")] = True,
) -> dict:
    """Wonderdraft's Create Detail Map: a new map made from an area of this one,
    enlarged, with or without its symbols, trees, mountains, paths and labels.
    Windroses, boxes, the frame and the scale bar are always left out. It
    replaces the open map, so it is refused while there are unsaved changes:
    save first. This is how to start a regional map of part of a country or
    world map: its coast and rivers carry over instead of being redrawn from a
    picture. It only enlarges what is there; the worldmap-region skill says
    what to add. Returns once the detail map is open."""
    try:
        out = _probe(
            "detail_map",
            rect=rect,
            zoom=zoom,
            symbols=symbols,
            trees=trees,
            mountains=mountains,
            paths=paths,
            labels=labels,
        )
    except BridgeProtocolError:
        out = {"rect": [round(v) for v in rect], "zoom": zoom}
    used = float(out["zoom"])
    expected = (round(out["rect"][2] * used), round(out["rect"][3] * used))
    deadline = time.monotonic() + GENERATE_TIMEOUT_SECONDS * 3
    status: dict = {}
    while time.monotonic() < deadline:
        status = _status_while_busy()
        # The editor keeps its history object here, so wait for the new size.
        if (
            status["map_open"]
            and not status["busy"]
            and abs(status["map_size"]["w"] - expected[0]) <= 1
            and abs(status["map_size"]["h"] - expected[1]) <= 1
            and not status.get("map_file")
        ):
            break
        time.sleep(GENERATE_POLL_SECONDS)
    else:
        raise BridgeCommandError(f"the detail map did not open in time: {status}")
    return {"rect": out["rect"], "zoom": out["zoom"], "map_size": status.get("map_size")}


@tool()
def resize_map(
    width: Annotated[int, Field(description="New width in map pixels, 512 to 8192.")],
    height: Annotated[int, Field(description="New height in map pixels, 512 to 8192.")],
    anchor: Annotated[
        str,
        Field(
            description=(
                "Where the old map sits: top_left, top, top_right, left, center, "
                "right, bottom_left, bottom or bottom_right (default center)."
            )
        ),
    ] = "center",
    scale: Annotated[
        bool,
        Field(
            description=(
                "Scale the content instead of adding or cutting edges, keeping the "
                "map's shape (default false)."
            )
        ),
    ] = False,
) -> dict:
    """Resize the map through Wonderdraft's Resize Map. Cannot be undone and
    clears the undo history, so it is refused while there are unsaved changes:
    save first, and reopen the file to go back. Shrinking deletes the symbols,
    paths and boxes left wholly outside. scale=true keeps the map's shape
    (height = width x old height / old width, within a pixel)."""
    return _probe("resize_map", width=width, height=height, anchor=anchor, scale=scale)


@tool()
def add_windrose(
    x: Annotated[float, Field(description="Its centre's x in map pixels.")],
    y: Annotated[float, Field(description="Its centre's y in map pixels.")],
    color: Annotated[
        str | None,
        Field(description='"#rrggbb" of the lines; omit to keep the windrose tool\'s colour.'),
    ] = None,
    opacity: Annotated[
        float | None,
        Field(
            description=(
                "Opacity of the lines, 0 to 1. With color: that colour at this opacity "
                "(default 0.55). Alone: the tool's colour at this opacity."
            )
        ),
    ] = None,
    divisions: Annotated[
        int | None, Field(description="Number of lines, 4 to 32; omit to keep the tool's setting.")
    ] = None,
    line_width: Annotated[
        float | None, Field(description="2 to 16; omit to keep the tool's setting.")
    ] = None,
    inner_radius: Annotated[
        float | None, Field(description="0 to 1024 map pixels; omit to keep the tool's setting.")
    ] = None,
    outer_radius: Annotated[
        float | None, Field(description="32 to 9999 map pixels; omit to keep the tool's setting.")
    ] = None,
    circles: Annotated[
        int | None, Field(description="Inner rings, 0 to 2; omit to keep the tool's setting.")
    ] = None,
    fade_out: Annotated[
        bool | None, Field(description="The windrose tool's fade out switch; omit to keep it.")
    ] = None,
) -> dict:
    """Place a windrose (thin compass rhumb lines radiating over the map, a nautical
    chart look) with Wonderdraft's windrose tool. For a compass-rose emblem,
    place a symbol: list_symbol_assets("compass"). Settings you pass stay as
    the tool's settings, as they would for a user. Placed by the tool's own
    methods: the view stays put. One undo step."""
    out = _probe(
        "add_windrose",
        x=round(x, 2),
        y=round(y, 2),
        **_given(
            color=color,
            opacity=opacity,
            divisions=divisions,
            line_width=line_width,
            inner_radius=inner_radius,
            outer_radius=outer_radius,
            circles=circles,
            fade_out=fade_out,
        ),
    )
    return {"x": out["x"], "y": out["y"], "placed": True}


@tool()
def move_windrose(
    x: Annotated[
        float,
        Field(
            description=(
                "The windrose's current centre x, within 30 map pixels (see get_overlays)."
            )
        ),
    ],
    y: Annotated[
        float,
        Field(
            description=(
                "The windrose's current centre y, within 30 map pixels (see get_overlays)."
            )
        ),
    ],
    to_x: Annotated[float, Field(description="Its new centre x in map pixels.")],
    to_y: Annotated[float, Field(description="Its new centre y in map pixels.")],
) -> dict:
    """Move an existing windrose to a new centre, keeping its look, as
    Wonderdraft's Move Windrose tool does; the view stays put. One undo step.
    Pick it by its current centre (get_overlays lists them). To change its look,
    delete_items(kind="windroses") and add_windrose again."""
    return _probe(
        "move_windrose", x=round(x, 2), y=round(y, 2), to_x=round(to_x, 2), to_y=round(to_y, 2)
    )


@tool()
def add_box(
    rect: Annotated[
        list[float],
        Field(description="[x, y, w, h] in map pixels, at least 16 x 16, on the map."),
    ],
    style: Annotated[
        str | None,
        Field(
            description=(
                "A box name from list_styles (fancy_paper, old_ink_opaque...); "
                "omit for the box tool's current style."
            )
        ),
    ] = None,
    tint: Annotated[
        str | None, Field(description='"#rrggbb"; omit for the box tool\'s current tint.')
    ] = None,
) -> dict:
    """Draw a box (a framed parchment panel, for a legend, title or notes) with
    Wonderdraft's box tool's own methods (the view stays put). Put a label on it
    with add_label. One undo step."""
    if len(rect) != 4:
        raise ValidationError("rect must be [x, y, w, h]")
    rect = [round(float(v), 2) for v in rect]
    out = _probe("add_box", rect=rect, **_given(style=style, tint=tint))
    return {"rect": out["rect"], "placed": True}


@tool()
def resample_symbols(
    rect: Annotated[
        list[float] | None,
        Field(description="[x, y, w, h] in map pixels; omit (with polygon) for the whole map."),
    ] = None,
    polygon: Annotated[
        list[list[float]] | None,
        Field(description="An outline [[x, y], ...] instead of rect, 3 or more points."),
    ] = None,
    ids: Annotated[
        list[int] | None,
        Field(description="Symbol ids from list_symbols (up to 300); omit for all."),
    ] = None,
) -> dict:
    """Make the symbols that take the ground's colour (trees, mountains and
    other sampling symbols) match the ground under them again. Wonderdraft
    reads that colour when a symbol is placed and when a ground stroke passes
    over it; ground recoloured another way (fill_color, an import, an older
    map) leaves them the old colour. ONE undo step for all of them. Hidden or
    locked symbol layers are left alone. Run it after repainting the ground
    under existing forests and ranges."""
    if rect is not None and polygon is not None:
        raise ValidationError("give rect or polygon, not both")
    out = _probe("resample_symbols", **_given(rect=rect, polygon=polygon, ids=ids))
    if out.get("resampled") and not out.get("recorded", True):
        raise BridgeCommandError(
            f"{out['resampled']} symbols were recoloured but "
            f"{out.get('reason', 'no undo step was recorded')}"
        )
    return {**out, "undo_steps": 1 if out.get("recorded") else 0}


@tool()
def paint_area(
    points: Annotated[
        list[list[float]],
        Field(
            description="Outline [[x, y], ...] in map pixels, 3 to 1000 points, edges not crossing."
        ),
    ],
    color: Annotated[str, Field(description='"#rrggbb".')],
    tool: Annotated[
        str,
        Field(
            description=(
                "ground (the land's colour, under its texture) or water (the sea's "
                "tint). Default ground."
            )
        ),
    ] = "ground",
    feather: Annotated[
        float,
        Field(
            description=(
                "Soft edge in map pixels, 0 to 400 (default 60): the colour fades out "
                "over this distance inside the outline; 0 is a hard edge."
            )
        ),
    ] = 60,
    opacity: Annotated[
        float,
        Field(
            description=(
                "Strength inside the area, 0.05 to 1 (default 0.6); paint over it to build up."
            )
        ),
    ] = 0.6,
) -> dict:
    """Paint a whole area of ground colour (or sea tint) at once: a soft-edged
    patch inside an outline, blended over what is there, in ONE undo step,
    with Wonderdraft's own Ground Color (or Water Color) brush. For deserts,
    marsh, snowfields, farmland, shallows of one bay. The trees and mountains
    standing in it take the new ground colour. For a line of colour use
    brush_stroke; for the whole map, fill_color; for every coast,
    shade_shallows."""
    if len(points) < 3:
        raise ValidationError("an area needs at least 3 points")
    if len(points) > 1000:
        raise ValidationError("at most 1000 points")
    if coast.self_crossing(points):
        raise ValidationError("the outline's edges cross; draw it without crossings")
    _hex_rgb(color)
    if tool not in ("ground", "water"):
        raise ValidationError("tool must be ground or water")
    if not 0 <= feather <= 400:
        raise ValidationError("feather must be from 0 to 400 pixels")
    if not 0.05 <= opacity <= 1:
        raise ValidationError("opacity must be from 0.05 to 1")
    _wait_idle("paint the area")
    size = _probe("status")["map_size"]
    try:
        rect, w, h, pixels = terrain.area_layer(
            points, float(size["w"]), float(size["h"]), feather, opacity
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    name, file = _write_layer(w, h, pixels, 4)
    try:
        out = _probe("tint_water", name=name, color=color.strip().lower(), target=tool, rect=rect)
    finally:
        file.unlink(missing_ok=True)
    if not out.get("recorded", True):
        raise BridgeCommandError(
            f"the area was painted but {out.get('reason', 'no undo step was recorded')}"
        )
    done: dict[str, Any] = {"tool": tool, "color": color, "rect": rect, "undo_steps": 1}
    if "symbols_resampled" in out:
        done["symbols_resampled"] = out["symbols_resampled"]
    return done


@tool()
def generate_names(
    kind: Annotated[str, Field(description="water (seas, lakes, bays, rivers) or settlement.")],
    count: Annotated[int, Field(description="How many, 1 to 50 (default 10).")] = 10,
) -> dict:
    """Names from Wonderdraft's own name generator, without placing them: pick
    the ones that suit, then add_label / label_symbol with text. Each name is
    different. Changes nothing. (add_label(generate_name=...) places one.)"""
    if not 1 <= count <= 50:
        raise ValidationError("count must be from 1 to 50")
    return _probe("generate_names", kind=kind, count=count)


@tool()
def label_presets(
    action: Annotated[
        str,
        Field(description="list (default), save (add or replace one) or remove."),
    ] = "list",
    name: Annotated[
        str | None, Field(description="The preset's name, for save and remove.")
    ] = None,
    font: Annotated[str | None, Field(description="A font from list_styles.")] = None,
    size: Annotated[int | None, Field(description="Text size, a whole number.")] = None,
    color: Annotated[str | None, Field(description='Text colour "#rrggbb".')] = None,
    outline_width: Annotated[int | None, Field(description="Outline 0 to 32.")] = None,
    outline_color: Annotated[str | None, Field(description='"#rrggbb".')] = None,
    glow_width: Annotated[int | None, Field(description="Glow 0 to 32.")] = None,
    glow_color: Annotated[str | None, Field(description='"#rrggbb".')] = None,
) -> dict:
    """The map's label presets (City, Town, Water...), which add_label and
    edit_labels take as preset. list shows each with its style; save adds or
    replaces one, starting from the preset of that name (or the first) and
    changing what you give; remove deletes one. They are saved with the map
    (part of its theme). No undo step (Wonderdraft records none). Use it to
    fix a house style once, then label with preset=..."""
    if action not in ("list", "save", "remove"):
        raise ValidationError("action must be list, save or remove")
    if action == "list":
        return _probe("label_presets", action="list")
    if not name:
        raise ValidationError(f"{action} needs a preset name")
    styles = _given(
        font=font,
        size=size,
        color=color,
        outline_width=outline_width,
        outline_color=outline_color,
        glow_width=glow_width,
        glow_color=glow_color,
    )
    if action == "remove" and styles:
        raise ValidationError("remove takes only the name")
    return _probe("label_presets", action=action, name=name, **styles)


SWATCHES_DESC = (
    'Swatches, 1 to 40: "#rrggbb" or {"color": "#rrggbb", "name": text}; they replace '
    "the whole palette. Omit to keep it."
)


@tool()
def set_palettes(
    ground: Annotated[
        list[str | dict[str, str]] | None,
        Field(description="The Ground Colour panel's palette. " + SWATCHES_DESC),
    ] = None,
    water: Annotated[
        list[str | dict[str, str]] | None,
        Field(description="The Water Colour panel's palette. " + SWATCHES_DESC),
    ] = None,
) -> dict:
    """The map's colour palettes: the swatches in the Ground Colour and Water
    Colour panels (part of its theme, saved with the map). With nothing, reads
    them. Setting one replaces its swatches as applying a theme does, and its
    brush takes the first swatch's colour; paint with brush_stroke or
    paint_area in those colours for a consistent look. Nothing is painted and
    no theme file is written. No undo step (Wonderdraft records none for
    palettes). Returns both palettes."""
    if ground is None and water is None:
        return _probe("palettes")
    return _probe("set_palettes", **_given(ground=ground, water=water))


@tool()
def set_undo_limit(
    limit: Annotated[
        int | None,
        Field(
            description=(
                "Undo steps kept, 1 to 64 (the Preferences' range); omit to read the "
                "limit and how many steps the history holds."
            )
        ),
    ] = None,
) -> dict:
    """Wonderdraft's undo limit for this map's session: raise it before a long
    build so every step can still be undone. The Preferences are not changed;
    a new or opened map takes their value again. Lower than the steps held,
    the oldest steps are dropped (never one you undid, which redo needs)."""
    if limit is not None and not 1 <= limit <= 64:
        raise ValidationError("limit must be from 1 to 64")
    return _probe("undo_limit", **_given(limit=limit))


@tool()
def dump_map(
    include: Annotated[
        list[str] | None,
        Field(
            description=(
                "Top-level parts to return in full, e.g. symbols, labels, paths, "
                "territories (regions), windroses, theme, layers, grid, frame, scale; omit for "
                "only the summary (the whole file stays on disk)."
            )
        ),
    ] = None,
) -> dict:
    """The whole map as data, as Wonderdraft would save it, written to a
    JSON file in the captures folder without saving the map: symbols,
    labels, paths, regions, windroses, theme, layers, grid, frame, scale bar,
    boxes. The land, ground colour and sea tint
    images are given as their size only (read_land, read_map_layers read
    them). Returns the file's path, counts and the part names; include
    returns those parts. It does not change or save the map; there is no
    load-back."""
    name = f"map-{os.urandom(16).hex()}.json"
    out = _probe("map_json", name=name)
    path = captures.capture_dir() / name
    data = json.loads(path.read_text(encoding="utf-8"))
    done: dict[str, Any] = {
        "path": str(path),
        "counts": out.get("counts", {}),
        "keys": sorted(data),
    }
    if include:
        missing = [key for key in include if key not in data]
        if missing:
            raise ValidationError(f"include: no part {missing}; the map has {sorted(data)}")
        done["data"] = {key: data[key] for key in include}
    return done


@tool()
def place_image(
    path: Annotated[
        str,
        Field(
            description=(
                "Your own .png picture, a full local path; not from "
                "Wonderdraft's own folders. Transparent PNGs work best."
            )
        ),
    ],
    x: Annotated[float, Field(description="Centre x in map pixels.")],
    y: Annotated[float, Field(description="Centre y in map pixels.")],
    scale: Annotated[float, Field(description="0.05 to 4 (default 1).")] = 1,
    rotation: Annotated[
        float, Field(description="Degrees clockwise, -360 to 360 (default 0).")
    ] = 0,
) -> dict:
    """Put a picture of your own on the map as a symbol, as dropping a .png on
    Wonderdraft does: it is kept in the map file, and edit_symbols,
    delete_items and the symbol tools work on it. ONE undo step (Wonderdraft's
    own drop records none). Up to 4096 px a side. For Wonderdraft's own
    symbols, place_symbol."""
    return _probe("place_image", path=_user_file(path), x=x, y=y, scale=scale, rotation=rotation)


def _user_file(path: str) -> str:
    resolved = path
    try:
        candidate = Path(path)
        if candidate.is_absolute() and candidate.is_file():
            resolved = str(candidate.resolve())
    except (OSError, ValueError):
        resolved = path
    return resolved.replace("\\", "/")


@tool()
def measure(
    points: Annotated[
        list[list[float]],
        Field(description="[[x, y], ...] in map pixels, 2 or more (3 or more with area)."),
    ],
    area: Annotated[
        bool, Field(description="Also the area of the outline the points close (default false).")
    ] = False,
) -> dict:
    """Measure a route or an area, as Wonderdraft's Measuring tool does: the
    length along the points, in map pixels and, when the map has a scale bar,
    in its units (miles, km...); with area, the enclosed area too. Changes
    nothing. Use it to space towns a day's travel apart or size a kingdom."""
    if len(points) < 2:
        raise ValidationError("measure needs at least 2 points")
    if area and len(points) < 3:
        raise ValidationError("an area needs at least 3 points")
    length = sum(
        math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:], strict=False)
    )
    out: dict[str, Any] = {"distance_px": round(length, 2)}
    shoelace = 0.0
    if area:
        for a, b in zip(points, points[1:] + points[:1], strict=True):
            shoelace += a[0] * b[1] - b[0] * a[1]
        out["area_px"] = round(abs(shoelace) / 2, 2)
    bar = _probe("get_overlays").get("scale_bar")
    if bar and bar.get("width") and bar.get("segments") and bar.get("segment_distance"):
        per_px = float(bar["segment_distance"]) / (float(bar["width"]) / float(bar["segments"]))
        out["units"] = bar.get("units", "")
        out["distance"] = round(length * per_px, 2)
        if area:
            out["area"] = round(abs(shoelace) / 2 * per_px * per_px, 2)
    else:
        out["note"] = "the map has no scale bar (set_scale_bar): pixels only"
    return out


TOOL_NAMES = (
    "territory (regions, as add_region draws), edit_territory, windrose, move_windrose, "
    "lake, box, move_label, move_path, move_symbol, erase_symbol, trace, grid, frame, "
    "scale, measure, "
    "water_appearance, river, freshwater, water_color, wizard, land_brush, lasso, "
    "ground_brush, path, symbol, tree, mountain, label, or current (the tool "
    "already selected, no button pressed)"
)
TOOL_INPUT_DESCRIPTION = (
    "Fallback for anything without a dedicated tool: select one of Wonderdraft's "
    "tools (as its toolbar button does) and feed it mouse input inside the engine, "
    "a few frames apart. drag_to moves with the left button held; waits add up "
    "to 600 frames at most. Points must be in the current view (use set_view). "
    "Returns whether Wonderdraft recorded an undo step. Prefer the "
    "dedicated tools; check the result with screenshot or export_map."
)


@tool(description=TOOL_INPUT_DESCRIPTION)
def tool_input(
    tool: Annotated[str, Field(description="The tool to drive: " + TOOL_NAMES + ".")],
    steps: Annotated[
        list[dict[str, Any]],
        Field(
            description=(
                'Up to 400 steps [{"action", "x", "y"}] in map pixels, inside the '
                "current view; action move, click, right_click, double_click, "
                'press, release or drag_to, or {"action": "wait", "frames": '
                "1-120}."
            )
        ),
    ],
    keep_tool: Annotated[
        bool,
        Field(
            description=(
                "Leave the tool selected afterwards instead of restoring yours (default false)."
            )
        ),
    ] = False,
) -> dict:
    out = _probe("tool_input", tool=tool, steps=steps, keep_tool=keep_tool)
    deadline = time.monotonic() + GENERATE_TIMEOUT_SECONDS
    while time.monotonic() < deadline and _probe("status")["busy"]:
        time.sleep(GENERATE_POLL_SECONDS)
    outcome = _probe("input_status")
    if not outcome.get("done"):
        raise BridgeCommandError("the input is still running; check get_status")
    if not outcome.get("ok"):
        raise BridgeCommandError(f"stopped: {outcome.get('reason')}")
    return {"tool": out["tool"], "events": out["events"], "recorded": outcome.get("recorded")}


@tool()
def list_panels() -> dict:
    """List Wonderdraft's tool panels (the settings column beside the map) and
    which one is showing. The first step for a setting without a dedicated
    tool: list_panels, then tool_options(panel), select_tool, set_tool_option."""
    return _probe("list_panels")


@tool()
def tool_options(
    panel: Annotated[str, Field(description="A panel name from list_panels.")],
) -> dict:
    """List the controls in one tool panel (names from list_panels): each
    control's path, kind, label, current value and range or items. Use it to
    find set_tool_option's control path and valid values, for a setting no
    dedicated tool covers."""
    return _probe("tool_options", panel=panel)


@tool()
def set_tool_option(
    panel: Annotated[str, Field(description="A panel name from list_panels; it must be showing.")],
    control: Annotated[str, Field(description="A control path from tool_options.")],
    value: Annotated[
        Any,
        Field(
            description=(
                "A number for sliders and spin boxes, an item's text for option "
                'buttons, true/false for check buttons, "#rrggbb" or "#rrggbbaa" '
                "for colour pickers, text for text fields; ignored for a plain "
                "button."
            )
        ),
    ] = None,
) -> dict:
    """Set one control in a tool panel the way a user does, running
    Wonderdraft's own handler; a plain button is pressed. The panel must be
    showing: select its tool first
    with select_tool. Fallback for settings without a dedicated tool; whether it
    records an undo step depends on the setting."""
    return _probe("set_tool_option", panel=panel, control=control, value=value)


@tool(
    description="Select one of Wonderdraft's tools as its toolbar button does and "
    "leave it selected, with its side panel showing (tool_input puts your tool back; "
    "this does not). Use it before set_tool_option, or to hand the user a tool ready "
    "to use. Changes nothing on the map."
)
def select_tool(
    tool: Annotated[str, Field(description="The tool to select: " + TOOL_NAMES + ".")],
) -> dict:
    return _probe("select_tool", tool=tool)


@tool()
def get_history() -> dict:
    """The undo stack: how many steps, how many are undone, whether undo or redo
    would do anything, and the fields of the next step undo would revert."""
    return _probe("history")


@tool()
def undo() -> dict:
    """Undo the last recorded step, as Wonderdraft's Undo button does. One
    call reverts one step, and some tools record several (their descriptions
    say how many): check get_history first. Changes a tool describes as not
    undoable record no step and are not reverted. redo brings a step back."""
    return _probe("undo")


@tool()
def redo() -> dict:
    """Redo the step undo last reverted, as Wonderdraft's Redo does. One call
    brings back one step; a tool that recorded several needs as many redos
    (get_history lists the steps)."""
    return _probe("redo")


@tool()
def save_map(
    path: Annotated[
        str,
        Field(
            description=(
                "Full local path ending .wonderdraft_map; empty (default) "
                "saves to the map's own file."
            )
        ),
    ] = "",
    overwrite: Annotated[
        bool,
        Field(
            description=("Replace a different existing file (default false); ask the user first.")
        ),
    ] = False,
) -> dict:
    """Save the map: to its own file, as Wonderdraft's Save does (with the
    user's "save sequentially" preference on, that is a new -v2, -v3... file;
    the reply's path says which), or to `path`, which then becomes its file.
    Refuses to replace any other existing file unless overwrite=true; ask the
    user before passing it. Waits until Wonderdraft has written it, up to two
    minutes, and fails if it could not write the file."""
    _wait_idle("save the map")
    out = _probe("save_map", path=path, overwrite=overwrite)
    if out.get("saving"):
        _wait_idle("save the map", seconds=120)
        last = _probe("status").get("last_save") or {}
        if last.get("ok") is False:
            raise BridgeCommandError(
                f"Wonderdraft could not write {last.get('path')}; the map is still unsaved "
                "(check the folder exists and the file isn't open elsewhere)"
            )
        out = {**out, "saving": False, "saved": True}
    return out


@tool()
def open_map(
    path: Annotated[str, Field(description="Absolute local path ending .wonderdraft_map.")],
) -> dict:
    """Open a saved map. Refused while the open map has unsaved changes
    (save_map first), and when Wonderdraft can't read the file (locked,
    missing or damaged). Returns once the map has loaded and can be used."""
    out = _probe("open_map", path=path)
    # Open reloads Wonderdraft's scene, and the bridge refuses map tools while
    # the new one settles ("loading the map"): wait, as new_map does.
    deadline = time.monotonic() + GENERATE_TIMEOUT_SECONDS
    status: dict = {}
    while time.monotonic() < deadline:
        status = _status_while_busy()
        if status["map_open"] and not status["busy"]:
            return out
        time.sleep(GENERATE_POLL_SECONDS)
    raise BridgeCommandError(
        f"the map did not finish loading in {GENERATE_TIMEOUT_SECONDS}s: {status}"
    )


@tool()
def add_label(
    text: Annotated[str, Field(description="The label's text, 1 to 200 characters.")],
    x: Annotated[float, Field(description="Its centre's x in map pixels.")],
    y: Annotated[float, Field(description="Its centre's y in map pixels.")],
    size: Annotated[
        int | None,
        Field(
            description=("Font size, whole number 8 to 400; omit for the label tool's current one.")
        ),
    ] = None,
    color: Annotated[
        str | None, Field(description='"#rrggbb"; omit for the label tool\'s current one.')
    ] = None,
    font: Annotated[
        str | None, Field(description="A font name from list_styles; omit for none.")
    ] = None,
    outline_width: Annotated[
        int | None, Field(description="Whole number 0 to 32; omit for none.")
    ] = None,
    outline_color: Annotated[str | None, Field(description='"#rrggbb"; omit for none.')] = None,
    glow_width: Annotated[
        int | None, Field(description="Whole number 0 to 32; omit for none.")
    ] = None,
    glow_color: Annotated[str | None, Field(description='"#rrggbb"; omit for none.')] = None,
    letter_spacing: Annotated[
        int | None, Field(description="Whole number -512 to 512; omit for none.")
    ] = None,
    curvature: Annotated[
        float | None,
        Field(
            description=(
                "-1 to 1, 0 straight; 0.05-0.15 bends a long name gently, 0.3+ is "
                "a strong arc; omit for none."
            )
        ),
    ] = None,
    align: Annotated[str | None, Field(description="left, center or right; omit for none.")] = None,
    rotation: Annotated[
        float | None, Field(description="Absolute rotation in degrees, -360 to 360; omit for none.")
    ] = None,
    layer: Annotated[int | None, Field(description="Whole number -5 to 5; omit for none.")] = None,
    preset: Annotated[
        str | None,
        Field(
            description=(
                "A label preset name, e.g. City, Town, Water: applied first, so "
                "other styles override it; omit for none."
            )
        ),
    ] = None,
    generate_name: Annotated[
        str | None,
        Field(
            description=(
                "water or settlement: Wonderdraft's name generator picks the "
                "text; omit to use text."
            )
        ),
    ] = None,
) -> dict:
    """Add a text label centred on map pixel (x, y), as Wonderdraft's label tool does.
    For a settlement's or landmark's name use label_symbol instead: centred on
    the town's point, a name covers its symbol. Names of seas, lakes and rivers
    read as water in an italic face (font="IM FELL English Italic"), land names
    in a roman one ("IM FELL DW Pica"). One undo step; your label-tool settings
    and active tool are left as they
    were. Curvature 0.05-0.15 bends a long name gently along a coast or range.
    Styles beyond size and color are checked first, then applied to the new
    label as a second undo step (as edit_labels does). Returns the final text."""
    params: dict[str, Any] = {"text": text, "x": x, "y": y}
    if size is not None:
        params["size"] = size
    if color is not None:
        params["color"] = color
    params.update(
        _given(
            font=font,
            outline_width=outline_width,
            outline_color=outline_color,
            glow_width=glow_width,
            glow_color=glow_color,
            letter_spacing=letter_spacing,
            curvature=curvature,
            align=align,
            rotation=rotation,
            layer=layer,
            preset=preset,
            generate_name=generate_name,
        )
    )
    return _probe("add_label", **params)


@tool()
def edit_labels(
    rect: Annotated[
        list[float],
        Field(
            description=(
                "[x, y, w, h] in map pixels; labels centred inside, at most 20, are edited."
            )
        ),
    ],
    text: Annotated[
        str | None,
        Field(description=("Only labels with exactly this text; omit for every label in rect.")),
    ] = None,
    new_text: Annotated[
        str | None, Field(description="Replacement text, 1 to 200 characters; omit to keep it.")
    ] = None,
    size: Annotated[
        int | None, Field(description="Font size, whole number 8 to 400; omit to keep it.")
    ] = None,
    color: Annotated[str | None, Field(description='"#rrggbb"; omit to keep it.')] = None,
    font: Annotated[
        str | None, Field(description="A font name from list_styles; omit to keep it.")
    ] = None,
    outline_width: Annotated[
        int | None, Field(description="Whole number 0 to 32; omit to keep it.")
    ] = None,
    outline_color: Annotated[str | None, Field(description='"#rrggbb"; omit to keep it.')] = None,
    glow_width: Annotated[
        int | None, Field(description="Whole number 0 to 32; omit to keep it.")
    ] = None,
    glow_color: Annotated[str | None, Field(description='"#rrggbb"; omit to keep it.')] = None,
    letter_spacing: Annotated[
        int | None, Field(description="Whole number -512 to 512; omit to keep it.")
    ] = None,
    curvature: Annotated[
        float | None,
        Field(
            description=(
                "-1 to 1, 0 straight; 0.05-0.15 bends a long name gently, 0.3+ is "
                "a strong arc; omit to keep it."
            )
        ),
    ] = None,
    align: Annotated[
        str | None, Field(description="left, center or right; omit to keep it.")
    ] = None,
    rotation: Annotated[
        float | None,
        Field(description="Absolute rotation in degrees, -360 to 360; omit to keep it."),
    ] = None,
    layer: Annotated[
        int | None, Field(description="Whole number -5 to 5; omit to keep it.")
    ] = None,
    preset: Annotated[
        str | None,
        Field(
            description=(
                "A label preset name, e.g. City, Town, Water: applied first, so "
                "other styles override it; omit to keep it."
            )
        ),
    ] = None,
    generate_name: Annotated[
        str | None,
        Field(
            description=(
                "water or settlement: Wonderdraft's name generator picks the text; omit to keep it."
            )
        ),
    ] = None,
    move_to: Annotated[
        list[float] | None,
        Field(
            description=(
                "[x, y]: the label's new centre in map pixels (rect must match "
                "one label); omit to leave it."
            )
        ),
    ] = None,
) -> dict:
    """Restyle, rename or move the labels centred inside rect, as Wonderdraft's
    label panel does. One undo step per label. Returns the edited labels."""
    return _probe(
        "edit_labels",
        rect=rect,
        **_given(
            text=text,
            new_text=new_text,
            size=size,
            color=color,
            font=font,
            outline_width=outline_width,
            outline_color=outline_color,
            glow_width=glow_width,
            glow_color=glow_color,
            letter_spacing=letter_spacing,
            curvature=curvature,
            align=align,
            rotation=rotation,
            layer=layer,
            preset=preset,
            generate_name=generate_name,
            move_to=move_to,
        ),
    )


# How near a symbol's drawn box the point given to label_symbol must be.
LABEL_SYMBOL_REACH = 40


@tool()
def label_symbol(
    text: Annotated[str, Field(description="The name to place, 1 to 200 characters.")],
    x: Annotated[float, Field(description="A point on or near the symbol to name, in map pixels.")],
    y: Annotated[float, Field(description="A point on or near the symbol to name, in map pixels.")],
    side: Annotated[
        str,
        Field(
            description=(
                "auto (default) tries right, left, below, above and takes the first "
                "side clear of other labels and symbols; or one of right, left, "
                "below, above."
            )
        ),
    ] = "auto",
    gap: Annotated[
        float,
        Field(description="Space between the symbol's box and the label, 0 to 40 px (default 6)."),
    ] = 6,
    size: Annotated[
        float | None, Field(description="Font size, 8 to 400; default the label tool's.")
    ] = None,
    color: Annotated[str | None, Field(description='Text colour "#rrggbb".')] = None,
    font: Annotated[str | None, Field(description="A font name from list_styles.")] = None,
    outline_width: Annotated[
        int | None, Field(description="Outline width 0 to 32 (default none).")
    ] = None,
    outline_color: Annotated[str | None, Field(description='Outline colour "#rrggbb".')] = None,
    preset: Annotated[
        str | None,
        Field(description="A label preset (City, Town...), applied before the other styles."),
    ] = None,
) -> dict:
    """Name a settlement or landmark beside its symbol, the way draughtsmen
    placed town names: horizontal, just past the symbol's drawn box, to the
    right first, then left, below, above, whichever is clear of other labels
    and symbols and inside the map. Use it instead of add_label for any name
    that belongs to a symbol: a label centred on a town's point covers the
    town. Three undo steps (add, style, move). Returns the side, the label's
    centre, and overlap_px (0 when clear)."""
    if side not in ("auto", *layout.SIDES):
        raise ValidationError("side must be auto, right, left, below or above")
    if not 0 <= gap <= 40:
        raise ValidationError("gap must be from 0 to 40 pixels")
    target = None
    nearest = math.inf
    for s in _all_symbols():
        if not s.get("w") or not s.get("h"):
            continue
        cx, cy = float(s.get("cx", s["x"])), float(s.get("cy", s["y"]))
        outside = max(abs(x - cx) - s["w"] / 2, abs(y - cy) - s["h"] / 2, 0)
        if outside <= LABEL_SYMBOL_REACH and outside + math.dist((x, y), (cx, cy)) / 1000 < nearest:
            target, nearest = s, outside + math.dist((x, y), (cx, cy)) / 1000
    if target is None:
        raise ValidationError(
            f"no symbol at ({x}, {y}); list_symbols gives each symbol's x, y and box"
        )
    style = {
        key: value
        for key, value in {
            "size": size,
            "color": color,
            "font": font,
            "outline_width": outline_width,
            "outline_color": outline_color,
            "preset": preset,
        }.items()
        if value is not None
    }
    cx, cy = float(target.get("cx", target["x"])), float(target.get("cy", target["y"]))
    add_label(text, cx, cy, **style)
    labels = _all_labels()
    mine = min(
        (lb for lb in labels if lb.get("text") == text),
        key=lambda lb: math.dist((float(lb["x"]), float(lb["y"])), (cx, cy)),
        default=None,
    )
    if mine is None or not mine.get("w"):
        raise BridgeCommandError("the label was added but could not be measured; check list_labels")
    size_now = _probe("status")["map_size"]
    sides = layout.SIDES if side == "auto" else (side,)
    chosen, lx, ly, clash = layout.choose_side(
        target,
        float(mine["w"]),
        float(mine["h"]),
        [lb for lb in labels if lb is not mine],
        _all_symbols(),
        size_now["w"],
        size_now["h"],
        gap=gap,
        sides=sides,
    )
    mx, my = float(mine["x"]), float(mine["y"])
    edit_labels([mx - 2, my - 2, 4, 4], text=text, move_to=[lx, ly])
    out: dict[str, Any] = {
        "text": text,
        "side": chosen,
        "x": lx,
        "y": ly,
        "symbol": str(target.get("texture", "")).rsplit("/", 1)[-1],
        "overlap_px": clash,
    }
    if clash:
        out["note"] = "no side was clear; this one overlaps least: check_layout to see what"
    return out


@tool()
def list_labels(
    limit: Annotated[int, Field(description="Most labels returned, 1-1000 (default 200).")] = 200,
    offset: Annotated[
        int, Field(description="Items to skip, for paging when `truncated` (default 0).")
    ] = 0,
) -> dict:
    """Labels on the map: text, centre (x, y), w and h (the box it covers before
    rotation, map pixels: keep labels and symbols apart with it), size, rotation
    (degrees), font, colours, align (0 left, 1 center, 2 right), curve, z_index
    (layer)."""
    return _probe("list_labels", limit=limit, offset=offset)


LOG_TAIL_BYTES = 256 * 1024


def _tail(path: Path, lines: int) -> list[str]:
    with path.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - LOG_TAIL_BYTES))
        data = f.read()
    return data.decode("utf-8", errors="replace").splitlines()[-lines:]


def _log_entry(path: Path, lines: int, missing_note: str) -> dict:
    if not path.is_file():
        return {"path": str(path), "lines": [], "note": missing_note}
    tail = _tail(path, lines)
    errors = sum(1 for line in tail if line.startswith(("**SCRIPT ERROR**", "ERROR:")))
    return {"path": str(path), "lines": tail, "errors": errors}


@tool()
def read_logs(
    lines: Annotated[
        int, Field(description="Newest lines from each log, 1 to 1000 (default 60).")
    ] = 60,
) -> dict:
    """The newest lines of two logs, to see what just happened:
    `wonderdraft` is Wonderdraft's own log (its prints and script errors, with file
    and line; needs an install with --dev-probes) and `bridge` is the bridge's log
    (start-up, refusals). `errors` counts error lines in the returned tail.
    `load_errors` is Wonderdraft's own list of resources it failed to load (what
    its Load Errors dialog shows; needs Wonderdraft running)."""
    lines = max(1, min(int(lines), 1000))
    try:
        load_errors = _probe("load_errors")
    except WorldmapMCPError as exc:
        load_errors = {"available": False, "errors": [], "note": str(exc)}
    return redact_secrets_deep(
        {
            "load_errors": load_errors,
            "wonderdraft": _log_entry(
                installer.wonderdraft_log_path(),
                lines,
                "not found: Wonderdraft's file logging is on only after "
                "`worldmap-mcp install DIR --dev-probes` (admin under Program Files, once) "
                "and a restart",
            ),
            "bridge": _log_entry(
                state_dir() / "bridge_log.txt", lines, "not found: no bridge has run"
            ),
        }
    )


@tool()
def set_view(
    x: Annotated[float, Field(description="Left edge of the area to frame, map pixels.")],
    y: Annotated[float, Field(description="Top edge of the area to frame, map pixels.")],
    w: Annotated[float, Field(description="Width of the area in map pixels, above 0.")],
    h: Annotated[float, Field(description="Height of the area in map pixels, above 0.")],
) -> dict:
    """Move and zoom Wonderdraft's view to frame a map rectangle; this moves the
    user's view too and changes nothing on the map. Use it before tool_input,
    whose points must be inside the view. To look at an area,
    screenshot(rect=...) aims and captures in one call. Returns the camera."""
    return _probe("view", x=x, y=y, w=w, h=h)


@tool()
def screenshot(
    rect: Annotated[
        list[float] | None,
        Field(
            description=(
                "[x, y, w, h] in map pixels to aim at first (padded to the "
                "window's shape); not with fit_map. Omit for the current view."
            )
        ),
    ] = None,
    fit_map: Annotated[
        bool, Field(description="Frame the whole map first (default false); not with rect.")
    ] = False,
) -> list:
    """See the map: a PNG of Wonderdraft's map view as it is now (no UI). rect or
    fit_map aims first; aiming moves the user's view too.
    Returns the image, the saved file's path (the newest 20 are kept) and the map
    area it shows, [x, y, w, h]: aiming pads rect to the window's shape."""
    if rect is not None and fit_map:
        raise ValidationError("pass rect or fit_map, not both")
    status = _probe("status")
    if status.get("drawing") is False:
        raise BridgeCommandError(
            "Wonderdraft's window is not drawing (minimised, the screen locked or asleep, "
            "or a remote desktop not on screen), so a screenshot would be black. Use "
            "export_map to see the map, or ask the user to show Wonderdraft's window."
        )
    if fit_map:
        size = status["map_size"]
        rect = [0, 0, size["w"], size["h"]]
    if rect is not None:
        if len(rect) != 4 or not all(math.isfinite(v) for v in rect):
            raise ValidationError("rect must be [x, y, w, h] with finite numbers")
        if rect[2] <= 0 or rect[3] <= 0:
            raise ValidationError("rect must be [x, y, w, h] with w and h above 0")
        x, y, w, h = rect
        _probe("view", x=x, y=y, w=w, h=h)
        time.sleep(captures.SETTLE_SECONDS)
    name = captures.new_name()
    reported = _probe("capture", name=name)
    path = captures.checked_path(reported.get("path"), name)
    data = captures.read_png(path)
    # How many to keep is the user's setting (the Worldmap MCP panel in Wonderdraft).
    keep = (status.get("settings") or {}).get("keep_captures", captures.KEEP)
    captures.prune(keep=int(keep), spare=path)
    out: list = [Image(data=data, format="png"), str(path)]
    view = _probe("view")
    if view.get("viewport") and view.get("zoom"):
        w = view["viewport"]["w"] * view["zoom"]
        h = view["viewport"]["h"] * view["zoom"]
        shown = [round(view["x"] - w / 2), round(view["y"] - h / 2), round(w), round(h)]
        out.append(f"shows map area [x, y, w, h] = {shown}")
    if reported.get("blank"):
        out.append(
            "The capture is black: Wonderdraft's window is not drawing (minimised, or a "
            "remote-desktop session not shown). Use export_map to see the map instead."
        )
    return out


def main() -> None:
    handshake.install()
    lifecycle.start()
    updates.start_background_check()
    mcp.run()
