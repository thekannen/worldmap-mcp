import math

import pytest

from worldmap_mcp import errors, server

OAK = "res://sprites/trees/hatch_oak/oak_01"
PINE = "res://sprites/trees/hatch_oak/oak_02"
SQUARE = [[100, 100], [600, 100], [600, 500], [100, 500]]


TOWER = "res://sprites/symbols/towers/tower_01"


class StubBridge:
    def __init__(self):
        self.requests = []
        # Symbols already on the map (list_symbols rows).
        self.existing = []
        self.limits = [0.1, 1.0]

    def request(self, cmd, **params):
        self.requests.append((cmd, params))
        if cmd == "list_symbol_assets":
            assets = [
                {"texture": OAK, "group": "trees", "set": "hatch_oak", "type": "tree"},
                {"texture": PINE, "group": "trees", "set": "hatch_oak", "type": "tree"},
                {
                    "texture": "res://x/other",
                    "group": "trees",
                    "set": "hatch_oakley",
                    "type": "tree",
                },
                {"texture": TOWER, "group": "symbols", "set": "towers", "type": "symbol"},
            ]
            for a in assets:
                a.update(size=[100, 100], radius=20, offset=[0, -10], draw_mode="normal")
            return {
                "assets": assets,
                "total": len(assets),
                "truncated": False,
                "scale_limits": self.limits,
            }
        if cmd == "list_symbols":
            return {"symbols": self.existing, "total": len(self.existing), "truncated": False}
        if cmd == "place_symbols":
            return {"placed": len(params["symbols"])}
        raise AssertionError(cmd)


@pytest.fixture
def stub(monkeypatch):
    bridge = StubBridge()
    monkeypatch.setattr(server, "bridge", bridge)
    return bridge


def test_place_symbols_packs_rows(stub):
    server.place_symbols(
        [
            {"texture": OAK, "x": 1, "y": 2},
            {
                "texture": PINE,
                "x": 3,
                "y": 4,
                "scale": 2,
                "mirror": True,
                "rotation": 10,
                "layer": 1,
            },
            {"texture": OAK, "x": 5, "y": 6},
        ]
    )
    cmd, params = stub.requests[-1]
    assert cmd == "place_symbols"
    assert params["textures"] == [OAK, PINE]
    assert params["symbols"] == [
        [0, 1, 2, 0, 1, False, None],
        [1, 3, 4, 10, 2, True, 1],
        [0, 5, 6, 0, 1, False, None],
    ]


def test_place_symbols_over_300_is_refused(stub):
    with pytest.raises(errors.ValidationError, match="300"):
        server.place_symbols([{"texture": OAK, "x": 1, "y": 1}] * 301)


def _rows(stub):
    cmd, params = stub.requests[-1]
    assert cmd == "place_symbols"
    return params["textures"], params["symbols"]


def test_scatter_stays_inside_and_keeps_its_spacing(stub):
    out = server.scatter_symbols(SQUARE, textures=[OAK, PINE], count=40, spacing=40, seed=1)
    textures, rows = _rows(stub)
    assert out["placed"] == len(rows) == 40
    for _, x, y, *_ in rows:
        assert 100 <= x <= 600 and 100 <= y <= 500
    for i, a in enumerate(rows):
        for b in rows[i + 1 :]:
            assert math.dist(a[1:3], b[1:3]) >= 40
    assert {r[0] for r in rows} == {0, 1}, "both textures used"


def test_scatter_is_repeatable_with_a_seed(stub):
    server.scatter_symbols(SQUARE, textures=[OAK], count=10, seed=7)
    first = _rows(stub)
    server.scatter_symbols(SQUARE, textures=[OAK], count=10, seed=7)
    assert _rows(stub) == first


def test_scatter_by_set_name_uses_exactly_that_set(stub):
    server.scatter_symbols(SQUARE, set="hatch_oak", count=5, seed=2)
    textures, _ = _rows(stub)
    assert sorted(textures) == sorted([OAK, PINE])


def test_scatter_reports_when_the_area_is_full(stub):
    out = server.scatter_symbols(
        [[0, 0], [50, 0], [50, 50], [0, 50]], textures=[OAK], count=50, spacing=40, seed=3
    )
    assert out["placed"] < 50 and out["requested"] == 50 and "spacing" in out["note"]


def test_scatter_needs_textures_or_a_set(stub):
    with pytest.raises(errors.ValidationError, match="textures or set"):
        server.scatter_symbols(SQUARE, count=5)
    with pytest.raises(errors.ValidationError, match="no symbols in set"):
        server.scatter_symbols(SQUARE, set="nope", count=5)


class GenerateStub:
    def __init__(self, busy_polls=2):
        self.requests = []
        self.busy_polls = busy_polls

    def request(self, cmd, **params):
        self.requests.append((cmd, params))
        if cmd == "generate_land":
            return {"pattern": "Continent", "seed": params.get("seed", 5), "generating": True}
        if cmd == "status":
            self.busy_polls -= 1
            return {"busy": "generating" if self.busy_polls > 0 else False, "map_open": True}
        raise AssertionError(cmd)


def test_generate_land_waits_until_done(monkeypatch):
    stub = GenerateStub()
    monkeypatch.setattr(server, "bridge", stub)
    monkeypatch.setattr(server, "GENERATE_POLL_SECONDS", 0)
    out = server.generate_land("Continent", seed=42, water_level=0.4)
    assert stub.requests[0] == (
        "generate_land",
        {"pattern": "Continent", "seed": 42, "water_level": 0.4},
    )
    assert [c for c, _ in stub.requests[1:]] == ["status", "status"]
    assert out["done"] is True and "replaces" in out["note"]


class RiverStub:
    def __init__(self):
        self.requests = []

    def request(self, cmd, **params):
        self.requests.append((cmd, params))
        if cmd == "view":
            return {"x": 0, "y": 0, "zoom": 1}
        if cmd == "carve_river":
            return {"points": len(params["points"]), "carving": True, "steps_before": 4}
        if cmd == "status":
            self.polls = getattr(self, "polls", 0) + 1
            return {"busy": "carving" if self.polls < 2 else False}
        if cmd == "input_status":
            return {"busy": False, "ok": True, "done": True, "reason": ""}
        raise AssertionError(cmd)


def test_carve_river_frames_the_river_first(monkeypatch):
    stub = RiverStub()
    monkeypatch.setattr(server, "bridge", stub)
    monkeypatch.setattr(server.captures, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(server, "GENERATE_POLL_SECONDS", 0)
    out = server.carve_river([[100, 200], [500, 400], [900, 300]])
    (view, vparams), (carve, cparams) = stub.requests[:2]
    assert view == "view" and carve == "carve_river"
    assert [c for c, _ in stub.requests[2:]] == ["status", "status", "input_status"]
    # The bounding box (100..900 x 200..400) plus a margin, so every click is
    # inside the visible map view.
    assert vparams["x"] < 100 and vparams["y"] < 200
    assert vparams["x"] + vparams["w"] > 900 and vparams["y"] + vparams["h"] > 400
    assert cparams == {"points": [[100, 200], [500, 400], [900, 300]]}
    assert out == {"points": 3, "carved": True}


class BrushStub(RiverStub):
    def request(self, cmd, **params):
        if cmd == "brush_stroke":
            self.requests.append((cmd, params))
            return {
                "tool": params["tool"],
                "points": len(params["points"]),
                "done": True,
                "recorded": True,
                "size": params.get("size", 64),
            }
        return super().request(cmd, **params)


def test_brush_stroke_paints_at_once_without_moving_the_view(monkeypatch):
    stub = BrushStub()
    monkeypatch.setattr(server, "bridge", stub)
    out = server.brush_stroke("ground", [[100, 100], [400, 300]], size=80, color="#336622")
    assert stub.requests == [
        (
            "brush_stroke",
            {"tool": "ground", "points": [[100, 100], [400, 300]], "size": 80, "color": "#336622"},
        )
    ]
    assert out == {"tool": "ground", "points": 2, "done": True}


class FailedQueueStub(RiverStub):
    def request(self, cmd, **params):
        if cmd == "input_status":
            self.requests.append((cmd, params))
            return {
                "busy": False,
                "ok": False,
                "done": True,
                "reason": "you switched tools in Wonderdraft; nothing was finished",
            }
        return super().request(cmd, **params)


def test_carve_river_reports_why_the_queue_stopped(monkeypatch):
    monkeypatch.setattr(server, "bridge", FailedQueueStub())
    monkeypatch.setattr(server.captures, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(server, "GENERATE_POLL_SECONDS", 0)
    with pytest.raises(errors.BridgeCommandError, match="switched tools"):
        server.carve_river([[1, 1], [9, 9]])


def test_place_symbols_rounds_and_needs_real_booleans(stub):
    server.place_symbols(
        [{"texture": OAK, "x": 1.23456, "y": 2.98765, "scale": 0.123456, "rotation": 12.3456}]
    )
    _, params = stub.requests[-1]
    assert params["symbols"] == [[0, 1.2, 3.0, 12.3, 0.123, False, None]]
    with pytest.raises(errors.ValidationError, match="mirror"):
        server.place_symbols([{"texture": OAK, "x": 1, "y": 1, "mirror": "false"}])


def test_scatter_in_a_concave_area_stays_out_of_the_notch(stub):
    # A U shape: the notch between the arms (x 200..400, y 100..400) is outside.
    u_shape = [
        [100, 100],
        [200, 100],
        [200, 400],
        [400, 400],
        [400, 100],
        [500, 100],
        [500, 500],
        [100, 500],
    ]
    server.scatter_symbols(u_shape, textures=[OAK], count=60, spacing=15, seed=9)
    _, rows = _rows(stub)
    assert rows
    for _, x, y, *_ in rows:
        assert not (200 < x < 400 and 100 < y < 400), (x, y)


class ExportStub:
    def __init__(self, target):
        self.requests = []
        self.target = target
        self.polls = 0

    def request(self, cmd, **params):
        self.requests.append((cmd, params))
        if cmd == "export_map":
            return {"path": params["path"], "format": params["format"], "exporting": True}
        if cmd == "status":
            if not any(sent == "export_map" for sent, _ in self.requests):
                return {"busy": False}
            self.polls += 1
            if self.polls >= 2:
                self.target.write_bytes(b"x" * 1234)
            return {"busy": "exporting" if self.polls < 2 else False}
        raise AssertionError(cmd)


def test_export_map_waits_for_the_file(monkeypatch, tmp_path):
    target = tmp_path / "map.png"
    stub = ExportStub(target)
    monkeypatch.setattr(server, "bridge", stub)
    monkeypatch.setattr(server, "GENERATE_POLL_SECONDS", 0)
    out = server.export_map(target.as_posix(), format="png", upscale=True, quality=80)
    exports = [r for r in stub.requests if r[0] == "export_map"]
    assert exports[0] == (
        "export_map",
        {
            "path": target.as_posix(),
            "format": "png",
            "upscale": True,
            "quality": 80,
            "overwrite": False,
        },
    )
    assert out == {"path": target.as_posix(), "format": "png", "bytes": 1234}


def test_scatter_never_mirrors_trees_or_mountains(stub):
    server.scatter_symbols(SQUARE, textures=[OAK, PINE], count=30, spacing=20, seed=4)
    _, rows = _rows(stub)
    assert rows and not any(r[5] for r in rows)
    server.scatter_symbols(SQUARE, textures=[TOWER], count=30, spacing=20, seed=4)
    _, rows = _rows(stub)
    assert any(r[5] for r in rows) and not all(r[5] for r in rows)


def test_a_range_never_mirrors_its_mountains(monkeypatch):
    peaks = [
        {
            "texture": f"res://sprites/mountains/peaks/m{i}",
            "set": "peaks",
            "type": "mountain",
            "size": [80, 40],
            "radius": 30,
        }
        for i in range(3)
    ]

    def probe(cmd, **kw):
        if cmd == "list_symbol_assets":
            return {"assets": peaks, "scale_limits": [0.1, 1.0]}
        if cmd == "list_symbols":
            return {"symbols": [], "truncated": False}
        if cmd == "status":
            return {"map_size": {"w": 1920, "h": 1080}}
        raise AssertionError(cmd)

    placed = []
    monkeypatch.setattr(server, "_probe", probe)
    monkeypatch.setattr(
        server, "place_symbols", lambda s, **_: placed.extend(s) or {"placed": len(s)}
    )
    server.scatter_symbols(spine=[[400, 500], [1400, 500]], set="peaks", count=40, seed=3)
    assert placed and not any(s["mirror"] for s in placed)


def test_scatter_keeps_off_symbols_already_on_the_map(stub):
    # A town at the square's centre, collision radius 60 at scale 1: the
    # brush never stamps inside radius * scale of a symbol already there.
    stub.existing = [
        {"texture": TOWER, "type": "symbol", "x": 350, "y": 300, "scale": 1, "radius": 60}
    ]
    server.scatter_symbols(SQUARE, textures=[OAK], count=80, spacing=15, seed=5)
    _, rows = _rows(stub)
    assert rows
    assert all(math.dist(r[1:3], (350, 300)) >= 60 for r in rows)
    server.scatter_symbols(SQUARE, textures=[OAK], count=80, spacing=15, seed=5, forest=True)
    _, rows = _rows(stub)
    assert rows and all(math.dist(r[1:3], (350, 300)) >= 60 for r in rows)


def test_scatter_ignores_hidden_symbols(stub):
    stub.existing = [
        {"x": 350, "y": 300, "scale": 1, "radius": 250, "hidden": True, "type": "symbol"}
    ]
    out = server.scatter_symbols(SQUARE, textures=[OAK], count=20, spacing=15, seed=5)
    assert out["placed"] == 20


def test_scatter_spacing_defaults_to_the_brush_radius(stub):
    # radius 20 at scale 0.5: the brush keeps 10 px between stamps.
    server.scatter_symbols(SQUARE, textures=[OAK], count=300, scale=0.5, seed=6)
    _, rows = _rows(stub)
    nearest = min(math.dist(a[1:3], b[1:3]) for i, a in enumerate(rows) for b in rows[i + 1 :])
    assert nearest >= 10 - 1e-6
    assert nearest < 40, "not the old fixed 40 px"


def test_scatter_scales_stay_inside_wonderdraft_limits(stub):
    out = server.scatter_symbols(
        SQUARE, textures=[OAK], count=10, spacing=20, symbol_width=300, seed=7
    )
    _, rows = _rows(stub)
    assert rows and all(0.1 <= r[4] <= 1.0 for r in rows), rows
    assert "can't" in out["note"] and "100 px" in out["note"], out
    out = server.scatter_symbols(SQUARE, textures=[OAK], count=10, spacing=20, scale=0.02, seed=7)
    _, rows = _rows(stub)
    assert all(0.1 <= r[4] <= 1.0 for r in rows), rows
    assert "can't" in out["note"], out
    stub.limits = [0.05, 4.0]
    server.scatter_symbols(SQUARE, textures=[OAK], count=10, spacing=20, symbol_width=300, seed=7)
    _, rows = _rows(stub)
    assert all(abs(r[4] / 3 - 1) <= 0.16 for r in rows), "unlocked: 3x reached"


def test_place_symbol_leaves_the_layer_to_wonderdraft(stub):
    stub.requests.clear()

    class One(StubBridge):
        def request(self, cmd, **params):
            self.requests.append((cmd, params))
            return {"texture": OAK, "layer": 0}

    one = One()
    server.bridge = one
    server.place_symbol(OAK, 10, 10)
    assert "layer" not in one.requests[-1][1]
    server.place_symbol(OAK, 10, 10, layer=2)
    assert one.requests[-1][1]["layer"] == 2
