---
name: worldmap-visual-review
description: Use when a Wonderdraft map is built far enough to judge - look at an export or screenshots, score it against the review rubric, and fix the worst problem first.
---

# Visual review

Judge the map the way a viewer sees it, not the way it was built. A plan
followed step by step can still fail where the steps interacted: a label
hiding a capital, a river that looks like it climbs, an even scatter that
reads as wallpaper. Look, score against the rubric, fix the single worst
thing, look again.

Status: the rubric comes from old maps, drafting manuals, tutorials and
measurements; this loop has not yet been proven in a full training build.

## 1. Measure, then look

1. `check_map()` first. Its findings are failures a viewer sees (blob land,
   symbols in the sea, a flat label ladder, colliding labels, no frame or
   scale bar); each names the skill that fixes it. Quote what it returned.
2. `export_map(path, format="png")` for the whole map at full resolution,
   or `screenshot(fit_map=true)` while building.
3. Zoomed `screenshot(rect=[x, y, w, h])` of the busiest areas, the capital,
   each range and river mouth: things too small to judge whole.
4. Numbers where they help: `read_land` (land share, landmass shapes),
   `check_layout` (collisions), `list_symbols` and `list_labels` (counts).

The map is shared and may have changed: always look fresh, never judge from
memory.

## 2. Score

Score the five criteria of the [review rubric](../_shared/review-rubric.md)
from 1 to 5: brief fit, geography, composition, labels, finish. Write one
line of evidence for each: what you see and where. Then:

- **Pass:** no criterion below 3 and at least 18 of 25.
- Otherwise, list the misses, each with its criterion.

## 3. Fix the worst first

Fix every `check_map` finding first: they are measured, not judged. Then
pick one miss: the one under the lowest score, and among those the one a
viewer notices first. Fix it with the skill that owns it:

| Miss | Skill |
|---|---|
| Brief: something missing or wrong | [art direction](../worldmap-art-direction/SKILL.md), then the stage's skill |
| Coasts, islands, land share | [landmass](../worldmap-landmass/SKILL.md) |
| Ranges, rivers, lakes, forests | [terrain](../worldmap-terrain/SKILL.md) |
| Towns, roads, realms | [settlements](../worldmap-settlements/SKILL.md) |
| Names, sizes, collisions | [labels](../worldmap-labels/SKILL.md) |
| Colour, ornament, frame, clean-up | [finishing](../worldmap-finishing/SKILL.md) |

Fixes that touch the land or terrain can disturb what sits on them: after
one, run `check_layout` and look at that area again.

## 4. Repeat, then stop

Look again and rescore only what the fix touched. Stop when:

- `check_map` is `ok`, the map passes and what remains is taste, or
- three fix rounds have not moved a score: report what is left and why.

`save_map` and `export_map` after the last fix.

## Report

Tell the user the five scores with their evidence lines, what you fixed, and
anything left, with the saved and exported paths.
