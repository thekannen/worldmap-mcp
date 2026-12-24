---
name: worldmap-finishing
description: Use when colouring the ground and finishing a Wonderdraft map - colour, title, scale bar, compass, frame, final clean-up and export.
---

# Finishing: colour, title, scale, compass, export

Finish is what makes a map look made rather than generated: a crisp coast
with a pale halo, restrained colour blended without hard edges, a title in
an empty corner, a small scale, one compass at most, a frame. Old plates
used three to five such elements; more than that crowds the map.

The frame, a title and a scale bar are not optional. In the first training
round not one map had them, and every map scored at most 2 of 5 on finish
for it; it was the single commonest failure.

Status: drawn from old maps, drafting manuals and tutorials; revised after
training round 1.

Follow the [build loop](../_shared/build-loop.md); colours and ornament
budget are in the [style bible](../_shared/style-bible.md).

## 1. Ground colour (after the symbols, before the labels)

Colour after every symbol is placed, so you judge it against the finished
terrain.

1. Base: `fill_color(color, tool="ground")` with a pale warm ground
   (parchment, pale sage or pale ochre). Keep it close to paper. fill_color
   leaves the trees and mountains in the old ground's colour: run
   `resample_symbols()` after it (one undo step) so they take the new one.
2. Zones, two or three related colours at most: a slightly greener tone on
   the wet side and along rivers, a warmer ochre or tan on the dry side and
   in hill country, a cool grey-white for snowy high ground. A whole zone
   in one go: `paint_area(outline, color, feather=80-150, opacity=0.4-0.6)`,
   a soft-edged patch (its trees and mountains take the colour too).
3. Blend: no hard edges. Along each boundary, soft strokes:
   `brush_stroke(tool="ground", points, size=150-400, color, opacity=0.3, brush="cloud_circle")`,
   overlapping, with irregular curves rather than ruler lines, until the
   change is gradual. Low opacity builds up where strokes cross; many short
   strokes beat one long one. `read_map_layers()` shows the ground colours
   as they are painted, to check a zone took.
4. A faint darker tone under forests and along rivers, a similar tone under
   the ranges so mountains do not look pasted on.
5. Look at the whole map: colour should support, not shout. Strong colour
   only on small important things.

## 1b. Sea, coast band and edges

Check the sea now, against the finished land. On the default look:
`set_water_color(hue=-0.2, saturation=-0.2, value=0.25, stain=0.15)`,
`set_map_style(coastline_style="Three-Tiered", coastline_color="#3f5f70a0", coastal_fx_distance=14, vignette=0.25)`.
That gives a pale grey-green sea with blue-grey water-lining along the
coast, the look of the reference charts. Then the **pale shallow band**:
`shade_shallows(color="#cfe6dc", width=80-160, strength=0.4-0.6)` paints a
light band along every coast fading out to sea, in one undo step. Round-3
judges marked the skilled maps down for lacking it; run it once the land is
final (it follows the coast as it is). Every round-3 map was marked down
for a dark, muddy sea under a heavy vignette; `check_map` names them
`dark_sea` (rendered brightness under 145 of 255) and `heavy_vignette`
(above 0.5). Another tradition may want a strong sea: say so and keep it.

## 2. Final clean-up

- Trees on rivers or roads, symbols hanging into the sea, half-erased specks
  of land: find them with zoomed `screenshot(rect=...)` and remove them
  (`delete_items`, `fill_land`, `fill_land(erase=true)`).
- Empty patches of land that look unfinished: a few hill or grass symbols,
  or a small forest, not an even sprinkle.

## 3. Title (required)

1. Find the emptiest corner or stretch of open sea that does not hide land
   that matters: `read_land` shows the water.
2. Optionally a panel: `add_box(rect, style, tint)` with a style from
   `list_styles` (keep it modest, about 5-12% of the map's area at most).
3. `add_label` for the title in the display face, its main name no taller
   than about 3% of the map's height (size about 30-50 on a 1080 px tall
   map), with a smaller subtitle if the brief has one.

## 3b. Legend

For a regional or local map, and any map whose symbols need explaining:

1. List what the map uses: one symbol per settlement rank, then roads, rivers,
   borders, special sites. 5-10 rows; leave out what explains itself.
2. `add_box(rect, style)` in an empty corner, big enough for the title and
   the scale bar too, so that they share one panel.
3. One row each, evenly spaced: the same texture as on the map
   (`place_symbols`, all about one row high; inside a box they draw on top),
   or a short `draw_path` in the road's or border's own style, then
   `add_label` to its right, names starting at one x.
4. `screenshot(rect=...)` of it: every row readable, nothing over the edge.

## 4. Scale bar (required)

`set_scale_bar(x, y, width, segments=4-5, segment_distance=round number, units="Miles" or "Leagues", numbers="ends")`
in a corner, small (about 10-15% of the map's width), with colours and font
matching the labels. Choose round distances that fit the plan's scale: the
whole map is about 20-60 miles across for a valley or a small island
group, 200-800 for a kingdom or coast, thousands for a continent. A small
vale with a 500-mile scale bar (round 2) reads as wrong.

## 5. Compass or windrose

At most one, in open sea, modest:

- a compass emblem: `list_symbol_assets("compass")`, then `place_symbol`
  at about 5-10% of the map's width across; or
- a windrose for a sea-heavy, nautical map:
  `add_windrose(x, y, color, opacity=0.15-0.3, fade_out=true)`, centred in
  open sea.

Figures (ships, sea creatures) only in large empty seas, away from coasts
and labels, 0-2 of them, and only from loaded packs
(`list_symbol_assets("ship")`).

## 6. Frame and edges (required)

The frame went on at the start (`set_frame(enabled=true)`); if it is off, turn
it on now. Check it again: no town, label, title or scale bar hides under
it. `check_map` names those as `under_frame`: move them inward. `set_frame(scale=...)` to fit. A light vignette
(`set_map_style(vignette=0.2-0.4)`) is a style choice, not a rule.

## 7. Check, then export

1. `check_map()`. It must return `ok: true`, or name each finding you are
   leaving and why: quote it, never call it clean. `no_frame` and
   `no_scale_bar` mean this skill is not done.
2. `save_map`.
3. `export_map(path, format="png")` (or `upscale=true` for print). Ask the
   user before replacing an existing file.
   For a hex crawl or a map the players uncover as they travel, with the Hex
   Crawl mod on: number the grid with `hex_crawl(show=true)`, mark what they
   have seen with `mark_cells`, and hand them `export_player_map`, never the
   full export.
4. Look at the export at full size, then judge it with
   [worldmap-visual-review](../worldmap-visual-review/SKILL.md).

## Checks

- Land and sea pale; colour restrained and blended, no hard edges.
- Crisp coast edge with a pale water band (`shade_shallows`).
- Title in an empty corner or open sea, modest.
- Scale bar small, in a corner, round distances.
- At most one compass or windrose; 3-5 ornaments in all.
- Nothing under the frame; no stray marks.
- Saved and exported.
