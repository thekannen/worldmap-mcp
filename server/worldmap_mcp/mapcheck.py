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
# A settlement this near water (a share of the map's width, past its own
# symbol) stands on it. About half of real towns do; under a third, with
# enough of them to judge, reads as scattered without regard to the rivers.
NEAR_WATER = 0.02
DRY_MIN_SETTLEMENTS = 6
DRY_SHARE = 1 / 3
MAX_SETTLEMENTS = 40
# A settlement's name is level and beside its symbol: within this many of its
# own heights of the symbol's box. Rivers' names follow the river, turned.
NAME_REACH = 1.5
NAME_LEVEL = 10  # degrees
# This share of a name's box over freshwater crosses the river, not brushes it.
NAME_WET = 0.1
FRESH_NAME = re.compile(
    r"\b(river|lake|loch|mere|tarn|pond|brook|stream|creek|beck|burn|rill|falls|water|waters)\b",
    re.IGNORECASE,
)
# A stream shorter than this share of the map's long side is a pond or a moat.
LOOSE_MIN = 0.03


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


def _name_owner(label: dict, settlements: list[dict]) -> dict | None:
    """The settlement a label names: the nearest one whose symbol it sits
    beside, if the label is level and not a water name; else None."""
    if not label.get("w") or not label.get("h"):
        return None
    turn = abs(float(label.get("rotation") or 0)) % 360
    text = str(label.get("text", ""))
    if min(turn, 360 - turn) > NAME_LEVEL or FRESH_NAME.search(text) or WATER_NAME.search(text):
        return None
    best, best_gap = None, NAME_REACH * float(label["h"])
    for s in settlements:
        dx = abs(float(label["x"]) - float(s.get("cx", s["x"])))
        dy = abs(float(label["y"]) - float(s.get("cy", s["y"])))
        gap = math.hypot(
            max(0.0, dx - (float(label["w"]) + float(s.get("w") or 0)) / 2),
            max(0.0, dy - (float(label["h"]) + float(s.get("h") or 0)) / 2),
        )
        if gap <= best_gap:
            best, best_gap = s, gap
    return best


def _wet_share(label: dict, is_fresh: Callable[[float, float], bool]) -> float:
    """How much of a level label's box lies over freshwater, 0 to 1."""
    x, y, w, h = (float(label[k]) for k in ("x", "y", "w", "h"))
    spots = [
        (x + w * ((i + 0.5) / 24 - 0.5), y + h * k) for i in range(24) for k in (-0.25, 0.0, 0.25)
    ]
    return sum(is_fresh(px, py) for px, py in spots) / len(spots)


def _loose_rivers(rows: list[str], map_w: float, map_h: float) -> list[dict]:
    """Streams that reach no water: freshwater cells joined to no sea, lake,
    other river or map edge. `rows` is read_map_layers' land grid (. sea,
    # land, ~ river, o lake). Each gives its bbox, and the closest pair of
    points between it and other water (`end` on it, `water` off it)."""
    gh, gw = len(rows), len(rows[0]) if rows else 0
    if not gw:
        return []
    cw, ch = map_w / gw, map_h / gh
    # Off the map, or under the frame, is an end: nobody sees past it.
    edge_x = max(1, round(FRAME_BAND * min(map_w, map_h) / cw))
    edge_y = max(1, round(FRAME_BAND * min(map_w, map_h) / ch))

    def around(x: int, y: int):
        for ny in range(max(0, y - 1), min(gh, y + 2)):
            for nx in range(max(0, x - 1), min(gw, x + 2)):
                if (nx, ny) != (x, y):
                    yield nx, ny

    def point(cell: tuple[int, int]) -> list[int]:
        return [round((cell[0] + 0.5) * cw), round((cell[1] + 0.5) * ch)]

    seen: set[tuple[int, int]] = set()
    loose = []
    for y0 in range(gh):
        for x0 in range(gw):
            if rows[y0][x0] != "~" or (x0, y0) in seen:
                continue
            seen.add((x0, y0))
            stream, stack, ends = [], [(x0, y0)], False
            while stack:
                x, y = stack.pop()
                stream.append((x, y))
                if x < edge_x or y < edge_y or x >= gw - edge_x or y >= gh - edge_y:
                    ends = True
                for cell in around(x, y):
                    kind = rows[cell[1]][cell[0]]
                    if kind in ".o":
                        ends = True
                    elif kind == "~" and cell not in seen:
                        seen.add(cell)
                        stack.append(cell)
            xs, ys = [x for x, _ in stream], [y for _, y in stream]
            span = max((max(xs) - min(xs) + 1) * cw, (max(ys) - min(ys) + 1) * ch)
            if ends or span < LOOSE_MIN * max(map_w, map_h):
                continue
            # Spread out over the land until other water is met.
            start = {cell: cell for cell in stream}
            ring, met = list(stream), None
            while ring and met is None:
                following = []
                for cell in ring:
                    for step in around(*cell):
                        if step in start:
                            continue
                        start[step] = start[cell]
                        if rows[step[1]][step[0]] != "#":
                            gap = math.dist(step, start[step])
                            if met is None or gap < met[0]:
                                met = (gap, start[step], step)
                        following.append(step)
                ring = following
            loose.append(
                {
                    "bbox": [
                        round(min(xs) * cw),
                        round(min(ys) * ch),
                        round((max(xs) - min(xs) + 1) * cw),
                        round((max(ys) - min(ys) + 1) * ch),
                    ],
                    "end": point(met[1]) if met else None,
                    "water": point(met[2]) if met else None,
                }
            )
    return loose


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
    rivers: list[str] | None = None,
) -> dict:
    findings: list[dict] = []

    def is_wet(x: float, y: float) -> bool:
        """Freshwater by the point samples, or by the averaged rows, which
        show streams too thin for the samples to hit."""
        if is_fresh is not None and is_fresh(x, y):
            return True
        if not rivers or not (0 <= x < map_w and 0 <= y < map_h):
            return False
        row = rivers[int(y * len(rivers) / map_h)]
        return row[int(x * len(row) / map_w)] in "~o"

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

    if rivers:
        loose = _loose_rivers(rivers, map_w, map_h)
        if loose:
            where = "; ".join(
                f"from {r['end']} to water at {r['water']}" if r["water"] else f"bbox {r['bbox']}"
                for r in loose[:MAX_EXAMPLES]
            )
            findings.append(
                _finding(
                    "loose_rivers",
                    f"{len(loose)} rivers reach no sea, lake, larger river or map edge. Shortest "
                    f"gaps: {where}. Undo and carve again with the last point on the water it "
                    "feeds, or carve the gap. Leave one only if it dries up in a desert.",
                    "terrain",
                    count=len(loose),
                    rivers=loose[:MAX_EXAMPLES],
                )
            )

    def in_box(s: dict) -> bool:  # a legend's symbols are not places
        x, y = float(s.get("cx", s["x"])), float(s.get("cy", s["y"]))
        return any(
            0 <= x - float(b["x"]) <= float(b["w"]) and 0 <= y - float(b["y"]) <= float(b["h"])
            for b in overlays.get("boxes", [])
        )

    settlements = [
        s
        for s in symbols
        if s.get("type", "symbol") == "symbol"
        and not in_box(s)
        and any(w in str(s.get("texture", "")).lower() for w in SETTLEMENT_WORDS)
    ]
    spots = [(float(s.get("cx", s["x"])), float(s.get("cy", s["y"]))) for s in settlements]
    places = []
    dry = 0
    for i, (s, (cx, cy)) in enumerate(zip(settlements, spots, strict=True)):
        water = _water_distance(cx, cy, is_land, WATER_SEARCH * map_w, is_wet)
        reach = NEAR_WATER * map_w + max(float(s.get("w") or 0), float(s.get("h") or 0)) / 2
        dry += water is None or water > reach
        others = [math.dist((cx, cy), spot) for j, spot in enumerate(spots) if j != i]
        places.append(
            {
                "name": _name(str(s.get("texture", ""))),
                "x": round(float(s["x"])),
                "y": round(float(s["y"])),
                "water_px": water,
                "nearest_px": round(min(others)) if others else None,
            }
        )
    if len(places) >= DRY_MIN_SETTLEMENTS and len(places) - dry < DRY_SHARE * len(places):
        findings.append(
            _finding(
                "dry_settlements",
                f"{dry} of {len(places)} settlements stand away from water (over about "
                f"{NEAR_WATER * map_w:.0f} px from any sea, lake or river; see settlements' "
                "water_px). Most cities and about half the towns stand on water: move them to "
                "it, or bring them a stream. Leave it only in a dry country.",
                "settlements",
                count=dry,
            )
        )
    if len(places) > MAX_SETTLEMENTS:  # list the ones to look at: the driest
        places.sort(key=lambda p: -(math.inf if p["water_px"] is None else p["water_px"]))

    if is_fresh is not None:
        wet = [
            str(lb.get("text", ""))
            for lb in labels
            if _name_owner(lb, settlements) is not None and _wet_share(lb, is_fresh) > NAME_WET
        ]
        if wet:
            findings.append(
                _finding(
                    "label_on_river",
                    f"{len(wet)} settlement names lie across a river or lake: "
                    f"{', '.join(wet[:MAX_EXAMPLES])}. Move each to a dry side of its symbol "
                    "(edit_labels move_to).",
                    "labels",
                    count=len(wet),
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
        "settlements": places[:MAX_SETTLEMENTS],
        "settlements_total": len(places),
        "not_checked": (
            "the title and colour: look at the map"
            if rivers
            else "the title, colour, and where the rivers end: look at the map"
        ),
    }
