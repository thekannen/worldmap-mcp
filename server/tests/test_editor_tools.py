import asyncio
from pathlib import Path

import pytest
from test_bridge_client import TOKEN, FakeBridge

from worldmap_mcp import errors, server
from worldmap_mcp.bridge_client import BridgeClient

EDITOR_TOOLS = [
    "get_status",
    "list_symbol_assets",
    "place_symbol",
    "list_symbols",
    "undo",
    "redo",
    "save_map",
    "open_map",
    "add_label",
    "list_labels",
    "get_history",
    "fill_land",
    "draw_path",
    "list_paths",
    "list_path_styles",
    "list_styles",
    "add_region",
    "list_regions",
    "set_grid",
    "set_frame",
    "set_water_color",
    "delete_items",
    "add_windrose",
    "add_box",
    "tool_input",
    "list_panels",
    "tool_options",
    "set_tool_option",
    "select_tool",
]


@pytest.fixture
def fake(monkeypatch):
    bridge = FakeBridge()
    monkeypatch.setattr(server, "bridge", BridgeClient(port=bridge.port, token=TOKEN))
    yield bridge
    bridge.close()


def test_server_lists_editor_tools():
    names = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    assert set(EDITOR_TOOLS) <= names


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (lambda: server.get_status(), {"cmd": "status"}),
        (
            lambda: server.list_symbol_assets("oak", limit=5),
            {"cmd": "list_symbol_assets", "search": "oak", "limit": 5, "offset": 0},
        ),
        (
            lambda: server.place_symbol("res://sprites/trees/a/b", 10, 20, rotation=45),
            {
                "cmd": "place_symbol",
                "mod_rules": True,
                "texture": "res://sprites/trees/a/b",
                "x": 10,
                "y": 20,
                "rotation": 45,
                "scale": 1.0,
                "mirror": False,
            },
        ),
        (lambda: server.list_symbols(), {"cmd": "list_symbols", "limit": 200, "offset": 0}),
        (
            lambda: server.list_symbols(limit=10, offset=20),
            {"cmd": "list_symbols", "limit": 10, "offset": 20},
        ),
        (
            lambda: server.add_label("Testland", 600, 300),
            {"cmd": "add_label", "text": "Testland", "x": 600, "y": 300},
        ),
        (
            lambda: server.add_label("Big", 1, 2, size=96, color="#992222"),
            {"cmd": "add_label", "text": "Big", "x": 1, "y": 2, "size": 96, "color": "#992222"},
        ),
        (lambda: server.list_labels(), {"cmd": "list_labels", "limit": 200, "offset": 0}),
        (lambda: server.get_history(), {"cmd": "history"}),
        (
            lambda: server.draw_path([[1, 2], [3, 4]], style="path_dash", width=6),
            {
                "cmd": "draw_path",
                "points": [[1, 2], [3, 4]],
                "style": "path_dash",
                "width": 6,
                "straight": False,
            },
        ),
        (lambda: server.list_paths(), {"cmd": "list_paths", "limit": 50, "offset": 0}),
        (lambda: server.list_path_styles(), {"cmd": "list_path_styles"}),
        (
            lambda: server.fill_land([[1, 2], [3, 4], [5, 6]], roughness=0),
            # It reads the newest undo record first, to see the lasso's step land.
            {"cmd": "history"},
        ),
        (
            # A natural coast keeps inside the map's bounds: it reads the size.
            lambda: server.fill_land([[1, 2], [3, 4], [5, 6]]),
            {"cmd": "status"},
        ),
        (lambda: server.undo(), {"cmd": "undo"}),
        (lambda: server.redo(), {"cmd": "redo"}),
        # Saving waits for anything still running first.
        (lambda: server.save_map(), {"cmd": "status"}),
        (
            lambda: server.open_map("C:/maps/x.wonderdraft_map"),
            {"cmd": "open_map", "path": "C:/maps/x.wonderdraft_map"},
        ),
        (lambda: server.list_styles(), {"cmd": "list_styles"}),
        (
            lambda: server.edit_paths([0, 0, 10, 10], color="#112233", width=5),
            {"cmd": "edit_paths", "rect": [0, 0, 10, 10], "color": "#112233", "width": 5},
        ),
        (
            lambda: server.set_map_style(vignette=0.3, coastline_style="Hatch Pattern"),
            {"cmd": "set_map_style", "vignette": 0.3, "coastline_style": "Hatch Pattern"},
        ),
        (
            lambda: server.edit_symbols([0, 0, 5, 5], colors=["#000000"] * 3),
            {
                "cmd": "edit_symbols",
                "rect": [0, 0, 5, 5],
                "reset_rotation": False,
                "mirror": False,
                "colors": ["#000000"] * 3,
            },
        ),
        (
            lambda: server.edit_labels([0, 0, 5, 5], curvature=0.5, generate_name="water"),
            {
                "cmd": "edit_labels",
                "rect": [0, 0, 5, 5],
                "curvature": 0.5,
                "generate_name": "water",
            },
        ),
        (
            lambda: server.set_trace_image(x=10, y=20),
            {"cmd": "set_trace_image", "clear": False, "x": 10, "y": 20},
        ),
        (
            lambda: server.edit_regions([0, 0, 5, 5], color="#112233", opacity=0.5),
            {"cmd": "edit_regions", "rect": [0, 0, 5, 5], "color": "#112233", "opacity": 0.5},
        ),
        (
            lambda: server.edit_labels([0, 0, 5, 5], move_to=[1, 2]),
            {"cmd": "edit_labels", "rect": [0, 0, 5, 5], "move_to": [1, 2]},
        ),
        (lambda: server.invert_land(), {"cmd": "invert_land"}),
        (
            lambda: server.randomize_water(mirrors=True),
            {"cmd": "randomize_water", "mirrors": True, "keep_stain": True},
        ),
        (
            lambda: server.randomize_water(keep_stain=False),
            {"cmd": "randomize_water", "keep_stain": False},
        ),
        (
            lambda: server.fill_color("#112233", tool="water"),
            {"cmd": "fill_color", "tool": "water", "color": "#112233"},
        ),
        (lambda: server.list_recent_maps(), {"cmd": "app_lists"}),
        (lambda: server.set_verbose(True), {"cmd": "set_verbose", "on": True}),
        (lambda: server.list_asset_packs(), {"cmd": "app_lists"}),
        # These read the map first (symbol count, windroses) before acting.
        (lambda: server.clone_symbols([0, 0, 5, 5], [10, 0]), {"cmd": "status"}),
        (lambda: server.merge_symbols([0, 0, 5, 5]), {"cmd": "status"}),
        # D14: moved by its own undo record, no drag (and no view framing).
        (
            lambda: server.move_windrose(1, 2, 3, 4),
            {"cmd": "move_windrose", "x": 1, "y": 2, "to_x": 3, "to_y": 4},
        ),
        (
            lambda: server.set_symbol_layers(enabled=True),
            {"cmd": "symbol_layers", "enabled": True},
        ),
        (
            lambda: server.rest_of_the_owl(close=True),
            {"cmd": "rest_of_the_owl", "close": True},
        ),
        (
            lambda: server.place_symbol("res://a", 1, 2, colors=["#000000"] * 3),
            {
                "cmd": "place_symbol",
                "mod_rules": True,
                "texture": "res://a",
                "x": 1,
                "y": 2,
                "rotation": 0,
                "scale": 1.0,
                "mirror": False,
                "colors": ["#000000"] * 3,
            },
        ),
        (
            lambda: server.add_label("A", 1, 2, font="Bilbo"),
            {"cmd": "add_label", "text": "A", "x": 1, "y": 2, "font": "Bilbo"},
        ),
        (
            lambda: server.add_region([[1, 2], [3, 4], [5, 6]], color="#aa2222", opacity=0.3),
            {
                "cmd": "add_territory",
                "points": [[1, 2], [3, 4], [5, 6]],
                "style": "border_dash",
                "color": "#aa2222",
                "opacity": 0.3,
            },
        ),
        (lambda: server.list_regions(), {"cmd": "list_territories", "limit": 50, "offset": 0}),
        (
            lambda: server.set_grid(pattern="flat_hex", size=100),
            {"cmd": "set_grid", "pattern": "flat_hex", "size": 100},
        ),
        (lambda: server.set_grid(), {"cmd": "set_grid"}),
        (
            lambda: server.set_frame(enabled=True, style="celtic_leaves"),
            {"cmd": "set_frame", "enabled": True, "style": "celtic_leaves"},
        ),
        (lambda: server.set_water_color(hue=0.1), {"cmd": "set_water", "hue": 0.1}),
        (
            lambda: server.delete_items("symbols", [0, 0, 10, 10], texture="res://a"),
            {
                "cmd": "delete_items",
                "kind": "symbols",
                "rect": [0, 0, 10, 10],
                "texture": "res://a",
            },
        ),
        (
            lambda: server.tool_input("measure", [{"action": "click", "x": 1, "y": 2}]),
            {
                "cmd": "tool_input",
                "tool": "measure",
                "steps": [{"action": "click", "x": 1, "y": 2}],
                "keep_tool": False,
            },
        ),
        (lambda: server.list_panels(), {"cmd": "list_panels"}),
        (lambda: server.tool_options("Grid_Panel"), {"cmd": "tool_options", "panel": "Grid_Panel"}),
        (
            lambda: server.set_tool_option("Grid_Panel", "Pattern_OptionButton", "Square"),
            {
                "cmd": "set_tool_option",
                "panel": "Grid_Panel",
                "control": "Pattern_OptionButton",
                "value": "Square",
            },
        ),
        # D5, D14: windroses and boxes are made by the tools' own methods,
        # so nothing frames the view first.
        (lambda: server.add_windrose(10, 20), {"cmd": "add_windrose", "x": 10, "y": 20}),
        (
            lambda: server.add_windrose(10, 20, opacity=0.2),
            {"cmd": "add_windrose", "x": 10, "y": 20, "opacity": 0.2},
        ),
        (
            lambda: server.add_box([1, 2, 30, 40], style="fancy_paper"),
            {"cmd": "add_box", "rect": [1.0, 2.0, 30.0, 40.0], "style": "fancy_paper"},
        ),
    ],
)
def test_editor_tools_forward_params(fake, call, expected):
    with pytest.raises(errors.BridgeCommandError):
        call()
    assert fake.received == [expected]


def test_edit_land_always_puts_the_tool_back(fake):
    with pytest.raises(errors.BridgeCommandError):
        server.edit_land([[0, 0], [5, 0], [5, 5]], "copy", [1, 1], scale=2, rotation=30)
    assert fake.received == [
        {"cmd": "lasso_land", "action": "select", "points": [[0, 0], [5, 0], [5, 5]]},
        {"cmd": "lasso_land", "action": "done"},
    ]


@pytest.mark.parametrize(
    "call",
    [
        lambda: server.edit_land([[0, 0], [5, 0], [5, 5]], "mirror", scale=2),
        lambda: server.edit_land([[0, 0], [5, 0], [5, 5]], "copy", [1, 1], scale=50),
        lambda: server.edit_land([[0, 0], [5, 0], [5, 5]], "copy", [1, 1], scale=[1, 2, 3]),
        lambda: server.edit_land([[0, 0], [5, 0], [5, 5]], "move", [1, 1], rotation=400),
        # Scaled to 0.25 x 0.25 pixels: refused before anything is cut.
        lambda: server.edit_land([[0, 0], [5, 0], [5, 5]], "move", [1, 1], scale=0.05),
        lambda: server.clone_symbols([0, 0, 5], [1, 1]),
        lambda: server.merge_symbols([0, 0]),
        # Exactly one of area and spine.
        lambda: server.scatter_symbols(textures=["res://a"]),
        lambda: server.scatter_symbols(
            [[0, 0], [9, 0], [9, 9]], textures=["res://a"], spine=[[0, 0], [5, 5]]
        ),
        # A forest is an area; a spine is a range.
        # forest on a spine is now foothill woods (E7); cover is an area layout.
        lambda: server.scatter_symbols(textures=["res://a"], spine=[[0, 0], [5, 5]], cover=0.3),
    ],
)
def test_new_tools_check_before_sending(fake, call):
    with pytest.raises(errors.ValidationError):
        call()
    assert fake.received == []


def test_add_box_needs_four_numbers(fake):
    with pytest.raises(errors.ValidationError):
        server.add_box([1, 2, 3])
    assert fake.received == []


def test_every_tool_has_a_description():
    tools = asyncio.run(server.mcp.list_tools())
    assert [t.name for t in tools if not (t.description or "").strip()] == []


def test_range_foothills_are_sized_against_the_mountains(monkeypatch):
    assets = [
        {"texture": f"res://sprites/mountains/peaks/m{i}", "set": "peaks", "size": [80, 40]}
        for i in range(3)
    ] + [
        {"texture": f"res://sprites/mountains/hills/h{i}", "set": "hills", "size": [40, 15]}
        for i in range(3)
    ]

    def probe(cmd, **kw):
        if cmd == "list_symbol_assets":
            search = kw.get("search") or ""
            found = [a for a in assets if search in a["set"]] if search else []
            return {"assets": found, "truncated": not search}
        if cmd == "status":
            return {"map_size": {"w": 1920, "h": 1080}}
        if cmd == "list_symbols":
            return {"symbols": [], "truncated": False}
        raise AssertionError(cmd)

    placed = []
    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(
        server, "place_symbols", lambda s, **_: placed.extend(s) or {"placed": len(s)}
    )
    server.scatter_symbols(
        spine=[[400, 500], [1400, 500]],
        width=200,
        set="peaks",
        foothills="hills",
        count=60,
        spacing=20,
        scale=0.5,
        seed=1,
        taper=False,  # sizing only; tapering is its own test
    )
    hills = [s["scale"] for s in placed if "/hills/" in s["texture"]]
    assert hills
    # Twice as wide a mountain: hills at the foothill band's 0.6 of it, so
    # 0.5 x 0.6 x 2 = 0.6 (inside Wonderdraft's 0.1-1 scale limits).
    assert all(0.6 * 0.9 - 1e-6 <= h <= 0.6 * 1.1 + 1e-6 for h in hills), hills


def test_label_symbol_puts_the_name_beside_its_symbol(monkeypatch):
    castle = {
        "texture": "res://s/castle",
        "type": "symbol",
        "x": 500,
        "y": 400,
        "cx": 500,
        "cy": 390,
        "w": 60,
        "h": 80,
        "rotation": 0,
    }
    tree = {
        "texture": "res://t/oak",
        "type": "tree",
        "x": 900,
        "y": 900,
        "cx": 900,
        "cy": 900,
        "w": 20,
        "h": 20,
    }
    labels = []
    moves = []

    def add_label(text, x, y, **style):
        labels.append({"text": text, "x": x, "y": y, "w": 120, "h": 24, "size": style.get("size")})
        return {"text": text, "x": x, "y": y}

    def edit_labels(rect, text=None, move_to=None, **_):
        moves.append((rect, text, move_to))
        return {"edited": 1}

    monkeypatch.setattr(server, "_all_symbols", lambda: [castle, tree])
    monkeypatch.setattr(server, "_all_labels", lambda: list(labels))
    monkeypatch.setattr(server, "add_label", add_label)
    monkeypatch.setattr(server, "edit_labels", edit_labels)
    monkeypatch.setattr(server, "_probe", lambda cmd, **kw: {"map_size": {"w": 1920, "h": 1080}})
    out = server.label_symbol("Aldmouth", 505, 395, size=26)
    assert out["side"] == "right" and out["symbol"] == "castle"
    # Just right of the castle's box (500 + 30), a 6 px gap, half the label.
    assert out["x"] == 500 + 30 + 6 + 60 and out["y"] == 390
    assert moves and moves[0][1] == "Aldmouth" and moves[0][2] == [out["x"], out["y"]]


def test_label_symbol_refuses_a_point_with_no_symbol(monkeypatch):
    monkeypatch.setattr(server, "_all_symbols", lambda: [])
    with pytest.raises(errors.ValidationError, match="no symbol"):
        server.label_symbol("Nowhere", 10, 10)


def _tree_probe(placed):
    trees = [
        {
            "texture": f"res://sprites/trees/_hd_oak/tree_oak_0{i}",
            "set": "_hd_oak",
            "size": [300, 300],
        }
        for i in range(3)
    ]

    def probe(cmd, **kw):
        if cmd == "list_symbol_assets":
            search = kw.get("search") or ""
            return {"assets": [a for a in trees if search and search in a["set"]]}
        if cmd == "status":
            return {"map_size": {"w": 1920, "h": 1080}}
        if cmd == "list_symbols":
            return {"symbols": [], "truncated": False}
        raise AssertionError(cmd)

    return probe


def test_symbol_width_sets_the_scale_from_the_textures(monkeypatch):
    placed = []
    monkeypatch.setattr(server, "_probe", _tree_probe(placed))
    monkeypatch.setattr(
        server, "place_symbols", lambda s, **_: placed.extend(s) or {"placed": len(s)}
    )
    server.scatter_symbols(
        area=[[100, 100], [700, 100], [700, 500], [100, 500]],
        set="_hd_oak",
        count=40,
        spacing=20,
        symbol_width=30,
        seed=1,
    )
    scales = [s["scale"] for s in placed]
    assert scales and all(0.1 * 0.85 - 1e-6 <= sc <= 0.1 * 1.15 + 1e-6 for sc in scales), scales


def test_a_forest_keeps_its_trees_from_merging(monkeypatch):
    placed = []
    monkeypatch.setattr(server, "_probe", _tree_probe(placed))
    monkeypatch.setattr(
        server, "place_symbols", lambda s, **_: placed.extend(s) or {"placed": len(s)}
    )
    out = server.scatter_symbols(
        area=[[100, 100], [900, 100], [900, 600], [100, 600]],
        set="_hd_oak",
        count=60,
        spacing=5,
        symbol_width=40,
        forest=True,
        seed=2,
    )
    assert "spacing" in out.get("note", ""), out
    xs = [(s["x"], s["y"]) for s in placed]
    import math as _m

    nearest = min(_m.dist(a, b) for i, a in enumerate(xs) for b in xs[i + 1 :])
    assert nearest >= 0.5 * 40 - 1e-6, nearest


def test_read_land_reads_the_mask_in_place_and_exports_nothing(monkeypatch):
    asked = []

    def probe(cmd, **kw):
        asked.append(cmd)
        if cmd == "status":
            return {"busy": False}
        if cmd == "land_grid":
            return {
                "map_size": {"w": 400, "h": 200},
                "grid": {"w": 4, "h": 2},
                "rows": ["1.2#1.", "4."],
                "water_level": 0.45,
            }
        if cmd == "list_symbols":
            return {"symbols": [{"type": "mountain", "x": 150, "y": 50}], "truncated": False}
        raise AssertionError(cmd)

    monkeypatch.setattr(server, "_probe", probe)
    out = server.read_land(columns=16)
    assert "export_map" not in asked and "land_grid" in asked
    assert out["map_size"] == {"w": 400, "h": 200}
    assert out["land_fraction"] == 0.25
    assert len(out["landmasses"]) == 1 and out["landmasses"][0]["bbox"][0] == 100


def test_save_map_reports_a_save_wonderdraft_could_not_write(monkeypatch):
    # A8: Wonderdraft marks the map saved before writing it; status.last_save
    # says how the write went.
    calls = iter(
        [
            {"busy": False},
            {"path": "C:/maps/x.wonderdraft_map", "modified": False, "saving": True},
            {"busy": "saving"},
            {"busy": False},
            {"busy": False, "last_save": {"path": "C:/maps/x.wonderdraft_map", "ok": False}},
        ]
    )
    monkeypatch.setattr(server, "_probe", lambda cmd, **kw: next(calls))
    monkeypatch.setattr(server, "GENERATE_POLL_SECONDS", 0)
    with pytest.raises(errors.BridgeCommandError, match="could not write"):
        server.save_map()


class _LassoProbe:
    """The bridge's lasso_land, as edit_land sees it: actions in order."""

    def __init__(self, mirror_holds: bool = False):
        self.actions: list[tuple[str, dict]] = []
        self.mirror_holds = mirror_holds

    def __call__(self, cmd, **params):
        assert cmd == "lasso_land"
        action = params.pop("action")
        self.actions.append((action, params))
        lasso = {
            "is_capturing": False,
            "holding": False,
            "rect": {"x": 0, "y": 0, "w": 50, "h": 40},
        }
        if action in ("lift", "paste", "scale", "rotate", "move"):
            lasso["holding"] = True
        if action == "mirror":
            lasso["holding"] = self.mirror_holds
        if action == "rotate":
            lasso["angle"] = 30.0
        return {"lasso": lasso}


@pytest.mark.parametrize(
    ("action", "offset", "expected"),
    [
        ("move", [10, 0], ["select", "lift", "scale", "rotate", "move", "confirm", "done"]),
        (
            "copy",
            [10, 0],
            ["select", "copy", "paste", "scale", "rotate", "move", "confirm", "done"],
        ),
        ("mirror", None, ["select", "mirror", "done"]),
    ],
)
def test_edit_land_lifts_moves_and_puts_down(monkeypatch, action, offset, expected):
    lasso = _LassoProbe()
    monkeypatch.setattr(server, "_probe", lasso)
    kwargs = {} if action == "mirror" else {"scale": 2, "rotation": 30}
    out = server.edit_land([[0, 0], [50, 0], [50, 40]], action, offset, **kwargs)
    done = [a for a, _ in lasso.actions if a != "state"]
    assert done == expected
    if action != "mirror":
        assert dict(lasso.actions)["scale"] == {"size": [100.0, 80.0]}
        assert out["angle"] == 30.0


def test_edit_land_mirror_confirms_a_piece_still_held(monkeypatch):
    # Should a mirror leave the flipped piece floating, it is put down.
    lasso = _LassoProbe(mirror_holds=True)
    monkeypatch.setattr(server, "_probe", lasso)
    server.edit_land([[0, 0], [50, 0], [50, 40]], "mirror")
    assert [a for a, _ in lasso.actions if a != "state"] == ["select", "mirror", "confirm", "done"]


def test_edit_land_puts_lifted_land_back_on_a_refusal(monkeypatch):
    lasso = _LassoProbe()

    def probe(cmd, **params):
        if params.get("action") == "rotate":
            raise errors.BridgeCommandError("degrees must be a number")
        return lasso(cmd, **params)

    monkeypatch.setattr(server, "_probe", probe)
    with pytest.raises(errors.BridgeCommandError, match="Nothing was moved"):
        server.edit_land([[0, 0], [50, 0], [50, 40]], "move", [10, 0], rotation=30)
    assert [a for a, _ in lasso.actions] == ["select", "lift", "cancel", "done"]


def test_brush_stroke_paints_by_method_without_framing(monkeypatch):
    asked = []

    def probe(cmd, **params):
        asked.append(cmd)
        return {"tool": "land", "points": 2, "done": True, "recorded": True}

    monkeypatch.setattr(server, "_probe", probe)
    out = server.brush_stroke("land", [[10, 10], [90, 10]], size=40)
    assert asked == ["brush_stroke"]
    assert out == {"tool": "land", "points": 2, "done": True}


def test_brush_stroke_says_why_no_step_was_recorded(monkeypatch):
    def probe(cmd, **params):
        return {
            "tool": "land",
            "points": 1,
            "done": True,
            "recorded": False,
            "reason": "Wonderdraft's undo limit is 0 (Preferences)",
        }

    monkeypatch.setattr(server, "_probe", probe)
    with pytest.raises(errors.BridgeCommandError, match="undo limit is 0"):
        server.brush_stroke("land", [[10, 10]])


def test_sharpen_is_a_map_style(fake):
    # D8: Sharpen Fonts restyles every label on the map (and is saved with
    # the map), so it is a map style, not a per-label one.
    import inspect

    assert "sharpen" not in inspect.signature(server.add_label).parameters
    assert "sharpen" not in inspect.signature(server.edit_labels).parameters
    with pytest.raises(errors.BridgeCommandError):
        server.set_map_style(sharpen_labels=True)
    assert fake.received == [{"cmd": "set_map_style", "sharpen_labels": True}]


def _land_grid_reply(rows, w=400, h=200, level=0.5):
    return {
        "map_size": {"w": w, "h": h},
        "grid": {"w": len(rows[0]) if rows else 0, "h": len(rows)},
        "rows": [f"{len(r)}{r[0]}" if len(set(r)) == 1 else _rle(r) for r in rows],
        "water_level": level,
    }


def _rle(row):
    out, last, run = "", "", 0
    for ch in row:
        if ch == last:
            run += 1
        else:
            if run:
                out += f"{run}{last}"
            last, run = ch, 1
    return out + f"{run}{last}"


def test_roughen_coast_stamps_the_coast_both_ways_in_one_stroke(monkeypatch):
    asked = []

    def probe(cmd, **params):
        asked.append((cmd, params))
        if cmd == "status":
            return {"map_size": {"w": 400, "h": 200}, "busy": False}
        if cmd == "land_grid":
            return _land_grid_reply(["####....", "####....", "........", "........"])
        return {"recorded": True, "events": 2 * len(params["points"])}

    monkeypatch.setattr(server, "_probe", probe)
    out = server.roughen_coast(roughness=0.3, size=96, direction="both")
    stroke = [p for c, p in asked if c == "brush_stroke"]
    assert len(stroke) == 1, "one stroke: one undo step"
    sent = stroke[0]
    assert sent["tool"] == "raise" and sent["both"] is True and sent["stamps"] is True
    assert sent["roughness"] == 0.3 and sent["size"] == 96
    # Coast cells of a 4x2 block of 50 px cells, not the map's edge.
    assert sent["points"] == [[175, 25], [25, 75], [75, 75], [125, 75], [175, 75]]
    assert out["stamps"] == 5 and out["undo_steps"] == 1
    grid_ask = [p for c, p in asked if c == "land_grid"][0]
    assert grid_ask["cells"] == 16  # about a third of the brush: 400 / 32 -> floor 16


def test_roughen_coast_directions_and_refusals(monkeypatch):
    sent = {}

    def probe(cmd, **params):
        if cmd == "status":
            return {"map_size": {"w": 400, "h": 200}, "busy": False}
        if cmd == "land_grid":
            return _land_grid_reply(["##..", "...."])
        sent.update(params)
        return {"recorded": True}

    monkeypatch.setattr(server, "_probe", probe)
    server.roughen_coast(direction="in")
    assert sent["tool"] == "lower" and sent["both"] is False
    server.roughen_coast(direction="out")
    assert sent["tool"] == "raise" and sent["both"] is False
    for kwargs, needle in (
        ({"roughness": 3}, "roughness"),
        ({"size": 200}, "size"),
        ({"direction": "sideways"}, "direction"),
        ({"rect": [0, 0, 0, 10]}, "rect"),
    ):
        with pytest.raises(errors.ValidationError, match=needle):
            server.roughen_coast(**kwargs)
    with pytest.raises(errors.ValidationError, match="no coast"):
        server.roughen_coast(rect=[300, 150, 10, 10])


def test_add_lake_sends_the_lake_brush_with_its_shape(monkeypatch):
    sent = {}

    def probe(cmd, **params):
        sent.update(cmd=cmd, **params)
        return {"recorded": True, "size": 200}

    monkeypatch.setattr(server, "_probe", probe)
    out = server.add_lake([[100.4, 200]], size=200, roughness=0.2, detail=3, seed=9)
    assert sent == {
        "cmd": "brush_stroke",
        "tool": "lake",
        "points": [[100.4, 200.0]],
        "size": 200,
        "roughness": 0.2,
        "detail": 3,
        "seed": 9,
    }
    assert out["lakes"] == 1 and out["seed"] == 9
    with pytest.raises(errors.ValidationError):
        server.add_lake([])


def test_import_land_from_a_sketch_writes_a_layer_and_removes_it(monkeypatch, tmp_path):
    from worldmap_mcp import captures

    monkeypatch.setattr(captures, "capture_dir", lambda: tmp_path)
    seen = {}

    def probe(cmd, **params):
        if cmd == "status":
            return {"map_size": {"w": 1000, "h": 500}, "busy": False}
        if cmd == "land_grid":
            return _land_grid_reply(["..##..", "..##.."], w=1000, h=500, level=0.45)
        if cmd == "import_land":
            path = tmp_path / params["name"]
            seen["png"] = path.read_bytes()
            seen["name"] = params["name"]
            return {"recorded": True, "water_level": 0.45}
        raise AssertionError(cmd)

    monkeypatch.setattr(server, "_probe", probe)
    square = [[[300, 100], [700, 100], [700, 400], [300, 400]]]
    out = server.import_land(outlines=square, seed=5)
    assert seen["png"].startswith(b"\x89PNG")
    assert not (tmp_path / seen["name"]).exists(), "the layer file is removed"
    assert out["source"] == "sketch" and out["seed"] == 5 and out["land_fraction"] == 0.333


def test_import_land_from_a_path_and_refusals(monkeypatch):
    sent = []

    def probe(cmd, **params):
        sent.append((cmd, params))
        if cmd == "status":
            return {"map_size": {"w": 400, "h": 200}, "busy": False}
        if cmd == "land_grid":
            return _land_grid_reply(["##..", "...."])
        return {"recorded": True, "water_level": 0.5}

    monkeypatch.setattr(server, "_probe", probe)
    server.import_land(path="C:/maps/height.png")
    assert ("import_land", {"path": "C:/maps/height.png"}) in sent
    for kwargs in ({}, {"path": "C:/a.png", "outlines": [[[0, 0], [1, 0], [0, 1]]]}):
        with pytest.raises(errors.ValidationError, match="not both"):
            server.import_land(**kwargs)
    with pytest.raises(errors.ValidationError, match="3 points"):
        server.import_land(outlines=[[[0, 0], [1, 1]]])
    with pytest.raises(errors.ValidationError, match="roughness"):
        server.import_land(path="C:/a.png", roughness=2)


def test_shade_shallows_blends_a_band_over_the_tint(monkeypatch, tmp_path):
    from worldmap_mcp import captures

    monkeypatch.setattr(captures, "capture_dir", lambda: tmp_path)
    sent = {}

    def probe(cmd, **params):
        if cmd == "status":
            return {"map_size": {"w": 640, "h": 640}, "busy": False}
        if cmd == "land_grid":
            sent["cells"] = params["cells"]
            return _land_grid_reply(["##......"] * 8, w=640, h=640)
        if cmd == "tint_water":
            sent["png"] = (tmp_path / params["name"]).read_bytes()
            return {"recorded": True}
        raise AssertionError(cmd)

    monkeypatch.setattr(server, "_probe", probe)
    out = server.shade_shallows(color="#aabbcc", width=120, strength=0.6)
    assert sent["png"].startswith(b"\x89PNG") and sent["cells"] == 64
    assert out["undo_steps"] == 1 and out["grid"] == [8, 8]
    assert list(tmp_path.iterdir()) == []
    for kwargs, needle in (
        ({"color": "blue"}, "color"),
        ({"width": 5}, "width"),
        ({"strength": 0}, "strength"),
    ):
        with pytest.raises(errors.ValidationError, match=needle):
            server.shade_shallows(**kwargs)


def test_set_sea_level_reports_the_land_before_and_after(monkeypatch):
    levels = iter([["##..", "...."], ["###.", "##.."]])

    def probe(cmd, **params):
        if cmd == "status":
            return {"map_size": {"w": 400, "h": 200}, "busy": False}
        if cmd == "land_grid":
            return _land_grid_reply(next(levels))
        assert params == {"level": 0.42}
        return {"water_level": 0.42, "previous": 0.5, "recorded": True}

    monkeypatch.setattr(server, "_probe", probe)
    out = server.set_sea_level(0.42)
    assert out == {
        "water_level": 0.42,
        "previous": 0.5,
        "land_fraction": 0.625,
        "land_fraction_before": 0.25,
    }
    with pytest.raises(errors.ValidationError):
        server.set_sea_level(1.5)


def test_read_map_layers_asks_for_the_long_side(monkeypatch):
    asked = {}

    def probe(cmd, **params):
        if cmd == "status":
            return {"map_size": {"w": 500, "h": 1000}, "busy": False}
        asked.update(params)
        return {
            "map_size": {"w": 500, "h": 1000},
            "grid": {"w": 2, "h": 4},
            "water_level": 0.5,
            "land": ["2#", "2#", "2.", "2."],
            "ground": None,
            "tint": None,
        }

    monkeypatch.setattr(server, "_probe", probe)
    out = server.read_map_layers(columns=20)
    assert asked == {"cells": 40}  # portrait: the long side is twice the columns
    assert out["land"] == ["##", "##", "..", ".."]
    with pytest.raises(errors.ValidationError):
        server.read_map_layers(columns=200)


def test_generate_land_passes_octaves_and_persistence(monkeypatch):
    sent = {}

    def probe(cmd, **params):
        if cmd == "generate_land":
            sent.update(params)
            return {"pattern": "Continent", "seed": 3}
        return {"busy": False}

    monkeypatch.setattr(server, "_probe", probe)
    server.generate_land(octaves=9, persistence=0.65, seed=3)
    assert sent == {"pattern": "Continent", "seed": 3, "octaves": 9, "persistence": 0.65}


def _owl_probe(assets, grid_rows=None, symbols=(), size=(1920, 1080)):
    asked = []

    def probe(cmd, **kw):
        asked.append((cmd, kw))
        if cmd == "list_symbol_assets":
            search = kw.get("search") or ""
            return {"assets": [a for a in assets if search and search in a["set"]]}
        if cmd == "status":
            return {"map_size": {"w": size[0], "h": size[1]}, "busy": False}
        if cmd == "list_symbols":
            return {"symbols": list(symbols), "truncated": False}
        if cmd == "land_grid":
            return _land_grid_reply(grid_rows, w=size[0], h=size[1])
        if cmd == "draw_path":
            return {"drawn": True, "points": len(kw["points"])}
        raise AssertionError(cmd)

    return probe, asked


PEAKS = [
    {"texture": f"res://sprites/mountains/peaks/m{i}", "set": "peaks", "size": [80, 40]}
    for i in range(3)
]
PINES = [
    {"texture": f"res://sprites/trees/pines/p{i}", "set": "pines", "size": [30, 30]}
    for i in range(3)
]


def test_a_range_tapers_to_smaller_peaks_at_its_ends(monkeypatch):
    placed = []
    probe, _ = _owl_probe(PEAKS)
    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(
        server, "place_symbols", lambda s, **_: placed.extend(s) or {"placed": len(s)}
    )
    server.scatter_symbols(
        spine=[[300, 500], [1600, 500]],
        width=150,
        set="peaks",
        count=120,
        spacing=20,
        scale=0.8,
        seed=4,
    )
    ends = [s["scale"] for s in placed if s["x"] < 400 or s["x"] > 1500]
    middle = [s["scale"] for s in placed if 850 < s["x"] < 1050 and abs(s["y"] - 500) < 30]
    assert ends and middle
    assert sum(ends) / len(ends) < 0.8 * sum(middle) / len(middle), (ends, middle)


def test_a_range_can_follow_the_coast_inland(monkeypatch):
    # Sea in the top 6 rows of 20 px cells (coast at y = 120), land below.
    rows = ["." * 96] * 6 + ["#" * 96] * 48
    placed = []
    probe, asked = _owl_probe(PEAKS, grid_rows=rows)
    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(
        server, "place_symbols", lambda s, **_: placed.extend(s) or {"placed": len(s)}
    )
    out = server.scatter_symbols(
        spine=[[300, 700], [1600, 500]],
        width=60,
        set="peaks",
        count=60,
        spacing=20,
        scale=0.5,
        seed=1,
        coast_inset=160,
    )
    assert all(abs(y - 280) <= 25 for _, y in out["spine"]), out["spine"]
    assert any(c == "land_grid" for c, _ in asked)
    assert placed and all(y > 120 for y in (s["y"] for s in placed))


def test_coast_inset_needs_a_spine_and_a_sane_distance(monkeypatch):
    probe, _ = _owl_probe(PEAKS, grid_rows=["#" * 8] * 4)
    monkeypatch.setattr(server, "_probe", probe)
    with pytest.raises(errors.ValidationError, match="coast_inset"):
        server.scatter_symbols(area=[[0, 0], [9, 0], [9, 9]], set="peaks", coast_inset=150)
    with pytest.raises(errors.ValidationError, match="coast_inset"):
        server.scatter_symbols(spine=[[0, 0], [99, 0]], set="peaks", coast_inset=5)


def test_forest_on_a_spine_lines_the_range_with_woods(monkeypatch):
    placed = []
    probe, _ = _owl_probe(PINES, grid_rows=["#" * 96] * 54)
    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(
        server, "place_symbols", lambda s, **_: placed.extend(s) or {"placed": len(s)}
    )
    out = server.scatter_symbols(
        spine=[[300, 500], [1600, 500]],
        width=150,
        set="pines",
        forest=True,
        count=80,
        spacing=20,
        seed=2,
    )
    assert out["placed"] > 20
    assert all(
        0.8 * 150 - 1 <= abs(s["y"] - 500) <= 1.6 * 150 + 1 for s in placed if 300 < s["x"] < 1600
    )


def test_cover_scatters_in_clumps_and_excludes_forest(monkeypatch):
    placed = []
    probe, _ = _owl_probe(PINES)
    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(
        server, "place_symbols", lambda s, **_: placed.extend(s) or {"placed": len(s)}
    )
    area = [[100, 100], [1700, 100], [1700, 1000], [100, 1000]]
    out = server.scatter_symbols(area=area, set="pines", count=200, spacing=24, cover=0.3, seed=3)
    assert out["placed"] > 100 and out["patches"] >= 2
    cells = {(int(s["x"] // 96), int(s["y"] // 96)) for s in placed}
    assert len(cells) < 0.55 * (1600 // 96) * (900 // 96)
    with pytest.raises(errors.ValidationError, match="cover"):
        server.scatter_symbols(area=area, set="pines", cover=0.3, forest=True)
    with pytest.raises(errors.ValidationError, match="cover"):
        server.scatter_symbols(area=area, set="pines", cover=1.5)


def test_draw_path_route_goes_round_the_sea_and_the_mountains(monkeypatch):
    # 48 x 27 cells of 40 px; a sea inlet down the middle to row 20.
    rows = []
    for gy in range(27):
        row = ["#"] * 48
        if gy < 20:
            row[23] = row[24] = "."
        rows.append("".join(row))
    probe, asked = _owl_probe([], grid_rows=rows)
    monkeypatch.setattr(server, "_probe", probe)
    out = server.draw_path([[400, 200], [1500, 200]], width=3, route=True)
    sent = [kw for c, kw in asked if c == "draw_path"][0]
    pts = sent["points"]
    assert pts[0] == [400, 200] and pts[-1] == [1500, 200]
    assert max(y for _, y in pts) >= 800  # round the inlet's head
    assert out["routed"] is True


def test_draw_path_route_refuses_when_water_divides(monkeypatch):
    rows = ["#" * 20 + "." * 8 + "#" * 20] * 27
    probe, _ = _owl_probe([], grid_rows=rows)
    monkeypatch.setattr(server, "_probe", probe)
    with pytest.raises(errors.ValidationError, match="no land route"):
        server.draw_path([[200, 500], [1700, 500]], route=True)


def test_foothill_woods_and_a_coastal_range_stay_on_land(monkeypatch):
    rows = ["." * 96] * 9 + ["#" * 96] * 45
    placed = []
    probe, _ = _owl_probe(PINES + PEAKS, grid_rows=rows)
    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(
        server, "place_symbols", lambda s, **_: placed.extend(s) or {"placed": len(s)}
    )
    server.scatter_symbols(
        spine=[[300, 250], [1600, 250]],
        width=60,
        set="pines",
        forest=True,
        count=150,
        spacing=15,
        seed=5,
    )
    assert placed and all(s["y"] >= 180 for s in placed), [s["y"] for s in placed if s["y"] < 180]
    placed.clear()
    server.scatter_symbols(
        spine=[[300, 400], [1600, 400]],
        width=120,
        set="peaks",
        count=120,
        spacing=15,
        scale=0.5,
        seed=6,
        coast_inset=100,
    )
    assert placed and all(s["y"] >= 180 for s in placed), [s["y"] for s in placed if s["y"] < 180]


def test_woods_judge_the_land_where_the_tree_is_drawn(monkeypatch):
    tall = [dict(p, offset=[0, -40]) for p in PINES]
    rows = ["." * 96] * 9 + ["#" * 96] * 45  # sea above y = 180
    placed = []
    probe, _ = _owl_probe(tall, grid_rows=rows)
    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(
        server, "place_symbols", lambda s, **_: placed.extend(s) or {"placed": len(s)}
    )
    server.scatter_symbols(
        spine=[[300, 250], [1600, 250]],
        width=60,
        set="pines",
        forest=True,
        count=150,
        spacing=15,
        scale=1.0,
        seed=5,
    )
    assert placed and all(s["y"] - 40 * s["scale"] / 1.15 >= 180 for s in placed)


def test_symbol_spots_keep_out_of_lakes():
    from worldmap_mcp.landread import LandMask

    gw, gh = 20, 10
    land = bytearray(b"\x01" * gw * gh)
    fresh = bytearray(gw * gh)
    for gy in range(2, 8):
        for gx in range(2, 8):
            fresh[gy * gw + gx] = 1  # a lake
        fresh[gy * gw + 15] = 1  # a river
    mask = LandMask(200, 100, land, gw, gh, fresh)
    blocked = server._on_land(None, mask)
    assert blocked(50, 50)  # in the lake
    assert not blocked(155, 50)  # on the river
    assert not blocked(115, 50)  # dry land


def test_read_map_layers_gives_a_tall_map_the_columns_asked(monkeypatch):
    asked = {}

    def probe(cmd, **params):
        if cmd == "status":
            return {"map_size": {"w": 1000, "h": 3000}, "busy": False}
        asked.update(params)
        return {
            "map_size": {"w": 1000, "h": 3000},
            "grid": {"w": 2, "h": 4},
            "water_level": 0.5,
            "land": ["2#", "2#", "2.", "2."],
            "ground": None,
            "tint": None,
        }

    monkeypatch.setattr(server, "_probe", probe)
    server.read_map_layers(columns=120)
    assert asked == {"cells": 360}


def test_clone_symbols_reads_the_bridges_one_request_reply(monkeypatch):
    # The bridge clones and records the step in one request ({"cloned", "steps"});
    # the server used to wait for the queued version's "cloning" (Linux UAT).
    counts = iter([10, 12])
    asked = []

    def probe(cmd, **kw):
        asked.append(cmd)
        if cmd == "status":
            return {"symbols": next(counts)}
        if cmd == "symbol_group":
            assert kw == {"action": "clone", "rect": [0.0, 0.0, 5.0, 5.0], "offset": [10.0, 0.0]}
            return {"cloned": 2, "steps": 1}
        raise AssertionError(cmd)

    monkeypatch.setattr(server, "_probe", probe)
    assert server.clone_symbols([0, 0, 5, 5], [10, 0]) == {"cloned": 2, "offset": [10.0, 0.0]}
    assert asked == ["status", "symbol_group", "status"]


def test_clone_symbols_refuses_copies_without_an_undo_step(monkeypatch):
    counts = iter([10, 11])
    monkeypatch.setattr(
        server,
        "_probe",
        lambda cmd, **kw: (
            {"symbols": next(counts)} if cmd == "status" else {"cloned": 1, "steps": 0}
        ),
    )
    with pytest.raises(server.BridgeCommandError, match="no undo step"):
        server.clone_symbols([0, 0, 5, 5], [10, 0])


def test_open_map_waits_for_the_map_to_load(monkeypatch):
    calls = []
    statuses = iter(
        [
            {"map_open": True, "busy": "loading the map"},
            {"map_open": False, "busy": "loading the map"},
            {"map_open": True, "busy": False},
        ]
    )

    def probe(cmd, **params):
        calls.append(cmd)
        if cmd == "open_map":
            return {"path": params["path"], "loading": False}
        return next(statuses)

    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(server, "GENERATE_POLL_SECONDS", 0)
    out = server.open_map("C:/maps/x.wonderdraft_map")
    assert out == {"path": "C:/maps/x.wonderdraft_map", "loading": False}
    assert calls == ["open_map", "status", "status", "status"]


def _check_map_world(monkeypatch, tmp_path, layers):
    """check_map against a stub map: land throughout, one stream that ends
    nowhere in the averaged layers. `layers` answers the map_layers command."""
    monkeypatch.setenv("WORLDMAP_MCP_STATE_DIR", str(tmp_path))
    asked = []

    def probe(cmd, **params):
        asked.append((cmd, params))
        if cmd == "land_grid":
            size = {"w": 1920, "h": 1080}
            return {"map_size": size, "grid": {"w": 4, "h": 2}, "rows": ["4#", "4#"]}
        if cmd == "map_layers":
            return layers(params)
        return {"map_size": {"w": 1920, "h": 1080}, "busy": False}

    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(server, "_all_symbols", lambda: [])
    monkeypatch.setattr(server, "_all_labels", lambda: [])
    monkeypatch.setattr(server, "set_map_style", lambda: {"style": {}})
    monkeypatch.setattr(
        server, "export_map", lambda path, overwrite: Path(path).write_bytes(b"png")
    )
    monkeypatch.setattr(server.landread, "sea_brightness", lambda png, mask: None)
    return asked


def test_check_map_reads_the_rivers_from_the_averaged_layers(monkeypatch, tmp_path):
    blank, stream = "20#", "8#5~7#"
    asked = _check_map_world(
        monkeypatch,
        tmp_path,
        lambda params: {
            "grid": {"w": 20, "h": 11},
            "land": [blank] * 5 + [stream] + [blank] * 5,
        },
    )
    out = server.check_map()
    assert [params for cmd, params in asked if cmd == "map_layers"] == [{"cells": 240}]
    assert "loose_rivers" in {f["check"] for f in out["findings"]}


def test_check_map_still_answers_when_the_rivers_cannot_be_read(monkeypatch, tmp_path):
    def slow(params):
        raise errors.BridgeUnavailableError("timed out")

    _check_map_world(monkeypatch, tmp_path, slow)
    out = server.check_map()
    assert "no_frame" in {f["check"] for f in out["findings"]}
    assert "rivers" in out["not_checked"]


def test_check_map_says_it_sees_towns_on_rivers():
    # It said it could not, while the code counted rivers as water.
    doc = " ".join(server.check_map.__doc__.split())
    assert "towns on rivers" not in doc and "sea, lake or river" in doc


def test_create_detail_map_waits_when_the_bridge_is_too_busy_to_answer(monkeypatch):
    sizes = iter([{"w": 1920, "h": 1080}, {"w": 8000, "h": 7800}])

    def probe(cmd, **params):
        if cmd == "detail_map":
            raise errors.BridgeProtocolError("Bridge did not answer in time")
        return {"map_open": True, "busy": False, "map_size": next(sizes), "map_file": None}

    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    out = server.create_detail_map([300, 300, 800, 780], zoom=10)
    assert out == {
        "rect": [300, 300, 800, 780],
        "zoom": 10,
        "map_size": {"w": 8000, "h": 7800},
    }


def test_export_map_waits_while_a_big_render_holds_the_bridge(monkeypatch, tmp_path):
    target = tmp_path / "big.png"
    answers = iter([{"busy": False}, None, {"busy": "exporting"}, None, {"busy": False}])

    def probe(cmd, **params):
        if cmd == "export_map":
            target.write_bytes(b"png")
            return {"path": str(target), "format": "png"}
        answer = next(answers)
        if answer is None:
            raise errors.BridgeProtocolError("Bridge did not answer in time")
        return answer

    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    assert server.export_map(str(target))["bytes"] == 3
    assert list(answers) == []  # waited until Wonderdraft said it was done


def test_a_bridge_that_never_answers_again_is_still_reported(monkeypatch):
    def probe(cmd, **params):
        raise errors.BridgeProtocolError("Bridge did not answer in time")

    monkeypatch.setattr(server, "_probe", probe)
    with pytest.raises(errors.WorldmapMCPError, match="not answering"):
        server._wait_idle("export the map", seconds=0.05)
