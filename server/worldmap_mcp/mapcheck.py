"""check_map: the checks a program can make on a world or regional map."""

from __future__ import annotations

import math
import re
from collections.abc import Callable

# Real land fills 45-90% of its convex outline (median 75%) and is about
# 2:1 (Natural Earth, 1:10m). Rounder and fuller than this reads as a blob.
BLOB_FILL = 0.88
BLOB_FILL_ANY = 0.93
BLOB_RATIO = 1.5
# Landmasses smaller than this share of the map are too coarse to judge.
SHAPE_MIN_SHARE = 0.01
# The largest island is a median 2x the second (IQR 1.3-5.2).
EQUAL_RATIO = 0.8
# Less land than this leaves the frame empty (an island map is 25-55%);
# more has no upper limit: an inland map fills the frame by design.
LAND_MIN = 0.15
# Labels: four or five sizes, the largest 3-5x the smallest.
LADDER_MIN_LABELS = 6
LADDER_MIN_SIZES = 4
LADDER_MIN_RATIO = 2.5
# Symbols that belong in the sea.
SEA_WORDS = ("ship", "boat", "compass", "kraken", "serpent", "whale", "monster", "fish", "wreck")
MAX_EXAMPLES = 5
# Labels may lie over trees and hills (symbols give way to labels); only
# label-on-label and label-on-town are collisions.
TERRAIN_TYPES = ("tree", "mountain")
# The band a frame covers, as a share of the map's short side (times the
# frame's scale): an estimate; frames differ in width.
FRAME_BAND = 0.035
# Symbols that are settlements, by their texture's name.
SETTLEMENT_WORDS = (
    "castle",
    "city",
    "town",
    "village",
    "house",
    "hamlet",
    "port",
    "fort",
    "keep",
    "capital",
    "settlement",
    "tower",
    "farm",
)
# Largest drawn width that reads at map scale, as a share of the map's
# width: trees 1-2% by the style bible, mountains 3-5%.
MAX_DRAWN = {"tree": 0.05, "mountain": 0.1}
SMOOTH_COAST = 1.08
DARK_SEA = 145
HEAVY_VIGNETTE = 0.5
# Names of open water, which belong in the water (a lake may be named beside it).
WATER_NAME = re.compile(
    r"\b(sea|ocean|gulf|bay|strait|straits|sound|channel|bight|firth|lagoon)\b",
    re.IGNORECASE,
)
# How far to look for water from a settlement, as a share of the map's width.
WATER_SEARCH = 0.3


def _finding(check: str, detail: str, skill: str, **extra) -> dict:
    return {"check": check, "detail": detail, "skill": f"worldmap-{skill}", **extra}


def _name(texture: str) -> str:
    return texture.rstrip("/").split("/")[-1]


def _touches_edge(mass: dict, map_w: float, map_h: float, margin: float = 4) -> bool:
    x, y, w, h = (float(v) for v in mass.get("bbox", (0, 0, 0, 0)))
    return x <= margin or y <= margin or x + w >= map_w - margin or y + h >= map_h - margin


def _box_edge(item: dict, map_w: float | None = None, map_h: float | None = None) -> float:
    """Distance from the item's box to the near map edges (left/top), or with
    map_w and map_h to the far ones (right/bottom)."""
    cx = float(item.get("cx", item["x"]))
    cy = float(item.get("cy", item["y"]))
    hw, hh = float(item["w"]) / 2, float(item["h"]) / 2
    if map_w is None or map_h is None:
        return min(cx - hw, cy - hh)
    return min(map_w - (cx + hw), map_h - (cy + hh))


def _water_distance(
    x: float,
    y: float,
    is_land: Callable[[float, float], bool],
    reach: float,
    is_fresh: Callable[[float, float], bool] | None = None,
) -> float | None:
    """Pixels from (x, y) to the nearest water (sea, lake or river), or None
    past reach."""

    def wet(px: float, py: float) -> bool:
        return not is_land(px, py) or (is_fresh is not None and is_fresh(px, py))

    if wet(x, y):
        return 0.0
    r = 4.0
    while r <= reach:
        for k in range(48):
            a = 2 * math.pi * k / 48
            if wet(x + r * math.cos(a), y + r * math.sin(a)):
                return round(r)
        r += 4.0
    return None


def check(
    land: dict,
    is_land: Callable[[float, float], bool],
    symbols: list[dict],
    labels: list[dict],
    layout: dict,
    overlays: dict,
    map_w: float,
    map_h: float,
    sea_brightness: float | None = None,
    style: dict | None = None,
    is_fresh: Callable[[float, float], bool] | None = None,
) -> dict:
    findings: list[dict] = []

    fraction = float(land.get("land_fraction", 0))
    if fraction < LAND_MIN:
        findings.append(
            _finding(
                "land_share",
                f"land is only {fraction:.0%} of the map: the frame is mostly empty sea. "
                "A regional map is about half land, an island map 25-55%; make the land "
                "bigger or the map smaller (resize_map)",
                "landmass",
            )
        )
    masses = land.get("landmasses", [])
    for number, m in enumerate(masses, 1):
        share = float(m.get("map_share", 0))
        if share < SHAPE_MIN_SHARE or _touches_edge(m, map_w, map_h):
            continue  # too small to judge, or its outline is the frame's
        fill, ratio = float(m.get("hull_fill", 0)), float(m.get("elongation", 0))
        if fill > BLOB_FILL_ANY or (fill > BLOB_FILL and ratio < BLOB_RATIO):
            findings.append(
                _finding(
                    "blob_land",
                    f"landmass {number} (bbox {m.get('bbox')}) fills {fill:.0%} of its convex "
                    f"outline at {ratio:.1f}:1; real land fills 45-90% (median 75%) at about "
                    "2:1. Cut big bays and add a peninsula.",
                    "landmass",
                    landmass=number,
                )
            )
    for number, m in enumerate(masses, 1):
        ratio = float(m.get("coast_ratio") or 0)
        if not ratio or float(m.get("map_share", 0)) < SHAPE_MIN_SHARE:
            continue
        if _touches_edge(m, map_w, map_h) or ratio >= SMOOTH_COAST:
            continue
        findings.append(
            _finding(
                "smooth_coast",
                f"landmass {number} (bbox {m.get('bbox')}) has a smooth, drawn-looking coast "
                f"(crinkle {ratio:.2f}; Wonderdraft's generated coasts measure about 1.2). "
                "Run roughen_coast over it.",
                "landmass",
                landmass=number,
            )
        )
    judged = [m for m in masses if float(m.get("map_share", 0)) >= SHAPE_MIN_SHARE]
    if len(judged) >= 2:
        first, second = float(judged[0]["map_share"]), float(judged[1]["map_share"])
        if first and second / first >= EQUAL_RATIO:
            findings.append(
                _finding(
                    "equal_landmasses",
                    f"the two largest landmasses are {first:.1%} and {second:.1%} of the map; "
                    "the largest is usually about twice the second",
                    "landmass",
                )
            )

    in_sea = [
        s
        for s in symbols
        if not any(w in str(s.get("texture", "")).lower() for w in SEA_WORDS)
        and not is_land(float(s.get("cx", s.get("x", 0))), float(s.get("cy", s.get("y", 0))))
    ]
    if in_sea:
        examples = ", ".join(
            f"{_name(str(s.get('texture', '')))} at ({round(s['x'])}, {round(s['y'])})"
            for s in in_sea[:MAX_EXAMPLES]
        )
        findings.append(
            _finding(
                "symbols_in_sea",
                f"{len(in_sea)} land symbols stand in the sea: {examples}. Delete or move them "
                "(delete_items).",
                "terrain",
                count=len(in_sea),
            )
        )

    oversized = [
        s
        for s in symbols
        if s.get("type") in MAX_DRAWN and float(s.get("w") or 0) > MAX_DRAWN[s["type"]] * map_w
    ]
    if oversized:
        findings.append(
            _finding(
                "oversized_symbols",
                f"{len(oversized)} trees or mountains are drawn far too big (e.g. "
                f"{_name(str(oversized[0].get('texture', '')))} {float(oversized[0]['w']):.0f} px "
                f"wide on a {map_w:.0f} px map); trees read at 1-2% of the width, mountains "
                "3-5%. Re-scatter with symbol_width, or edit_symbols(scale=...).",
                "terrain",
                count=len(oversized),
            )
        )

    sizes = sorted({round(float(lb["size"]) / 2) * 2 for lb in labels if lb.get("size")})
    if len(labels) >= LADDER_MIN_LABELS and sizes:
        ratio = sizes[-1] / max(sizes[0], 1)
        if len(sizes) < LADDER_MIN_SIZES or ratio < LADDER_MIN_RATIO:
            findings.append(
                _finding(
                    "label_ladder",
                    f"labels use {len(sizes)} sizes ({', '.join(map(str, sizes))}), largest "
                    f"{ratio:.1f}x the smallest; use four or five by rank, the largest 3-5x "
                    "the smallest (seas and realms biggest, rivers and villages smallest)",
                    "labels",
                )
            )
    overlaps = [o for o in layout.get("overlaps", []) if o.get("b_type", "") not in TERRAIN_TYPES]
    over_terrain = len(layout.get("overlaps", [])) - len(overlaps)
    off_map = layout.get("off_map", [])
    if overlaps or off_map:
        findings.append(
            _finding(
                "label_collisions",
                f"check_layout: {len(overlaps)} overlaps, {len(off_map)} labels off the map; "
                "run check_layout and clear them",
                "labels",
                count=len(overlaps) + len(off_map),
            )
        )

    on_land = [
        str(lb.get("text", ""))
        for lb in labels
        if WATER_NAME.search(str(lb.get("text", "")))
        and is_land(float(lb.get("x", 0)), float(lb.get("y", 0)))
    ]
    if on_land:
        findings.append(
            _finding(
                "water_name_on_land",
                f"water names centred on land: {', '.join(on_land[:MAX_EXAMPLES])}. A sea, bay "
                "or gulf is named inside its water (edit_labels move_to), in the water style.",
                "labels",
                count=len(on_land),
            )
        )
    if sea_brightness is not None and sea_brightness < DARK_SEA:
        findings.append(
            _finding(
                "dark_sea",
                f"the sea renders at brightness {sea_brightness:.0f} of 255; a pale atlas sea is "
                "about 150-200 (set_water_color value up, saturation down; see the finishing "
                "skill). Leave it only if the brief's tradition uses a dark sea.",
                "finishing",
            )
        )
    vignette = float((style or {}).get("vignette") or 0)
    if vignette > HEAVY_VIGNETTE:
        findings.append(
            _finding(
                "heavy_vignette",
                f"vignette {vignette:.2f} darkens the edges of the map; 0.2-0.4 at most "
                "(set_map_style(vignette=...)).",
                "finishing",
            )
        )
    frame = overlays.get("frame") or {}
    if not frame.get("enabled"):
        findings.append(_finding("no_frame", "the frame is off (set_frame)", "finishing"))
    else:
        band = FRAME_BAND * min(map_w, map_h) * float(frame.get("scale") or 1)
        covered = [
            str(item.get("text") or _name(str(item.get("texture", ""))))
            for item in [
                s
                for s in symbols
                if s.get("type", "symbol") not in TERRAIN_TYPES and s.get("w") and s.get("h")
            ]
            + [lb for lb in labels if lb.get("w") and lb.get("h")]
            if _box_edge(item) < band or _box_edge(item, map_w, map_h) < band
        ]
        if covered:
            findings.append(
                _finding(
                    "under_frame",
                    f"{len(covered)} symbols or labels reach under the frame "
                    f"(within about {band:.0f} px of the edge): "
                    f"{', '.join(covered[:MAX_EXAMPLES])}. Move them inward.",
                    "finishing",
                    count=len(covered),
                )
            )
    if not overlays.get("scale_bar"):
        findings.append(_finding("no_scale_bar", "no scale bar (set_scale_bar)", "finishing"))
    compasses = len(overlays.get("windroses", [])) + sum(
        1 for s in symbols if "compass" in str(s.get("texture", "")).lower()
    )
    if compasses > 1:
        findings.append(
            _finding(
                "too_many_compasses",
                f"{compasses} compasses or windroses; one at most",
                "finishing",
            )
        )

    return {
        "ok": not findings,
        "findings": findings,
        "land_fraction": fraction,
        "landmasses": [
            {k: m.get(k) for k in ("bbox", "map_share", "hull_fill", "elongation")}
            for m in masses[:8]
        ],
        "symbols": len(symbols),
        "labels": len(labels),
        "label_sizes": sizes,
        "labels_over_terrain": over_terrain,
        "sea_brightness": sea_brightness,
        "settlements": [
            {
                "name": _name(str(s.get("texture", ""))),
                "x": round(float(s["x"])),
                "y": round(float(s["y"])),
                "water_px": _water_distance(
                    float(s.get("cx", s["x"])),
                    float(s.get("cy", s["y"])),
                    is_land,
                    WATER_SEARCH * map_w,
                    is_fresh,
                ),
            }
            for s in symbols
            if s.get("type", "symbol") == "symbol"
            and any(w in str(s.get("texture", "")).lower() for w in SETTLEMENT_WORDS)
        ][:40],
        "not_checked": (
            "the title and colour: look at the map (settlements' water_px counts sea, "
            "lakes and rivers)"
        ),
    }
