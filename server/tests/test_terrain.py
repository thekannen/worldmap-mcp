import struct
import zlib

import pytest

from worldmap_mcp import landread, terrain
from worldmap_mcp.landread import LandMask


def grid(rows: list[str], width: float = 100.0, height: float | None = None) -> LandMask:
    """ "#" land, "." sea, "~" land with freshwater (as land_grid reports a
    lake or a river: the mask's red channel)."""
    gw, gh = len(rows[0]), len(rows)
    land = bytearray(1 if ch in "#~" else 0 for row in rows for ch in row)
    fresh = bytearray(1 if ch == "~" else 0 for row in rows for ch in row)
    height = height if height is not None else width * gh / gw
    return LandMask(width, height, land, gw, gh, fresh)


def decode(png: bytes) -> tuple[int, int, int, bytes]:
    """(width, height, colour type, unfiltered pixel bytes) of our own PNGs."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, head = 8, b"", None
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos : pos + 4])
        kind = png[pos + 4 : pos + 8]
        body = png[pos + 8 : pos + 8 + length]
        crc = struct.unpack(">I", png[pos + 8 + length : pos + 12 + length])[0]
        assert crc == zlib.crc32(kind + body) & 0xFFFFFFFF, kind
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    w, h, depth, colour = head[0], head[1], head[2], head[3]
    assert depth == 8
    raw = zlib.decompress(idat)
    stride = w * (3 if colour == 2 else 4)
    rows = b"".join(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)] for y in range(h))
    assert all(raw[y * (stride + 1)] == 0 for y in range(h))
    return w, h, colour, rows


def test_encode_png_round_trips_rgb_and_rgba():
    pixels = bytes(range(2 * 3 * 3))
    w, h, colour, rows = decode(terrain.encode_png(3, 2, pixels, 3))
    assert (w, h, colour, rows) == (3, 2, 2, pixels)
    rgba = bytes(range(2 * 2 * 4))
    assert decode(terrain.encode_png(2, 2, rgba, 4))[2:] == (6, rgba)
    with pytest.raises(ValueError):
        terrain.encode_png(2, 2, rgba, 3)


def test_encoded_png_reads_back_with_landread():
    # The same decoder the server uses for heightmaps reads ours.
    w, h, pixels = 4, 2, bytes([200, 200, 200] * 4 + [10, 10, 10] * 4)
    mask = landread.land_mask(terrain.encode_png(w, h, pixels, 3))
    assert mask.land_pixels() == 4 and mask.is_land(0, 0) and not mask.is_land(0, 1)


def test_layer_names_are_what_the_bridge_accepts():
    name = terrain.layer_name()
    assert terrain.LAYER_NAME.fullmatch(name) and len(name) == 42


def test_coast_stamps_are_land_cells_beside_water_not_the_map_edge():
    mask = grid(
        [
            "#####",
            "#####",
            "##...",
            "##...",
        ],
        width=50,
    )
    # Cells are 10 px; the map's edge is not a coast.
    points = terrain.coast_stamps(mask)
    assert points == [[25, 15], [35, 15], [45, 15], [15, 25], [15, 35]]


def test_coast_stamps_include_lake_shores_and_respect_rect_and_limit():
    rows = ["#######", "#~~~###", "#~~~###", "#~~~###", "#######"]
    mask = grid(rows, width=70)
    stamps = terrain.coast_stamps(mask)
    shore = [[15, 5], [25, 5], [35, 5], [5, 15], [45, 15], [5, 25], [45, 25], [5, 35]]
    assert all(p in stamps for p in shore), stamps
    assert [15, 15] not in stamps and [65, 25] not in stamps
    assert terrain.coast_stamps(mask, rect=[0, 0, 30, 20]) == [[15, 5], [25, 5], [5, 15]]
    big = grid(["#" * 40, "." * 40], width=400)
    assert len(terrain.coast_stamps(big, limit=10)) == 10


def test_heightfield_cut_at_the_level_follows_the_sketch():
    square = [[[250, 250], [750, 250], [750, 750], [250, 750]]]
    w, h, pixels = terrain.heightfield(square, 1000, 1000, 0.5, 0.0, seed=1, side=100)
    assert (w, h) == (100, 100)

    def land(x, y):
        return pixels[(y * w + x) * 3] > 0.5 * 255

    assert land(50, 50) and not land(5, 5) and not land(95, 50)
    assert land(26, 50) and not land(23, 50)  # the edge at x = 25 cells
    # Grey: R = G = B (Wonderdraft reads red).
    assert all(pixels[i] == pixels[i + 1] == pixels[i + 2] for i in range(0, len(pixels), 3))


def test_heightfield_noise_moves_the_coast_but_not_far_inland_or_open_sea():
    square = [[[250, 250], [750, 250], [750, 750], [250, 750]]]
    w, h, smooth = terrain.heightfield(square, 1000, 1000, 0.45, 0.0, seed=3, side=100)
    _, _, rough = terrain.heightfield(square, 1000, 1000, 0.45, 1.0, seed=3, side=100)
    cut = 0.45 * 255

    def flips(a, b):
        return sum(1 for i in range(0, len(a), 3) if (a[i] > cut) != (b[i] > cut))

    assert flips(smooth, rough) > 20  # bays and capes
    assert rough[(50 * w + 50) * 3] > cut and rough[(2 * w + 2) * 3] <= cut
    # The same seed gives the same land.
    assert terrain.heightfield(square, 1000, 1000, 0.45, 1.0, seed=3, side=100)[2] == rough


def test_heightfield_inner_outline_is_water_and_shape_follows_the_map():
    outer = [[100, 100], [1900, 100], [1900, 900], [100, 900]]
    inner = [[800, 400], [1200, 400], [1200, 600], [800, 600]]
    w, h, pixels = terrain.heightfield([outer, inner], 2000, 1000, 0.5, 0.0, seed=1, side=200)
    assert (w, h) == (200, 100)
    assert pixels[(50 * w + 100) * 3] < 128 and pixels[(20 * w + 30) * 3] > 128


def test_shallows_fade_out_to_sea_and_cover_the_land():
    mask = grid(["###......."], width=100, height=10)
    w, h, pixels = terrain.shallows(mask, width_px=40, strength=0.5)
    assert (w, h) == (10, 1)
    alpha = [pixels[i * 4 + 3] for i in range(10)]
    assert alpha[0] == alpha[2] == 128  # land: full strength
    assert alpha[2] > alpha[3] > alpha[4] > alpha[5] > 0
    assert alpha[7:] == [0, 0, 0]  # 4 cells (40 px) out it is gone
    assert pixels[3 * 4 : 3 * 4 + 3] == bytes((255, 255, 255)), "a white brush tip"


def test_shallows_with_no_land_is_clear():
    mask = grid(["....."], width=50, height=10)
    _, _, pixels = terrain.shallows(mask, 30, 1.0)
    assert set(pixels) == {0}


def test_a_river_is_not_a_coast():
    # A one-cell freshwater stroke is a river, not a lake: no coast stamps.
    mask = grid(["#######", "###~###", "###~###", "###~###", "#######"], width=70)
    assert terrain.coast_stamps(mask) == []


def test_sea_distance_measures_to_a_lake_too():
    rows = ["#########"] + ["##~~~####"] * 3 + ["#########"]
    far = terrain.sea_distance(grid(rows, width=90))
    gw = 9
    assert far[2 * gw + 3] == 0  # the lake's middle is water
    assert far[2 * gw + 6] == pytest.approx(20, abs=1)  # two cells east of it


def test_shallows_shade_a_lakes_shore_not_its_middle():
    rows = ["###########"] + ["###~~~~~###"] * 5 + ["###########"]
    w, h, pixels = terrain.shallows(grid(rows, width=110), width_px=20, strength=1.0)
    alpha = [pixels[i * 4 + 3] for i in range(w * h)]
    assert alpha[0] == 255  # land
    assert 0 < alpha[3 * w + 3] < 255  # the lake's shore water fades
    assert alpha[3 * w + 5] < alpha[3 * w + 3]  # less in its middle
