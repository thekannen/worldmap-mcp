"""Draw the Worldmap MCP icons: the mod's bridge/icon.png (64x64 RGBA), the
Windows companion's packaging/icon.ico and the Claude desktop bundle's
packaging/icon.png (256x256).

Our own mark, nothing of Wonderdraft's: a deep blue tile with a parchment
globe, its graticule, and a gold compass needle across it. Pure Python
(zlib only), 4x4 supersampled, so the files are the same on every machine.
Every size is drawn from the same 64-unit design.
Run: python tools/make_icon.py          # writes all three
     python tools/make_icon.py --out PATH   # only the mod icon, to PATH
"""

from __future__ import annotations

import argparse
import functools
import math
import struct
import zlib
from pathlib import Path

SIZE = 64
SUPER = 4
# The .ico holds each size Windows asks for, as PNG images.
ICO_SIZES = (16, 24, 32, 48, 64, 256)
BUNDLE_SIZE = 256
TILE = (24, 48, 74)
GLOBE = (233, 221, 186)
LINES = (120, 150, 160)
RIM = (16, 32, 50)
NEEDLE_N = (214, 160, 52)
NEEDLE_S = (245, 238, 220)

CENTRE = SIZE / 2
RADIUS = 22.5


def _rounded_tile(x: float, y: float) -> bool:
    r = 12.0
    dx = max(abs(x - CENTRE) - (CENTRE - r), 0)
    dy = max(abs(y - CENTRE) - (CENTRE - r), 0)
    return dx * dx + dy * dy <= r * r


def _in_triangle(p, a, b, c) -> bool:
    def side(p1, p2, p3):
        return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])

    d1, d2, d3 = side(p, a, b), side(p, b, c), side(p, c, a)
    neg = d1 < 0 or d2 < 0 or d3 < 0
    pos = d1 > 0 or d2 > 0 or d3 > 0
    return not (neg and pos)


def _needle(x: float, y: float):
    # Tilted 30 degrees, north half gold, south half pale.
    angle = math.radians(30)
    ux, uy = math.sin(angle), -math.cos(angle)
    px, py = -uy, ux
    tip_n = (CENTRE + ux * 27, CENTRE + uy * 27)
    tip_s = (CENTRE - ux * 27, CENTRE - uy * 27)
    left = (CENTRE + px * 5, CENTRE + py * 5)
    right = (CENTRE - px * 5, CENTRE - py * 5)
    if _in_triangle((x, y), tip_n, left, right):
        return NEEDLE_N
    if _in_triangle((x, y), tip_s, left, right):
        return NEEDLE_S
    return None


def _sample(x: float, y: float) -> tuple[int, int, int, int]:
    needle = _needle(x, y)
    if needle is not None:
        return (*needle, 255)
    if not _rounded_tile(x, y):
        return (0, 0, 0, 0)
    dx, dy = x - CENTRE, y - CENTRE
    d = math.hypot(dx, dy)
    if d <= RADIUS:
        # Graticule: parallels and meridians of an orthographic globe.
        lat = math.asin(max(-1.0, min(1.0, dy / RADIUS)))
        width = math.sqrt(max(RADIUS * RADIUS - dy * dy, 1e-6))
        lon = math.asin(max(-1.0, min(1.0, dx / width)))
        on_line = any(abs(lat - math.radians(v)) < 0.035 for v in (-45, 0, 45)) or any(
            abs(lon - math.radians(v)) < 0.05 for v in (-60, 0, 60)
        )
        return (*(LINES if on_line else GLOBE), 255)
    if d <= RADIUS + 1.6:
        return (*RIM, 255)
    return (*TILE, 255)


@functools.cache
def render(size: int = SIZE) -> bytes:
    """The icon as a size x size PNG."""
    scale = SIZE / size
    rows = []
    for py in range(size):
        row = bytearray([0])
        for px in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(SUPER):
                for sx in range(SUPER):
                    r, g, b, a = _sample(
                        (px + (sx + 0.5) / SUPER) * scale, (py + (sy + 0.5) / SUPER) * scale
                    )
                    acc[0] += r * a
                    acc[1] += g * a
                    acc[2] += b * a
                    acc[3] += a
            n = SUPER * SUPER
            alpha = acc[3] / n
            if acc[3]:
                row += bytes(round(acc[i] / acc[3]) for i in range(3))
            else:
                row += b"\x00\x00\x00"
            row.append(round(alpha))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def render_ico() -> bytes:
    """A Windows .ico of PNG images, one per ICO_SIZES entry (0 means 256)."""
    images = [render(size) for size in ICO_SIZES]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries = b""
    for size, image in zip(ICO_SIZES, images, strict=True):
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), offset)
        offset += len(image)
    return header + entries + b"".join(images)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    root = Path(__file__).resolve().parents[1]
    parser.add_argument("--out", type=Path, help="write only the mod icon, here")
    args = parser.parse_args(argv)
    if args.out is not None:
        outputs = {args.out: render()}
    else:
        outputs = {
            root / "bridge" / "icon.png": render(),
            root / "packaging" / "icon.ico": render_ico(),
            root / "packaging" / "icon.png": render(BUNDLE_SIZE),
        }
    for path, data in outputs.items():
        path.write_bytes(data)
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
