# Changelog

Versions follow major.minor.patch.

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
