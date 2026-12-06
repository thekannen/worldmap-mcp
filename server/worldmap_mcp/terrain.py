"""Land and water shapes made in plain Python for Wonderdraft to take in.

- `coast_stamps`: points along the coast of a land grid (the bridge's
  land_grid), for roughen_coast's raise/lower stamps.
- `heightfield`: a fractal heightfield from a sketch of outlines, for
  import_land: the sketch's signed distance plus fractal value noise, so
  that cutting it at the water level gives a natural coast that follows the
  sketch (Wonderdraft's Import Heightmap makes land where the image's red is
  above the water level).
- `shallows`: a band along the coast that fades out to sea, as a brush tip
  (white, alpha coverage), for shade_shallows (the Water Color brush paints
  the sea's tint with it).
- `encode_png`: 8-bit RGB or RGBA PNG, no dependencies.

Images are written at a coarse resolution; Wonderdraft stretches them to the
map (cubic for the heightmap, bilinear for the tint). Deterministic for a seed.
"""

from __future__ import annotations

import math
import random
import re
import struct
import uuid
import zlib

from .landread import LandMask

LAYER_NAME = re.compile(r"layer-[0-9a-f]{32}\.png")
HEIGHTFIELD_SIDE = 400  # the heightfield's long side, in cells
MAX_STAMPS = 900  # the bridge takes 1000 points a stroke, 1500 stamps (both: 2 each)
_DIAGONAL = math.sqrt(2)


def layer_name() -> str:
    """A fresh file name the bridge accepts for a layer image."""
    return f"layer-{uuid.uuid4().hex}.png"


def encode_png(width: int, height: int, pixels: bytes | bytearray, channels: int) -> bytes:
    """An 8-bit PNG from row-major pixels, `channels` 3 (RGB) or 4 (RGBA)."""
    if channels not in (3, 4):
        raise ValueError("channels must be 3 or 4")
    stride = width * channels
    if len(pixels) != stride * height:
        raise ValueError(f"expected {stride * height} bytes, got {len(pixels)}")
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter: none
        raw.extend(pixels[y * stride : (y + 1) * stride])

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    colour_type = 2 if channels == 3 else 6
    head = struct.pack(">IIBBBBB", width, height, 8, colour_type, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", head)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + chunk(b"IEND", b"")
    )


# --- coast stamps --------------------------------------------------------------


def coast_stamps(
    mask: LandMask, rect: list[float] | None = None, limit: int = MAX_STAMPS
) -> list[list[int]]:
    """The centres of the land cells that touch the sea (or a lake), in map
    pixels, row by row. The map's edge is not a coast. Only cells inside rect
    [x, y, w, h], if given. Thinned evenly to at most `limit`. Lakes
    (wide freshwater, LandMask.lakes) are water; rivers are not a coast."""
    gw, gh = mask.grid_w, mask.grid_h
    if not gw:
        raise ValueError("coast_stamps needs a land grid")
    mask = mask.dry()
    cw, ch = mask.width / gw, mask.height / gh
    land = mask.land
    out: list[list[int]] = []
    for y in range(gh):
        for x in range(gw):
            if not land[y * gw + x]:
                continue
            coast = False
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < gw and 0 <= ny < gh and not land[ny * gw + nx]:
                    coast = True
                    break
            if not coast:
                continue
            px, py = (x + 0.5) * cw, (y + 0.5) * ch
            if rect is not None:
                rx, ry, rw, rh = rect
                if not (rx <= px <= rx + rw and ry <= py <= ry + rh):
                    continue
            out.append([round(px), round(py)])
    if len(out) > limit:
        step = len(out) / limit
        out = [out[int(i * step)] for i in range(limit)]
    return out


# --- distances -------------------------------------------------------------------


def _distance(grid: bytearray, w: int, h: int, target: int) -> list[float]:
    """Each cell's distance (in cells, chamfer 1 / sqrt 2) to the nearest cell
    whose value is `target`; 0 on those cells, inf where there are none."""
    inf = math.inf
    d = [0.0 if grid[i] == target else inf for i in range(w * h)]
    for y in range(h):
        row = y * w
        for x in range(w):
            i = row + x
            best = d[i]
            if best == 0.0:
                continue
            if x > 0 and d[i - 1] + 1 < best:
                best = d[i - 1] + 1
            if y > 0:
                up = i - w
                if d[up] + 1 < best:
                    best = d[up] + 1
                if x > 0 and d[up - 1] + _DIAGONAL < best:
                    best = d[up - 1] + _DIAGONAL
                if x < w - 1 and d[up + 1] + _DIAGONAL < best:
                    best = d[up + 1] + _DIAGONAL
            d[i] = best
    for y in range(h - 1, -1, -1):
        row = y * w
        for x in range(w - 1, -1, -1):
            i = row + x
            best = d[i]
            if best == 0.0:
                continue
            if x < w - 1 and d[i + 1] + 1 < best:
                best = d[i + 1] + 1
            if y < h - 1:
                down = i + w
                if d[down] + 1 < best:
                    best = d[down] + 1
                if x > 0 and d[down - 1] + _DIAGONAL < best:
                    best = d[down - 1] + _DIAGONAL
                if x < w - 1 and d[down + 1] + _DIAGONAL < best:
                    best = d[down + 1] + _DIAGONAL
            d[i] = best
    return d


def sea_distance(mask: LandMask) -> list[float]:
    """Each land grid cell's distance to the nearest sea or lake cell, in map
    pixels (0 on water; inf when there is no water). The map's edge is not
    water. Lakes (LandMask.lakes) are water."""
    gw, gh = mask.grid_w, mask.grid_h
    if not gw:
        raise ValueError("sea_distance needs a land grid")
    mask = mask.dry()
    cell = (mask.width / gw + mask.height / gh) / 2
    return [d * cell for d in _distance(mask.land, gw, gh, 0)]


# --- heightfield -----------------------------------------------------------------


def _fill_outlines(
    outlines: list[list[list[float]]], map_w: float, map_h: float, w: int, h: int
) -> bytearray:
    """1 per cell inside the outlines (even-odd: an outline inside another is
    water), sampled at cell centres."""
    sx, sy = w / map_w, h / map_h
    edges = []
    for outline in outlines:
        pts = [(p[0] * sx, p[1] * sy) for p in outline]
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            if a[1] != b[1]:
                edges.append((a, b))
    inside = bytearray(w * h)
    for y in range(h):
        cy = y + 0.5
        xs = []
        for (ax, ay), (bx, by) in edges:
            if (ay <= cy < by) or (by <= cy < ay):
                xs.append(ax + (cy - ay) * (bx - ax) / (by - ay))
        xs.sort()
        for k in range(0, len(xs) - 1, 2):
            x0 = max(0, math.ceil(xs[k] - 0.5))
            x1 = min(w - 1, math.floor(xs[k + 1] - 0.5))
            for x in range(x0, x1 + 1):
                inside[y * w + x] = 1
    return inside


def _value_noise(w: int, h: int, seed: int, base_cells: float, octaves: int) -> list[float]:
    """Fractal value noise in about [-1, 1]: `octaves` layers, each twice as
    fine and half as strong, the coarsest with lattice points `base_cells`
    apart. Smoothstep interpolation."""
    rng = random.Random(seed)
    total = [0.0] * (w * h)
    amplitude, norm, spacing = 1.0, 0.0, base_cells
    for _ in range(octaves):
        gx = int(w / spacing) + 2
        gy = int(h / spacing) + 2
        lattice = [rng.uniform(-1.0, 1.0) for _ in range(gx * gy)]
        xs = []
        for x in range(w):
            fx = x / spacing
            ix = int(fx)
            t = fx - ix
            xs.append((ix, t * t * (3 - 2 * t)))
        for y in range(h):
            fy = y / spacing
            iy = int(fy)
            ty = fy - iy
            ty = ty * ty * (3 - 2 * ty)
            r0 = iy * gx
            r1 = r0 + gx
            row = y * w
            for x in range(w):
                ix, tx = xs[x]
                a = lattice[r0 + ix]
                b = lattice[r0 + ix + 1]
                c = lattice[r1 + ix]
                d = lattice[r1 + ix + 1]
                top = a + (b - a) * tx
                bottom = c + (d - c) * tx
                total[row + x] += amplitude * (top + (bottom - top) * ty)
        norm += amplitude
        amplitude *= 0.5
        spacing /= 2
        if spacing < 1:
            break
    return [v / norm for v in total]


def heightfield(
    outlines: list[list[list[float]]],
    map_w: float,
    map_h: float,
    level: float,
    roughness: float,
    seed: int,
    side: int = HEIGHTFIELD_SIDE,
) -> tuple[int, int, bytes]:
    """(width, height, RGB pixels): a heightfield whose cut at `level` (0-1)
    follows the outlines, moved in and out by fractal noise: at roughness 1
    typically by most of a band of 6% of the map's long side (at most two
    bands). Land two bands inside stays land, and sea two bands out stays sea."""
    if map_w >= map_h:
        w, h = side, max(1, round(side * map_h / map_w))
    else:
        w, h = max(1, round(side * map_w / map_h)), side
    inside = _fill_outlines(outlines, map_w, map_h, w, h)
    to_sea = _distance(inside, w, h, 0)
    to_land = _distance(inside, w, h, 1)
    band = max(4.0, 0.06 * max(w, h))
    noise = _value_noise(w, h, seed, base_cells=max(w, h) / 6, octaves=6)
    # Scaled to a spread of 0.5, whatever the octaves made of it.
    spread = math.sqrt(sum(v * v for v in noise) / len(noise)) or 1.0
    noise = [v * 0.5 / spread for v in noise]
    out = bytearray(w * h * 3)
    for i in range(w * h):
        if inside[i]:
            signed = to_sea[i] - 0.5
        else:
            signed = -(to_land[i] - 0.5)
        s = max(-2.0, min(2.0, signed / band))
        value = level + 0.25 * s + 0.5 * roughness * noise[i]
        v = max(0, min(255, round(value * 255)))
        out[i * 3] = out[i * 3 + 1] = out[i * 3 + 2] = v
    return w, h, bytes(out)


# --- shallows --------------------------------------------------------------------


def shallows(mask: LandMask, width_px: float, strength: float) -> tuple[int, int, bytes]:
    """(width, height, RGBA pixels) at the land grid's size, a brush tip as
    Wonderdraft's are (white, the alpha the coverage): `strength` (0-1) on
    land and at the coast, fading smoothly to nothing `width_px` map pixels
    out to sea, and into lakes (LandMask.lakes) from their shores."""
    gw, gh = mask.grid_w, mask.grid_h
    if not gw:
        raise ValueError("shallows needs a land grid")
    mask = mask.dry()
    cell = mask.width / gw
    reach = max(width_px / cell, 0.5)
    to_land = _distance(mask.land, gw, gh, 1)
    out = bytearray(gw * gh * 4)
    for i in range(gw * gh):
        d = to_land[i]
        if d == math.inf or d >= reach:
            continue
        t = d / reach
        fade = 1.0 - t * t * (3 - 2 * t)
        out[i * 4 : i * 4 + 4] = bytes(
            (255, 255, 255, max(0, min(255, round(255 * strength * fade))))
        )
    return gw, gh, bytes(out)


# --- painted areas (paint_area) ------------------------------------------------

AREA_SIDE = 1000


def area_layer(
    points: list[list[float]], map_w: float, map_h: float, feather: float, strength: float
) -> tuple[list[int], int, int, bytes]:
    """([x, y, w, h] in map pixels, width, height, RGBA pixels): a brush tip
    for one painted area (white, the alpha the coverage) over the outline's
    box on the map, which the bridge stretches it to. `strength` (0-1)
    inside the outline, fading to nothing over `feather` map pixels inward
    to its edge (0: a hard edge); clear outside."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    span = max(max(xs) - min(xs), max(ys) - min(ys))
    pad = max(2, math.ceil(2 * max(1.0, span / AREA_SIDE)))
    x0 = max(0, math.floor(min(xs)) - pad)
    y0 = max(0, math.floor(min(ys)) - pad)
    x1 = min(math.ceil(map_w), math.ceil(max(xs)) + pad)
    y1 = min(math.ceil(map_h), math.ceil(max(ys)) + pad)
    if x1 - x0 < 1 or y1 - y0 < 1:
        raise ValueError("the area lies outside the map")
    bw, bh = x1 - x0, y1 - y0
    cell = max(1.0, max(bw, bh) / AREA_SIDE)
    w = max(1, round(bw / cell))
    h = max(1, round(bh / cell))
    local = [[p[0] - x0, p[1] - y0] for p in points]
    inside = _fill_outlines([local], bw, bh, w, h)
    out = bytearray(w * h * 4)
    full = max(0, min(255, round(255 * strength)))
    to_edge = _distance(inside, w, h, 0) if feather > 0 else None
    reach = feather / (bw / w) if feather > 0 else 0
    for i in range(w * h):
        if not inside[i]:
            continue
        alpha = full
        if to_edge is not None:
            d = to_edge[i] - 0.5  # cell centres: half a cell in from the edge
            if d < reach:
                t = max(0.0, d / reach)
                alpha = max(0, min(255, round(255 * strength * t * t * (3 - 2 * t))))
        out[i * 4 : i * 4 + 4] = bytes((255, 255, 255, alpha))
    return [x0, y0, bw, bh], w, h, bytes(out)
