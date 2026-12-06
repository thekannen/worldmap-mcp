"""The map's layers, from the bridge's map_layers reply, made readable.

The bridge averages each grid cell of Wonderdraft's own images: the land
mask (land, rivers, lakes), the ground colour painted on land and the
sea's tint. This turns its run-length rows into a few aligned text grids
with a small colour palette each (letters), so an assistant can see where
the rivers run, which land is painted what colour and which sea is tinted.
"""

from __future__ import annotations

from collections import Counter

LAND_CHARS = ".#~o"
PALETTE_LETTERS = "abcdefghijklmnopqrstuvwxyz"
MAX_PALETTE = 12
MERGE_DISTANCE = 2  # in hex steps per channel (of 15): closer colours share a letter


def decode_land(rows: list[str], width: int) -> list[str]:
    out = []
    for y, row in enumerate(rows):
        text, count = [], ""
        for ch in row:
            if ch.isdigit():
                count += ch
                continue
            if ch not in LAND_CHARS or not count:
                raise ValueError(f"bad land row {y}: {row[:40]!r}")
            text.append(ch * int(count))
            count = ""
        line = "".join(text)
        if len(line) != width or count:
            raise ValueError(f"land row {y} is {len(line)} cells, expected {width}")
        out.append(line)
    return out


def decode_colours(rows: list[str], width: int) -> list[list[str]]:
    """Colour rows ("3*0000 5*8a6f") as lists of 4-hex-digit tokens."""
    out = []
    for y, row in enumerate(rows):
        cells: list[str] = []
        for part in row.split():
            count, _, token = part.partition("*")
            if (
                not count.isdigit()
                or len(token) != 4
                or any(c not in "0123456789abcdef" for c in token)
            ):
                raise ValueError(f"bad colour row {y}: {part!r}")
            cells.extend([token] * int(count))
        if len(cells) != width:
            raise ValueError(f"colour row {y} is {len(cells)} cells, expected {width}")
        out.append(cells)
    return out


def _rgb(token: str) -> tuple[int, int, int]:
    return int(token[0], 16), int(token[1], 16), int(token[2], 16)


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#" + "".join(f"{v * 17:02x}" for v in rgb)


def palette_grid(tokens: list[list[str]], applies: list[str], applies_chars: str) -> dict:
    """A colour layer as letter rows: ' ' where it doesn't apply (the cell's
    land char is not in applies_chars), '.' where nothing is painted, else a
    palette letter. Colours within MERGE_DISTANCE share a letter; at most
    MAX_PALETTE letters, the rarest folded into their nearest."""
    counts: Counter[tuple[int, int, int]] = Counter()
    for y, row in enumerate(tokens):
        for x, token in enumerate(row):
            if applies[y][x] in applies_chars and token[3] != "0":
                counts[_rgb(token)] += 1
    entries: list[dict] = []
    owner: dict[tuple[int, int, int], int] = {}
    for rgb, n in counts.most_common():
        best, best_d = None, None
        for k, entry in enumerate(entries):
            d = max(abs(a - b) for a, b in zip(rgb, entry["rgb"], strict=True))
            if best_d is None or d < best_d:
                best, best_d = k, d
        if best is not None and (best_d <= MERGE_DISTANCE or len(entries) >= MAX_PALETTE):
            owner[rgb] = best
            entries[best]["cells"] += n
        else:
            owner[rgb] = len(entries)
            entries.append({"rgb": rgb, "cells": n, "cover": 0.0})
    rows, painted, total = [], 0, 0
    for y, row in enumerate(tokens):
        line = []
        for x, token in enumerate(row):
            if applies[y][x] not in applies_chars:
                line.append(" ")
                continue
            total += 1
            if token[3] == "0":
                line.append(".")
                continue
            k = owner[_rgb(token)]
            entries[k]["cover"] += int(token[3], 16) / 15
            painted += 1
            line.append(PALETTE_LETTERS[k])
        rows.append("".join(line))
    palette = {
        PALETTE_LETTERS[k]: {
            "color": _hex(e["rgb"]),
            "cells": e["cells"],
            "coverage": round(e["cover"] / e["cells"], 2) if e["cells"] else 0,
        }
        for k, e in enumerate(entries)
    }
    return {
        "rows": rows,
        "palette": palette,
        "painted_fraction": round(painted / total, 3) if total else 0.0,
    }


def summarise(reply: dict) -> dict:
    """read_map_layers' answer from the bridge's map_layers reply."""
    gw, gh = int(reply["grid"]["w"]), int(reply["grid"]["h"])
    land = decode_land(reply["land"], gw)
    if len(land) != gh:
        raise ValueError(f"map_layers has {len(land)} land rows, expected {gh}")
    flat = "".join(land)
    cells = gw * gh
    land_cells = sum(1 for c in flat if c != ".")
    size = reply["map_size"]
    out: dict = {
        "grid": {"w": gw, "h": gh, "cell": round(int(size["w"]) / gw, 1)},
        "map_size": size,
        "water_level": round(float(reply["water_level"]), 3),
        "land": land,
        "land_fraction": round(land_cells / cells, 3) if cells else 0.0,
        "river_cells": flat.count("~"),
        "lake_cells": flat.count("o"),
        "legend": {
            "land": ". sea, # land, ~ some freshwater (a river, or a lake's edge), o lake",
            "ground": "' ' sea, '.' unpainted land (the theme's ground texture), letters: palette",
            "sea_tint": "' ' land, '.' untinted sea, letters: palette",
        },
    }
    if reply.get("ground") is not None:
        out["ground"] = palette_grid(decode_colours(reply["ground"], gw), land, "#~o")
        if reply.get("ground_base"):
            out["ground"]["unpainted_color"] = reply["ground_base"]
    if reply.get("tint") is not None:
        out["sea_tint"] = palette_grid(decode_colours(reply["tint"], gw), land, ".")
    return out
