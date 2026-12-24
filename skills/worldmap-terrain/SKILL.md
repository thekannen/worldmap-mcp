---
name: worldmap-terrain
description: Use when adding the terrain of a Wonderdraft map - mountain ranges and hills, rivers and lakes, and forests - after the land is drawn.
---

# Terrain: ranges, rivers, lakes, forests

Terrain is a system, not a scatter. High ground makes the rivers, rivers
make the lakes and the green valleys, and the wet side of a range carries
the forests. When each piece follows from the one before, the map explains
itself; when they are placed independently, viewers notice at once (rivers
running uphill or splitting, mountains in a ring, forests as wallpaper).

In the first training round, ranges came out as a single file of identical
peaks (hand-placed with `place_symbols`), peaks spilled into the sea, a named
pass was only a label with mountains running straight through it, rivers rose
on flat land, and a lake had two broken outlets.

Status: drawn from old maps, drafting manuals, tutorials and river and lake
measurements; revised after training round 1.

Follow the [build loop](../_shared/build-loop.md); the numbers are in the
[style bible](../_shared/style-bible.md). Start by reading the land:
`read_land(columns=64)` gives the landmasses, their coasts and a grid to
plan on.

## 1. Mountain ranges

Ranges run along an axis, toward one side of the land, leaving a broad
lowland. Biggest and densest on the spine, smaller on the flanks, hills
outermost, reaching into the lowland.

Where: on a region or continent the highlands lie toward one side; on an
island a central spine down its length is normal. Ridges and rivers
interlock like two combs: each valley between two ridges carries a river,
each ridge divides two rivers' basins. Plan them together.

1. Find the sets: `list_symbol_assets("mountain", sets=true)`. Pick one
   mountain set and its matching hills set (same style family).
2. Size them with `symbol_width`, not a guessed scale: the spine's mountains
   about 3-5% of the map's width (on 1920 px, 60-90 px). Texture sizes differ
   tenfold between sets, so a scale that suits one set buries the map in
   another. Keep that width for every range on the map.
3. Draw each range's spine as a gently curving line of 3-6 points, inside the
   land, following the plan. Long ranges bend; they are not straight rulers.
   A spine ends inside the land, tapering out; it does not run edge to edge
   across the map unless the land itself runs off both edges there.
4. **Every range** goes down with the spine mode, never as a row of
   `place_symbols` (a single file of same-size peaks is the commonest failure
   there is). Lay it in one call:
   `scatter_symbols(spine=[[x, y], ...], width=W, set=mountains, foothills=hills, count=N, spacing=S, symbol_width=D, seed=...)`.
   - width (half-width) about 5-10% of the map's width for a major range,
     3-5% for a minor one;
   - spacing about half a mountain's drawn width, so they overlap like
     scales;
   - count about one mountain per spacing-squared of range area: start with
     100-150 for a major range and check the reply's `placed`.
   - The range tapers on its own: narrower, with peaks down to half size,
     over the first and last quarter of the spine. Only a range that runs
     off the map edge wants `taper=false`.
5. Keep the range on land: its spine at least its `width` back from the
   coast, so the foothills stop at the shore. **A range beside a coast** (the
   rugged side's high ground) runs parallel to it: add `coast_inset=120-200`
   (more than `width`) and the tool moves your rough spine onto a line that
   far inland, following every bend of the coast; the reply's `spine` is the
   line it used (keep it for the woods, rivers and the range's label). Round
   4's ranges were straight bands through the middle; a coastal range that
   follows the shore reads as grown. Then `check_map()`: a
   `symbols_in_sea` finding means peaks are standing in the water; delete
   them (`delete_items(kind="symbols", rect=...)`) or pull the spine inland.
6. **A pass is a gap.** A named pass, or a valley where a river or road
   crosses, is drawn by splitting the range: two spine calls whose ends stop
   at least three mountain widths apart, then the road or river through the
   gap. A label over unbroken mountains is not a pass. A branch ridge is a
   second, shorter spine.
7. Hill country and lone hill groups in the lowland: lay them in clumps with
   open land between, not as an even sprinkle:
   `scatter_symbols(area=[...], set=hills, count=30-80, cover=0.25-0.4, symbol_width=D*0.6)`.
   Lone peaks only for a volcano.
8. Look. Range sizes should fall off outward; the coast should stay readable
   where mountains meet the sea.
9. A volcano is one cone, not a range: `list_symbol_assets("volcano")` and
   place a single one, with a short river or two running off its flanks to
   the sea. With no volcano symbol loaded, make it read as one anyway: a
   single large peak alone (no snowy range round it), a dark scorched patch at
   its summit and down one flank (`brush_stroke(tool="ground", color="#4a2a22")`),
   and a ring of small peaks or hills round its foot.

Never cover the whole land with mountains; never ring the coast with them.

## 2. Rivers

Rivers rise in the ranges and run down the valleys to the sea, a lake or a
larger river. They merge, never split, and never cross a spine.

1. Every river rises in high ground (a range, hills, or a lake), never on a
   flat plain. Plan the drainage first, in words: the main river (rising near the range
   and reaching a coast, often the far one: real rivers run about twice as
   long as their source's distance to the nearest coast), 3-8 short rivers
   from the range to the near coast, and 1-3 tributaries per long river.
2. Main river: `carve_river(points, widths=[2, 3, 5, ..., 10], roughness=2, meander=0.4)`,
   from source to mouth, 6-15 points following valleys between hill groups,
   ending exactly on the coast at the head of a bay. `widths` gives one
   width per point, rising from 2 at the source to 8-12 at the mouth, so the
   river grows as it gathers water (one `width` for all reads as a canal).
   The smallest width is `get_status` `river_width.min`: 2, or 1 when a mod
   that allows thinner rivers (such as Thin Rivers) is on. With 1, start
   sources and small streams at 1; widths below the minimum are refused.
   Meander more in the lowland half: if needed, carve the lowland stretch as
   its own call with `meander=0.5-0.6` continuing from the last point.
3. Tributaries: `carve_river` with `width` 2-3 smaller than the river they
   join, ending exactly on that river's course. Join at 50-90 degrees,
   pointing downstream (a Y that opens upstream). Never a right angle back
   against the flow.
4. Short coastal rivers: `width=3-6`, 3-6 points, fairly direct.
5. Bends are gentle. A stretch should be only about 15-30% longer than a
   straight line; tight loops (meander above 0.7) on at most a tenth of a
   river, and only on flat land.
6. Never from sea to sea, never forking downstream (a small delta at a flat
   mouth is the only exception), never through a range's spine except at a
   gap.
7. Look at each river after carving: `screenshot(rect=...)` around it. Then
   `check_map()`: `loose_rivers` names each river that reaches no water, with
   the gap from its `end` to the nearest `water`.

Wet and dry sides: the windward side of the main range gets most of the
rivers; the far side a few short ones, or a river that wanders far to reach
the sea.

## 3. Lakes

Every freshwater lake sits on a river and has exactly one outlet; a lake
with none is a salt lake in a dry basin.

1. Carve the river first, as **one `carve_river` call through the lake**:
   from its source, across where the lake will be, on to its mouth. Two
   separate rivers meeting at a lake leave broken ends and a second outlet.
2. Draw the lake over it: `fill_land(points, erase=true, roughness=0.4)`, an
   outline about 2:1, longer along the valley in hills, rounder on plains.
   The river then runs in and out of it on its own.
3. One lake dominates; others shrink (the second about half the first).
4. For a small lake on a river, `add_lake([[x, y]], size=60-200, roughness=0.3-0.6)`
   centres a lake on the river with its own natural shore (several points:
   several lakes, one undo step). Low roughness gives a round tarn, high a
   ragged lake with inlets.

## 4. Forests

Forests are patches with edges and open land between, not wallpaper: on a
regional map 3-8 patches of different sizes, in valleys, on flanks and on
the wet side, thinning toward dry land and high peaks.

1. Find tree sets: `list_symbol_assets("tree", sets=true)` (and searches like
   `"pine"`, `"oak"`, `"palm"`). One style; two or three species. Pines for
   cold or high ground, broadleaf for temperate lowland, palms for the
   tropics.
   With the Symbols mod on, trees in water are taken back (`taken_back` in the
   reply): fine at a ragged coast, but many mean the outline runs into the sea.
2. Lay each forest in one call with the forest mode:
   `scatter_symbols(area=[irregular outline], textures=[mixed], count=N, spacing=S, symbol_width=D, forest=true)`.
   It thins the trees toward a ragged edge, leaves a few outliers beyond it
   and a clearing or two in a big wood. Without it the trees come out evenly
   spaced: a slab or a dot grid.
   - `symbol_width` about 1.2-2% of the map's width (24-38 px on 1920): a
     forest of trees 10% of the map wide merges into one white mass;
   - some sets are too small for that: Wonderdraft caps the scale at 1, and
     inked_oak, inked_pine, penciled_oak and penciled_pine are only 17-19 px
     wide there, hatch_pine 23. Then the reply's note says the width
     can't be reached and gives the drawn width: accept it, set spacing to
     about half of it and raise count, or pick a set that reaches 30 px
     (hatch_oak, hatch_ash, brushed_spruce; inked_palm for the tropics).
     `symbol_width` sets the width only: a tall, narrow set (inked_sequoia is
     nearly four times as tall as wide) comes out as towering trunks, so
     keep to trees about as tall as they are wide;
   - spacing about half that width (the tool raises it if it is less);
   - count about the outline's area divided by spacing squared, times 0.6.
3. In the round-2 training builds, forests were solid slabs, puffballs and
   dot grids every time the trees were too big or evenly spaced; `check_map`
   reports oversized trees and mountains as `oversized_symbols`.
4. Line-art sets (inked, penciled, hatch) suit the pale atlas look; an
   uncoloured set reads as white blobs on a coloured map.
5. Not regimented: never forests as straight columns or rows of trees, and
   never one solid round blob. An irregular outline with points in and out,
   like a coast, gives a forest edge that reads as grown.
6. Vary the patches: one round a lake, one along a river, one up a mountain
   flank, one filling between range and coast. Do not repeat one shape.
7. **Foothill woods** along each range, as Wonderdraft's own generator draws
   them: `scatter_symbols(spine=<the range's spine>, width=<its width>, set=pines, forest=true, count=40-100, symbol_width=D)`.
   With a spine, forest=true lays trees just outside the range's foothills,
   in stretches that break off and change sides, clear of the mountains.
   Do it after the range; give more count on the wet side's range.
8. Scattered woods in open country: `cover=0.2-0.35` on an area (clumps of
   different sizes, open land between) instead of forest=true.
9. Keep trees off rivers and out of town sites: after placing, check
   rivers with `screenshot(rect=...)` and delete trees on them
   (`delete_items(kind="symbols", polygon=[...])` follows a river's bank).

## Checks

- Ranges laid with the spine mode, along axes, toward one side, sizes
  falling off outward and tapering at the ends; a coastal range follows its
  coast inland; lowland left; a gap at every pass.
- Foothill woods beside the ranges; hills and open woods in clumps.
- `check_map` has no `symbols_in_sea` and no `oversized_symbols` finding.
- No range runs edge to edge across the map unless the land does.
- Every river rises in high ground and ends at the sea, a lake or a river;
  none splits or crosses a spine; tributaries join pointing downstream.
- Each lake has one outlet.
- Forests are distinct patches with gaps; none on rivers.
- More rivers and forest on the wet side.
- `save_map`.

Then place towns, roads and realms with
[worldmap-settlements](../worldmap-settlements/SKILL.md).
