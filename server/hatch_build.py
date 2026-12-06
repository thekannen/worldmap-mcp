"""Pack the repository's bridge mod and skills into source and wheel builds."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

PAYLOAD = "worldmap_mcp/bridge_payload"
SKILLS = "worldmap_mcp/skills_payload"
BRIDGE_FILES = ("worldmap_mcp_bridge.gd", "mod.json", "icon.png")


class CustomBuildHook(BuildHookInterface):
    """Bundle the bridge and skills; the repository's copies stay canonical."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            return
        root = Path(self.root)
        if (root / PAYLOAD).is_dir():
            return
        bridge = root.parent / "bridge"
        skills = root.parent / "skills"
        missing = [
            str(path) for path in (*(bridge / n for n in BRIDGE_FILES), skills) if not path.exists()
        ]
        if missing:
            raise RuntimeError(f"bridge or skills missing from the checkout: {missing}")
        include = build_data.setdefault("force_include", {})
        for name in BRIDGE_FILES:
            include[str(bridge / name)] = f"{PAYLOAD}/{name}"
        include[str(skills)] = SKILLS
