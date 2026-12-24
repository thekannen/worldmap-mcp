---
name: worldmap-art-direction
description: Use when starting a Wonderdraft world or regional map from a brief, to turn it into a written plan (scale, land, ranges, rivers, realms, names, look) before the first edit.
---

# Art direction for a world or regional map

A map that reads as real is planned from the geography outward: where the
high ground is decides the rivers, the rivers decide the towns, the towns
decide the roads and borders. Decide those things in words first. Every
later stage then has a reason for where it puts things, and the map does not
come out as evenly spread decoration.

Status: these steps come from old maps, drafting manuals, tutorials and
measurements of real geography; they have not yet been proven in a full
training build.

**Part of a map the user already has** (a region of their country, the land
round one town)? Read [region](../worldmap-region/SKILL.md) first: it enlarges
that map instead of inventing the land, and replaces section 2 here.

## 1. Read the brief for five things

1. **Kind and scale.** One island, a coast, a kingdom, a continent, a world.
   This sets how many features you can show: a kingdom shows towns and
   rivers by name, a world shows realms and seas.
2. **What must be there.** Every named place, landmass, range, river, realm
   and the number of each. These are the brief-fit checks of the
   [review rubric](../_shared/review-rubric.md).
3. **Climate and mood.** Cold, temperate, dry, tropical; peaceful, contested,
   ancient. Climate decides forests and colours; mood decides ornament.
4. **Look.** The [style bible](../_shared/style-bible.md) default (a pale
   hand-coloured atlas) unless the brief asks for another.
5. **Use.** A campaign handout wants names; a showpiece wants finish.

If the brief leaves the kind or scale open, choose and say so in the plan.

## 2. Decide the geography

Write each as one line in the plan.

- **Canvas.** 1920 x 1080 for most regional maps; larger (up to about
  4096 x 2304) only when the brief needs many named places.
- **Land share.** A coastal region about half land, running off the map edge
  on its landward side (a coast, not an island in a box); an island map with
  its islands filling 25-55% of the frame and sea all round (not a few specks
  in an empty frame); a continent can run off the edges; an inland region
  fills the frame.
- **The main landmass.** Its long axis (about 2:1), where its mass sits
  (off-centre), its one or two long peninsulas, its two to four big bays.
- **Rugged side.** Which coast faces open sea with high ground behind it:
  that side gets fjords, inlets and island chains; the others stay calmer.
- **Ranges.** Each range as a spine line, toward one side of the land,
  leaving a broad lowland, kept back from the coast. Where valleys or passes
  cut through: a named pass is a real gap in the range, not a label.
- **Named features.** Plan how each one the brief names will *read*: a
  volcano is a single cone (a volcano symbol if the packs have one), a port
  is on the shore of a bay, a lake sits on its river.
- **Wet side.** The prevailing wind; the windward side of the main range gets
  most rivers and forest, the far side less.
- **Rivers.** The main river (where it rises, where it reaches the sea, why
  it is long if it is), and a handful of shorter ones. Lakes on rivers.
- **Islands.** Where the chains and clusters are (off the rugged side, off
  headlands), with one clearly larger than the rest.
- **Settlements.** The capital (on a river mouth, confluence or sheltered
  bay), the few cities, where towns gather (lowland, coast, rivers).
- **Realms.** If the brief has more than one, where their borders run
  (rivers and ridges, not straight lines).

## 3. Decide the names and the look

- **One tradition.** The default is the pale European atlas. If the brief
  asks for another (an Edo or Korean map, a portolan chart, a pictorial
  bird's-eye), follow that tradition throughout: its label boxes, colour and
  ornament. Mixing conventions reads as a collage.
- **Unknown land stays blank.** Land the brief leaves unexplored gets one
  spaced name across it and nothing invented inside; old maps leave it empty
  rather than fill it.
- **Ornament off the land.** Heavy decoration belongs in margins, empty sea
  or an inset; a small inset locating the map in a wider world is a strong
  finishing touch.

- List every label with its rank (sea or realm, region or range, city, town,
  village, river), using the size ladder in the style bible. A regional map
  names about 15 places; fewer for a wild region, up to 50 for a busy one.
- Pick the symbol sets: one mountain set and its hills, one tree style with
  two or three species, one settlement family. Find them with
  `list_symbol_assets(sets=true)` and searches like `"mountain"`, `"hill"`,
  `"tree"`, `"castle"`, `"city"`, `"village"`.
- Pick the theme (`apply_theme`), the frame style (`list_styles`), and two
  or three ground colours.
- Pick the ornament budget: frame, title, scale bar, at most one compass or
  windrose, 0-2 figures (ships or creatures, only where the sea is big and
  empty, and only if the loaded packs have them).

## 4. Write the plan, then build

Put the plan in your reply as short lines under the headings above, then
follow the [build loop](../_shared/build-loop.md) stage by stage, to its end.
When a stage shows that part of the plan does not work (a range has no room,
a river cannot reach the sea), change the plan in a line and carry on.

**Load each stage's skill before its first edit.** This skill plans; it does
not carry the building rules. Before the first `fill_land`, read
[landmass](../worldmap-landmass/SKILL.md); before the first mountain,
[terrain](../worldmap-terrain/SKILL.md); before the first town,
[settlements](../worldmap-settlements/SKILL.md); before the first label,
[labels](../worldmap-labels/SKILL.md); before colour and the title,
[finishing](../worldmap-finishing/SKILL.md). In the first training round the
builds that skipped this drew ellipse islands and single-file ranges that the
stage skills forbid.

## Checks before the first edit

- Every feature the brief names has a place in the plan.
- The range sits toward one side; there is a lowland.
- Every river has a source in high ground and an end (sea, lake, river).
- The capital is on water.
- The label list has four or five ranks, not one.
- The look and its symbol sets are chosen, from what `list_symbol_assets`
  returned.

Then build the land with [worldmap-landmass](../worldmap-landmass/SKILL.md).
