---
name: worldmap-labels
description: Use when naming the places and features of a Wonderdraft map - choosing sizes and styles, placing labels, and clearing collisions - after the terrain and settlements are in.
---

# Labels

Labels carry the map's meaning, and draughtsmen were taught the same few
rules for centuries: size by importance, area names spread across the area,
water names in the water and in italic, settlement names horizontal beside
their symbol, and no name covering another. Breaking them is what makes a
handsome map hard to read.

In the first training round, town names were printed over their own castle
symbols, river and lake names were bigger than the realm names, and a river's
name sat beside a road instead of the river.

Status: drawn from drafting manuals, old maps and tutorials; revised after
training round 1.

Follow the [build loop](../_shared/build-loop.md); the size ladder and
typefaces are in the [style bible](../_shared/style-bible.md). Label last:
labels placed early box in everything after them.

## 1. Plan the list

Names the brief does not give: `generate_names(kind="settlement", count=20)`
and `generate_names(kind="water")` return Wonderdraft's own generated names
without placing anything; pick ones that sound like one language and pass
them as text.

From the plan's label list, give every name a rank:

| Rank | Examples |
|---|---|
| 1 | Seas, oceans, realms |
| 2 | Regions, large ranges, big bays, large islands |
| 3 | Capital and cities |
| 4 | Towns, lakes, smaller islands |
| 5 | Villages, rivers, passes, small features |

Four or five sizes only, the largest about 3-5 times the smallest. Rank
decides size, not how much room there is: a river or lake name is always
smaller than any realm or sea name, however big the lake. Fix the styles
once and reuse them exactly:

- `list_styles()` for the fonts. One roman face for land, one italic for
  water; a display face only for the title. Wonderdraft's own list pairs
  well: "IM FELL DW Pica" (roman) for land, "IM FELL English Italic" for
  seas, lakes and rivers, "Cinzel Decorative" or "Uncial Antiqua" for the
  title. In round 2 nearly every map set its water names in the land face.
- Land ink: dark brown or near black. Water: a muted blue or grey, lighter.
- No outline by default; `outline_width=2-4` in the paper colour only where
  texture or symbols behind make a name hard to read.

## 2. Place them, biggest first

**Seas and realms (rank 1).** In spaced capitals across the area they name:
`add_label(text, x, y, size, font, letter_spacing=...)` with the spacing set
so the word spans about half to four fifths of the area's width. Water names
sit in open water, never on land. Curve them gently along a coast with
`curvature=0.05-0.15` and `rotation` to the coast's direction.

**Regions, ranges, big bays (rank 2).** Spaced capitals along the feature: a
range's name follows its spine (`rotation` to the spine's direction,
`curvature` 0.05-0.1 if it bends), placed beside or across the range where it
does not hide the highest peaks.

**Settlements and landmarks (ranks 3-5): use `label_symbol`.** A name is
never on its own symbol: centred on a town's point it covers the castle,
and placed by eye it lands 70-100 px away (both happened in round 2).
`label_symbol(text, x, y, size=..., font=...)` with the symbol's position
finds its drawn box and sets the name just past it: right first, then left,
below, above, whichever is clear. Horizontal, never curved, mixed case. If
it reports `overlap_px` above 0, no side was clear: move a neighbour or
shorten the name.

**Rivers (rank 5).** On the river, not near it: pick a straight-ish stretch,
put the label's centre on the river's line there. Small italic, along the
river's course: `rotation` to
the local direction and a slight `curvature`, about half a letter height off
the bank. A long river may be named twice, far apart.

**Lakes.** Fully inside the lake if it fits, otherwise fully outside beside
it; never across the shore.

Never upside down: rotate so names read from the bottom or the right
(between -90 and 90 degrees).

## 3. Clear the collisions

1. `check_layout()`. It reports label on label, label on symbol, and labels
   off the map, each with a `move` [dx, dy] that would clear it.
2. For each, prefer moving the smaller-rank label: `edit_labels(rect=[...],
   text="Name", move_to=[x + dx, y + dy])`. For a settlement name, move it to
   the next side (left, below, above) rather than far away.
3. If a name sits on minor symbols (trees, hills) and moving it would detach
   it from its feature, delete the few symbols under it instead: symbols give
   way to labels.
4. Run `check_layout()` again until `clean` is true, or only overlaps you
   chose to keep remain (a region name across faint hills is fine).
5. `check_layout` does not see water. `check_map()` does: `label_on_river`
   names each settlement name lying across a river or lake; move it to a dry
   side (`label_symbol` does not look for water either).
6. `check_map()` also judges the size ladder (`label_ladder`): fix it before
   finishing. Quote both checks as they returned.

## 4. Look

`screenshot(fit_map=true)`, then zoomed views of the busiest areas. Check
the hierarchy reads at a glance: the seas and realms first, then cities, then
the rest.

## Checks

- Four or five sizes by rank; largest about 3-5x the smallest.
- Rank 1 and 2 names in spaced capitals across their areas; water names in
  water, in the water style.
- Settlement names horizontal, beside their symbols, on a consistent side.
- Names along rivers, coasts and ranges follow them gently.
- `check_layout` clean, or only deliberate overlaps left.
- Nothing upside down; two typefaces plus the title's.
- `save_map`.

Then finish the map with [worldmap-finishing](../worldmap-finishing/SKILL.md).
