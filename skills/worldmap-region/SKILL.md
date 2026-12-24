---
name: worldmap-region
description: Use when making a regional, local or detail map of part of an existing Wonderdraft map - zooming in on a country, province or the land round one town, or making the neighbour of a region already made.
---

# A regional map from a larger one

A closer map keeps what its parent shows and adds what the parent was too
small to show. Enlarging gives the first half: the same coast, rivers and
places. Stop there and the region is the country map with bigger trees. The
second half is yours: streams, lakes, villages, lanes and a legend.

Status: written from a first user's account and planning runs. Enlarging, the
coast advice and the checks were tried live on a bare test map (2026-12-16);
not yet proven in a full training build.

Follow the [build loop](../_shared/build-loop.md) from stage 5, rivers: the
land, its ranges and the water look come from the parent. Where a number here
differs from the other skills' (town spacing, places named, a pale sea), this
skill's holds: theirs are for a map started from nothing.

## 1. Work out the scale first

Write these lines in the plan, with the numbers filled in:

| Line | How |
|---|---|
| Parent scale | miles per pixel: `get_overlays()` for its scale bar, checked with `measure([[0, 0], [1000, 0]])`. No scale bar: ask how far apart two places are. Then check it, below. |
| Spacing | the user's, or a day's walk: 15-25 miles |
| Places | 30-50 for settled country, about 15 for wild |
| Area | side in miles = spacing x square root of places: 20 miles and 36 places is 120 miles a side |
| `rect` | that side in parent pixels, centred on the place asked for, inside the map |
| `zoom` | the new width over the rect's width, 10 at most. Aim for 1920-4096 px |
| New scale | parent miles per pixel divided by `zoom` |

**A scale bar can be wrong,** and every distance here hangs on it. Before
using it, hold it against one thing the user knows: the distance or days of
travel between two places (15-25 miles a day on foot), or the size of the
country. Nothing known: say what the bar makes the whole map, in miles, and
ask if that sounds right. A larger map whose size is known settles it too:
measure something both maps show, such as a coast or the distance between two
places, on the larger one and work down, world to continent to country. An
Earth-sized world is about 24,900 miles round at the equator; a flat map of a
whole world is stretched toward the poles, so measure near the equator. Only
a size in words, such as "the continent is 3,000 miles wide"? Work out how
wide the bar makes this map, say what share of the continent that is, and ask
if it fits. If the bar disagrees, tell the user, take their figure and use it
for the new map's bar. Leave the parent's bar alone unless asked.

**How many regions does the country need?** Its land's width and height in
miles, each divided by a region's side and rounded up, then multiplied; leave
out the squares that are all sea. Say the number before choosing the area.

The area follows from the spacing. Choose a larger one and either the places
stand days apart or there are hundreds. If the user fixed both the area and
the spacing, work out the count, say it, and build that many: names get small
past about 50, so use a larger `zoom`.

## 2. Enlarge the parent

With the parent open, never redraw it from a picture.

1. `save_map` the parent if it has unsaved changes and the user agrees; if
   not, offer to save it under another name, since the next step is refused
   while there are unsaved changes. `create_detail_map` replaces the open map;
   it does not change the file.
2. Note the parent's look: `set_map_style()`, `get_overlays()`, `list_labels`
   (fonts, sizes, colours) and the textures in `list_symbols`.
3. `create_detail_map(rect=[...], zoom=...)`.
4. `save_map(path)` under a new name at once, before any edit.
5. `set_scale_bar(...)` with the new scale (its `width` in pixels times miles
   per pixel is `segments` times `segment_distance`) and `set_frame(enabled=true)`: the
   frame, scale bar, boxes and windroses never carry over. Check the bar with
   `measure` between two places that are on both maps.
6. Resize what came over: every symbol and name grows by `zoom`, so at zoom 4
   a 42 px castle is 168 px and an 18 px name is 72. Bring them back to the
   [style bible](../_shared/style-bible.md) sizes with `edit_symbols(scale=)`
   (its scale in `list_symbols` divided by `zoom` gives the parent's size) and
   `edit_labels(size=)`, then move the names back beside their symbols.
   `screenshot(fit_map=true)` to look. Or delete the trees and
   mountains and scatter them again in the same places with the same textures.
7. A coast enlarged many times has small square steps.
   `roughen_coast(size=64, rect=[...])` breaks them up a little; look, and
   leave it if it does not help. Always pass a `rect` along the coast that
   keeps clear of the rivers: without one it frays the rivers' banks. Do it
   now, before anything stands on the shore.

Only a picture of the parent, no Wonderdraft map? Rebuild the parent first
([landmass](../worldmap-landmass/SKILL.md), section 7), then enlarge it. Say
that its rivers and places will be approximate.

**Keep the parent's look.** Same theme, sea, ground colours, fonts and symbol
sets, even where the other skills suggest a paler sea: the two maps are read
side by side. Name any `check_map` finding you leave for that reason.

## 3. Add what the parent was too small to show

Do all five without being asked, and say so in the plan. The user can refuse
one there.

1. **Streams** ([terrain](../worldmap-terrain/SKILL.md), section 2). The
   parent's rivers are now the trunks. Give each 3-6 tributaries and each
   larger tributary 1-3 brooks, all rising in high ground. Widths grow at
   every confluence: brooks at `river_width.min`, streams 3-4, and more
   below each join. The last point lies on the water the stream feeds.
2. **Lakes** (terrain, section 3). One or two on streams, more in wet or
   hilly country, each a different size. None in a dry region.
3. **Settlements** ([settlements](../worldmap-settlements/SKILL.md)). The
   parent's places stay put and keep their names. Fill the whole land at the
   spacing, not only the river: a few towns, then villages and hamlets, every
   city and most towns on water. Leave a gap only where the land explains it.
4. **Roads**. The parent's are highways; add lanes from each village to the
   next town. A region is cut out of a larger land, so roads leave it: on
   every edge that is land, run a road off the map from each town or village
   nearest that edge, the last point on the edge itself, toward the next place
   the parent shows there. Without them the region looks like an island.
5. **A legend** ([finishing](../worldmap-finishing/SKILL.md), section 3b).

For travel off the road, offer a hex grid: `set_grid(pattern="pointed_hex", size=...)`,
its size the pixels in one mile, or in five when a mile is under 16 px.

## 4. Check it as a region

`check_map()`, then read these in what it returned:

- `loose_rivers`: streams that stop short. Each gives the gap: carve it.
- `settlements`: `nearest_px` times miles per pixel is the walk to the next
  place. Compare it with the spacing; move or add places that are far off.
- `dry_settlements`, `label_on_river`: move the place or the name.
- The four corners in a `screenshot(fit_map=true)`: no large empty land
  without a reason.

## 5. The neighbouring region

- Start again from the parent, never from this region: `open_map` the parent,
  then `create_detail_map` with the same size and `zoom`, its `rect` moved by
  exactly one width or height. Same scale, and the parent's rivers meet.
- Streams, lanes and forests you added are not on the parent. Before leaving a
  region, list what crosses each edge: the kind, the position along the edge,
  its width. Give the user that list with the paths, `rect`, `zoom` and scale.
- In the neighbour, draw those first, starting at the same position on the
  shared edge. If the list is lost, open the finished region and read it:
  `list_paths`, `read_map_layers`, and a `screenshot(rect=[...])` of the edge.

## Checks

- The plan has the scale lines of section 1, with numbers.
- The region was enlarged from the parent and saved under its own name.
- Streams, lakes, settlements, roads and a legend are in, or the plan says why
  not.
- Roads run off every edge that is land.
- Every river ends at water; places stand about the spacing apart.
- It looks like its parent; the scale bar agrees with it.
- The user has the edge list, `rect` and `zoom`.
