"""Roads found over the land: draw_path's route mode.

Wonderdraft's own generator (Rest of the Owl) joins its towns by
A* over a grid of land points, the points under mountains and woods weighted
so heavily that roads go round them. Here the grid is the bridge's land grid:
sea and lakes (wide freshwater, LandMask.lakes) are closed, rivers cost a
little more (a road crosses a river, a bridge, it doesn't run along it),
mountains cost a lot (a road crosses a
range only where there is no way round), trees a little. The cell path is
then thinned to the points draw_path needs, never cutting a corner across
water or into dearer ground.
"""

from __future__ import annotations

import heapq
import math

from .landread import LandMask

WEIGHT_LAND = 1.0
WEIGHT_FRESH = 4.0
WEIGHT_TREES = 2.0
WEIGHT_MOUNTAINS = 25.0
SNAP_CELLS = 6  # a start or end this many cells from land moves onto it
# Longest straight stretch kept, as a share of the map's width: the skills'
# "a point every 3-6% of the width", so draw_path's wobble bends it.
MAX_STRETCH = 0.05


def _weights(
    mask: LandMask,
    mountains: list[tuple[float, float, float]],
    trees: list[tuple[float, float, float]],
) -> list[float]:
    gw, gh = mask.grid_w, mask.grid_h
    cw, ch = mask.width / gw, mask.height / gh
    fresh = mask.fresh or bytearray(gw * gh)
    lake = mask.lakes()
    weight = [
        (WEIGHT_FRESH if fresh[i] else WEIGHT_LAND) if mask.land[i] and not lake[i] else math.inf
        for i in range(gw * gh)
    ]
    for items, cost in ((trees, WEIGHT_TREES), (mountains, WEIGHT_MOUNTAINS)):
        for x, y, r in items:
            reach = max(r, 0.5 * min(cw, ch))
            for gy in range(max(0, int((y - reach) / ch)), min(gh, int((y + reach) / ch) + 1)):
                for gx in range(max(0, int((x - reach) / cw)), min(gw, int((x + reach) / cw) + 1)):
                    i = gy * gw + gx
                    if weight[i] == math.inf:
                        continue
                    if math.hypot((gx + 0.5) * cw - x, (gy + 0.5) * ch - y) <= reach:
                        weight[i] = max(weight[i], cost)
    return weight


def _cell(mask: LandMask, weight: list[float], point: list[float]) -> int:
    gw, gh = mask.grid_w, mask.grid_h
    cw, ch = mask.width / gw, mask.height / gh
    gx = min(gw - 1, max(0, int(point[0] / cw)))
    gy = min(gh - 1, max(0, int(point[1] / ch)))
    if weight[gy * gw + gx] < math.inf:
        return gy * gw + gx
    best, best_d = -1, math.inf
    for ny in range(max(0, gy - SNAP_CELLS), min(gh, gy + SNAP_CELLS + 1)):
        for nx in range(max(0, gx - SNAP_CELLS), min(gw, gx + SNAP_CELLS + 1)):
            d = math.hypot(nx - gx, ny - gy)
            if weight[ny * gw + nx] < math.inf and d < best_d:
                best, best_d = ny * gw + nx, d
    if best < 0:
        raise ValueError(f"no land route: {point} is not on land")
    return best


def _astar(gw: int, gh: int, weight: list[float], start: int, goal: int) -> list[int]:
    gx, gy = goal % gw, goal // gw
    best = {start: 0.0}
    came: dict[int, int] = {}
    queue = [(0.0, start)]
    steps = (
        (1, 0, 1.0),
        (-1, 0, 1.0),
        (0, 1, 1.0),
        (0, -1, 1.0),
        (1, 1, math.sqrt(2)),
        (1, -1, math.sqrt(2)),
        (-1, 1, math.sqrt(2)),
        (-1, -1, math.sqrt(2)),
    )
    while queue:
        _, i = heapq.heappop(queue)
        if i == goal:
            path = [i]
            while i in came:
                i = came[i]
                path.append(i)
            return path[::-1]
        x, y = i % gw, i // gw
        here = best[i]
        for dx, dy, length in steps:
            nx, ny = x + dx, y + dy
            if not (0 <= nx < gw and 0 <= ny < gh):
                continue
            j = ny * gw + nx
            if weight[j] == math.inf:
                continue
            if dx and dy and (weight[y * gw + nx] == math.inf or weight[ny * gw + x] == math.inf):
                continue  # no cutting a corner of the sea
            cost = here + length * (weight[i] + weight[j]) / 2
            if cost < best.get(j, math.inf):
                best[j] = cost
                came[j] = i
                heapq.heappush(queue, (cost + math.hypot(gx - nx, gy - ny), j))
    raise ValueError("no land route between these points (water all round one of them)")


def route(
    mask: LandMask,
    start: list[float],
    end: list[float],
    mountains: list[tuple[float, float, float]] | None = None,
    trees: list[tuple[float, float, float]] | None = None,
) -> list[list[float]]:
    """The cheapest way over the land from start to end, in map pixels:
    sea closed, rivers and lakes, trees and above all mountains (each (x, y,
    radius)) dear. Starts and ends exactly at the given points. Raises
    ValueError when water separates them."""
    gw, gh = mask.grid_w, mask.grid_h
    if not gw:
        raise ValueError("route needs a land grid")
    cw, ch = mask.width / gw, mask.height / gh
    weight = _weights(mask, mountains or [], trees or [])
    cells = _astar(gw, gh, weight, _cell(mask, weight, start), _cell(mask, weight, end))
    centres = [((i % gw + 0.5) * cw, (i // gw + 0.5) * ch) for i in cells]
    if len(centres) == 1:  # start and end in one cell: both ends, nothing between
        centres = [centres[0], centres[0]]
    centres[0] = (float(start[0]), float(start[1]))
    centres[-1] = (float(end[0]), float(end[1]))

    def fits(i: int, j: int) -> bool:
        # The straight cut stays on ground no dearer than the path it replaces.
        worst = max(_cost_at(mask, weight, *p) for p in centres[i : j + 1])
        return _cut_fits(mask, weight, centres[i], centres[j], worst)

    tolerance = 1.0 * min(cw, ch)
    longest = MAX_STRETCH * mask.width
    keep = {0, len(centres) - 1}

    def simplify(i: int, j: int) -> None:
        if j <= i + 1:
            return
        (ax, ay), (bx, by) = centres[i], centres[j]
        length = math.hypot(bx - ax, by - ay) or 1.0
        far, far_d = i + 1, -1.0
        for k in range(i + 1, j):
            px, py = centres[k]
            d = abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / length
            if d > far_d:
                far, far_d = k, d
        if far_d <= tolerance and length <= longest and fits(i, j):
            return
        if far_d <= tolerance:
            far = (i + j) // 2
        keep.add(far)
        simplify(i, far)
        simplify(far, j)

    simplify(0, len(centres) - 1)
    return [[round(centres[k][0], 1), round(centres[k][1], 1)] for k in sorted(keep)]


def _cost_at(mask: LandMask, weight: list[float], x: float, y: float) -> float:
    gw, gh = mask.grid_w, mask.grid_h
    gx = min(gw - 1, max(0, int(x * gw / mask.width)))
    gy = min(gh - 1, max(0, int(y * gh / mask.height)))
    return weight[gy * gw + gx]


def _samples(mask: LandMask, a, b):
    step = 0.25 * min(mask.width / mask.grid_w, mask.height / mask.grid_h)
    n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) / step))
    return [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n + 1)]


def _cut_fits(mask: LandMask, weight: list[float], a, b, worst: float) -> bool:
    """The straight cut a-b stays on ground no dearer than `worst` (so never
    on water when `worst` is finite)."""
    return all(_cost_at(mask, weight, x, y) <= worst for x, y in _samples(mask, a, b))


def thin(
    mask: LandMask,
    path: list[list[float]],
    limit: int,
    mountains: list[tuple[float, float, float]] | None = None,
    trees: list[tuple[float, float, float]] | None = None,
) -> list[list[float]]:
    """`path` with at most `limit` points, keeping both ends, by the rule
    route() thins with: a point goes only if the straight cut between its
    neighbours stays on ground no dearer than the two stretches it replaces
    (so never across water). The flattest such points go first. Raises
    ValueError when the road cannot be thinned that far without crossing
    water."""
    if len(path) <= limit:
        return [list(p) for p in path]
    if limit < 2:
        raise ValueError("a road needs at least 2 points")
    weight = _weights(mask, mountains or [], trees or [])
    pts = [tuple(p) for p in path]

    def worst_along(a, k, b) -> float:
        return max(
            _cost_at(mask, weight, x, y) for x, y in _samples(mask, a, k) + _samples(mask, k, b)
        )

    while len(pts) > limit:
        scored = []
        for i in range(1, len(pts) - 1):
            a, k, b = pts[i - 1], pts[i], pts[i + 1]
            area = abs((b[0] - a[0]) * (k[1] - a[1]) - (k[0] - a[0]) * (b[1] - a[1]))
            scored.append((area, i))
        scored.sort()
        drop: set[int] = set()
        want = len(pts) - limit
        for _, i in scored:
            if len(drop) >= want:
                break
            if i - 1 in drop or i + 1 in drop:
                continue
            a, k, b = pts[i - 1], pts[i], pts[i + 1]
            worst = worst_along(a, k, b)
            if worst < math.inf and _cut_fits(mask, weight, a, b, worst):
                drop.add(i)
        if not drop:
            raise ValueError(
                f"the road cannot be thinned to {limit} points without crossing water; "
                "route fewer stops per call"
            )
        pts = [p for i, p in enumerate(pts) if i not in drop]
    return [[round(p[0], 1), round(p[1], 1)] for p in pts]
