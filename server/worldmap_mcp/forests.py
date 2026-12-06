"""A forest patch for scatter_symbols' forest mode.

Two more patterns come from Wonderdraft's own generator (Rest of the Owl):
`clustered` lays woods (or hills) only where a fractal noise is
high, so they come in clumps of different sizes with open land between, and
`foothill_woods` lines a ridge with trees in a band just outside its
mountains (the generator: 30-90 px off the ridge, never in a mountain), here
in stretches rather than one unbroken ribbon."""

from __future__ import annotations

import math
import random
from collections.abc import Callable

from .terrain import _value_noise

# Share of the count placed as outliers just outside the edge.
OUTLIER_SHARE = 0.05
# Spacing grows toward the edge: at the edge it is this much larger.
EDGE_LOOSENING = 0.9


def _inside(x: float, y: float, poly: list[list[float]]) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _edge_distance(x: float, y: float, poly: list[list[float]]) -> float:
    best = math.inf
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1], strict=True):
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0.0 if not length2 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length2))
        best = min(best, math.hypot(x - (ax + t * dx), y - (ay + t * dy)))
    return best


def sample(
    area: list[list[float]],
    count: int,
    spacing: float,
    seed: int | None,
    blocked: Callable[[float, float], bool] | None = None,
) -> dict:
    """Up to `count` tree positions for a forest in polygon `area`: denser in
    the core, thinning to the edge, with clearings and a few outliers.
    `blocked(x, y)` true keeps a spot free (a symbol already there).
    Returns {"points": [(x, y)...] sorted top to bottom, "clearings": [(x, y, r)]}."""
    rng = random.Random(seed)
    xs = [p[0] for p in area]
    ys = [p[1] for p in area]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)

    def random_inside() -> tuple[float, float] | None:
        for _ in range(200):
            x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
            if _inside(x, y, area):
                return x, y
        return None

    # The deepest point's distance to the edge, from a coarse grid.
    step = max(4.0, min(x1 - x0, y1 - y0) / 30)
    depth = 1.0
    gx = x0
    while gx <= x1:
        gy = y0
        while gy <= y1:
            if _inside(gx, gy, area):
                depth = max(depth, _edge_distance(gx, gy, area))
            gy += step
        gx += step

    # Clearings: open ground inside a large forest, away from the edge.
    clearings: list[tuple[float, float, float]] = []
    if count >= 40 and depth > 3 * spacing:
        for _ in range(1 if count < 120 else 2):
            for _try in range(50):
                spot = random_inside()
                if spot and _edge_distance(*spot, area) > depth * 0.45:
                    radius = rng.uniform(0.2, 0.32) * depth
                    clearings.append((round(spot[0], 1), round(spot[1], 1), round(radius, 1)))
                    break

    # Clumps: a few centres of extra density, so the inside is not uniform.
    clumps = [c for c in (random_inside() for _ in range(rng.randint(3, 5))) if c]
    clump_reach = max(depth, spacing * 2)

    def keep_chance(x: float, y: float, edge_t: float) -> float:
        clump = max(
            (math.exp(-((math.dist((x, y), c) / clump_reach) ** 2)) for c in clumps), default=1
        )
        return (0.2 + 0.8 * edge_t**0.6) * (0.45 + 0.55 * clump)

    points: list[tuple[float, float]] = []
    gaps: list[float] = []

    def fits(x: float, y: float, gap: float) -> bool:
        if any(math.hypot(x - cx, y - cy) < r for cx, cy, r in clearings):
            return False
        if blocked is not None and blocked(x, y):
            return False
        return all(
            math.hypot(x - px, y - py) >= max(gap, other)
            for (px, py), other in zip(points, gaps, strict=True)
        )

    inner = count - max(1, round(count * OUTLIER_SHARE)) if count >= 10 else count
    attempts = 0
    while len(points) < inner and attempts < count * 120:
        attempts += 1
        spot = random_inside()
        if spot is None:
            break
        x, y = spot
        edge_t = min(1.0, _edge_distance(x, y, area) / depth)
        if rng.random() > keep_chance(x, y, edge_t):
            continue
        gap = spacing * (1 + EDGE_LOOSENING * (1 - edge_t))
        if fits(x, y, gap):
            points.append((x, y))
            gaps.append(gap)

    # Outliers: single trees a little beyond the edge.
    edges = list(zip(area, area[1:] + area[:1], strict=True))
    attempts = 0
    while len(points) < count and attempts < count * 40:
        attempts += 1
        (ax, ay), (bx, by) = rng.choice(edges)
        t = rng.random()
        px, py = ax + (bx - ax) * t, ay + (by - ay) * t
        angle = rng.uniform(0, 2 * math.pi)
        reach = rng.uniform(0.6, 2.5) * spacing
        x, y = px + math.cos(angle) * reach, py + math.sin(angle) * reach
        if _inside(x, y, area) or _edge_distance(x, y, area) > 3 * spacing:
            continue
        if fits(x, y, spacing * 1.5):
            points.append((x, y))
            gaps.append(spacing * 1.5)

    ordered = sorted((round(x, 1), round(y, 1)) for x, y in points)
    ordered.sort(key=lambda p: p[1])
    return {"points": ordered, "clearings": clearings}


def _components(cells: set[tuple[int, int]]) -> int:
    seen: set[tuple[int, int]] = set()
    count = 0
    for start in cells:
        if start in seen:
            continue
        count += 1
        stack = [start]
        seen.add(start)
        while stack:
            x, y = stack.pop()
            for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if n in cells and n not in seen:
                    seen.add(n)
                    stack.append(n)
    return count


# The most noise cells clustered() works over.
MAX_GRID_CELLS = 160_000


def clustered(
    area: list[list[float]],
    count: int,
    spacing: float,
    cover: float,
    seed: int | None,
    blocked: Callable[[float, float], bool] | None = None,
) -> dict:
    """Up to `count` points in polygon `area`, only where a smooth fractal
    noise is in its top `cover` share (0-1) of the area: clumps of different
    sizes and open land between, thinner at each clump's rim. Spacing holds;
    `blocked(x, y)` keeps a spot free. Returns {"points": [(x, y)...] top to
    bottom, "patches": how many separate clumps}."""
    if not spacing > 0:
        raise ValueError("spacing must be more than 0")
    rng = random.Random(seed)
    xs = [p[0] for p in area]
    ys = [p[1] for p in area]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    area_box = max(x1 - x0, 1.0) * max(y1 - y0, 1.0)
    cell = max(spacing, 2.0, math.sqrt(area_box / MAX_GRID_CELLS) * 1.01)
    gw = int((x1 - x0) / cell) + 1
    gh = int((y1 - y0) / cell) + 1
    feature = max(4 * spacing, min(x1 - x0, y1 - y0) / 4)
    noise = _value_noise(gw, gh, rng.randrange(1 << 30), feature / cell, 3)
    inside = [
        i
        for i in range(gw * gh)
        if _inside(x0 + (i % gw + 0.5) * cell, y0 + (i // gw + 0.5) * cell, area)
    ]
    if not inside:
        return {"points": [], "patches": 0}
    ranked = sorted(noise[i] for i in inside)
    cut = ranked[min(len(ranked) - 1, int((1 - cover) * len(ranked)))]
    top = ranked[-1]
    kept = [i for i in inside if noise[i] >= cut]
    points: list[tuple[float, float]] = []
    attempts = 0
    while len(points) < count and attempts < count * 80:
        attempts += 1
        i = rng.choice(kept)
        # Thinner toward a clump's rim, full inside it.
        depth = (noise[i] - cut) / max(top - cut, 1e-9)
        if rng.random() > 0.4 + 0.6 * min(1.0, depth * 4):
            continue
        # Rounded as they will be placed, so the spacing holds after rounding.
        x = round(x0 + (i % gw + rng.random()) * cell, 1)
        y = round(y0 + (i // gw + rng.random()) * cell, 1)
        if not _inside(x, y, area):
            continue
        if blocked is not None and blocked(x, y):
            continue
        if any(math.hypot(x - px, y - py) < spacing for px, py in points):
            continue
        points.append((x, y))
    ordered = sorted(points)
    ordered.sort(key=lambda p: p[1])
    patches = _components({(i % gw, i // gw) for i in kept})
    return {"points": ordered, "patches": patches}


def _noise_1d(rng: random.Random, length: float, period: float) -> Callable[[float], float]:
    lattice = [rng.uniform(-1.0, 1.0) for _ in range(int(length / period) + 3)]

    def at(s: float) -> float:
        f = max(s, 0.0) / period
        i = int(f)
        t = f - i
        t = t * t * (3 - 2 * t)
        return lattice[i] + (lattice[i + 1] - lattice[i]) * t

    return at


def foothill_woods(
    spine: list[list[float]],
    near: float,
    far: float,
    count: int,
    spacing: float,
    seed: int | None,
    blocked: Callable[[float, float], bool] | None = None,
) -> dict:
    """Up to `count` tree points beside a ridge, `near` to `far` map pixels
    from its line on either side, in stretches: each side is wooded only
    where a smooth noise along the ridge is high, so the woods break off and
    switch sides. `blocked(x, y)` (the mountains) keeps a spot free.
    Returns {"points": [(x, y)...] top to bottom}."""
    rng = random.Random(seed)
    segments = [(a, b) for a, b in zip(spine, spine[1:], strict=False) if math.dist(a, b) > 0]
    if not segments:
        return {"points": []}
    lengths = [math.dist(a, b) for a, b in segments]
    total = sum(lengths)
    period = max(far, total / 8)
    sides = {1: _noise_1d(rng, total, period), -1: _noise_1d(rng, total, period)}
    points: list[tuple[float, float]] = []
    attempts = 0
    while len(points) < count and attempts < count * 80:
        attempts += 1
        along = rng.uniform(0, total)
        side = rng.choice((1, -1))
        if sides[side](along) < -0.1:
            continue
        run = along
        for (a, b), length in zip(segments, lengths, strict=True):
            if run <= length or (a, b) == segments[-1]:
                break
            run -= length
        t = min(run / length, 1.0)
        px, py = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        nx, ny = -(b[1] - a[1]) / length, (b[0] - a[0]) / length
        offset = side * rng.uniform(near, far)
        x, y = round(px + nx * offset, 1), round(py + ny * offset, 1)
        d = _line_distance(x, y, spine)
        if not near <= d <= far:
            continue  # a bend brought it nearer another stretch
        if blocked is not None and blocked(x, y):
            continue
        if any(math.hypot(x - qx, y - qy) < spacing for qx, qy in points):
            continue
        points.append((x, y))
    ordered = sorted((round(x, 1), round(y, 1)) for x, y in points)
    ordered.sort(key=lambda p: p[1])
    return {"points": ordered}


def _line_distance(x: float, y: float, line: list[list[float]]) -> float:
    best = math.inf
    for (ax, ay), (bx, by) in zip(line, line[1:], strict=False):
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0.0 if not length2 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length2))
        best = min(best, math.hypot(x - (ax + t * dx), y - (ay + t * dy)))
    return best
