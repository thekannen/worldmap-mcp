"""A mountain range along a spine line (scatter_symbols' range mode).

Two of Wonderdraft's own layout rules (its Rest of the Owl generator)
follow: a range tapers at its ends (its symbols fall to half size over
the first and last quarter of the spine, and here the range narrows with
them), and `coast_spine` lays a ridge parallel to a coast, a set distance
inland (the generator offsets the coast 120-200 px inward for its ridges)."""

from __future__ import annotations

import math
import random
from collections.abc import Callable

from .landread import LandMask
from .terrain import sea_distance

# Band edges as a share of the half-width, and their symbol scale.
BANDS = (("spine", 0.0, 0.25), ("flanks", 0.25, 0.6), ("foothills", 0.6, 1.0))
BAND_SCALE = {"spine": 1.0, "flanks": 0.8, "foothills": 0.6}
# Share of the count each band aims for: density falls off outward because
# the outer bands are wider.
BAND_SHARE = {"spine": 0.4, "flanks": 0.35, "foothills": 0.25}
# Spacing grows outward a little: looser foothills.
BAND_SPACING = {"spine": 1.0, "flanks": 1.15, "foothills": 1.3}
# Tapering, as Wonderdraft's generator does: over this share of the spine at
# each end, size (and here width) falls to TAPER_MIN at the tip.
TAPER_SHARE = 0.25
TAPER_MIN = 0.5


def taper(along: float) -> float:
    """The size factor at `along` (0-1) of the spine's length: 1 in the
    middle, falling linearly to TAPER_MIN at each end."""
    end = min(max(along, 0.0), max(1.0 - along, 0.0))
    if end >= TAPER_SHARE:
        return 1.0
    return TAPER_MIN + (1.0 - TAPER_MIN) * end / TAPER_SHARE


def _project(x: float, y: float, spine: list[list[float]]) -> tuple[float, float]:
    """(distance to the spine, share 0-1 of its length at the nearest point)."""
    best, best_run = math.inf, 0.0
    run = 0.0
    for (ax, ay), (bx, by) in zip(spine, spine[1:], strict=False):
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        t = 0.0 if length == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length**2))
        d = math.hypot(x - (ax + t * dx), y - (ay + t * dy))
        if d < best:
            best, best_run = d, run + t * length
        run += length
    return best, (best_run / run if run else 0.5)


def size_factor(x: float, y: float, spine: list[list[float]]) -> float:
    """The taper at the spine point nearest (x, y)."""
    return taper(_project(x, y, spine)[1])


def _distance(x: float, y: float, spine: list[list[float]]) -> float:
    best = math.inf
    for (ax, ay), (bx, by) in zip(spine, spine[1:], strict=False):
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length2))
        best = min(best, math.hypot(x - (ax + t * dx), y - (ay + t * dy)))
    return best


def _band(share: float) -> str | None:
    for name, lo, hi in BANDS:
        if lo <= share <= hi:
            return name
    return None


def sample(
    spine: list[list[float]],
    width: float,
    count: int,
    spacing: float,
    seed: int | None,
    map_w: float,
    map_h: float,
    blocked: Callable[[float, float], bool] | None = None,
    tapered: bool = False,
) -> list[tuple[float, float, str]]:
    """Up to `count` points (x, y, band) around the spine, `width` being the
    range's half-width in pixels, each band at its share of the count and
    spacing, none off the map and none where `blocked(x, y)` (a symbol
    already there). Tapered: the half-width at each point is `width` times
    taper() there, so the range narrows to half at its ends (size_factor
    gives the matching symbol scale). Sorted top to bottom (draw order)."""
    rng = random.Random(seed)
    segments = list(zip(spine, spine[1:], strict=False))
    lengths = [math.dist(a, b) for a, b in segments]
    total = sum(lengths)
    targets = {name: max(1, round(count * BAND_SHARE[name])) for name, _, _ in BANDS}
    placed: list[tuple[float, float, str]] = []
    for name, lo, hi in BANDS:
        gap = spacing * BAND_SPACING[name]
        got, attempts = 0, 0
        while got < targets[name] and attempts < targets[name] * 80:
            attempts += 1
            # A point along the spine (or its start, for a zero-length spine).
            if total > 0:
                along = rng.uniform(0, total)
                for (a, b), length in zip(segments, lengths, strict=True):
                    if along <= length or (a, b) == segments[-1]:
                        t = along / length if length else 0.0
                        px, py = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
                        nx, ny = (
                            (-(b[1] - a[1]) / length, (b[0] - a[0]) / length)
                            if length
                            else (0.0, 1.0)
                        )
                        break
                    along -= length
            else:
                px, py = spine[0]
                angle = rng.uniform(0, 2 * math.pi)
                nx, ny = math.cos(angle), math.sin(angle)
            reach = width
            if tapered:
                reach = width * taper(_project(px, py, spine)[1])
            offset = rng.uniform(lo, hi) * reach * rng.choice((-1, 1))
            x, y = px + nx * offset, py + ny * offset
            if not (0 <= x <= map_w and 0 <= y <= map_h):
                continue
            if tapered:
                d, along = _project(x, y, spine)
                share = d / (width * taper(along))
            else:
                share = _distance(x, y, spine) / width
            if _band(share) != name:
                continue  # a bend put it in another band
            if blocked is not None and blocked(x, y):
                continue
            if any(
                math.hypot(x - qx, y - qy) < max(gap, spacing * BAND_SPACING[qb])
                for qx, qy, qb in placed
            ):
                continue
            placed.append((round(x, 1), round(y, 1), name))
            got += 1
    placed.sort(key=lambda p: p[1])
    return placed


def coast_spine(mask: LandMask, spine: list[list[float]], inset: float) -> list[list[float]]:
    """A ridge line parallel to the coast, `inset` map pixels inland, along
    the stretch that the rough `spine` runs beside: each point of the spine
    (resampled about every inset/4 px) moves to the nearest land that lies
    `inset` from the sea, then the line is smoothed. Points come every
    inset/4 px or so, so the line between them keeps its distance from the
    coast's bays. The map's edge is not a coast. Raises ValueError when no
    land lies that far from the sea near the spine. Lakes count as water."""
    gw, gh = mask.grid_w, mask.grid_h
    if not gw:
        raise ValueError("coast_spine needs a land grid")
    mask = mask.dry()
    cw, ch = mask.width / gw, mask.height / gh
    cell = (cw + ch) / 2
    far = sea_distance(mask)
    tolerance = max(cell * 0.75, 1.0)
    ring = [
        ((i % gw + 0.5) * cw, (i // gw + 0.5) * ch)
        for i, d in enumerate(far)
        if mask.land[i] and abs(d - inset) <= tolerance
    ]
    if not ring:
        raise ValueError(f"no land lies {inset:g} px from the coast; lower coast_inset")
    step = max(inset / 4, cell)
    samples: list[tuple[float, float]] = []
    for (ax, ay), (bx, by) in zip(spine, spine[1:], strict=False):
        n = max(1, math.ceil(math.dist((ax, ay), (bx, by)) / step))
        samples.extend((ax + (bx - ax) * i / n, ay + (by - ay) * i / n) for i in range(n))
    samples.append((float(spine[-1][0]), float(spine[-1][1])))
    reach = 4 * inset
    line: list[tuple[float, float]] = []
    for sx, sy in samples:
        best = min(ring, key=lambda p: (p[0] - sx) ** 2 + (p[1] - sy) ** 2)
        if math.dist(best, (sx, sy)) > reach:
            continue  # no coast near this stretch
        if line and math.dist(best, line[-1]) < step / 2:
            continue
        line.append(best)
    if len(line) < 2:
        raise ValueError(f"no land lies {inset:g} px from a coast near this spine")
    # Smooth: each inner point toward its neighbours' midpoint (keeps the ends).
    smooth = (
        [line[0]]
        + [
            ((a[0] + 2 * b[0] + c[0]) / 4, (a[1] + 2 * b[1] + c[1]) / 4)
            for a, b, c in zip(line, line[1:], line[2:], strict=False)
        ]
        + [line[-1]]
    )
    return [[round(x, 1), round(y, 1)] for x, y in smooth]
