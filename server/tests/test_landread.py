"""read_land's pure parts: PNG decoding, the grid, landmasses and coasts."""

import struct
import zlib

import pytest

from worldmap_mcp import landread


def _filter_row(kind: int, row: bytes, prev: bytes, bpp: int) -> bytes:
    out = bytearray()
    for i, x in enumerate(row):
        a = row[i - bpp] if i >= bpp else 0
        b = prev[i]
        c = prev[i - bpp] if i >= bpp else 0
        if kind == 0:
            p = 0
        elif kind == 1:
            p = a
        elif kind == 2:
            p = b
        elif kind == 3:
            p = (a + b) // 2
        else:
            pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
            p = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
        out.append((x - p) & 0xFF)
    return bytes([kind]) + bytes(out)


def make_png(mask: list[str], scale: int = 4, colour: int = 2, filters=(0, 1, 2, 3, 4)) -> bytes:
    """A PNG from rows of '#' (white land) and '.' (black water), each cell
    `scale` px; colour 0 = grey, 2 = RGB, 6 = RGBA; rows cycle the filters."""
    bpp = {0: 1, 2: 3, 6: 4}[colour]
    rows = []
    for line in mask:
        row = bytearray()
        for ch in line:
            v = 255 if ch == "#" else 0
            px = {0: [v], 2: [v, v, v], 6: [v, v, v, 255]}[colour]
            row.extend(bytes(px) * scale)
        rows.extend([bytes(row)] * scale)
    w, h = len(mask[0]) * scale, len(rows)
    raw = bytearray()
    prev = bytes(len(rows[0]))
    for i, row in enumerate(rows):
        raw.extend(_filter_row(filters[i % len(filters)], row, prev, bpp))
        prev = row

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    head = struct.pack(">IIBBBBB", w, h, 8, colour, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", head)
        + chunk(b"IDAT", zlib.compress(bytes(raw)))
        + chunk(b"IEND", b"")
    )


ISLAND = [
    "........",
    "..####..",
    "..####..",
    "........",
]


@pytest.mark.parametrize("colour", [0, 2, 6])
def test_every_filter_and_colour_type_decodes(colour):
    mask = landread.land_mask(make_png(ISLAND, scale=4, colour=colour))
    assert (mask.width, mask.height) == (32, 16)
    assert mask.is_land(10, 6) and not mask.is_land(2, 2)
    assert mask.land_pixels() == 16 * 8


def test_the_grid_marks_land_water_and_mountains():
    mask = landread.land_mask(make_png(ISLAND, scale=10))
    out = landread.summarise(mask, columns=8, mountains=[(35, 15)])
    assert out["grid"][1] == "..#^##.." and out["grid"][0] == "........"
    assert out["land_fraction"] == pytest.approx(0.25, abs=0.01)


def test_two_islands_are_two_landmasses_largest_first():
    mask = landread.land_mask(make_png(["#....", "#....", ".....", "..###", "..###"], scale=20))
    masses = landread.summarise(mask, columns=10)["landmasses"]
    assert [m["area_px"] for m in masses] == [6 * 400, 2 * 400]
    big = masses[0]
    assert big["bbox"] == [40, 60, 60, 40] and big["centroid"] == [70, 80]
    assert 4 <= len(big["coast"]) <= 60


def test_all_water_and_all_land():
    water = landread.summarise(landread.land_mask(make_png(["...."] * 4, scale=8)), columns=4)
    assert water["land_fraction"] == 0 and water["landmasses"] == []
    land = landread.summarise(landread.land_mask(make_png(["####"] * 4, scale=8)), columns=4)
    assert land["land_fraction"] == 1 and len(land["landmasses"]) == 1


def test_a_lake_does_not_split_its_island():
    ring = ["#####", "#...#", "#####"]
    masses = landread.summarise(landread.land_mask(make_png(ring, scale=10)), columns=5)[
        "landmasses"
    ]
    assert len(masses) == 1 and masses[0]["area_px"] == 12 * 100


def test_hundreds_of_specks_stay_bounded():
    speckled = ["#." * 30, ".." * 30] * 15
    out = landread.summarise(landread.land_mask(make_png(speckled, scale=8)), columns=48)
    assert len(out["landmasses"]) <= landread.MAX_LANDMASSES
    assert out["landmasses_total"] == 450
    assert all(len(m["coast"]) <= landread.MAX_COAST_POINTS for m in out["landmasses"])


def test_not_a_png_is_refused():
    with pytest.raises(ValueError, match="PNG"):
        landread.land_mask(b"GIF89a....")


def _mask_of(fn, w=240, h=160) -> landread.LandMask:
    land = bytearray(1 if fn(x, y) else 0 for y in range(h) for x in range(w))
    return landread.LandMask(w, h, land)


def test_a_round_blob_fills_its_hull_and_is_not_elongated():
    disc = _mask_of(lambda x, y: (x - 120) ** 2 + (y - 80) ** 2 < 60**2)
    mass = landread.summarise(disc)["landmasses"][0]
    assert mass["hull_fill"] > 0.93 and mass["elongation"] < 1.1, mass


def test_bays_lower_the_hull_fill_and_a_long_island_reads_elongated():
    def bitten(x, y):
        inside = 20 <= x < 220 and 40 <= y < 120
        bay = (x - 120) ** 2 + (y - 120) ** 2 < 45**2  # a big bite from the south
        return inside and not bay

    mass = landread.summarise(_mask_of(bitten))["landmasses"][0]
    assert mass["hull_fill"] < 0.85, mass
    assert 2.0 < mass["elongation"] < 3.0, mass  # 200 x 80


def test_each_landmass_reports_its_share_of_the_map():
    half = _mask_of(lambda x, y: x < 120)
    mass = landread.summarise(half)["landmasses"][0]
    assert mass["map_share"] == pytest.approx(0.5, abs=0.02)


def test_sea_brightness_averages_the_water_away_from_the_frame():
    mask_rows = ["." * 60] * 40
    for r in range(10, 30):
        mask_rows[r] = "." * 20 + "#" * 20 + "." * 20
    mask = landread.land_mask(make_png(mask_rows, scale=4))
    # A colour render of the same map: make_png draws water black, land white.
    colour = make_png(mask_rows, scale=4, colour=2)
    value = landread.sea_brightness(colour, mask, step=4)
    assert value is not None and value < 20  # make_png draws water black
    light = landread.sea_brightness(make_png(["#" * 60] * 40, scale=4, colour=2), mask, step=4)
    assert light > 240  # same mask, an all-white render: the sea reads white


def _rle(rows: list[str]) -> list[str]:
    """Rows of '.', '#', '~' run-length encoded as the bridge's land_grid sends them."""
    out = []
    for row in rows:
        runs, prev, n = "", row[0], 0
        for ch in row:
            if ch == prev:
                n += 1
            else:
                runs += f"{n}{prev}"
                prev, n = ch, 1
        out.append(runs + f"{n}{prev}")
    return out


def test_the_land_grid_reply_reads_as_a_mask_over_the_whole_map():
    rows = ["........", "..##~#..", "..####..", "........"]
    reply = {"map_size": {"w": 800, "h": 400}, "grid": {"w": 8, "h": 4}, "rows": _rle(rows)}
    mask = landread.grid_mask(reply)
    assert (mask.width, mask.height) == (800, 400)
    assert mask.is_land(250, 150) and mask.is_land(450, 150) and not mask.is_land(50, 50)
    assert not mask.is_land(-1, 150) and not mask.is_land(800, 150)
    assert mask.fresh[1 * 8 + 4] == 1 and mask.fresh[1 * 8 + 3] == 0
    assert mask.is_fresh(450, 150) and not mask.is_fresh(350, 150) and not mask.is_fresh(-5, 0)
    out = landread.summarise(mask, columns=8)
    assert out["map_size"] == {"w": 800, "h": 400}
    assert out["grid"][1] == "..####.." and out["land_fraction"] == pytest.approx(0.25)
    assert len(out["landmasses"]) == 1 and out["landmasses"][0]["bbox"] == [200, 100, 400, 200]


@pytest.mark.parametrize(
    "rows",
    [["3.4#"], ["9."], ["8"], ["8x"], ["#8"]],
)
def test_a_malformed_land_grid_is_refused(rows):
    with pytest.raises(ValueError):
        landread.grid_mask({"map_size": {"w": 80, "h": 10}, "grid": {"w": 8, "h": 1}, "rows": rows})


def _fresh_grid(rows):
    gw, gh = len(rows[0]), len(rows)
    land = bytearray(1 if ch in "#~" else 0 for row in rows for ch in row)
    fresh = bytearray(1 if ch == "~" else 0 for row in rows for ch in row)
    return landread.LandMask(gw * 10, gh * 10, land, gw, gh, fresh)


def test_lakes_are_wide_freshwater_and_rivers_are_not():
    rows = [
        "##########",
        "#~~~####~#",
        "#~~~####~#",
        "#~~~####~#",
        "##########",
    ]
    mask = _fresh_grid(rows)
    lake = mask.lakes()
    assert lake[1 * 10 + 1] and lake[3 * 10 + 3]  # the 3x3 lake, all of it
    assert not lake[2 * 10 + 8]  # the 1-wide river
    dry = mask.dry()
    assert not dry.is_land(25, 25) and dry.is_land(85, 25) and dry.is_fresh(85, 25)
    assert mask.is_land(25, 25)  # the mask itself is unchanged


def test_coast_ratio_tells_a_smooth_outline_from_a_crinkled_one():
    import math

    def comp(inside):
        return [(x, y) for y in range(135) for x in range(240) if inside(x + 0.5, y + 0.5)]

    smooth = comp(lambda x, y: ((x - 120) / 70) ** 2 + ((y - 67) / 45) ** 2 < 1)

    def crinkled(x, y):
        a = math.atan2((y - 67) / 45, (x - 120) / 70)
        r = 1 + 0.06 * math.sin(23 * a) + 0.04 * math.sin(41 * a)
        return ((x - 120) / 70) ** 2 + ((y - 67) / 45) ** 2 < r * r

    assert 0.9 < landread.coast_ratio(smooth) < 1.08
    assert landread.coast_ratio(comp(crinkled)) > 1.15
    assert landread.coast_ratio([(0, 0), (1, 0)]) == 0.0
