# Known limitations

What doesn't work, works only partly, or behaves in a way you might not
expect. Work on a map you can afford to lose, and save often.

## Requirements

- **Windows and Wonderdraft 1.1.8.2**, with Cartouche. Other Wonderdraft
  versions are untested; after a Wonderdraft update, Cartouche switches mods
  off until they list the new version. The program also comes for Macs with
  Apple silicon and for Intel Macs; the Intel build is untested on an Intel
  Mac and carries cryptography 48.0.1, the last release for Intel Macs. It
  also comes for 64-bit Intel/AMD Linux with glibc 2.35 or newer (Ubuntu
  22.04 or later; no Linux ARM build). On Linux it was tested only on
  Ubuntu 24.04 under WSL2, not on a Linux desktop computer or other
  distributions.
- **Claude Desktop on Linux is untested.** Connect Claude Desktop writes its
  config file where the MCP documentation puts it
  (`~/.config/Claude/claude_desktop_config.json`), but was not tried with the
  app, which is a beta for Ubuntu and Debian.
- **Some tools need Wonderdraft's window to be drawing.** While it is
  minimised, the screen is locked or asleep, or a remote desktop is not on
  screen, these are refused: drawing land with the lasso (`fill_land`,
  `edit_land`), carving rivers, screenshots, detail maps and Rest of the Owl.
  Symbols, labels, paths, brushes and the land generator keep working.
  `get_status` reports `drawing`.
- **A dialog open in Wonderdraft** (its welcome screen, a load-errors list, a
  menu) blocks commands until you close it. `get_status` names it.

## Undo

- **Undo keeps Wonderdraft's undo limit**, a preference: 20 steps by
  default. A long build can go past it, and its first steps can then no
  longer be undone. `set_undo_limit` raises it to 64 for the session; a new
  or opened map takes the preference again. Save before big changes.
- **Not undoable, as in Wonderdraft itself:** the grid, frame, theme, layer
  visibility, scale bar, trace image, label presets, undo limit, and the map
  style's colour filter, colour grading and label sharpening. Each tool
  returns the previous settings so they can be set back.
- **`resize_map` can't be undone** and clears the undo history. It and
  `new_map` are refused while the map has unsaved work.
- **Rest of the Owl** can be undone for its roads only. It runs once per map
  and blocks Wonderdraft for several seconds.
- **Undoing a path or region edit** puts that item on top of the others.

## Refused because they closed Wonderdraft in testing

- Multiplane export (`export_map(kind="multiplane")`); normal, 2x and
  heightmap exports work.
- The windrose colour picker through `set_tool_option`; use
  `add_windrose(color=...)`.

## Partly working

- **Regions** are made from outlines, not drawn click by click.
  `add_region(snap_to_coast=true)` follows Wonderdraft's own traced coast,
  which is coarser than the drawn one, so small coves are smoothed.
- **`roughen_coast`** works near the water level; on generated land with
  gentle slopes, `direction="both"` can crumble the coast and lose land.
- **`edit_labels` edits at most 20 labels per call** (each is an undo step).
- **Symbol outlines** (the symbol panel's outline width and colour) are not
  supported.
- **`merge_symbols`** makes one image symbol with no texture name; undo splits
  it again.
- **One scale bar per map**: `set_scale_bar` replaces the existing one.
- **`read_land`** sees land and water only; rivers and lakes drawn with the
  freshwater tools count as land there.
- **`check_map`** can miss a river that stops only a few pixels short of the
  water it should reach, or a wide river that ends nowhere. `not_checked`
  says so when the rivers could not be read.
- **`dump_map` is read-only**: a map can't be loaded back from its JSON.
- **`place_image`** takes your own .png files only, from outside
  Wonderdraft's folders. The picture is kept in the map file, so big pictures
  make big maps.
- **`create_detail_map`** leaves out windroses, boxes, the frame and the
  scale bar, as Wonderdraft's Create Detail Map does.
- **`resize_map(scale=true)`** keeps the map's shape; shrinking without scale
  deletes symbols, paths and boxes left wholly outside the new edges.

## Asset packs

Custom asset packs in Wonderdraft's `assets` folder work: their symbols,
mountains, trees, fonts, ground and water textures and path styles are listed
and used like the built-in ones (tested with Wonderdraft's example pack).
Custom border styles and frames are untested live.

## Not yet tested

- Wonderdraft's edge scrolling preference while the assistant draws rivers.
- Most panels' controls through `set_tool_option`, beyond the grid, water
  and frame panels.
