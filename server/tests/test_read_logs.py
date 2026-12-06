import pytest

from worldmap_mcp import installer, server


@pytest.fixture
def state(tmp_path, monkeypatch):
    folder = tmp_path / "state"
    (folder / "logs").mkdir(parents=True)
    monkeypatch.setattr(server, "state_dir", lambda: folder)
    monkeypatch.setattr(installer, "state_dir", lambda: folder)

    def no_bridge(cmd, **params):
        raise server.BridgeUnavailableError("no bridge in this test")

    monkeypatch.setattr(server, "_probe", no_bridge)
    return folder


def test_read_logs_returns_the_tails(state):
    (state / "bridge_log.txt").write_text("".join(f"bridge {i}\n" for i in range(100)))
    (state / "logs" / "wonderdraft.log").write_text(
        "hello\n**SCRIPT ERROR**: Invalid get index\n   At: res://x.gd:5\n"
    )
    out = server.read_logs(lines=3)
    assert out["bridge"]["lines"] == ["bridge 97", "bridge 98", "bridge 99"]
    assert out["wonderdraft"]["lines"][-2:] == [
        "**SCRIPT ERROR**: Invalid get index",
        "   At: res://x.gd:5",
    ]
    assert out["wonderdraft"]["errors"] == 1


def test_missing_logs_say_how_to_get_them(state):
    out = server.read_logs()
    assert out["bridge"]["lines"] == [] and "not found" in out["bridge"]["note"]
    assert "--dev-probes" in out["wonderdraft"]["note"]


def test_lines_is_bounded(state):
    (state / "bridge_log.txt").write_text("".join(f"{i}\n" for i in range(5000)))
    assert len(server.read_logs(lines=100000)["bridge"]["lines"]) == 1000
    assert len(server.read_logs(lines=0)["bridge"]["lines"]) == 1


def test_the_log_with_rotated_siblings_reads_the_newest(state):
    # Godot rotates the file at each start: wonderdraft_<stamp>.log are older runs.
    (state / "logs" / "wonderdraft_2026-11-30_09.00.00.log").write_text("old run\n")
    (state / "logs" / "wonderdraft.log").write_text("this run\n")
    assert server.read_logs()["wonderdraft"]["lines"] == ["this run"]


def test_wonderdraft_load_errors_come_from_the_bridge(state, monkeypatch):
    asked = []

    def probe(cmd, **params):
        asked.append(cmd)
        return {"available": True, "errors": ["res://x.png: missing"]}

    monkeypatch.setattr(server, "_probe", probe)
    out = server.read_logs()
    assert asked == ["load_errors"]
    assert out["load_errors"] == {"available": True, "errors": ["res://x.png: missing"]}


def test_load_errors_say_why_when_the_bridge_is_down(state, monkeypatch):
    def probe(cmd, **params):
        raise server.BridgeUnavailableError("Wonderdraft is not running")

    monkeypatch.setattr(server, "_probe", probe)
    out = server.read_logs()
    assert out["load_errors"]["errors"] == [] and "not running" in out["load_errors"]["note"]
    assert "bridge" in out and "wonderdraft" in out
