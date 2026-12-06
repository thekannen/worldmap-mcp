"""Map captures: where the bridge writes them, and how they are checked and pruned."""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path

from .errors import BridgeProtocolError
from .state_paths import state_dir

KEEP = 20
SETTLE_SECONDS = 0.25  # one or two frames: the camera move must be drawn first
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
NAME = re.compile(r"capture-[0-9a-f]{32}\.png")


def capture_dir() -> Path:
    """The captures folder, created if missing: Wonderdraft's export writes
    into it and does not create folders."""
    folder = state_dir() / "captures"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def new_name() -> str:
    return f"capture-{uuid.uuid4().hex}.png"


def checked_path(reported: object, name: str) -> Path:
    """The capture the bridge reported, provided it is `name` in capture_dir()."""
    root = capture_dir().resolve()
    candidate = Path(str(reported))
    resolved = candidate.resolve()
    inside = candidate.is_absolute() and os.path.normcase(str(resolved.parent)) == os.path.normcase(
        str(root)
    )
    if not (inside and resolved.name == name and NAME.fullmatch(name)):
        raise BridgeProtocolError(
            f"the bridge reported {reported!r}, which is not a capture this server asked for"
        )
    return resolved


def read_png(path: Path) -> bytes:
    data = path.read_bytes()
    if not data.startswith(PNG_SIGNATURE):
        raise BridgeProtocolError(f"{path} is not a PNG")
    return data


def prune(keep: int = KEEP, spare: Path | None = None) -> None:
    """Keep the newest `keep` captures; never remove `spare` or files we didn't name."""
    files = sorted(
        (p for p in capture_dir().glob("capture-*.png") if NAME.fullmatch(p.name)),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in files[keep:]:
        if spare is not None and old.name == spare.name:
            continue
        try:
            old.unlink()
        except OSError:
            pass
