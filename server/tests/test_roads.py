"""draw_path's route mode: roads found over the land, around mountains."""

import math

import pytest

from worldmap_mcp import roads
from worldmap_mcp.landread import LandMask

W, H, CELLS = 1000, 600, 100  # 10 px cells


def mask_from(rows):
    """ "#" land, "." sea, "~" freshwater on land (a river or a lake)."""
    gh, gw = len(rows), len(rows[0])
    land = bytearray(1 if ch in "#~" else 0 for row in rows for ch in row)
    fresh = bytearray(1 if ch == "~" else 0 for row in rows for ch in row)
    return LandMask(gw * 10, gh * 10, land, gw, gh, fresh)


def land_with_inlet():
    """All land but a sea inlet from the top edge down to y=450 at x 480-520."""
    rows = []
    for gy in range(60):
        row = ["#"] * CELLS
        if gy < 45:
            for gx in range(48, 52):
                row[gx] = "."
        rows.append("".join(row))
    return mask_from(rows)


def on_land(mask, x, y):
    return mask.is_land(int(x), int(y))


def densify(path, step=2.0):
    out = []
    for a, b in zip(path, path[1:], strict=False):
        n = max(1, int(math.dist(a, b) / step))
        out.extend((a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n))
    return out + [tuple(path[-1])]


def test_a_road_goes_round_the_sea_not_through_it():
    mask = land_with_inlet()
    path = roads.route(mask, [200, 200], [800, 200])
    assert path[0] == [200, 200] and path[-1] == [800, 200]
    assert all(on_land(mask, x, y) for x, y in densify(path))
    assert max(y for _, y in path) >= 450  # round the inlet's head


def test_a_road_takes_the_pass_through_a_range():
    mask = mask_from(["#" * CELLS] * 60)
    # A wall of mountains along x=500, with a gap at y 380-440.
    peaks = [(500.0, float(y), 25.0) for y in range(0, 600, 20) if not 360 <= y <= 460]
    path = roads.route(mask, [200, 150], [800, 150], mountains=peaks)
    crossing = [(x, y) for x, y in densify(path) if abs(x - 500) < 5]
    assert crossing and all(360 <= y <= 460 for _, y in crossing), crossing


def test_a_road_with_no_way_round_crosses_the_mountains_rather_than_fail():
    mask = mask_from(["#" * CELLS] * 60)
    peaks = [(500.0, float(y), 25.0) for y in range(0, 620, 20)]
    path = roads.route(mask, [200, 300], [800, 300], mountains=peaks)
    assert path[0] == [200, 300] and path[-1] == [800, 300]


def test_no_land_route_between_two_islands():
    rows = ["#" * 40 + "." * 20 + "#" * 40] * 60
    with pytest.raises(ValueError, match="no land route"):
        roads.route(mask_from(rows), [100, 300], [900, 300])


def test_a_routed_road_is_thinned_but_keeps_its_shape():
    mask = land_with_inlet()
    path = roads.route(mask, [200, 200], [800, 200])
    assert 3 <= len(path) <= 60
    # Thinned, it still keeps to land and still rounds the inlet's head.
    assert all(on_land(mask, x, y) for x, y in densify(path, 1.0))
    assert max(y for _, y in path) >= 450
    # No straight stretch longer than MAX_STRETCH of the width.
    longest = roads.MAX_STRETCH * mask.width
    assert all(math.dist(a, b) <= longest + 1 for a, b in zip(path, path[1:], strict=False))


def test_thinning_a_long_road_to_the_point_limit_keeps_off_the_water():
    rows = []
    for gy in range(60):
        row = ["#"] * CELLS
        for k, gx in enumerate(range(8, CELLS - 4, 8)):
            if (k % 2 == 0 and gy < 52) or (k % 2 == 1 and gy >= 8):
                row[gx] = "."
        rows.append("".join(row))
    mask = mask_from(rows)
    path = roads.route(mask, [20, 300], [980, 300])
    assert len(path) > 60
    # Every n-th point (the old way) cuts across the inlets...
    step = len(path) / 30
    nth = [path[int(i * step)] for i in range(29)] + [path[-1]]
    assert not all(on_land(mask, x, y) for x, y in densify(nth, 1.0))
    # ...route()'s own rule does not.
    thin = roads.thin(mask, path, 30)
    assert len(thin) <= 30 and thin[0] == path[0] and thin[-1] == path[-1]
    assert all(on_land(mask, x, y) for x, y in densify(thin, 1.0))
    assert roads.thin(mask, path, len(path)) == path
    with pytest.raises(ValueError, match="water"):
        roads.thin(mask, path, 5)  # too few to round every inlet


def test_a_road_goes_round_a_lake():
    rows = []
    for gy in range(60):
        row = ["#"] * CELLS
        if gy < 56:  # a lake from the top edge; land below it
            for gx in range(40, 60):
                row[gx] = "~"
        rows.append("".join(row))
    mask = mask_from(rows)
    path = roads.route(mask, [200, 50], [800, 50])
    lake = mask.lakes()
    for x, y in densify(path):
        gx, gy = min(CELLS - 1, int(x / 10)), min(59, int(y / 10))
        assert not lake[gy * CELLS + gx], (x, y)


def test_a_road_crosses_a_river_once_and_straight():
    # A river (one cell wide) is crossable, at a cost: the road crosses it
    # rather than run along it.
    rows = ["#" * 50 + "~" + "#" * 49] * 60
    mask = mask_from(rows)
    path = roads.route(mask, [200, 300], [800, 300])
    wet = [(x, y) for x, y in densify(path, 1.0) if mask.is_fresh(int(x), int(y))]
    assert wet and max(y for _, y in wet) - min(y for _, y in wet) <= 10, wet


def test_freshwater_and_trees_cost_more_than_open_land():
    rows = ["#" * 10 + "~" + "#" * 9] * 3
    mask = mask_from(rows)
    weight = roads._weights(mask, [], [(55.0, 15.0, 10.0)])
    assert weight[10 + 20] == roads.WEIGHT_FRESH  # the river, row 1
    assert weight[5 + 20] == roads.WEIGHT_TREES  # under the tree
    assert weight[18 + 20] == roads.WEIGHT_LAND
    assert roads.WEIGHT_LAND < roads.WEIGHT_TREES < roads.WEIGHT_FRESH


def test_a_leg_inside_one_cell_keeps_both_ends():
    mask = mask_from(["#" * CELLS] * 60)
    path = roads.route(mask, [201, 202], [207, 206])
    assert path[0] == [201, 202] and path[-1] == [207, 206]
    path = roads.route(mask, [201, 202], [201, 202])
    assert path[0] == [201, 202] and path[-1] == [201, 202]
