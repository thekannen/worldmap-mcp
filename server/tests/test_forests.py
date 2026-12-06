"""scatter_symbols' forest mode: a dense core, a ragged edge, clearings."""

import math

import pytest

from worldmap_mcp import forests

AREA = [[200, 200], [900, 180], [1000, 500], [700, 760], [250, 650]]


def edge_distance(x, y):
    return forests._edge_distance(x, y, AREA)


def test_trees_keep_their_spacing():
    out = forests.sample(AREA, count=200, spacing=24, seed=1)
    pts = out["points"]
    for i, (x, y) in enumerate(pts):
        for x2, y2 in pts[i + 1 :]:
            assert math.hypot(x - x2, y - y2) >= 24 * 0.999


def test_the_core_is_denser_than_the_edge():
    out = forests.sample(AREA, count=260, spacing=20, seed=2)
    inside = [p for p in out["points"] if forests._inside(p[0], p[1], AREA)]
    deepest = max(edge_distance(x, y) for x, y in inside)
    core = [p for p in inside if edge_distance(*p) > deepest * 0.5]
    rim = [p for p in inside if edge_distance(*p) < deepest * 0.2]
    # Area of each band, by sampling the polygon's bounding box.
    core_area = rim_area = 0
    for gx in range(200, 1001, 10):
        for gy in range(180, 761, 10):
            open_ground = any(math.hypot(gx - cx, gy - cy) < r for cx, cy, r in out["clearings"])
            if forests._inside(gx, gy, AREA) and not open_ground:
                d = edge_distance(gx, gy)
                core_area += d > deepest * 0.5
                rim_area += d < deepest * 0.2
    assert len(core) / core_area > 1.4 * len(rim) / rim_area, (len(core), len(rim))


def test_clearings_stay_clear():
    out = forests.sample(AREA, count=200, spacing=20, seed=3)
    assert out["clearings"]
    for cx, cy, r in out["clearings"]:
        assert all(math.hypot(x - cx, y - cy) >= r for x, y in out["points"])


def test_a_few_outliers_stand_just_outside():
    out = forests.sample(AREA, count=200, spacing=20, seed=4)
    outside = [p for p in out["points"] if not forests._inside(p[0], p[1], AREA)]
    assert 0 < len(outside) <= 0.1 * len(out["points"])
    assert all(edge_distance(x, y) <= 3 * 20 for x, y in outside)


def test_a_seed_repeats_and_count_is_a_ceiling():
    a = forests.sample(AREA, count=80, spacing=20, seed=9)
    b = forests.sample(AREA, count=80, spacing=20, seed=9)
    assert a == b and len(a["points"]) <= 80


def test_a_small_patch_still_fills():
    small = [[100, 100], [220, 110], [210, 210], [110, 200]]
    out = forests.sample(small, count=20, spacing=18, seed=5)
    assert len(out["points"]) >= 12


BIG = [[100, 100], [1700, 100], [1700, 1000], [100, 1000]]


def _cells_with_trees(points, cell):
    return {(int(x // cell), int(y // cell)) for x, y in points}


def test_clustered_trees_cover_about_the_asked_share_in_separate_clumps():
    out = forests.clustered(BIG, count=300, spacing=24, cover=0.3, seed=1)
    pts = out["points"]
    assert len(pts) >= 200
    assert all(forests._inside(x, y, BIG) for x, y in pts)
    # Open land between: about 30% of the area's 96 px cells hold trees.
    cell = 96
    total = sum(1 for gx in range(100, 1700, cell) for gy in range(100, 1000, cell))
    covered = len(_cells_with_trees(pts, cell))
    assert 0.18 * total <= covered <= 0.5 * total, (covered, total)
    assert out["patches"] >= 3


def test_clustered_trees_keep_spacing_and_a_seed_repeats():
    a = forests.clustered(BIG, count=150, spacing=30, cover=0.4, seed=7)
    b = forests.clustered(BIG, count=150, spacing=30, cover=0.4, seed=7)
    assert a == b
    pts = a["points"]
    for i, (x, y) in enumerate(pts):
        for x2, y2 in pts[i + 1 :]:
            assert math.hypot(x - x2, y - y2) >= 30 * 0.999


def test_more_cover_means_more_ground_wooded():
    cell = 96
    low = forests.clustered(BIG, count=300, spacing=24, cover=0.2, seed=3)
    high = forests.clustered(BIG, count=300, spacing=24, cover=0.6, seed=3)
    assert len(_cells_with_trees(high["points"], cell)) > 1.5 * len(
        _cells_with_trees(low["points"], cell)
    )


RIDGE = [[300, 500], [900, 420], [1500, 520]]


def _dist(x, y, line):
    best = math.inf
    for (ax, ay), (bx, by) in zip(line, line[1:], strict=False):
        dx, dy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(x - (ax + t * dx), y - (ay + t * dy)))
    return best


def test_foothill_woods_lie_in_a_band_off_the_ridge():
    out = forests.foothill_woods(RIDGE, near=150, far=260, count=160, spacing=22, seed=1)
    pts = out["points"]
    assert len(pts) >= 60
    for x, y in pts:
        assert 150 - 1e-6 <= _dist(x, y, RIDGE) <= 260 + 1e-6


def test_foothill_woods_come_in_stretches_not_a_ribbon():
    # Along each side, some stretches of the ridge carry no wood at all.
    out = forests.foothill_woods(RIDGE, near=150, far=260, count=300, spacing=20, seed=2)
    pts = out["points"]
    xs_north = sorted(x for x, y in pts if y < 470)
    xs_south = sorted(x for x, y in pts if y > 470)
    gaps = [b - a for side in (xs_north, xs_south) for a, b in zip(side, side[1:], strict=False)]
    assert max(gaps) >= 150, max(gaps)


def test_foothill_woods_keep_out_of_the_mountains():
    def mountain(x, y):
        return _dist(x, y, RIDGE) < 200

    out = forests.foothill_woods(
        RIDGE, near=150, far=260, count=120, spacing=22, seed=3, blocked=mountain
    )
    assert out["points"] and all(_dist(x, y, RIDGE) >= 200 for x, y in out["points"])


def test_clustered_keeps_its_noise_grid_bounded(monkeypatch):
    seen = []
    real = forests._value_noise

    def spy(gw, gh, *args):
        seen.append((gw, gh))
        return real(gw, gh, *args)

    monkeypatch.setattr(forests, "_value_noise", spy)
    huge = [[0, 0], [16000, 0], [16000, 16000], [0, 16000]]
    out = forests.clustered(huge, count=50, spacing=2, cover=0.4, seed=1)
    gw, gh = seen[-1]
    assert gw * gh <= forests.MAX_GRID_CELLS, (gw, gh)
    assert out["points"]
    with pytest.raises(ValueError, match="spacing"):
        forests.clustered(huge, count=5, spacing=0, cover=0.4, seed=1)
