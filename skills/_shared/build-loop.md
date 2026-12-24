# Build loop

The order to build a world or regional map in, where to stop, look and
save, and what "finished" means. Each stage builds on the ones before it:
rivers need the ranges they rise in, towns need the rivers they sit on,
labels need everything else.

In the first training round every map stopped after the land, a range, a
river and some labels: no frame, no title, no scale bar, blob-shaped land.
Each stopped well short of this loop's end. Work through every stage.

## Before anything

1. `ping`, then `get_status`. If a map is open with unsaved changes, it may be
   the user's: ask before touching it. Build on a new map (`new_map`) unless
   the user says to work on this one. If `drawing` is false, Wonderdraft's
   window is minimised or the screen is locked: land, rivers and screenshots
   need it drawing, so say so and stop rather than building half a map.
2. Plan with [art direction](../worldmap-art-direction/SKILL.md) and write the
   plan in your reply before the first edit.
   A closer map of part of an existing one starts with
   [region](../worldmap-region/SKILL.md) instead: it takes the place of
   stages 1-4. A map redrawn from a picture of it starts with
   [landmass](../worldmap-landmass/SKILL.md), section 7.
3. **Say which way you went.** If the brief leaves open something that changes
   what you build (the kind of map, its scale, the climate) and the user is
   there to answer, ask once, in one round of at most five questions. If the
   brief settles it, or nobody can answer, decide, and state your choices in
   one line. Never stop mid-build to ask what you could decide.

## Stages

Read each stage's skill before its first edit, even if you read it before:
the rules that matter are in the skill, not in memory.

| # | Stage | Skill | Main tools | Gate before moving on |
|---|---|---|---|---|
| 1 | Canvas, theme and frame | [landmass](../worldmap-landmass/SKILL.md) | `new_map`, `set_frame` | frame on |
| 2 | Land, coasts and islands | [landmass](../worldmap-landmass/SKILL.md) | `fill_land` or `import_land`, `roughen_coast`, `read_land` | shape numbers in range; coast broken |
| 3 | Water and coast look | [landmass](../worldmap-landmass/SKILL.md) | `set_map_style`, `set_water_color` | pale sea |
| 4 | Ranges and hills | [terrain](../worldmap-terrain/SKILL.md) | `scatter_symbols` (spine) | no `symbols_in_sea` |
| 5 | Rivers and lakes | [terrain](../worldmap-terrain/SKILL.md) | `carve_river`, `fill_land(erase=true)` | each river source to mouth |
| 6 | Forests | [terrain](../worldmap-terrain/SKILL.md) | `scatter_symbols` (area) | patches, not wallpaper |
| 7 | Settlements, roads, realms | [settlements](../worldmap-settlements/SKILL.md) | `place_symbols`, `draw_path` (route), `add_region` | towns on water |
| 8 | Ground colour, shallows | [finishing](../worldmap-finishing/SKILL.md) | `fill_color`, `paint_area`, `shade_shallows` | no hard edges; pale band |
| 9 | Labels | [labels](../worldmap-labels/SKILL.md) | `add_label`, `check_layout` | `check_layout` clean |
| 10 | Title, scale bar, compass | [finishing](../worldmap-finishing/SKILL.md) | `add_box`, `add_label`, `set_scale_bar` | all present |
| 11 | Check and review | [visual review](../worldmap-visual-review/SKILL.md) | `check_map`, `export_map` | `check_map` `ok`; rubric passes |

Colour comes after the symbols, so they are all in place when you judge it.
Labels come late: placed early, they box in everything after them.

## At the end of every stage

1. **Look.** `screenshot(fit_map=true)` for the whole map; a zoomed
   `screenshot(rect=[x, y, w, h])` where detail matters.
2. **Measure** where a tool can: `read_land` after the land (its
   `land_fraction` and each landmass's `hull_fill` and `elongation`),
   `check_map` after the terrain and again at the end, `check_layout` after
   the labels.
3. **Gate.** If the stage's gate fails, fix it now: later stages hide
   problems, they don't solve them.
4. **Save.** `save_map` after every stage. The first save needs a path; use
   the one the user gave, or ask.

If a stage has gone wrong, undo it (`undo`, or reopen the last save) and redo
it rather than patching it for ever. Redo a stage at most twice, then take the
better attempt and move on.

## Quote the checks; never summarise them

`read_land`, `check_layout` and `check_map` answer with numbers and a verdict.
Report what they returned: `check_map` says `ok: true` or lists findings, and
a finding stays a finding until it is fixed or you say plainly why you are
leaving it. Never summarise a check as "clean" or "looks good" while it
returns findings, and never skip one because the screenshot looked fine: the
first training round's maps looked finished to their builders and failed on
exactly what these checks measure.

## A map is finished only when

- every stage above has run, in order;
- the frame is on, and the map has a title and a scale bar (they are not
  optional: a map without them looks unfinished);
- `check_layout` is clean, or reports only overlaps you chose to keep;
- `check_map` returns `ok: true`, or each remaining finding is named in your
  report with the reason it stays;
- the [visual review](../worldmap-visual-review/SKILL.md) passes the rubric;
- the map is saved (`save_map`) and exported (`export_map`).

Then report: the plan's choices, the checks as they returned, the rubric
scores, and the saved and exported paths.

## Working rules

- Coordinates are map pixels, origin top-left, y grows down. `get_status`
  gives the map size.
- Never guess a symbol texture: take it from `list_symbol_assets`.
- Place symbols in batches (`place_symbols`, `scatter_symbols`), not one call
  each: one undo step per batch.
- The map is shared: re-read it (`list_symbols`, `list_labels`,
  `screenshot`) before saying what is on it.
- Some changes are not undoable (frame, water colour, style sliders, themes):
  they return the previous values; note them in case you need them back.
