"""Read where the land is, and summarise it for an assistant.

The land comes from the bridge's land_grid command: Wonderdraft's land mask
sampled on a grid and compared with the map's water level, as its shader
does (land is mask alpha above landmass.water_level), run-length encoded per
row (`grid_mask`). This module also decodes PNGs in plain Python (8-bit
grey, grey+alpha, RGB or RGBA; all five row filters; no interlacing): a
heightmap export as a mask (`land_mask`, tests) and a rendered map for the
sea's brightness. The summary is a coarse grid, each landmass (area, box,
centre) and its coast as a short outline. High ground comes from mountain
symbols the caller passes in.
"""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass

MAX_LANDMASSES = 30
MAX_COAST_POINTS = 60
FINE_CELLS = 240  # the fine grid's long side, for landmasses and coasts
COAST_FACTOR = 4  # coast_ratio compares the fine grid with one this much coarser
CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}


@dataclass
class LandMask:
    """Land over a width x height map (map pixels). `land` holds 1 per land
    cell, row-major: one cell per pixel, or, with grid_w and grid_h set, a
    grid_w x grid_h sampling of the map (land_grid)."""

    width: int
    height: int
    land: bytearray
    grid_w: int = 0
    grid_h: int = 0
    fresh: bytearray | None = None  # 1 per cell with freshwater (grid only)

    def is_land(self, x: int, y: int) -> bool:
        if not (0 <= x < self.width and 0 <= y < self.height):
            return False
        if self.grid_w:
            x = x * self.grid_w // self.width
            y = y * self.grid_h // self.height
            return self.land[y * self.grid_w + x] == 1
        return self.land[y * self.width + x] == 1

    def is_fresh(self, x: int, y: int) -> bool:
        """Freshwater (a river, lake or freshwater-brush stroke) at a map pixel:
        the mask's red channel, reported by land_grid only."""
        if self.fresh is None or not self.grid_w:
            return False
        if not (0 <= x < self.width and 0 <= y < self.height):
            return False
        x = x * self.grid_w // self.width
        y = y * self.grid_h // self.height
        return self.fresh[y * self.grid_w + x] == 1

    def lakes(self) -> bytearray:
        gw, gh = self.grid_w, self.grid_h
        out = bytearray(gw * gh)
        if self.fresh is None or not gw:
            return out
        fresh = self.fresh
        core = bytearray(gw * gh)
        for y in range(1, gh - 1):
            for x in range(1, gw - 1):
                if all(fresh[(y + dy) * gw + x + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
                    core[y * gw + x] = 1
        for y in range(gh):
            for x in range(gw):
                if core[y * gw + x]:
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            out[(y + dy) * gw + x + dx] = 1
        return out

    def dry(self) -> LandMask:
        """This mask with lakes (see `lakes`) counted as water, for the helpers
        that must keep off water: coast stamps, shallows, distance to the sea,
        symbol spots. Rivers stay land (freshwater on land). A pixel mask
        (no grid) has no freshwater and comes back as it is."""
        if self.fresh is None or not self.grid_w or not any(self.fresh):
            return self
        lake = self.lakes()
        if not any(lake):
            return self
        land = bytearray(a & (1 - b) for a, b in zip(self.land, lake, strict=True))
        fresh = bytearray(a & (1 - b) for a, b in zip(self.fresh, lake, strict=True))
        return LandMask(self.width, self.height, land, self.grid_w, self.grid_h, fresh)

    def land_pixels(self) -> int:
        return sum(self.land)

    def land_fraction(self) -> float:
        return sum(self.land) / len(self.land) if self.land else 0.0


def grid_mask(reply: dict) -> LandMask:
    """A LandMask from the bridge's land_grid reply: rows run-length encoded
    as "<count><char>...", "." water, "#" land, "~" land with freshwater."""
    gw, gh = int(reply["grid"]["w"]), int(reply["grid"]["h"])
    rows = reply["rows"]
    if len(rows) != gh:
        raise ValueError(f"land grid has {len(rows)} rows, expected {gh}")
    land = bytearray(gw * gh)
    fresh = bytearray(gw * gh)
    for y, row in enumerate(rows):
        x, count = 0, ""
        for ch in row:
            if ch.isdigit():
                count += ch
                continue
            if ch not in ".#~" or not count:
                raise ValueError(f"bad land grid row {y}: {row[:40]!r}")
            n = int(count)
            count = ""
            if x + n > gw:
                raise ValueError(f"land grid row {y} is longer than {gw}")
            if ch != ".":
                base = y * gw + x
                land[base : base + n] = b"\x01" * n
                if ch == "~":
                    fresh[base : base + n] = b"\x01" * n
            x += n
        if x != gw or count:
            raise ValueError(f"land grid row {y} is {x} cells, expected {gw}")
    size = reply["map_size"]
    return LandMask(int(size["w"]), int(size["h"]), land, gw, gh, fresh)


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _rows(png: bytes):
    """Decode an 8-bit PNG: yields (y, row bytes, bytes per pixel, width)."""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG image")
    pos, idat, head = 8, bytearray(), None
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos : pos + 4])
        kind = png[pos + 4 : pos + 8]
        body = png[pos + 8 : pos + 8 + length]
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.extend(body)
        elif kind == b"IEND":
            break
        pos += 12 + length
    if head is None:
        raise ValueError("PNG without a header")
    width, height, depth, colour, _, _, interlace = head
    if depth != 8 or colour not in CHANNELS or interlace:
        raise ValueError(f"unsupported PNG (depth {depth}, colour {colour}, interlace {interlace})")
    bpp = CHANNELS[colour]
    stride = width * bpp
    raw = zlib.decompress(bytes(idat))
    prev = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind = raw[start]
        row = bytearray(raw[start + 1 : start + 1 + stride])
        if kind == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif kind == 2:
            row = bytearray((x + p) & 0xFF for x, p in zip(row, prev, strict=True))
        elif kind == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + (left + prev[i]) // 2) & 0xFF
        elif kind == 4:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                corner = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(left, prev[i], corner)) & 0xFF
        elif kind != 0:
            raise ValueError(f"unknown PNG row filter {kind}")
        yield y, row, bpp, width, height
        prev = row


def land_mask(png: bytes, threshold: int = 128) -> LandMask:
    """Decode a heightmap PNG into a land mask (first channel above threshold)."""
    land = bytearray()
    width = height = 0
    for y, row, bpp, width, height in _rows(png):
        if not land:
            land = bytearray(width * height)
        base = y * width
        first = row[0::bpp]
        for x in range(width):
            if first[x] >= threshold:
                land[base + x] = 1
    return LandMask(width, height, land)


def sea_brightness(png: bytes, mask: LandMask, step: int = 8, inset: float = 0.08) -> float | None:
    """Mean brightness (0-255) of the rendered sea: an export's pixels where
    the mask is water, every `step` pixels, leaving out a band of `inset` of
    the short side round the edge (where the frame is drawn). None if no
    water was sampled."""
    total = count = 0
    for y, row, bpp, width, height in _rows(png):
        band = inset * min(width, height)
        if y % step or y < band or y > height - band:
            continue
        sy = y * mask.height // height
        for x in range(int(band), int(width - band), step):
            if mask.is_land(x * mask.width // width, sy):
                continue
            i = x * bpp
            if bpp >= 3:
                total += (299 * row[i] + 587 * row[i + 1] + 114 * row[i + 2]) // 1000
            else:
                total += row[i]
            count += 1
    return round(total / count, 1) if count else None


def _components(cells: list[list[int]]) -> list[list[tuple[int, int]]]:
    """4-connected land components of a 0/1 grid, each a list of (col, row)."""
    rows, cols = len(cells), len(cells[0]) if cells else 0
    seen = [[False] * cols for _ in range(rows)]
    out = []
    for r in range(rows):
        for c in range(cols):
            if not cells[r][c] or seen[r][c]:
                continue
            stack, comp = [(c, r)], []
            seen[r][c] = True
            while stack:
                x, y = stack.pop()
                comp.append((x, y))
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < cols and 0 <= ny < rows and cells[ny][nx] and not seen[ny][nx]:
                        seen[ny][nx] = True
                        stack.append((nx, ny))
            out.append(comp)
    return out


def _trace(comp: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The outer boundary cells of a component, in order (Moore neighbour
    tracing from its top-left cell)."""
    cells = set(comp)
    start = min(comp, key=lambda p: (p[1], p[0]))
    # Clockwise neighbours starting west.
    ring = [(-1, 0), (-1, -1), (0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1)]
    path = [start]
    current, came = start, 0  # we entered `start` from the west (water there)
    for _ in range(4 * len(comp) + 8):
        found = None
        for k in range(8):
            d = (came + 1 + k) % 8
            nx, ny = current[0] + ring[d][0], current[1] + ring[d][1]
            if (nx, ny) in cells:
                found = (nx, ny)
                came = (d + 4) % 8
                break
        if found is None or (found == start and len(path) > 1):
            break
        path.append(found)
        current = found
    return path


def _simplify(points: list[tuple[float, float]], limit: int) -> list[tuple[float, float]]:
    """Ramer-Douglas-Peucker, loosened until at most `limit` points remain."""
    if len(points) <= limit:
        return points

    def rdp(pts, tol):
        if len(pts) < 3:
            return pts
        a, b = pts[0], pts[-1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        norm = math.hypot(dx, dy) or 1.0
        far, index = -1.0, 0
        for i in range(1, len(pts) - 1):
            d = abs(dy * (pts[i][0] - a[0]) - dx * (pts[i][1] - a[1])) / norm
            if d > far:
                far, index = d, i
        if far <= tol:
            return [a, b]
        return rdp(pts[: index + 1], tol)[:-1] + rdp(pts[index:], tol)

    tol = 1.0
    out = points
    while len(out) > limit:
        half = len(points) // 2
        out = rdp(points[: half + 1], tol)[:-1] + rdp(points[half:] + [points[0]], tol)[:-1]
        tol *= 1.5
    return out


def _edges(cells: set[tuple[int, int]]) -> int:
    """Cell edges between land and water: the coast's length in cells."""
    return sum(
        (nx, ny) not in cells
        for x, y in cells
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
    )


def coast_ratio(comp: list[tuple[int, int]], factor: int = COAST_FACTOR) -> float:
    """How much longer a landmass's coast is in fine cells than at `factor`
    times coarser: about 1 for a smooth outline (a stepped outline is as long
    at any scale), more as the coast crinkles at small scales, as real coasts
    do. 0 when the landmass is too small to tell."""
    fine = set(comp)
    counts: dict[tuple[int, int], int] = {}
    for x, y in comp:
        key = (x // factor, y // factor)
        counts[key] = counts.get(key, 0) + 1
    coarse = {key for key, n in counts.items() if n * 2 >= factor * factor}
    coarse_edges = _edges(coarse)
    if len(coarse) < 16 or not coarse_edges:
        return 0.0
    return _edges(fine) / (coarse_edges * factor)


def _hull_area(cells: list[tuple[int, int]]) -> float:
    """Area of the convex hull round a set of grid cells (their corners)."""
    pts = sorted({(x + dx, y + dy) for x, y in cells for dx in (0, 1) for dy in (0, 1)})
    if len(pts) < 3:
        return float(len(cells))

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[int, int]] = []
    for pt in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], pt) <= 0:
            lower.pop()
        lower.append(pt)
    upper: list[tuple[int, int]] = []
    for pt in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], pt) <= 0:
            upper.pop()
        upper.append(pt)
    hull = lower[:-1] + upper[:-1]
    twice = sum(
        hull[i][0] * hull[(i + 1) % len(hull)][1] - hull[(i + 1) % len(hull)][0] * hull[i][1]
        for i in range(len(hull))
    )
    return abs(twice) / 2 or float(len(cells))


def _elongation(cells: list[tuple[int, int]]) -> float:
    """Long axis over short axis, from the spread of the cells (an ellipse's
    axis ratio; a w x h rectangle gives w / h)."""
    n = len(cells)
    mx = sum(x for x, _ in cells) / n
    my = sum(y for _, y in cells) / n
    sxx = sum((x - mx) ** 2 for x, _ in cells) / n + 1 / 12
    syy = sum((y - my) ** 2 for _, y in cells) / n + 1 / 12
    sxy = sum((x - mx) * (y - my) for x, y in cells) / n
    mid, half = (sxx + syy) / 2, math.sqrt(((sxx - syy) / 2) ** 2 + sxy**2)
    return math.sqrt((mid + half) / max(mid - half, 1e-9))


def summarise(
    mask: LandMask, columns: int = 48, mountains: list[tuple[float, float]] | None = None
) -> dict:
    """The land as an assistant can use it: a coarse grid ('.' water, '#' land,
    '^' land with mountain symbols), land fraction, and the landmasses
    (largest first) with area, box [x, y, w, h], centre and coast outline."""
    w, h = mask.width, mask.height
    cell = max(1, math.ceil(w / max(1, columns)))
    grid_rows = math.ceil(h / cell)
    peaks = {(int(x // cell), int(y // cell)) for x, y in (mountains or [])}
    step = max(1, cell // 4)
    grid = []
    for r in range(grid_rows):
        line = []
        for c in range(math.ceil(w / cell)):
            xs = range(c * cell + step // 2, min(w, (c + 1) * cell), step)
            ys = range(r * cell + step // 2, min(h, (r + 1) * cell), step)
            samples = [mask.is_land(x, y) for y in ys for x in xs]
            land = bool(samples) and sum(samples) * 2 >= len(samples)
            line.append(("^" if (c, r) in peaks else "#") if land else ".")
        grid.append("".join(line))

    fine = max(2, math.ceil(max(w, h) / FINE_CELLS))
    fine_cells = [
        [
            1 if mask.is_land(c * fine + fine // 2, r * fine + fine // 2) else 0
            for c in range(math.ceil(w / fine))
        ]
        for r in range(math.ceil(h / fine))
    ]
    comps = sorted(_components(fine_cells), key=len, reverse=True)
    masses = []
    for number, comp in enumerate(comps[:MAX_LANDMASSES]):
        xs = [x for x, _ in comp]
        ys = [y for _, y in comp]
        box = [
            min(xs) * fine,
            min(ys) * fine,
            (max(xs) - min(xs) + 1) * fine,
            (max(ys) - min(ys) + 1) * fine,
        ]
        centre = [round((sum(xs) / len(xs) + 0.5) * fine), round((sum(ys) / len(ys) + 0.5) * fine)]
        traced = [((x + 0.5) * fine, (y + 0.5) * fine) for x, y in _trace(comp)]
        if len(traced) < 4:
            bx, by, bw, bh = box
            traced = [(bx, by), (bx + bw, by), (bx + bw, by + bh), (bx, by + bh)]
        coast = [[round(x), round(y)] for x, y in _simplify(traced, MAX_COAST_POINTS)]
        masses.append(
            {
                "id": number + 1,
                "area_px": len(comp) * fine * fine,
                "bbox": box,
                "centroid": centre,
                "coast": coast,
                "map_share": round(len(comp) * fine * fine / (w * h), 4),
                "hull_fill": round(len(comp) / _hull_area(comp), 3),
                "elongation": round(_elongation(comp), 2),
                "coast_ratio": round(coast_ratio(comp), 3),
            }
        )
    total = sum(1 for _ in comps)
    return {
        "map_size": {"w": w, "h": h},
        "cell": cell,
        "land_fraction": round(mask.land_fraction(), 4) if w and h else 0,
        "grid": grid,
        "landmasses": masses,
        "landmasses_total": total,
    }
