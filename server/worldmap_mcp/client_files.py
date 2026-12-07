"""Add this server to another app's MCP config file, safely.

The file belongs to that app, so this only runs when the user asked. It
refuses a file it cannot parse, backs the file up beside itself first, changes
only its own entry and replaces the file in one step.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any


class ClientFileError(ValueError):
    """The config file cannot be changed safely; it was left as it was."""


def _load(path: Path, servers_key: str) -> dict[str, Any]:
    try:
        # utf-8-sig: some editors add a byte-order mark.
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ClientFileError(
            f"{path} is not plain JSON that can be read ({exc}); left unchanged. "
            "Fix it or remove the comments, then try again."
        ) from exc
    if not isinstance(config, dict):
        raise ClientFileError(f"{path} does not hold a JSON object; left unchanged.")
    if servers_key in config and not isinstance(config[servers_key], dict):
        raise ClientFileError(f'"{servers_key}" in {path} is not an object; left unchanged.')
    return config


def _backup(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.{stamp}.bak")
    number = 1
    while backup.exists():
        number += 1
        backup = path.with_name(f"{path.name}.{stamp}-{number}.bak")
    shutil.copy2(path, backup)
    return backup


def add_server(path: Path, servers_key: str, name: str, entry: dict[str, Any]) -> Path | None:
    """Set `servers_key[name]` to `entry` in the JSON file at `path`.

    Returns the backup's path, or None when the file did not exist (a new file
    needs no backup). Raises ClientFileError, changing nothing, if the file is
    not valid JSON (comments included) or has the wrong shape.
    """
    backup = None
    try:
        existed = path.exists()
        if existed:
            config = _load(path, servers_key)
            backup = _backup(path)
        else:
            config = {}
        config.setdefault(servers_key, {})[name] = entry
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
                json.dump(config, out, indent=2, ensure_ascii=False)
                out.write("\n")
            if existed:
                shutil.copymode(path, temp_name)
            os.replace(temp_name, path)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise
    except OSError as exc:
        kept = f" A backup was saved at {backup}." if backup else ""
        raise ClientFileError(f"{path} was left unchanged: {exc}.{kept}") from exc
    return backup
