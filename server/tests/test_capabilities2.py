import json
import math
import sys

import pytest

from worldmap_mcp import coast, errors, server, terrain


class Probe:
    """Records bridge commands; answers from `replies` (a dict or a callable)."""

    def __init__(self, replies=None):
        self.calls: list[tuple[str, dict]] = []
        self.replies = replies or {}

    def __call__(self, cmd, **params):
        self.calls.append((cmd, params))
        reply = self.replies.get(cmd, {})
        return reply(**params) if callable(reply) else reply

    def sent(self, cmd: str) -> dict:
        return [p for c, p in self.calls if c == cmd][-1]


@pytest.fixture
def probe(monkeypatch):
    p = Probe(
        {
            "status": {"map_size": {"w": 1000, "h": 500}, "busy": False},
            "resample_symbols": {"resampled": 3, "unchanged": 1, "recorded": True},
            "brush_stroke": {"tool": "ground", "points": 2, "recorded": True},
            "delete_items": {"deleted": 2},
            "generate_names": {"kind": "water", "names": ["Bay A", "Bay B"]},
            "label_presets": {"presets": {}},
            "undo_limit": {"undo_limit": 40, "previous": 20, "steps": 5},
            "place_image": {"recorded": True, "x": 10, "y": 20},
            "set_map_style": {"style": {}},
            "add_territory": {"added": True},
            "get_overlays": {"scale_bar": None},
        }
    )
    monkeypatch.setattr(server, "_probe", p)
    return p


# --- E5 resample_symbols ---------------------------------------------------------


def test_resample_symbols_sends_the_area_and_reports(probe):
    out = server.resample_symbols(rect=[0, 0, 100, 50])
    assert probe.sent("resample_symbols") == {"rect": [0, 0, 100, 50]}
    assert out["resampled"] == 3 and out["undo_steps"] == 1
    server.resample_symbols(ids=[4, 5])
    assert probe.sent("resample_symbols") == {"ids": [4, 5]}
    server.resample_symbols()
    assert probe.sent("resample_symbols") == {}


def test_resample_symbols_refuses_two_areas(probe):
    with pytest.raises(errors.ValidationError, match="rect or polygon"):
        server.resample_symbols(rect=[0, 0, 1, 1], polygon=[[0, 0], [1, 0], [0, 1]])


def test_resample_symbols_says_when_nothing_was_recorded(monkeypatch):
    monkeypatch.setattr(
        server,
        "_probe",
        Probe(
            {"resample_symbols": {"resampled": 2, "recorded": False, "reason": "undo limit is 0"}}
        ),
    )
    with pytest.raises(errors.BridgeCommandError, match="undo limit is 0"):
        server.resample_symbols()


# --- E6 brush options and paint_area ---------------------------------------------


def test_brush_stroke_passes_opacity_tip_and_filter(probe):
    server.brush_stroke(
        "ground", [[1, 1], [9, 9]], opacity=0.4, brush="hard_circle", filter=["trees", "ground"]
    )
    sent = probe.sent("brush_stroke")
    assert sent["opacity"] == 0.4 and sent["brush"] == "hard_circle"
    assert sent["filter"] == ["trees", "ground"]
    server.brush_stroke("water", [[1, 1]])
    assert "opacity" not in probe.sent("brush_stroke")


def test_brush_stroke_symbols_only_with_nothing_under_it_is_not_an_error(monkeypatch):
    reply = {
        "tool": "ground",
        "points": 1,
        "recorded": False,
        "symbols_recolored": 0,
        "reason": "no symbols that take the ground's colour were under the stroke",
    }
    monkeypatch.setattr(server, "_probe", Probe({"brush_stroke": reply}))
    out = server.brush_stroke("ground", [[1, 1]], filter=["trees"])
    assert out["symbols_recolored"] == 0 and "no symbols" in out["note"]


def test_area_layer_is_opaque_inside_soft_at_the_edge_clear_outside():
    rect, w, h, pixels = terrain.area_layer(
        [[100, 100], [900, 100], [900, 400], [100, 400]], 1000, 500, feather=100, strength=0.8
    )
    # The outline's box (2 px of margin), at cells of 1 px here.
    assert rect == [98, 98, 804, 304] and (w, h) == (804, 304)
    assert len(pixels) == w * h * 4

    def alpha(x: float, y: float) -> int:
        gx, gy = int((x - rect[0]) * w / rect[2]), int((y - rect[1]) * h / rect[3])
        return pixels[(gy * w + gx) * 4 + 3]

    assert alpha(500, 250) == round(255 * 0.8)
    assert 0 < alpha(130, 250) < alpha(170, 250) < alpha(500, 250)
    assert alpha(99, 250) == 0 and alpha(899.5, 399.5) < 10
    centre = (int(150 * h / rect[3]) * w + int(400 * w / rect[2])) * 4
    assert pixels[centre : centre + 3] == bytes((255, 255, 255))


def test_area_layer_keeps_cells_small_and_hard_edges_without_feather():
    rect, w, h, pixels = terrain.area_layer(
        [[0, 0], [3000, 0], [3000, 2000], [0, 2000]], 3000, 2000, 0, 1
    )
    assert max(w, h) <= terrain.AREA_SIDE and rect[2] / w <= 3.0
    assert pixels[((h // 2) * w + w // 2) * 4 + 3] == 255
    with pytest.raises(ValueError, match="outside the map"):
        terrain.area_layer([[5000, 5000], [6000, 5000], [6000, 6000]], 1000, 500, 0, 1)


def test_paint_area_paints_ground_through_the_layer(monkeypatch, tmp_path):
    from worldmap_mcp import captures

    monkeypatch.setattr(captures, "capture_dir", lambda: tmp_path)
    sent = {}

    def tint(**params):
        sent.update(params)
        sent["png"] = (tmp_path / params["name"]).read_bytes()
        return {"recorded": True, "symbols_resampled": 2}

    monkeypatch.setattr(
        server,
        "_probe",
        Probe({"status": {"map_size": {"w": 1000, "h": 500}, "busy": False}, "tint_water": tint}),
    )
    out = server.paint_area([[10, 10], [500, 10], [500, 300]], "#667744", feather=40, opacity=0.5)
    assert sent["target"] == "ground" and sent["color"] == "#667744"
    assert sent["rect"] == [8, 8, 494, 294] and out["rect"] == sent["rect"]
    assert sent["png"].startswith(b"\x89PNG")
    assert out["undo_steps"] == 1 and out["symbols_resampled"] == 2
    assert list(tmp_path.iterdir()) == []
    server.paint_area([[10, 10], [500, 10], [500, 300]], "#336699", tool="water")
    assert sent["target"] == "water"
    for kwargs, needle in (
        ({"color": "green"}, "color"),
        ({"feather": -1}, "feather"),
        ({"opacity": 0}, "opacity"),
        ({"tool": "land"}, "tool"),
        ({"points": [[0, 0], [1, 1]]}, "3 points"),
    ):
        args = {"points": [[10, 10], [500, 10], [500, 300]], "color": "#667744", **kwargs}
        with pytest.raises(errors.ValidationError, match=needle):
            server.paint_area(**args)


# --- E8 carve_river widths and seed ------------------------------------------------


def test_carve_river_sends_widths_and_seed(monkeypatch):
    p = Probe({"carve_river": {"points": 3, "steps_before": 1}})
    monkeypatch.setattr(server, "_probe", p)
    monkeypatch.setattr(server, "_frame", lambda *a, **k: None)
    monkeypatch.setattr(server, "_wait_one_step", lambda *a, **k: None)
    out = server.carve_river([[0, 0], [50, 0], [90, 40]], widths=[3, 6, 10], seed=7)
    assert p.sent("carve_river")["widths"] == [3, 6, 10] and p.sent("carve_river")["seed"] == 7
    assert out["widths"] == [3, 6, 10] and out["seed"] == 7
    with pytest.raises(errors.ValidationError, match="one width per point"):
        server.carve_river([[0, 0], [50, 0]], widths=[3])
    with pytest.raises(errors.ValidationError, match="width or widths"):
        server.carve_river([[0, 0], [50, 0]], width=4, widths=[3, 4])


# --- Thin rivers: the smallest width is the river tool's, read live ----------------


@pytest.mark.parametrize("smallest", [1, 2])
def test_carve_river_leaves_the_width_floor_to_the_live_river_tool(monkeypatch, smallest):
    # No 2 px floor in the server: width 1 reaches the bridge, which takes it
    # when the river tool's minimum is 1 (Thin Rivers) and refuses it at 2.
    def reply(**params):
        given = params.get("widths") or [params.get("width", smallest)]
        if min(given) < smallest:
            raise errors.BridgeCommandError(f"width must be from {smallest} to 16")
        return {"points": 2, "steps_before": 1, **params}

    p = Probe({"carve_river": reply})
    monkeypatch.setattr(server, "_probe", p)
    monkeypatch.setattr(server, "_frame", lambda *a, **k: None)
    monkeypatch.setattr(server, "_wait_one_step", lambda *a, **k: None)
    if smallest == 1:
        assert server.carve_river([[0, 0], [50, 0]], width=1)["width"] == 1
        assert server.carve_river([[0, 0], [50, 0]], widths=[1, 3])["widths"] == [1, 3]
        assert p.sent("carve_river")["widths"] == [1, 3]
    else:
        with pytest.raises(errors.BridgeCommandError, match="from 2 to 16"):
            server.carve_river([[0, 0], [50, 0]], width=1)
        with pytest.raises(errors.BridgeCommandError, match="from 2 to 16"):
            server.carve_river([[0, 0], [50, 0]], widths=[1, 3])
        assert server.carve_river([[0, 0], [50, 0]], width=2)["width"] == 2


@pytest.mark.parametrize("smallest", [1, 2])
def test_get_status_reports_the_river_width_range(monkeypatch, smallest):
    status = {"map_open": True, "river_width": {"min": smallest, "max": 16}}
    monkeypatch.setattr(server, "_probe", Probe({"status": status}))
    monkeypatch.setattr(server.updates, "available", lambda: None)
    assert server.get_status()["river_width"] == {"min": smallest, "max": 16}


def test_river_width_docs_point_at_the_live_range():
    for text in (
        server.get_status.__doc__,
        str(server.carve_river.__annotations__["width"]),
        str(server.carve_river.__annotations__["widths"]),
    ):
        assert "river_width" in text, text
    assert "2 to 16;" not in str(server.carve_river.__annotations__["width"])


# --- E9 coast snapping --------------------------------------------------------------

SQUARE_COAST = [[100.0, 100.0], [300.0, 100.0], [300.0, 300.0], [100.0, 300.0]]


def test_snap_follows_the_coast_between_two_points_near_it():
    # A region drawn from the coast's top edge, out to sea and back to its
    # right edge: the stretch between the two coast points follows the coast
    # round the corner (the shorter way), the rest is kept.
    outline = [[150, 103], [400, 50], [297, 250]]
    snapped = coast.snap_to_coast(outline, [SQUARE_COAST], reach=20)
    assert [400, 50] in snapped
    assert [300.0, 100.0] in snapped, snapped
    assert [150.0, 100.0] in snapped and [300.0, 250.0] in snapped, snapped
    # Nothing near the coast: unchanged.
    far = [[500, 500], [600, 500], [550, 600]]
    assert coast.snap_to_coast(far, [SQUARE_COAST], reach=20) == far


def test_snap_takes_the_shorter_way_round():
    outline = [[110, 98], [290, 98], [200, 0]]
    snapped = coast.snap_to_coast(outline, [SQUARE_COAST], reach=20)
    # Along the top edge, not round the other three sides.
    assert [100.0, 300.0] not in snapped and [300.0, 300.0] not in snapped, snapped


def test_snap_keeps_within_the_point_limit():
    ring = [[500 + 300 * (i % 2), 100 + i * 0.5] for i in range(4000)]
    outline = [[500, 98], [800, 2098], [400, 1000]]
    snapped = coast.snap_to_coast(outline, [ring], reach=20, max_points=200)
    assert len(snapped) <= 200


def test_add_region_snaps_to_the_coast_on_request(probe):
    # Traced on a thread: started, then fetched until done.
    probe.replies["coast_polygons"] = lambda **p: (
        {"polygons": [SQUARE_COAST], "truncated": False} if p.get("fetch") else {"tracing": True}
    )
    out = server.add_region([[150, 103], [400, 50], [297, 250]], snap_to_coast=True)
    sent = probe.sent("add_territory")["points"]
    assert [300, 100] in sent and len(sent) > 3
    assert out["snapped_points"] == len(sent)
    assert [c for c, _ in probe.calls].count("coast_polygons") == 2
    server.add_region([[150, 103], [400, 50], [297, 250]])
    assert probe.sent("add_territory")["points"] == [[150, 103], [400, 50], [297, 250]]


# --- Lower items ----------------------------------------------------------------------


def test_set_map_style_passes_a_colour_grading_ramp(probe):
    server.set_map_style(color_grading=[[0, "#102030"], [1, "#f0e0d0"]], color_filter=0.4)
    sent = probe.sent("set_map_style")
    assert sent["color_grading"] == [[0, "#102030"], [1, "#f0e0d0"]] and sent["color_filter"] == 0.4


def test_generate_names_batch(probe):
    out = server.generate_names("water", count=2)
    assert probe.sent("generate_names") == {"kind": "water", "count": 2}
    assert out["names"] == ["Bay A", "Bay B"]
    with pytest.raises(errors.ValidationError, match="count"):
        server.generate_names("water", count=0)


def test_delete_items_takes_a_polygon_or_ids(probe):
    server.delete_items("symbols", polygon=[[0, 0], [9, 0], [0, 9]])
    assert probe.sent("delete_items") == {"kind": "symbols", "polygon": [[0, 0], [9, 0], [0, 9]]}
    server.delete_items("symbols", ids=[3, 4])
    assert probe.sent("delete_items") == {"kind": "symbols", "ids": [3, 4]}
    with pytest.raises(errors.ValidationError, match="rect, polygon or ids"):
        server.delete_items("symbols")


def test_label_presets_list_save_remove(probe):
    server.label_presets()
    assert probe.sent("label_presets") == {"action": "list"}
    server.label_presets("save", name="Harbor", size=30, color="#112233")
    assert probe.sent("label_presets") == {
        "action": "save",
        "name": "Harbor",
        "size": 30,
        "color": "#112233",
    }
    with pytest.raises(errors.ValidationError, match="name"):
        server.label_presets("remove")


def test_set_undo_limit(probe):
    out = server.set_undo_limit(40)
    assert probe.sent("undo_limit") == {"limit": 40} and out["undo_limit"] == 40
    server.set_undo_limit()
    assert probe.sent("undo_limit") == {}


def test_place_image_sends_the_users_file(probe):
    server.place_image("C:/pics/tower.png", 10, 20, scale=0.5, rotation=30)
    assert probe.sent("place_image") == {
        "path": "C:/pics/tower.png",
        "x": 10,
        "y": 20,
        "scale": 0.5,
        "rotation": 30,
    }
    server.place_image(r"C:\pics\tower.png", 10, 20)
    assert probe.sent("place_image")["path"] == "C:/pics/tower.png"


def test_dump_map_reads_the_file_the_bridge_wrote(monkeypatch, tmp_path):
    from worldmap_mcp import captures

    monkeypatch.setattr(captures, "capture_dir", lambda: tmp_path)
    data = {
        "map_width": 1000,
        "map_height": 500,
        "symbols": [{"texture": "a"}, {"texture": "b"}],
        "labels": [],
        "mask": {"image": [1000, 500]},
    }

    def write(**params):
        assert params["name"].startswith("map-") and params["name"].endswith(".json")
        path = tmp_path / params["name"]
        path.write_text(json.dumps(data), encoding="utf-8")
        return {"path": str(path), "counts": {"symbols": 2, "labels": 0}}

    monkeypatch.setattr(server, "_probe", Probe({"map_json": write}))
    out = server.dump_map()
    assert out["counts"] == {"symbols": 2, "labels": 0}
    assert out["keys"] == sorted(data) and out["path"].endswith(".json")
    out = server.dump_map(include=["symbols"])
    assert out["data"] == {"symbols": [{"texture": "a"}, {"texture": "b"}]}
    with pytest.raises(errors.ValidationError, match="include"):
        server.dump_map(include=["nope"])


def test_measure_in_pixels_and_scale_bar_units(probe):
    out = server.measure([[0, 0], [300, 0], [300, 400]])
    assert out["distance_px"] == 700 and "units" not in out
    probe.replies["get_overlays"] = {
        "scale_bar": {"segments": 5, "segment_distance": 100, "width": 250, "units": "Miles"}
    }
    out = server.measure([[0, 0], [300, 0], [300, 400]], area=True)
    # 250 px for 5 segments of 100 miles: 2 miles a pixel.
    assert out["distance"] == 1400 and out["units"] == "Miles"
    assert out["area_px"] == 60000 and out["area"] == 240000
    with pytest.raises(errors.ValidationError, match="2 points"):
        server.measure([[0, 0]])
    with pytest.raises(errors.ValidationError, match="3 points"):
        server.measure([[0, 0], [1, 1]], area=True)


def test_a_capped_snap_fits_the_bridges_request_limit():
    import json

    from worldmap_mcp.bridge_client import MAX_REQUEST_BYTES

    centre, radius = 8000.0, 7000.0
    ring = [
        [
            centre + radius * math.cos(2 * math.pi * i / 3000) + 0.37,
            centre + radius * math.sin(2 * math.pi * i / 3000) + 0.61,
        ]
        for i in range(3000)
    ]
    outline = [
        [centre + (radius + 5) * math.cos(a), centre + (radius + 5) * math.sin(a)]
        for a in (0.0, 2.0, 4.0)
    ]
    snapped = coast.snap_to_coast(outline, [ring], reach=20)
    assert len(snapped) > 700
    assert all(isinstance(v, int) for p in snapped for v in p), snapped[:3]
    payload = json.dumps({"cmd": "add_region", "points": snapped, "name": "x" * 40})
    size = len(json.dumps({"seq": 1, "payload": payload, "auth": "0" * 64}).encode()) + 1
    assert size < MAX_REQUEST_BYTES, size


def test_area_layer_keeps_its_feather_on_a_big_area():
    rect, w, h, pixels = terrain.area_layer(
        [[1000, 1000], [9000, 1000], [9000, 7000], [1000, 7000]], 10000, 8000, 300, 1.0
    )
    cell = rect[2] / w
    assert rect[0] <= 1000 - 1.5 * cell  # about two cells of margin

    def alpha(x: float, y: float) -> int:
        gx, gy = int((x - rect[0]) * w / rect[2]), int((y - rect[1]) * h / rect[3])
        return pixels[(gy * w + gx) * 4 + 3]

    assert alpha(5000, 4000) == 255
    assert alpha(1000 + cell, 4000) < 64, alpha(1000 + cell, 4000)
    assert alpha(5000, 1000 + cell) < 64


def test_import_land_takes_a_windows_path(probe):
    probe.replies["import_land"] = {"recorded": True, "water_level": 0.5}
    probe.replies["land_grid"] = {
        "grid": {"w": 2, "h": 1},
        "rows": ["2#"],
        "map_size": {"w": 1000, "h": 500},
    }
    server.import_land(path=r"C:\maps\height.png")
    assert probe.sent("import_land")["path"] == "C:/maps/height.png"


def test_user_file_paths_are_normalised_before_the_bridge_checks_them(probe, tmp_path):
    picture = tmp_path / "Long Folder Name" / "tower.png"
    picture.parent.mkdir()
    picture.write_bytes(b"x")
    full = str(picture.resolve()).replace("\\", "/")
    dotted = str(tmp_path / "Long Folder Name" / "." / "tower.png")
    server.place_image(dotted, 10, 20)
    assert probe.sent("place_image")["path"].lower() == full.lower()
    probe.replies["import_land"] = {"recorded": True, "water_level": 0.5}
    probe.replies["land_grid"] = {
        "grid": {"w": 2, "h": 1},
        "rows": ["2#"],
        "map_size": {"w": 1000, "h": 500},
    }
    # A backslash separates folders on Windows only.
    sep = "\\" if sys.platform.startswith("win") else "/"
    server.import_land(path=dotted.replace("tower.png", f"..{sep}Long Folder Name{sep}tower.png"))
    assert probe.sent("import_land")["path"].lower() == full.lower()
    if sys.platform.startswith("win"):
        import ctypes

        buffer = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(str(picture), buffer, 1024) and (
            buffer.value.lower() != str(picture).lower()
        ):
            server.place_image(buffer.value, 10, 20)
            assert probe.sent("place_image")["path"].lower() == full.lower()
