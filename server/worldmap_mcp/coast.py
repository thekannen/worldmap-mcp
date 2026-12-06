from __future__ import annotations

import math
import random

MIN_SEGMENT = 10.0  # map pixels: stop splitting below this
MAX_POINTS = 1000


def _segments_cross(a, b, c, d) -> bool:
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0) and 0 not in (o1, o2, o3, o4)


def self_crossing(points: list[list[float]]) -> bool:
    """Whether any two non-adjacent edges of the closed outline cross. Edges are
    bucketed in a grid, so a 2000-point coast takes milliseconds."""
    n = len(points)
    if n < 4:
        return False
    edges = [(points[i], points[(i + 1) % n]) for i in range(n)]
    longest = max(math.dist(a, b) for a, b in edges) or 1.0
    cell = max(longest, 1.0)
    grid: dict[tuple[int, int], list[int]] = {}
    for k, (a, b) in enumerate(edges):
        for gx in range(int(min(a[0], b[0]) // cell), int(max(a[0], b[0]) // cell) + 1):
            for gy in range(int(min(a[1], b[1]) // cell), int(max(a[1], b[1]) // cell) + 1):
                grid.setdefault((gx, gy), []).append(k)
    seen: set[tuple[int, int]] = set()
    for bucket in grid.values():
        for x in range(len(bucket)):
            for y in range(x + 1, len(bucket)):
                i, j = bucket[x], bucket[y]
                if j - i == 1 or (i == 0 and j == n - 1) or (i, j) in seen:
                    continue
                seen.add((i, j))
                a, b = edges[i]
                c, d = edges[j]
                if _segments_cross(a, b, c, d):
                    return True
    return False


def natural_outline(points: list[list[float]], roughness: float, seed: int) -> list[list[float]]:
    """The closed outline with every edge broken into a natural coast.

    roughness 0 returns the points as given; 1 is very ragged. The result
    follows the sketch with its corners rounded, stays under MAX_POINTS and
    never crosses itself: if a pass would, it tries again gentler, down to the
    plain outline.
    """
    if roughness <= 0 or len(points) < 3:
        return [list(p) for p in points]
    points = _rounded(points, rounds=1)
    perimeter = sum(math.dist(points[i], points[(i + 1) % len(points)]) for i in range(len(points)))
    # Shortest piece: small enough for detail, large enough to stay in budget.
    # (Corner cutting doubles the points, hence the factor.)
    floor = max(MIN_SEGMENT, perimeter / MAX_POINTS * 3)
    strength = roughness
    for _ in range(4):
        rng = random.Random(seed)
        out: list[list[float]] = []
        n = len(points)
        for i in range(n):
            a, b = points[i], points[(i + 1) % n]
            out.append([float(a[0]), float(a[1])])
            out.extend(_split(a, b, strength, floor, rng))
        # Checked as sent: rounding once made two edges touch.
        out = [[round(x), round(y)] for x, y in _rounded(out, rounds=1)]
        if len(out) <= MAX_POINTS and not self_crossing(out):
            return out
        strength /= 2
    return [list(p) for p in points]


def _rounded(points: list[list[float]], rounds: int) -> list[list[float]]:
    """Chaikin's corner cutting on a closed outline: each edge keeps its middle
    half, so every corner is cut off and the shape rounds out."""
    out = [[float(x), float(y)] for x, y in points]
    for _ in range(rounds):
        cut = []
        n = len(out)
        for i in range(n):
            a, b = out[i], out[(i + 1) % n]
            cut.append([a[0] * 0.75 + b[0] * 0.25, a[1] * 0.75 + b[1] * 0.25])
            cut.append([a[0] * 0.25 + b[0] * 0.75, a[1] * 0.25 + b[1] * 0.75])
        out = cut
    return out


def _split(a, b, strength: float, floor: float, rng: random.Random) -> list[list[float]]:
    length = math.dist(a, b)
    if length <= floor:
        return []
    nx, ny = (a[1] - b[1]) / length, (b[0] - a[0]) / length  # unit normal
    shift = (rng.random() * 2 - 1) * strength * 0.3 * length
    along = 0.5 + (rng.random() * 2 - 1) * 0.15
    mid = [a[0] + (b[0] - a[0]) * along + nx * shift, a[1] + (b[1] - a[1]) * along + ny * shift]
    return _split(a, mid, strength, floor, rng) + [mid] + _split(mid, b, strength, floor, rng)


def _project(p, poly: list[list[float]], lengths: list[float]):
    """(distance, position along the closed polyline, the nearest point)."""
    best = (math.inf, 0.0, (p[0], p[1]))
    n = len(poly)
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        dx, dy = bx - ax, by - ay
        seg = dx * dx + dy * dy
        t = 0.0 if seg == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / seg))
        qx, qy = ax + t * dx, ay + t * dy
        d = math.hypot(p[0] - qx, p[1] - qy)
        if d < best[0]:
            best = (d, lengths[i] + t * math.sqrt(seg), (qx, qy))
    return best


def _arc(poly: list[list[float]], lengths: list[float], start: float, end: float) -> list:
    """The polygon's vertices strictly between two positions along it, the
    shorter way round, in order from start to end."""
    total = lengths[-1]
    forward = (end - start) % total
    n = len(poly)
    if forward <= total - forward:
        picked = [i for i in range(n) if 0 < (lengths[i] - start) % total < forward]
        picked.sort(key=lambda i: (lengths[i] - start) % total)
    else:
        back = total - forward
        picked = [i for i in range(n) if 0 < (start - lengths[i]) % total < back]
        picked.sort(key=lambda i: (start - lengths[i]) % total)
    return [[float(poly[i][0]), float(poly[i][1])] for i in picked]


def snap_to_coast(
    points: list[list[float]],
    polygons: list[list[list[float]]],
    reach: float = 20.0,
    max_points: int = MAX_POINTS,
) -> list[list[float]]:
    """The closed outline `points` with each edge whose two ends lie within
    `reach` of the same coast polygon replaced by that coast, the shorter way
    round; the ends move onto the coast. Unchanged when nothing is near."""
    rings = []
    for poly in polygons:
        if len(poly) < 3:
            continue
        lengths = [0.0]
        for i in range(len(poly)):
            a, b = poly[i], poly[(i + 1) % len(poly)]
            lengths.append(lengths[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        rings.append((poly, lengths))
    n = len(points)
    edges: list = [None] * n  # per edge i (point i to i + 1): (ring, a, b)
    for i in range(n):
        a, b = points[i], points[(i + 1) % n]
        best = None
        for ring in rings:
            pa = _project(a, ring[0], ring[1])
            if pa[0] > reach:
                continue
            pb = _project(b, ring[0], ring[1])
            if pb[0] > reach:
                continue
            if best is None or pa[0] + pb[0] < best[0]:
                best = (pa[0] + pb[0], ring, pa, pb)
        if best is not None:
            edges[i] = best[1:]
    if not any(edges):
        return [list(p) for p in points]
    out: list[list[float]] = []
    arcs: list[list[list[float]]] = []
    for i in range(n):
        before, here = edges[i - 1], edges[i]
        if before is not None:
            q = before[2][2]
        elif here is not None:
            q = here[1][2]
        else:
            q = points[i]
        out.append([round(float(q[0])), round(float(q[1]))])
        arc = []
        if here is not None:
            ring, pa, pb = here
            arc = _arc(ring[0], ring[1], pa[1], pb[1])
        arcs.append(arc)
    # Thin the coast stretches (never the outline's own points) to fit.
    budget = max_points - n
    total = sum(len(a) for a in arcs)
    step = 1 if total <= budget else math.ceil(total / max(1, budget))
    result: list[list[float]] = []
    for i in range(n):
        result.append(out[i])
        for k, p in enumerate(arcs[i]):
            if k % step == 0:
                result.append([round(p[0]), round(p[1])])
    # Drop points on top of the one before.
    cleaned = [result[0]]
    for p in result[1:]:
        if math.hypot(p[0] - cleaned[-1][0], p[1] - cleaned[-1][1]) >= 1.0:
            cleaned.append(p)
    return cleaned[:max_points]
