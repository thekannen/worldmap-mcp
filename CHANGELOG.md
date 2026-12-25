# Changelog

Versions follow major.minor.patch.

## 0.5.1 — 2026-12-24

- Linux: **Connect Claude Desktop** now works there, and the Linux download
  includes its shortcut. Not yet tried with the Claude Desktop for Linux beta.
- When the mod and your AI app's side are different versions, the Worldmap MCP
  panel in Wonderdraft says which one is older, with a **How to update**
  button, and your assistant is told how to update it.
- Fixed: with a newer mod than program, the advice was to reinstall the mod,
  which would have put the older one back.

## 0.5.0 — 2026-12-24

- Works with the Symbols mod: symbols your assistant places follow the rules
  you set there (on land, off paths, in the middle of grid cells, tinted with
  the sea's color), and it says how many were taken back. `symbol_rules` reads
  and changes the rules; `mod_rules=false` places a symbol exactly where asked.
- Works with the Hex Crawl mod: `hex_crawl` numbers the grid's cells and tracks
  explored ones, `mark_cells` reveals and hides them, and `export_player_map`
  exports the map with every unexplored cell covered, as a picture or, with
  UVTT Export, a Universal VTT file.
- Exports that replace a file now fail if the new one was not written, instead
  of reporting the old file as the result.
- New skill `worldmap-region`: make a regional or detail map of part of a
  larger map, at the right scale and in the same look.
- `check_map` also finds rivers that end nowhere, settlement names across a
  river or lake, and settlements that are mostly far from water.
- More map-making advice: legends, roads that run off the map, and rebuilding a
  map from a picture of it.
- Fixed: on big maps, `create_detail_map`, `export_map` and `check_map` failed
  with "Bridge did not answer in time" while Wonderdraft was still working.
- Fixed: on Retina Macs some rivers stopped with "the mouse moved over
  Wonderdraft" while the mouse was still.
- Setup steps: switch the mod on in Cartouche (a new mod starts switched
  off), where the Connect shortcuts are, and what to do the next time.
- When nothing answers, the message says to check that the mod is switched on
  in Cartouche and restart Wonderdraft.

## 0.4.1 — 2026-12-14

- Fixed: Wonderdraft could close without warning when a map was opened, or
  a new one made, just after another. Worldmap MCP now waits until the new
  map has finished loading, and `open_map` returns once the map can be used.
- A program for Intel Macs too. Cartouche offers the build for your Mac's
  processor. On Intel Macs Worldmap MCP uses cryptography 48.0.1, the last
  release for them, so `uv tool install` there no longer needs to compile it.
- A program for 64-bit Linux (Ubuntu 22.04 or later), with executable
  `.command` shortcuts. Cartouche 1.2.1 offers it on Linux.

## 0.4.0 — 2026-12-13

- A program for Macs with Apple silicon, with `.command` shortcuts.
  Cartouche 1.2.1 offers the build for your computer; the release `mod.json`
  lists every build.
- On macOS and Linux, the update notice recognises a program Cartouche
  installed and links the download for your computer, and `install` sees a
  running Wonderdraft.
- Fixed on macOS: map, export and picture paths were refused unless they
  had a drive letter, so nothing could be saved, opened or exported. Full
  paths from `/` work, with the same refusals as on Windows.
- Fixed: installed from Cartouche, nothing wrote the bridge token, so every
  tool said "No bridge token". The Connect shortcuts now write it when there
  is none, and keep an existing one; restart Wonderdraft afterwards.

## 0.3.1 — 2026-12-11

- Works with the Thin Rivers mod: `carve_river` takes widths down to the
  river tool's own smallest width, read live from Wonderdraft: 2 px as it
  ships, 1 px with Thin Rivers on. Widths below it are refused with the
  range. `get_status` reports it as `river_width`, and lists `thin-rivers`
  under `mods`. The terrain skill starts sources and streams at 1 px when
  thin rivers are available.

## 0.3.0 — 2026-12-06

- Install from Cartouche (1.1.0 or later): the mod comes with the Windows
  program, which Cartouche installs only after the community list has
  approved its file, and never starts. Open it with the mod's "Program
  folder" button and run a Connect shortcut.
- Connect Claude Desktop, Cursor and VS Code, besides Claude Code and Codex
  (`register claude-desktop|cursor|vscode`, and shortcuts). Claude Desktop
  and Cursor have their config file edited: it shows the file, asks first,
  backs it up and changes only its own entry. VS Code uses its own add
  command. These three are untested in those apps.
- When Cartouche installed the program, the update notice says to update
  through Cartouche, and "Install the bridge" has nothing to do.
- Fixed: adding a label right after an undo could be reported as not
  created, although it was.

## 0.2.0 — 2026-12-06

First public release of Worldmap MCP: an MCP server that drives a running
Wonderdraft through a Cartouche mod.

- Map tools: new, open, save and export maps; sketch, import or generate
  land and roughen its coasts; rivers, lakes and shallows; symbols,
  scattering and symbol layers; paths, regions, labels, boxes, windroses,
  the frame, grid and scale bar; map style, water, palettes and themes;
  undo and redo.
- Reading the map back as text (`read_land`, `read_map_layers`, the list
  tools) and checks (`check_map`, `check_layout`).
- Map-making procedures (`get_skill`), shipped in the mod as well, so a
  Cartouche update of the mod updates them.
- Optional support for the UVTT Export and Advanced Layers mods.
- Custom asset packs: their symbols, mountains, trees, fonts, textures and
  path and border styles, by the names the list tools give or by bare name.
- A Worldmap MCP panel in Cartouche's mod dock: pause AI edits, undo the
  assistant's last step, screenshots and logging settings.
- The bridge listens on 127.0.0.1 only, with a per-install token.
- A daily update check: `ping` and `get_status` say when a newer release is
  out and how to update (`WORLDMAP_MCP_UPDATE_CHECK=0` turns it off).
- Security policy, privacy page and known limitations.
