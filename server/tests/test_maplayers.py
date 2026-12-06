import pytest

from worldmap_mcp import maplayers


def reply(**overrides):
    out = {
        "map_size": {"w": 400, "h": 200},
        "mask_size": {"w": 40, "h": 20},
        "grid": {"w": 4, "h": 2},
        "water_level": 0.5,
        "land": ["2#1~1.", "1o3."],
        "ground": ["1*9638 1*0000 2*0000", "1*f00f 3*0000"],
        "tint": ["2*0000 1*0000 1*0f08", "4*0f08"],
        "ground_base": "#c0b090",
    }
    out.update(overrides)
    return out


def test_decode_land_expands_runs_and_checks_widths():
    assert maplayers.decode_land(["2#1~1.", "1o3."], 4) == ["##~.", "o..."]
    for rows in (["3#"], ["2#1x1."], ["#3."]):
        with pytest.raises(ValueError):
            maplayers.decode_land(rows, 4)


def test_decode_colours_expands_runs_and_checks_tokens():
    assert maplayers.decode_colours(["2*0000 1*9638"], 3) == [["0000", "0000", "9638"]]
    for rows in (["2*0000"], ["3*00g0"], ["x*0000 1*0000 2*0000"]):
        with pytest.raises(ValueError):
            maplayers.decode_colours(rows, 3)


def test_summarise_aligns_ground_on_land_and_tint_on_sea():
    out = maplayers.summarise(reply())
    assert out["land"] == ["##~.", "o..."]
    assert out["land_fraction"] == round(4 / 8, 3)
    assert out["river_cells"] == 1 and out["lake_cells"] == 1
    assert out["grid"] == {"w": 4, "h": 2, "cell": 100.0}
    ground = out["ground"]
    # Ground applies on land (#, ~, o): ' ' on sea, '.' unpainted.
    assert ground["rows"] == ["a.. ", "b   "]
    assert ground["palette"]["a"] == {"color": "#996633", "cells": 1, "coverage": 0.53}
    assert ground["palette"]["b"]["color"] == "#ff0000"
    assert ground["painted_fraction"] == 0.5
    assert ground["unpainted_color"] == "#c0b090"
    tint = out["sea_tint"]
    assert tint["rows"] == ["   a", " aaa"]
    assert tint["painted_fraction"] == 1.0


def test_close_colours_share_a_letter_and_the_palette_is_capped():
    tokens = [["8888", "8988", "f00f"]]
    out = maplayers.palette_grid(tokens, ["###"], "#")
    assert out["rows"] == ["aab"] and out["palette"]["a"]["cells"] == 2
    many = [[f"{r:x}{g:x}0f" for r in range(0, 16, 3) for g in range(0, 16, 3)]]
    capped = maplayers.palette_grid(many, ["#" * len(many[0])], "#")
    assert len(capped["palette"]) <= maplayers.MAX_PALETTE
    assert "." not in capped["rows"][0] and " " not in capped["rows"][0]


def test_missing_layers_are_left_out():
    out = maplayers.summarise(reply(ground=None, tint=None))
    assert "ground" not in out and "sea_tint" not in out
