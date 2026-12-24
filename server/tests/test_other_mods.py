import pytest

from worldmap_mcp import errors, server


class Probe:
    def __init__(self, replies):
        self.calls: list[tuple[str, dict]] = []
        self.replies = replies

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
            "status": {"busy": False},
            "draw_path": {"points": 2},
            "edit_paths": {"edited": 1},
            "layer_presets": {"presets": []},
            "edit_layer_presets": {"presets": []},
        }
    )
    monkeypatch.setattr(server, "_probe", p)
    monkeypatch.setattr(server, "_wait_idle", lambda what: None)
    return p


def test_draw_path_sends_the_layer(probe):
    server.draw_path([[0, 0], [10, 10]], layer=-2)
    assert probe.sent("draw_path")["layer"] == -2
    server.draw_path([[0, 0], [10, 10]])
    assert "layer" not in probe.sent("draw_path")


def test_edit_paths_sends_the_layer(probe):
    server.edit_paths([0, 0, 10, 10], layer=3)
    assert probe.sent("edit_paths") == {"rect": [0, 0, 10, 10], "layer": 3}


def test_layer_presets_list_and_edits(probe):
    server.layer_presets()
    assert probe.calls[-1] == ("layer_presets", {})
    server.layer_presets("save", name="Players", overwrite=True)
    assert probe.sent("edit_layer_presets") == {
        "action": "save",
        "name": "Players",
        "overwrite": True,
    }
    server.layer_presets("rename", name="Players", new_name="GM")
    assert probe.sent("edit_layer_presets")["new_name"] == "GM"


@pytest.mark.parametrize(
    "kwargs, needle",
    [
        ({"action": "fly"}, "action must be"),
        ({"action": "apply"}, "needs a preset name"),
        ({"action": "rename", "name": "GM"}, "new_name"),
        ({"name": "GM"}, "list takes no name"),
    ],
)
def test_layer_presets_refusals(probe, kwargs, needle):
    with pytest.raises(errors.ValidationError, match=needle):
        server.layer_presets(**kwargs)


def test_export_uvtt_waits_and_reports_the_file(probe, tmp_path):
    target = tmp_path / "map.dd2vtt"

    def started(**params):
        target.write_text("{}", encoding="utf-8")
        return {"path": target.as_posix(), "size": [700, 400], "exporting": True, "ppi": 70}

    probe.replies["export_uvtt"] = started
    out = server.export_uvtt(str(target), ppi=70)
    assert probe.sent("export_uvtt") == {
        "path": str(target),
        "ppi": 70,
        "grid_lines": False,
        "cell": 100,
        "overwrite": False,
    }
    assert out["bytes"] == 2 and "exporting" not in out, out


def test_export_uvtt_says_when_nothing_was_written(probe, tmp_path):
    probe.replies["export_uvtt"] = {
        "path": (tmp_path / "none.dd2vtt").as_posix(),
        "size": [10, 10],
        "exporting": False,
    }
    with pytest.raises(errors.BridgeCommandError, match="did not write"):
        server.export_uvtt(str(tmp_path / "none.dd2vtt"))


def test_set_palettes_reads_with_nothing_and_sends_what_is_given(probe):
    probe.replies["palettes"] = {"ground": [], "water": []}
    server.set_palettes()
    assert probe.calls[-1] == ("palettes", {})
    server.set_palettes(water=["#112233"])
    assert probe.calls[-1] == ("set_palettes", {"water": ["#112233"]})


OAK = "res://sprites/trees/hatch_oak/oak_01"


def test_placing_follows_the_symbols_mod_unless_told_not_to(probe):
    probe.replies["place_symbols"] = {"placed": 1, "taken_back": 1, "moved": 0}
    row = {"texture": OAK, "x": 1, "y": 2}
    assert server.place_symbols([row, row])["taken_back"] == 1
    assert probe.sent("place_symbols")["mod_rules"] is True
    server.place_symbols([row], mod_rules=False)
    assert "mod_rules" not in probe.sent("place_symbols")
    server.place_symbol(OAK, 1, 2, mod_rules=False)
    assert "mod_rules" not in probe.sent("place_symbol")
    with pytest.raises(errors.ValidationError, match="mod_rules"):
        server.place_symbol(OAK, 1, 2, mod_rules="no")


def test_placing_waits_for_the_seas_colour(probe, monkeypatch):
    monkeypatch.setattr(server.time, "sleep", lambda seconds: None)

    def reply(**params):
        if not params.get("water_ready"):
            return {"needs_water": True}
        return {"placed": 1, "taken_back": 0, "moved": 0, "sea_tint": False}

    probe.replies["place_symbols"] = reply
    out = server.place_symbols([{"texture": OAK, "x": 1, "y": 2}])
    assert len(probe.calls) == 2 and out["placed"] == 1
    assert "land's tint" in out["note"]


def test_a_scatter_says_what_the_symbols_mod_took_back(probe):
    asset = {"texture": OAK, "set": "hatch_oak", "type": "tree", "size": [40, 40], "radius": 10}
    probe.replies["list_symbol_assets"] = {"assets": [asset]}
    probe.replies["list_symbols"] = {"symbols": [], "truncated": False}
    probe.replies["place_symbols"] = {
        "placed": 3,
        "taken_back": 2,
        "moved": 0,
        "symbol_rules": {"land_trees": True},
    }
    area = [[0, 0], [900, 0], [900, 900], [0, 900]]
    out = server.scatter_symbols(area, textures=[OAK], count=5, spacing=20, seed=1)
    assert out["placed"] == 3 and out["taken_back"] == 2, out
    assert out["symbol_rules"] == {"land_trees": True}
    server.scatter_symbols(area, textures=[OAK], count=5, spacing=20, seed=1, mod_rules=False)
    assert "mod_rules" not in probe.sent("place_symbols")


def test_symbol_rules_read_and_set(probe):
    server.symbol_rules()
    assert probe.calls[-1] == ("symbol_rules", {})
    server.symbol_rules(grid_snap=True, path_margin=0)
    assert probe.calls[-1] == ("set_symbol_rules", {"grid_snap": True, "path_margin": 0})


HEX = {"numbers": {"show": False}, "player_map": {"tracking": False, "fog_color": "#000000"}}


def test_hex_crawl_reads_sets_and_says_what_it_was(probe):
    probe.replies["hex_crawl"] = lambda **_: dict(HEX)
    probe.replies["set_hex_crawl"] = lambda **_: {"numbers": {"show": True}}
    server.hex_crawl(list="explored")
    assert probe.calls == [("hex_crawl", {"list": "explored"})]
    out = server.hex_crawl(show=True, track=False)
    assert probe.sent("set_hex_crawl") == {"show": True, "track": False}
    assert out["previous"] == {"show": False, "track": False, "fog_color": "#000000"}
    with pytest.raises(errors.ValidationError, match="list must be"):
        server.hex_crawl(list="all")


def test_mark_cells_takes_one_way(probe):
    server.mark_cells(numbers=["0101"], reveal=False)
    assert probe.calls[-1] == ("mark_cells", {"reveal": False, "numbers": ["0101"]})
    server.mark_cells(all=True)
    assert probe.calls[-1] == ("mark_cells", {"reveal": True, "all": True})
    for kwargs in ({}, {"all": True, "numbers": ["0101"]}, {"rect": [0, 0, 1, 1], "points": []}):
        with pytest.raises(errors.ValidationError, match="one way"):
            server.mark_cells(**kwargs)


def player_export(probe, target, outcome, write=True):
    def started(**params):
        if write:
            target.write_bytes(b"12")
        return {"path": target.as_posix(), "exporting": True, "explored": 3, "cells": 9}

    probe.replies["export_player_map"] = started
    probe.replies["status"] = {"busy": False, "player_export": outcome}


def test_export_player_map(probe, tmp_path):
    target = tmp_path / "players.jpg"
    done = {"state": "done", "error": None, "window_hidden": False}
    player_export(probe, target, done)
    out = server.export_player_map(str(target))
    assert probe.sent("export_player_map") == {
        "path": str(target),
        "kind": "normal",
        "overwrite": False,
        "format": "jpeg",
        "quality": 90,
    }
    assert out["bytes"] == 2 and out["explored"] == 3 and out["cells"] == 9
    # Rewritten at once, it could keep its time on a coarse file clock (Linux).
    target.unlink()
    server.export_player_map(str(target), kind="uvtt", ppi=70)
    sent = probe.sent("export_player_map")
    assert sent["ppi"] == 70 and "format" not in sent


@pytest.mark.parametrize(
    "outcome, needle",
    [
        ({"state": "done", "window_hidden": True}, "do not share"),
        ({"state": "failed", "error": "no cover", "window_hidden": False}, "no cover"),
        (None, "did not finish"),
    ],
)
def test_export_player_map_never_passes_off_a_bad_one(probe, tmp_path, outcome, needle):
    target = tmp_path / "players.png"
    player_export(probe, target, outcome)
    with pytest.raises(errors.BridgeCommandError, match=needle):
        server.export_player_map(str(target))


def test_export_player_map_refusals(probe):
    with pytest.raises(errors.ValidationError, match="kind must be"):
        server.export_player_map("/x/a.png", kind="heightmap")
    with pytest.raises(errors.ValidationError, match="path must end"):
        server.export_player_map("/x/a.gif")


@pytest.mark.parametrize("export", [server.export_player_map, server.export_uvtt])
def test_a_file_from_before_is_never_passed_off_as_the_export(probe, tmp_path, export):
    target = tmp_path / "players.dd2vtt"
    target.write_bytes(b"the whole map, hidden cells and all")
    player_export(probe, target, {"state": "done", "window_hidden": False}, write=False)
    probe.replies["export_uvtt"] = {"path": target.as_posix(), "size": [10, 10]}
    kwargs = {"kind": "uvtt"} if export is server.export_player_map else {}
    with pytest.raises(errors.BridgeCommandError, match="from before"):
        export(str(target), overwrite=True, **kwargs)
    target.unlink()
    with pytest.raises(errors.BridgeCommandError, match="did not write"):
        export(str(target), overwrite=True, **kwargs)
