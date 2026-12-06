"""The range mode of scatter_symbols: three bands along a spine line."""

import math

import pytest

from worldmap_mcp import ranges

SPINE = [[300, 500], [900, 400], [1500, 520]]


def dist_to_spine(x, y, spine):
    best = math.inf
    for (ax, ay), (bx, by) in zip(spine, spine[1:], strict=False):
        dx, dy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(x - (ax + t * dx), y - (ay + t * dy)))
    return best


def test_points_sit_in_their_bands():
    width = 200
    points = ranges.sample(SPINE, width, count=120, spacing=30, seed=1, map_w=1920, map_h=1080)
    assert points
    limits = {"spine": (0, 0.25), "flanks": (0.25, 0.6), "foothills": (0.6, 1.0)}
    for x, y, band in points:
        lo, hi = limits[band]
        d = dist_to_spine(x, y, SPINE) / width
        assert lo - 1e-6 <= d <= hi + 1e-6, (band, d)


def test_the_spine_is_densest():
    points = ranges.sample(SPINE, 200, count=150, spacing=25, seed=2, map_w=1920, map_h=1080)
    counts = {
        b: sum(1 for *_, band in points if band == b) for b in ("spine", "flanks", "foothills")
    }
    area = {"spine": 0.25 * 2, "flanks": 0.35 * 2, "foothills": 0.4 * 2}
    density = {b: counts[b] / area[b] for b in counts}
    assert density["spine"] > density["flanks"] > density["foothills"] > 0, counts


def test_spacing_is_kept():
    points = ranges.sample(SPINE, 200, count=200, spacing=35, seed=3, map_w=1920, map_h=1080)
    for i, (x, y, _) in enumerate(points):
        for x2, y2, _ in points[i + 1 :]:
            assert math.hypot(x - x2, y - y2) >= 35 * 0.999


def test_a_seed_repeats():
    a = ranges.sample(SPINE, 200, count=60, spacing=30, seed=9, map_w=1920, map_h=1080)
    b = ranges.sample(SPINE, 200, count=60, spacing=30, seed=9, map_w=1920, map_h=1080)
    assert a == b


def test_nothing_off_the_map():
    near_edge = [[20, 20], [400, 30]]
    points = ranges.sample(near_edge, 300, count=80, spacing=20, seed=4, map_w=1920, map_h=1080)
    assert points and all(0 <= x <= 1920 and 0 <= y <= 1080 for x, y, _ in points)


@pytest.mark.parametrize(
    "spine",
    [[[500, 500], [520, 505]], [[300, 300], [900, 300], [320, 320]]],
    ids=["short", "doubled-back"],
)
def test_awkward_spines_still_work(spine):
    points = ranges.sample(spine, 250, count=60, spacing=25, seed=5, map_w=1920, map_h=1080)
    assert points
    for x, y, _band in points:
        d = dist_to_spine(x, y, spine) / 250
        assert d <= 1.0 + 1e-6, d


def test_scales_fall_off_outward():
    assert ranges.BAND_SCALE["spine"] > ranges.BAND_SCALE["flanks"] > ranges.BAND_SCALE["foothills"]


def _along(x, y, spine):
    best, best_along, run = math.inf, 0.0, 0.0
    total = sum(math.dist(a, b) for a, b in zip(spine, spine[1:], strict=False))
    for (ax, ay), (bx, by) in zip(spine, spine[1:], strict=False):
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (length * length)))
        d = math.hypot(x - (ax + t * dx), y - (ay + t * dy))
        if d < best:
            best, best_along = d, (run + t * length) / total
        run += length
    return best_along


def test_taper_is_half_size_at_the_ends_and_full_in_the_middle():
    assert ranges.taper(0.0) == pytest.approx(0.5)
    assert ranges.taper(1.0) == pytest.approx(0.5)
    assert ranges.taper(0.5) == pytest.approx(1.0)
    assert ranges.taper(0.3) == pytest.approx(1.0)
    assert 0.5 < ranges.taper(0.1) < 1.0
    assert ranges.size_factor(300, 500, SPINE) == pytest.approx(0.5)


def test_a_tapered_range_narrows_toward_its_ends():
    width = 200
    points = ranges.sample(
        SPINE, width, count=200, spacing=20, seed=11, map_w=1920, map_h=1080, tapered=True
    )
    ends = [
        dist_to_spine(x, y, SPINE)
        for x, y, _ in points
        if min(a := _along(x, y, SPINE), 1 - a) < 0.06
    ]
    middle = [dist_to_spine(x, y, SPINE) for x, y, _ in points if 0.4 < _along(x, y, SPINE) < 0.6]
    assert ends and middle
    assert max(ends) <= 0.62 * width, max(ends)
    assert max(middle) > 0.85 * width
    # Bands are judged against the narrowed width: foothills still reach it.
    assert any(
        b == "foothills" for x, y, b in points if min(a := _along(x, y, SPINE), 1 - a) < 0.06
    )


def test_untapered_ranges_are_unchanged_by_default():
    a = ranges.sample(SPINE, 200, count=60, spacing=30, seed=9, map_w=1920, map_h=1080)
    b = ranges.sample(
        SPINE, 200, count=60, spacing=30, seed=9, map_w=1920, map_h=1080, tapered=False
    )
    assert a == b


def _coast_mask(sea_rows=6, w=1920, h=1080, cells=96):
    """Sea along the top (sea_rows of 20 px cells: coast at y=120), land below."""
    gh = round(cells * h / w)
    land = bytearray(cells * gh)
    for y in range(sea_rows, gh):
        land[y * cells : (y + 1) * cells] = b"\x01" * cells
    from worldmap_mcp.landread import LandMask

    return LandMask(w, h, land, cells, gh)


def test_coast_spine_runs_parallel_to_the_coast_at_the_inset():
    mask = _coast_mask()
    rough = [[200, 800], [1000, 600], [1700, 900]]  # anywhere inland, not parallel
    spine = ranges.coast_spine(mask, rough, inset=160)
    assert len(spine) >= 6
    for x, y in spine:
        assert abs((y - 120) - 160) <= 20, (x, y)  # one cell
    xs = [p[0] for p in spine]
    assert min(xs) < 300 and max(xs) > 1600  # spans the rough spine's stretch
    assert xs == sorted(xs)  # in the rough spine's order


def test_coast_spine_follows_a_bending_coast():
    # An island: a disc of land, radius 400, centred at (960, 540).
    from worldmap_mcp.landread import LandMask

    w, h, cells = 1920, 1080, 192
    gh = round(cells * h / w)
    land = bytearray(cells * gh)
    for gy in range(gh):
        for gx in range(cells):
            if math.hypot((gx + 0.5) * 10 - 960, (gy + 0.5) * 10 - 540) <= 400:
                land[gy * cells + gx] = 1
    mask = LandMask(w, h, land, cells, gh)
    rough = [[700, 300], [960, 250], [1220, 300]]  # along the north shore
    spine = ranges.coast_spine(mask, rough, inset=120)
    for x, y in spine:
        assert abs((400 - math.hypot(x - 960, y - 540)) - 120) <= 15, (x, y)


def test_coast_spine_refuses_land_too_narrow_for_the_inset():
    mask = _coast_mask(sea_rows=50)  # a strip of land 4 cells deep, sea above
    with pytest.raises(ValueError, match="no land"):
        ranges.coast_spine(mask, [[200, 1050], [1700, 1050]], inset=400)


def test_coast_spine_keeps_its_inset_from_a_lake():
    from worldmap_mcp.landread import LandMask

    gw, gh = 100, 60
    land = bytearray(b"\x01" * gw * gh)
    fresh = bytearray(gw * gh)
    for gy in range(20, 40):
        for gx in range(40, 60):
            fresh[gy * gw + gx] = 1
    mask = LandMask(1000, 600, land, gw, gh, fresh)
    spine = ranges.coast_spine(mask, [[300, 150], [500, 120], [700, 150]], inset=60)
    for x, y in spine:
        assert abs((200 - y) - 60) <= 12 or abs(x - 400) < 80 or abs(x - 600) < 80, (x, y)
