# Style bible

The default look and the numbers every skill uses. A brief may ask for
another look; then write that look's choices down in the same shape before
building, and keep to them.

## The default: a pale hand-coloured atlas

Old atlas plates and survey charts share one look that reads well at any
size: pale paper land, pale water, dark ink detail, colour kept for small
important things and for the coast. This is the default because it is what
most of the reference maps do, not because it is the only good look.

| Element | Default |
|---|---|
| Land | Parchment or a pale warm ground; two or three related ground colours at most, blended, never hard-edged |
| Sea | Pale, close to the paper: light grey, blue-grey or cream; never a deep saturated blue |
| Coast | A crisp dark edge and a pale band of shallow water outside it (coastal effect) |
| Relief | Mountain and hill symbols from one set family; no rainbow tints |
| Forests | One tree style, two or three species mixed |
| Settlements | One family of settlement symbols, by rank |
| Ink | Dark brown or near-black for labels, roads and borders |
| Colour accents | Region tints at opacity 0.1-0.15, or borders only |

Saturated colour belongs only to a political map whose brief asks for it.

## Measure against the map

Distances below are shares of the map's **width** (W), so they hold at any
size. On a 1920 px map, 1% of W is about 19 px. They come from measuring real
regional maps about 1000 km across; for a whole continent, use fewer, larger
features rather than shrinking everything.

| What | Number |
|---|---|
| Land on a coastal regional map | about half the frame; one main landmass holds ~90% of it |
| Land on an island map | 50-75% of the frame, all inside it, slightly off-centre |
| Main landmass shape | about 2:1, fills only ~75% of its convex outline (bays, lobes) |
| Islands | the largest ~2x the second, ~1.5x the third; most within 5 of their own widths of larger land |
| Coast detail | 2-4 big bays, 8-20 coves and capes per side, then roughness 0.4-0.6 |
| Range | spine, flanks, foothills; half-width about 5-10% of W for a major range |
| River | about 2x as long as its source's distance to the coast; gentle bends |
| Tributaries | about 1 per 30% of W along a long river, joining at 50-90 degrees |
| Towns | about 6% of W apart; cities about 14% of W apart |
| Places named on a regional map | 6-30, typically ~15; settled regions 30-50 |
| Ornaments | 3-5 in all: frame, title, scale bar, a legend on a regional map, at most one compass or windrose, 0-2 figures |

## Labels

Four or five sizes, by importance, the largest about 3-5 times the smallest.
On a 1920 px map a good starting ladder is:

| Rank | Size | Style |
|---|---|---|
| Sea or realm | 60-90 | spaced capitals across the area; water names italic and a water colour |
| Region, large range | 36-50 | spaced capitals, gently curved along the feature |
| Capital, city | 24-30 | mixed case, horizontal |
| Town | 18-22 | mixed case, horizontal |
| Village, small feature | 14-16 | mixed case; rivers small and curved along their course |

Scale the ladder with the map: multiply by the map width over 1920. Use one
roman face for land names and one italic or water style for water names; a
display face only for the title. Labels sit on the paper in dark ink; add an
outline or glow only where the ground behind makes them hard to read.

## Title, compass, scale

- Title in an empty corner or open sea, in a box or on the paper, its main
  name no taller than about 3% of the map's height.
- At most one compass or windrose, modest, in open sea.
- A small scale bar in a corner, with round distances.
- A frame, chosen early so no land hides under it.
