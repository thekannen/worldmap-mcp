"""Find labels that collide with other labels or with symbols (check_layout).

Boxes are centred rectangles with a rotation in degrees: labels from
list_labels (their text box, before rotation), symbols from list_symbols (the
sprite's drawn rect). Overlap uses the separating axis theorem; the suggested
move is the shortest push that separates the label from what it hits, plus a
small margin. Symbols overlapping each other (a forest) are not reported.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

MAX_REPORTED = 50
MIN_SYMBOL_PX = 4.0
MARGIN_PX = 3.0


@dataclass(frozen=True)
class Box:
    cx: float
    cy: float
    w: float
    h: float
    angle: float = 0.0  # degrees

    def corners(self) -> list[tuple[float, float]]:
        a = math.radians(self.angle)
        ux, uy = math.cos(a), math.sin(a)
        vx, vy = -uy, ux
        hw, hh = self.w / 2, self.h / 2
        return [
            (self.cx + sx * hw * ux + sy * hh * vx, self.cy + sx * hw * uy + sy * hh * vy)
            for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]

    def axes(self) -> list[tuple[float, float]]:
        a = math.radians(self.angle)
        return [(math.cos(a), math.sin(a)), (-math.sin(a), math.cos(a))]

    def radius(self) -> float:
        return math.hypot(self.w, self.h) / 2


def _project(box: Box, axis: tuple[float, float]) -> tuple[float, float]:
    dots = [x * axis[0] + y * axis[1] for x, y in box.corners()]
    return min(dots), max(dots)


def overlap(a: Box, b: Box) -> float:
    """Penetration depth in pixels (0 when the boxes are apart)."""
    return _push(a, b)[0]


def _push(a: Box, b: Box) -> tuple[float, tuple[float, float]]:
    """(depth, unit axis to push `a` along) for the smallest separation."""
    if math.hypot(a.cx - b.cx, a.cy - b.cy) > a.radius() + b.radius():
        return 0.0, (0.0, 0.0)
    best, best_axis = math.inf, (0.0, 0.0)
    for axis in a.axes() + b.axes():
        amin, amax = _project(a, axis)
        bmin, bmax = _project(b, axis)
        # How far `a` must move along +axis or -axis to clear `b`: the
        # intervals' overlap is not enough when one sits off-centre.
        forward, backward = bmax - amin, amax - bmin
        if forward <= 0 or backward <= 0:
            return 0.0, (0.0, 0.0)
        if forward < best:
            best, best_axis = forward, axis
        if backward < best:
            best, best_axis = backward, (-axis[0], -axis[1])
    return best, best_axis


def _label_box(item: dict) -> Box:
    return Box(
        float(item["x"]),
        float(item["y"]),
        float(item["w"]),
        float(item["h"]),
        float(item.get("rotation", 0)),
    )


def _symbol_box(item: dict) -> Box:
    return Box(
        float(item.get("cx", item["x"])),
        float(item.get("cy", item["y"])),
        float(item["w"]),
        float(item["h"]),
        float(item.get("rotation", 0)),
    )


def check(labels: list[dict], symbols: list[dict], map_w: float, map_h: float) -> dict:
    """Collisions involving labels, labels off the map, and a move for each."""
    label_boxes = [
        (item.get("text", ""), _label_box(item))
        for item in labels
        if item.get("w") and item.get("h")
    ]
    symbol_boxes = [
        (item.get("texture", "").rsplit("/", 1)[-1], _symbol_box(item), item.get("type", ""))
        for item in symbols
        if item.get("w")
        and item.get("h")
        and min(float(item["w"]), float(item["h"])) >= MIN_SYMBOL_PX
    ]
    found = []
    for i, (name, box) in enumerate(label_boxes):
        others = [("label/label", n, b, "") for n, b in label_boxes[i + 1 :]]
        others += [("label/symbol", n, b, t) for n, b, t in symbol_boxes]
        for kind, other, obox, other_type in others:
            depth, axis = _push(box, obox)
            if depth > 0:
                push = depth + MARGIN_PX
                found.append(
                    {
                        "kind": kind,
                        "a": name,
                        "b": other,
                        "overlap_px": round(depth, 1),
                        "move": [round(axis[0] * push, 1), round(axis[1] * push, 1)],
                    }
                )
                if other_type:
                    found[-1]["b_type"] = other_type
    found.sort(key=lambda o: -o["overlap_px"])
    off_map = []
    for name, box in label_boxes:
        xs = [x for x, _ in box.corners()]
        ys = [y for _, y in box.corners()]
        if min(xs) < 0 or min(ys) < 0 or max(xs) > map_w or max(ys) > map_h:
            off_map.append(name)
    return {
        "clean": not found and not off_map,
        "overlaps": found[:MAX_REPORTED],
        "overlaps_total": len(found),
        "off_map": off_map,
        "counted": {"labels": len(label_boxes), "symbols": len(symbol_boxes)},
    }


# --- A label beside its symbol (label_symbol) --------------------------------

# Draughtsmen's order for a settlement's name: right, then left, below, above.
SIDES = ("right", "left", "below", "above")


def beside(
    symbol: dict, label_w: float, label_h: float, side: str, gap: float
) -> tuple[float, float]:
    """The label's centre just past the symbol's drawn box on `side`."""
    cx = float(symbol.get("cx", symbol["x"]))
    cy = float(symbol.get("cy", symbol["y"]))
    half_w, half_h = float(symbol["w"]) / 2, float(symbol["h"]) / 2
    if side == "right":
        return cx + half_w + gap + label_w / 2, cy
    if side == "left":
        return cx - half_w - gap - label_w / 2, cy
    if side == "below":
        return cx, cy + half_h + gap + label_h / 2
    if side == "above":
        return cx, cy - half_h - gap - label_h / 2
    raise ValueError(f"side must be one of {', '.join(SIDES)}")


def choose_side(
    symbol: dict,
    label_w: float,
    label_h: float,
    labels: list[dict],
    symbols: list[dict],
    map_w: float,
    map_h: float,
    gap: float = 6,
    sides: tuple[str, ...] = SIDES,
) -> tuple[str, float, float, float]:
    """The first side, in order, where the label touches no other label or
    symbol and stays on the map; else the side with the least overlap.
    Returns (side, x, y, overlap in pixels)."""
    others = [_label_box(item) for item in labels if item.get("w") and item.get("h")]
    others += [
        _symbol_box(item)
        for item in symbols
        if item is not symbol
        and item.get("w")
        and item.get("h")
        and min(float(item["w"]), float(item["h"])) >= MIN_SYMBOL_PX
    ]
    best = None
    for side in sides:
        x, y = beside(symbol, label_w, label_h, side, gap)
        box = Box(x, y, label_w, label_h, 0.0)
        clash = sum(max(0.0, _push(box, other)[0]) for other in others)
        if (
            x - label_w / 2 < 0
            or x + label_w / 2 > map_w
            or y - label_h / 2 < 0
            or y + label_h / 2 > map_h
        ):
            clash += 10_000  # off the map: only if nothing else will do
        if clash == 0:
            return side, round(x, 1), round(y, 1), 0.0
        if best is None or clash < best[3]:
            best = (side, round(x, 1), round(y, 1), round(clash, 1))
    return best
