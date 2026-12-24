---
name: worldmap-settlements
description: Use when placing the towns, cities, roads and realm borders of a Wonderdraft map, after the land and terrain are in.
---

# Settlements, roads and realms

People settle on water and along routes. On real maps a city is five to ten
times likelier than a random spot to sit on a coast, a big river or a lake,
and towns thin out with rank: one capital, a few cities, many towns. Place
them from the geography and the map tells a story; place them evenly and it
looks generated.

In the first training round most towns stood on dry land away from any
water, and an island chain's "main port" stood inland on no shore at all.

Status: drawn from old maps, tutorials and settlement measurements; revised
after training round 1.

Follow the [build loop](../_shared/build-loop.md); the numbers are in the
[style bible](../_shared/style-bible.md).

## 1. Find the symbols

`list_symbol_assets(sets=true)` and searches such as `"castle"`, `"city"`,
`"town"`, `"village"`. Pick one family with a clear size ladder: a capital
symbol, a city, a town, a village. Read their `size`: on a 1920 px map a
capital about 50-80 px across, a village about 20-30 px. Scale the rest
between.

## 2. Choose the sites

Work from `read_land`, `read_map_layers()` and a `screenshot(fit_map=true)`.
`read_land` shows only sea and land; `read_map_layers` also marks rivers
(`~`) and lakes (`o`), so sites on a river or lake come from it. In round 4
towns still stood off the water.

1. **Capital.** At a river mouth in a sheltered bay, at a confluence, or on a
   lake, near the realm's heart. Not on a bare coast facing open ocean, not
   on a peak.
   **A port stands on the shore:** its symbol's seaward edge touching the
   water, at the head or side of a bay, never inland. Find the shore from
   `read_land`'s coast outline. Then `check_map()`: its `settlements` list
   gives each one's `water_px`, the distance to the nearest sea, lake or
   river. A port's should be under about 1% of the map's width (about 20 px
   on 1920); the round-2 ports stood 80-90 px inland and read as inland towns.
2. **Cities (2-6).** Other river mouths, confluences, the head of big bays,
   the foot of a pass. About 14% of the map's width apart.
3. **Towns.** About half on a coast, river or lake, within about 0.5% of the
   map's width of the water (`check_map` reports `dry_settlements` when under
   a third of all places are near it); the rest on roads and smaller streams. About 6%
   of the map's width apart, closer in rich lowland, far apart in hills.
4. **Villages.** Fill farmland between towns, fairly evenly, each with room
   round it.
5. Few in mountains, deserts and dense forest: a fort at a pass, a mine, a
   monastery.

A regional map names about 15 places (6 for a wild region, up to 30-50 for
a busy one). Do not place more than the labels can carry.

Spacing in travel: once the scale is planned, `measure([[x1, y1], [x2, y2]])`
gives the distance in the scale bar's units (set it first, from finishing):
market towns about a day's travel apart (15-25 miles), cities several days.
`check_map` gives each place's `nearest_px`, the distance to the next one.

Place them with `place_symbols` in one batch per rank, on `layer=1` so
forests do not hide them. Clear trees from each town site first
(`delete_items(kind="symbols", polygon=[...])` round it, a little wider
than the town): towns sit in clearings. If the reply has `taken_back`, the
user's Symbols mod kept some off water, a path or a filled grid cell: move
those and place them again; use `mod_rules=false` only where the spot is meant,
such as a lighthouse on a rock or a bridge on a road.

## 3. Roads

Roads join places and follow the easy ground: along valleys, rivers and
coasts, through passes, never straight over a ridge.

1. Find a style: `list_path_styles()`. A dashed or thin solid line in dark
   ink suits the default look.
2. Main roads first: capital to each city, through the lowland and the
   passes. Then town to town, branching like spokes into a network.
3. Let the tool find the way: `draw_path([town_a, pass, town_b], style, width=2-4, color="#3b2a1a", roughness=0.2, route=true)`.
   With route=true the points are stops; each stretch between them is found
   over the land, round bays, lakes and mountains (a range is crossed only
   where there is no way round: put the pass in as a stop). The reply's
   `route` is the line drawn. Without it, give points every 3-6% of the
   map's width that bend with the land; straight lines read as railways.
4. A road goes somewhere. Dead ends only to a mine, castle or port.
5. The world goes on past the frame. Where land meets the map's edge, run the
   main roads near it off the map: the last point on the edge itself (x or y
   0, or the map's width or height), toward the next place out there. No road
   leaves over sea or a range without a pass.
6. Where a road crosses a forest, delete the trees along it.
7. Sea routes (optional): `draw_path` with a dotted style from
   `list_path_styles` in a pale blue, hugging coasts, then out to sea.

## 4. Realms and regions

Only when the brief has realms, provinces or zones.

1. Borders follow rivers, ridgelines and coasts. A straight border only where
   the brief implies surveyed or colonial land.
2. `add_region(points, color, opacity=0.1-0.15, style="border_dash", width=3-6, smoothing=0.3)`;
   neighbouring realms get different hues of similar lightness, muted (sage,
   ochre, rose, slate). For a coloured landscape use opacity 0 and keep only
   the border.
3. Where a realm meets the sea, let it follow the coast:
   `add_region(points, ..., snap_to_coast=true)` with the inland border
   sketched and a point on the coast at each end of the seaward stretch; the
   outline then runs along the shore between them. A region need not cover
   wasteland, lakes or unclaimed hills.
4. Political maps with full colour are a style choice the brief must ask
   for: then mute the ground colours first.

## Checks

- One capital, few cities, more towns: sizes clearly by rank.
- Most cities and about half the towns on a coast, river or lake: check each
  in a zoomed `screenshot`; a town a few symbol widths from the nearest water
  reads as off the water.
- Every port on its shore.
- Towns denser in the lowland and along coasts, sparse in mountains.
- Roads join places, follow valleys and passes, no long straight runs.
- No town symbol covered by trees; none in the sea.
- Realm borders follow rivers and ridges; tints pale.
- `save_map`.

Then colour the ground and label the map: [finishing](../worldmap-finishing/SKILL.md)
(ground colour first) and [labels](../worldmap-labels/SKILL.md).
