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
