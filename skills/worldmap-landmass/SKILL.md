---
name: worldmap-landmass
description: Use when drawing the land of a Wonderdraft map - the canvas and frame, the main landmass, its coasts, bays and islands, and the water and coast look - or when redrawing a lost map from a picture of it (PNG, JPEG, scan).
---

# Landmass, coasts and islands

The coastline is the first thing a viewer reads and the hardest to fix
later, since every symbol, river and label is placed against it. Real coasts
are uneven: long calm runs beside stretches broken into bays, inlets and
islands, rugged where high ground meets the sea. A coast with the same
wiggle all round, or a round or square blob of land, is the surest sign of a
made-up map.

In the first training round every landmass came out as an ellipse, a
stadium or a rectangle, drawn from sketches of 8-15 points, and two island
maps left 88% of the frame as empty sea. This skill exists to stop both.

Status: drawn from old maps, tutorials and coast measurements; revised after
training round 1.

Follow the [build loop](../_shared/build-loop.md); the numbers are in the
[style bible](../_shared/style-bible.md).

## 1. Canvas, theme, frame

1. `new_map(width, height, theme)` at the size the plan chose.
2. `apply_theme` if the plan picked parts of another theme (save first: it
   is not undoable).
3. `set_frame(enabled=true, style=...)` now, not at the end, so no land is
   drawn where the frame will cover it. A frame is part of a finished map.

## 2. Decide where the land meets the frame

- **A coast or a kingdom on a coast:** the land runs off the map edge on its
  landward side, and the sea fills the other side. A kingdom drawn as a box
  of land with sea on all four sides reads as an island, not a coast.
- **An island map or archipelago:** all land inside the frame, sea all round,
  and the islands together filling 25-55% of the frame. A few small islands in
  an empty frame read as unfinished: make the islands bigger, or the map
  smaller (`resize_map`), until they fill it.
- **A continent:** may touch two or more edges; one main landmass.
- **An inland region:** land fills the frame; lakes and rivers carry the water.

## 3. Sketch the main landmass: never an ellipse or a rectangle

`fill_land(points, roughness, seed)` breaks every edge of your sketch into a
natural coast, but only at the scale of that edge: the big bays and capes
must already be in your points. A sketch of a dozen points round an oval
comes back as an oval with fuzz.

Build the outline with **at least 30 points** for a main landmass (40-60 for a
continent), like this:

1. Draw the long axis first: the land about 2:1, its mass off-centre (more
   land toward one end).
2. Walk round the outline, a point every 3-5% of the map's width. Do not keep
   the same distance from the centre: push points out for capes and a long
   peninsula or spit, pull them in hard for bays.
3. Put in 2-4 **big bays**, each a real bite into the land: its depth at least
   a third of its mouth, its sides several points long.
4. Make one or two sides **rugged** (the side facing open sea with high ground
   behind): more points, sharper in-and-out. Keep the others calm: longer
   runs, gentle curves, few points.
5. No straight runs longer than about 10% of the map's width, no right-angle
   corners, unless the land runs off the map edge there.

Then `fill_land(points, roughness=0.5)`; for the rugged side, about 0.6-0.7 as
its own overlapping `fill_land`. Cut inlets on the rugged side with
`fill_land(points, erase=true)`: narrow, wide at the mouth, tapering inland,
some splitting in two.

Or, for the main landmass when nothing else is on the map yet,
`import_land(outlines=[your outline, each island's], roughness=0.5-0.7)`:
it turns the sketch into a natural heightfield whose coast follows your
outline with bays, capes and islets of every size (an outline inside
another is a lake). It replaces all land, in one undo step.

**Then roughen every coast:** `roughen_coast()` (defaults: out, roughness
0.4, size 128) stamps Wonderdraft's noisy coast brush all along the shore in
one undo step. Through round 4 every coast drawn from a sketch alone still
read as a smooth blob at full size; this is the step that fixes it. Look; if
it is too much, `undo` and try `size=64`. `direction="both"` crumbles a coast
into rocks and pools, for the rugged side only (`rect=[...]`).

**Check the shape in numbers.** `read_land()`. For each landmass wholly
inside the frame it reports `hull_fill` (how much of its convex outline the
land fills) and `elongation` (long axis over short):

| | Real land | Redraw if |
|---|---|---|
| `hull_fill` | 0.45-0.90, median 0.75 | above 0.88 while `elongation` is under 1.5, or above 0.93 |
| `elongation` | median about 1.9 | under 1.3 for the main landmass |

A blob fails these (an ellipse fills about 0.95 of its hull). If it fails,
cut deeper bays with `fill_land(erase=true)` or `undo` and sketch again; do
not move on. `check_map` reports the same failure as `blob_land`.

`read_land()` also gives each landmass a `coast_ratio`, how much the coast
crinkles: about 1.0 for a smooth drawn outline, about 1.2 for Wonderdraft's
own generated coasts. Under 1.08 `check_map` reports `smooth_coast`: run
`roughen_coast` over that landmass and read again.

A generator start is fine when the brief does not care about the exact
shape: `generate_land(pattern="Continent", water_level=0.4, roughness=0.6)`,
regenerate with new seeds until the shape has bays and a long axis, then
reshape with `fill_land` and `fill_land(erase=true)`. It replaces all land,
so use it before anything else, and check its shape the same way.
Generated and imported land has gentle slopes, so `set_sea_level(level)`
grows or drowns it by its own contours: 0.02-0.05 lower for more land and
broader peninsulas, higher to flood lowland into bays and straits (it barely
moves land drawn with `fill_land`).

## 4. Islands

Islands are not sprinkled, and they are not circles. Nine in ten sit near
larger land, in chains along the rugged coast, trailing off a headland in its
direction, or in a cluster inside a bay.

1. Decide the chain's line and its sizes before drawing: the largest island
   about twice the second, the second about 1.5x the third, then a tail of
   small ones and specks. Never several of the same size.
2. Most islands about 2:1, one in five a long sliver of 3:1 or more, each
   with its own bay or point: 10-15 points for a medium island, 6-8 for a
   small one, 4-5 for a speck. Vary the shapes; a row of round dots reads as
   stamped.
3. Keep most within about five of their own widths of larger land. One lone
   islet far out is allowed, not more.
4. A range that reaches the coast carries on as a line of islands across the
   strait.

For an archipelago, the main island is the largest landmass and gets the
full 30-point treatment of section 3.

## 5. Lakes and inland water

- Fill any accidental inland sea with `fill_land` over it.
- Lakes come with the rivers, in [terrain](../worldmap-terrain/SKILL.md), so
  each one sits on a river with one outlet.
- A strait is erased land (`fill_land(points, erase=true, roughness=0)` for a
  clean channel), never a river from sea to sea.

## 6. Water and coast look

1. `set_map_style()` with no arguments lists the options and current values.
2. A crisp coast edge and a pale band of water-lining outside it, as on old
   charts: `set_map_style(coastline_style="Three-Tiered", coastline_color="#3f5f70a0", coastal_fx_distance=14, vignette=0.25)`.
3. A pale sea: `set_water_color(hue=-0.2, saturation=-0.2, value=0.25, stain=0.15)`
   on the default Worn water (measured: it renders at about 156 of 255; round
   3's seas at 130 were judged dark and muddy). Themes often start with a
   dark sea and a heavy vignette (0.78): fix both now. `check_map` reports
   `dark_sea` and `heavy_vignette`.
4. The pale shallow band comes with the finish (`shade_shallows`, after the
   land is final): the coast effect alone is a thin line, not the band the
   reference charts show.

## 7. Rebuilding a map from its picture

When the user has only a picture of their map. Say first what they get: a new,
editable map redrawn to match, not the old file back. This section takes the
place of sections 2-5 for the land, and the shape numbers do not apply: the
picture decides the shape.

1. `new_map(width, height)` in the picture's proportions, best at its own size.
   A point in the picture times map width / picture width is the map's point.
   Frame on, like the picture's (section 1).
2. Make a second picture of the land alone: white land and black sea, nothing
   else, in the same proportions. Use your own code or image tools, or ask the
   user to paint one. Neither: do step 4 first, then draw the land over the
   trace with `fill_land`. Picking by colour leaves faults, so look at the
   result and mend it: stained corners and names on the sea black; rivers,
   symbols and names on the land white. A lake stays black. Under the frame
   and the title box, carry on the land or sea beside them.
3. `import_land(path=that picture)`. Import never the coloured picture: its
   brightness is read as height, so rivers come out as sea channels and towns
   as pits. Do not `roughen_coast` afterwards; the coast is already the map's.
4. `set_trace_image(path=the coloured picture, scale=map width / picture width, opacity=0.5, sorting="top")`
   and `screenshot(fit_map=true)`: the two coasts should lie on each other.
   If not, mend the land picture and import again before anything else is on
   the map.
5. The rest by the build loop, one stage at a time, the trace image showing
   where: rivers, ranges, forests, towns, roads, borders, names. After each,
   compare with the picture, fix, and `save_map`. Use the nearest symbols and
   fonts this Wonderdraft has and say which differ. Ask about a name you
   cannot read; never guess it.
6. `set_trace_image(clear=true)` at the end. The scale bar comes from the
   picture's, checked as [region](../worldmap-region/SKILL.md) section 1 says.

## Checks (the gate before terrain)

- `read_land`: `land_fraction` at least 0.25 on an island map, about 0.4-0.6
  on a coastal region; the main landmass's `hull_fill` and `elongation` in
  the real range; the largest landmass clearly bigger than the second.
- A coast map's land runs off the map edge on the landward side.
- The rugged side has visibly more inlets and islands than the calm side.
- `roughen_coast` has run: at full size the coast is broken, not smooth.
- Islands in chains or clusters, sizes falling off, no circles.
- No land under the frame; pale sea.
- `save_map`.

Then build the ranges, rivers and forests with
[worldmap-terrain](../worldmap-terrain/SKILL.md).
