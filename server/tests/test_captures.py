import os
import re

import pytest

from worldmap_mcp import captures, errors, server

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class StubBridge:
    """Answers like the bridge; capture writes `payload` where it was asked to."""

    def __init__(self, root, payload=PNG, report=None, status=None):
        self.root = root
        self.payload = payload
        self.report = report
        self.status = status or {"map_size": {"w": 1920, "h": 1080}, "map_open": True}
        self.requests = []

    def request(self, cmd, **params):
        self.requests.append((cmd, params))
        if cmd == "status":
            return self.status
        if cmd == "view":
            return {"x": 100, "y": 50, "zoom": 2.0, "viewport": {"w": 40, "h": 20}}
        if cmd == "capture":
            path = self.root / params["name"]
            path.write_bytes(self.payload)
            return {"path": self.report or path.as_posix(), "width": 4, "height": 2}
        raise AssertionError(cmd)


@pytest.fixture
def root(tmp_path, monkeypatch):
    folder = tmp_path / "captures"
    folder.mkdir()
    monkeypatch.setattr(captures, "capture_dir", lambda: folder)
    monkeypatch.setattr(captures, "SETTLE_SECONDS", 0)
    return folder


def test_screenshot_returns_the_png_and_its_path(root, monkeypatch):
    stub = StubBridge(root)
    monkeypatch.setattr(server, "bridge", stub)
    image, path, shown = server.screenshot()
    assert image.data == PNG and image._format == "png"
    assert path.startswith(str(root)) and os.path.isfile(path)
    # The view reads back 40 x 20 screen px at zoom 2, centred on (100, 50).
    assert shown == "shows map area [x, y, w, h] = [60, 30, 80, 40]"
    (status, (cmd, params), view) = stub.requests
    assert status == ("status", {}) and view == ("view", {})
    assert cmd == "capture" and re.fullmatch(r"capture-[0-9a-f]{32}\.png", params["name"])


def test_rect_aims_before_capturing(root, monkeypatch):
    stub = StubBridge(root)
    monkeypatch.setattr(server, "bridge", stub)
    server.screenshot(rect=[10, 20, 300, 200])
    assert stub.requests[1] == ("view", {"x": 10, "y": 20, "w": 300, "h": 200})
    assert stub.requests[2][0] == "capture"


def test_fit_map_frames_the_whole_map(root, monkeypatch):
    stub = StubBridge(root)
    monkeypatch.setattr(server, "bridge", stub)
    server.screenshot(fit_map=True)
    assert [c for c, _ in stub.requests] == ["status", "view", "capture", "view"]
    assert stub.requests[1][1] == {"x": 0, "y": 0, "w": 1920, "h": 1080}


def test_screenshot_refused_while_wonderdraft_is_not_drawing(root, monkeypatch):
    stub = StubBridge(root, status={"map_size": {"w": 10, "h": 10}, "drawing": False})
    monkeypatch.setattr(server, "bridge", stub)
    with pytest.raises(errors.BridgeCommandError, match="export_map"):
        server.screenshot()
    assert [c for c, _ in stub.requests] == ["status"]


def test_rect_and_fit_map_together_are_refused(root, monkeypatch):
    monkeypatch.setattr(server, "bridge", StubBridge(root))
    with pytest.raises(errors.ValidationError, match="not both"):
        server.screenshot(rect=[0, 0, 1, 1], fit_map=True)


@pytest.mark.parametrize("bad", [[0, 0, float("inf"), 10], [float("nan"), 0, 5, 5]])
def test_rect_must_be_finite(root, monkeypatch, bad):
    monkeypatch.setattr(server, "bridge", StubBridge(root))
    with pytest.raises(errors.ValidationError, match="finite"):
        server.screenshot(rect=bad)


def test_rect_must_have_a_positive_size(root, monkeypatch):
    monkeypatch.setattr(server, "bridge", StubBridge(root))
    with pytest.raises(errors.ValidationError, match="rect"):
        server.screenshot(rect=[0, 0, 0, 10])


def test_a_path_outside_the_captures_folder_is_refused(root, tmp_path, monkeypatch):
    elsewhere = tmp_path / "secret.png"
    elsewhere.write_bytes(PNG)
    monkeypatch.setattr(server, "bridge", StubBridge(root, report=elsewhere.as_posix()))
    with pytest.raises(errors.BridgeProtocolError, match="not a capture"):
        server.screenshot()


def test_a_file_that_is_not_a_png_is_refused(root, monkeypatch):
    monkeypatch.setattr(server, "bridge", StubBridge(root, payload=b"not an image"))
    with pytest.raises(errors.BridgeProtocolError, match="PNG"):
        server.screenshot()


def test_old_captures_are_pruned(root, monkeypatch):
    for i in range(25):
        old = root / f"capture-{i:032x}.png"
        old.write_bytes(PNG)
        os.utime(old, (1000 + i, 1000 + i))
    (root / "keep-me.txt").write_text("not ours")
    monkeypatch.setattr(server, "bridge", StubBridge(root))
    _, path, _ = server.screenshot()
    left = sorted(p.name for p in root.glob("capture-*.png"))
    assert len(left) == captures.KEEP and os.path.basename(path) in left
    assert (root / "keep-me.txt").exists()


def test_screenshots_kept_follow_the_users_setting(root, monkeypatch):
    # The Worldmap MCP panel in Wonderdraft sets how many screenshots to keep.
    for i in range(12):
        old = root / f"capture-{i:032x}.png"
        old.write_bytes(PNG)
        os.utime(old, (1000 + i, 1000 + i))
    status = {"map_size": {"w": 10, "h": 10}, "settings": {"keep_captures": 5}}
    monkeypatch.setattr(server, "bridge", StubBridge(root, status=status))
    server.screenshot()
    assert len(list(root.glob("capture-*.png"))) == 5


def test_capture_dir_exists_on_a_fresh_state_folder(tmp_path, monkeypatch):
    # check_map exports its sea sample there, and Wonderdraft's export does not
    # create folders: a first run on a new machine failed with "did not write".
    monkeypatch.setattr(captures, "state_dir", lambda: tmp_path / "fresh")
    assert captures.capture_dir().is_dir()
