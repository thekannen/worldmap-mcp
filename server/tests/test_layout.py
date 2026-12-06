"""check_layout's geometry: rotated boxes, overlaps and the suggested moves."""

import pytest

from worldmap_mcp import layout


def label(text, x, y, w, h, rotation=0):
    return {"text": text, "x": x, "y": y, "w": w, "h": h, "rotation": rotation}


def symbol(texture, x, y, w, h, rotation=0):
    return {
        "texture": texture,
        "cx": x,
        "cy": y,
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "rotation": rotation,
    }


def test_a_label_on_a_symbol_is_reported_with_a_move_that_clears_it():
    out = layout.check(
        [label("Highmere", 500, 500, 160, 40)], [symbol("castle", 520, 510, 80, 80)], 1920, 1080
    )
    assert not out["clean"] and len(out["overlaps"]) == 1
    hit = out["overlaps"][0]
    assert hit["kind"] == "label/symbol" and hit["a"] == "Highmere" and hit["overlap_px"] > 0
    dx, dy = hit["move"]
    moved = label("Highmere", 500 + dx, 500 + dy, 160, 40)
    assert layout.check([moved], [symbol("castle", 520, 510, 80, 80)], 1920, 1080)["clean"]


def test_one_pixel_apart_is_clean():
    out = layout.check(
        [label("A", 100, 100, 100, 20)], [symbol("tree", 100, 131, 40, 40)], 1920, 1080
    )
    assert out["clean"], out


def test_rotation_matters():
    # A long thin label rotated 90 degrees no longer reaches a symbol beside it.
    straight = [label("Long River Name", 500, 500, 300, 20)]
    turned = [label("Long River Name", 500, 500, 300, 20, rotation=90)]
    beside = [symbol("hill", 600, 500, 30, 30)]
    assert not layout.check(straight, beside, 1920, 1080)["clean"]
    assert layout.check(turned, beside, 1920, 1080)["clean"]


def test_two_labels_overlapping():
    out = layout.check(
        [label("A", 100, 100, 100, 30), label("B", 150, 110, 100, 30)], [], 1920, 1080
    )
    assert [o["kind"] for o in out["overlaps"]] == ["label/label"]


def test_symbols_overlapping_each_other_are_not_reported():
    trees = [symbol("tree", 100, 100, 50, 50), symbol("tree", 110, 105, 50, 50)]
    assert layout.check([], trees, 1920, 1080)["clean"]


def test_specks_are_ignored_and_off_map_labels_listed():
    out = layout.check(
        [label("Edge", 10, 500, 100, 30)], [symbol("dot", 10, 500, 2, 2)], 1920, 1080
    )
    assert out["overlaps"] == [] and out["off_map"] == ["Edge"] and not out["clean"]


def test_the_list_is_capped_with_a_total():
    labels = [label(f"L{i}", 100, 100, 50, 20) for i in range(20)]
    out = layout.check(labels, [], 1920, 1080)
    assert out["overlaps_total"] == 190 and len(out["overlaps"]) == layout.MAX_REPORTED


@pytest.mark.parametrize("angle", [0, 30, 45, 90, 135])
def test_identical_boxes_always_overlap(angle):
    assert layout.overlap(layout.Box(0, 0, 40, 20, angle), layout.Box(0, 0, 40, 20, angle)) > 0


CASTLE = {"texture": "res://x/castle", "x": 500, "y": 400, "cx": 500, "cy": 390, "w": 60, "h": 80}


def test_beside_puts_the_label_just_past_the_symbols_box():
    x, y = layout.beside(CASTLE, 100, 20, "right", gap=6)
    assert (x, y) == (500 + 30 + 6 + 50, 390)
    x, y = layout.beside(CASTLE, 100, 20, "left", gap=6)
    assert (x, y) == (500 - 30 - 6 - 50, 390)
    x, y = layout.beside(CASTLE, 100, 20, "below", gap=6)
    assert (x, y) == (500, 390 + 40 + 6 + 10)
    x, y = layout.beside(CASTLE, 100, 20, "above", gap=6)
    assert (x, y) == (500, 390 - 40 - 6 - 10)


def test_the_right_side_comes_first():
    side, x, y, clash = layout.choose_side(CASTLE, 100, 20, [], [CASTLE], 1920, 1080)
    assert side == "right" and clash == 0


def test_a_taken_side_is_skipped():
    taken = {"text": "Other", "x": 586, "y": 390, "w": 100, "h": 20}
    side, *_ = layout.choose_side(CASTLE, 100, 20, [taken], [CASTLE], 1920, 1080)
    assert side == "left"


def test_the_map_edge_counts_as_taken():
    edge = dict(CASTLE, x=1880, cx=1880)
    side, x, *_ = layout.choose_side(edge, 100, 20, [], [edge], 1920, 1080)
    assert side == "left" and x + 50 <= 1920
