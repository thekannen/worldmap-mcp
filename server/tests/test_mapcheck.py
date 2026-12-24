"""check_map's pure part: findings from the land, symbols, labels and overlays."""

from worldmap_mcp import mapcheck

W, H = 1920, 1080


def land(*masses, fraction=0.4):
    return {"land_fraction": fraction, "landmasses": list(masses)}


def mass(share=0.3, fill=0.75, ratio=1.9, bbox=(300, 200, 900, 500)):
    return {"map_share": share, "hull_fill": fill, "elongation": ratio, "bbox": list(bbox)}


GOOD_LABELS = [
    {"text": t, "x": 900, "y": 100 + 60 * i, "size": s}
    for i, (t, s) in enumerate(
        [("SEA", 80), ("REALM", 48), ("Capital", 28), ("Town", 20), ("Village", 15), ("Hamlet", 15)]
    )
]
FINISHED = {
    "frame": {"enabled": True},
    "scale_bar": {"units": "Miles"},
    "windroses": [],
    "boxes": [{"x": 50, "y": 50, "w": 300, "h": 100}],
}
CLEAN_LAYOUT = {"clean": True, "overlaps": [], "off_map": []}


def run(land_info=None, symbols=(), labels=GOOD_LABELS, overlays=FINISHED, layout=CLEAN_LAYOUT):
    return mapcheck.check(
        land_info or land(mass()),
        lambda x, y: 300 <= x <= 1200 and 200 <= y <= 700,
        list(symbols),
        list(labels),
        layout,
        overlays,
        W,
        H,
    )


def names(report):
    return {f["check"] for f in report["findings"]}


def test_a_finished_map_passes():
    report = run()
    assert report["ok"] is True and report["findings"] == []


def test_a_blob_landmass_is_named():
    report = run(land(mass(fill=0.95, ratio=1.1)))
    assert "blob_land" in names(report) and report["ok"] is False


def test_small_islands_are_not_judged_for_shape():
    report = run(land(mass(), mass(share=0.004, fill=0.99, ratio=1.0)))
    assert "blob_land" not in names(report)


def test_equal_islands_are_named():
    report = run(land(mass(share=0.1), mass(share=0.09)))
    assert "equal_landmasses" in names(report)


def test_too_little_land_is_named():
    assert "land_share" in names(run(land(mass(share=0.08), fraction=0.08)))


def test_symbols_in_the_sea_are_named_but_ships_are_not():
    report = run(
        symbols=[
            {"texture": "res://sprites/mountains/x/m1", "x": 1500, "y": 900, "type": "mountain"},
            {"texture": "res://sprites/symbols/ships/ship_01", "x": 1600, "y": 900},
            {"texture": "res://sprites/symbols/towns/town", "x": 500, "y": 400},
        ]
    )
    found = [f for f in report["findings"] if f["check"] == "symbols_in_sea"]
    assert found and found[0]["count"] == 1 and "m1" in found[0]["detail"]


def test_a_flat_label_ladder_is_named():
    flat = [
        {"text": f"L{i}", "x": 900, "y": 100 + 50 * i, "size": 24 + (i % 2) * 4} for i in range(8)
    ]
    assert "label_ladder" in names(run(labels=flat))


def test_label_collisions_from_check_layout_are_named():
    layout = {"clean": False, "overlaps": [{"a": "Saltreach", "b": "castle"}], "off_map": []}
    assert "label_collisions" in names(run(layout=layout))


def test_missing_finish_is_named_item_by_item():
    report = run(
        overlays={"frame": {"enabled": False}, "scale_bar": None, "windroses": [], "boxes": []}
    )
    assert {"no_frame", "no_scale_bar"} <= names(report)


def test_more_than_one_compass_is_named():
    report = run(
        symbols=[
            {"texture": "res://sprites/symbols/compass/rose_1", "x": 1500, "y": 900},
            {"texture": "res://sprites/symbols/compass/rose_2", "x": 1700, "y": 900},
        ]
    )
    assert "too_many_compasses" in names(report)


def test_every_finding_points_at_a_skill():
    report = run(
        land(mass(fill=0.95, ratio=1.1)),
        overlays={"frame": {"enabled": False}, "scale_bar": None, "windroses": [], "boxes": []},
    )
    assert report["findings"] and all(
        f["skill"].startswith("worldmap-") for f in report["findings"]
    )


def test_land_cut_by_the_map_edge_is_not_judged_for_shape_or_share():
    # Round-1 river-valley (an inland map, as its brief asked) filled the
    # frame: its outline is the frame's, not a coast, and that much land is
    # the brief's choice.
    inland = mass(share=0.99, fill=0.99, ratio=1.8, bbox=(0, 0, 1920, 1080))
    report = run(land(inland, fraction=0.99))
    assert not {"blob_land", "land_share"} & names(report), report["findings"]


def test_labels_over_trees_and_hills_are_not_collisions():
    layout = {
        "clean": False,
        "overlaps": [
            {"kind": "label/symbol", "a": "Western Downs", "b": "hill_1", "b_type": "mountain"},
            {"kind": "label/symbol", "a": "Oakwood", "b": "oak_2", "b_type": "tree"},
        ],
        "off_map": [],
    }
    report = run(layout=layout)
    assert "label_collisions" not in names(report)
    assert report["labels_over_terrain"] == 2


def test_a_label_on_a_town_is_still_a_collision():
    layout = {
        "clean": False,
        "overlaps": [{"kind": "label/symbol", "a": "Aldmouth", "b": "castle", "b_type": "symbol"}],
        "off_map": [],
    }
    assert "label_collisions" in names(run(layout=layout))


def test_symbols_and_labels_under_the_frame_are_named():
    report = run(
        symbols=[
            {
                "texture": "res://s/castle_1",
                "type": "symbol",
                "x": 1900,
                "y": 500,
                "cx": 1900,
                "cy": 500,
                "w": 40,
                "h": 40,
            }
        ],
        labels=GOOD_LABELS + [{"text": "Edge", "x": 30, "y": 500, "w": 80, "h": 20, "size": 20}],
    )
    found = [f for f in report["findings"] if f["check"] == "under_frame"]
    assert found and found[0]["count"] == 2


def test_settlements_report_their_distance_to_water():
    town = {
        "texture": "res://sprites/symbols/castles/castle_1",
        "type": "symbol",
        "x": 750,
        "y": 450,
        "cx": 750,
        "cy": 450,
        "w": 40,
        "h": 40,
    }
    report = run(symbols=[town])
    [row] = report["settlements"]
    # The land in run() spans x 300-1200, y 200-700: nearest water is 250 px away.
    assert row["name"] == "castle_1" and 240 <= row["water_px"] <= 260


def test_rivers_and_lakes_count_as_water_for_settlements():
    town = {"texture": "castle_1", "type": "symbol", "x": 750, "y": 450, "cx": 750, "cy": 450}
    report = mapcheck.check(
        land(mass()),
        lambda x, y: 300 <= x <= 1200 and 200 <= y <= 700,
        [town],
        GOOD_LABELS,
        CLEAN_LAYOUT,
        FINISHED,
        W,
        H,
        is_fresh=lambda x, y: 780 <= x <= 800,
    )
    [row] = report["settlements"]
    assert 28 <= row["water_px"] <= 36, row
    assert "not rivers" not in report["not_checked"]


def test_oversized_trees_are_named():
    big = {
        "texture": "res://sprites/trees/_hd_oak/tree_oak_01",
        "type": "tree",
        "x": 600,
        "y": 400,
        "cx": 600,
        "cy": 400,
        "w": 180,
        "h": 180,
    }
    small = dict(big, x=700, cx=700, w=30, h=30)
    report = run(symbols=[big, small])
    found = [f for f in report["findings"] if f["check"] == "oversized_symbols"]
    assert found and found[0]["count"] == 1


def test_a_dark_sea_and_a_heavy_vignette_are_named():
    report = mapcheck.check(
        land(mass()),
        lambda x, y: 300 <= x <= 1200 and 200 <= y <= 700,
        [],
        GOOD_LABELS,
        CLEAN_LAYOUT,
        FINISHED,
        W,
        H,
        sea_brightness=130,
        style={"vignette": 0.78},
    )
    assert {"dark_sea", "heavy_vignette"} <= names(report)
    pale = mapcheck.check(
        land(mass()),
        lambda x, y: 300 <= x <= 1200 and 200 <= y <= 700,
        [],
        GOOD_LABELS,
        CLEAN_LAYOUT,
        FINISHED,
        W,
        H,
        sea_brightness=156,
        style={"vignette": 0.25},
    )
    assert not {"dark_sea", "heavy_vignette"} & names(pale)


def test_a_sea_name_on_land_is_named():
    labels = GOOD_LABELS + [
        {"text": "Sundering Sea", "x": 700, "y": 400, "w": 200, "h": 30, "size": 60}
    ]
    found = [f for f in run(labels=labels)["findings"] if f["check"] == "water_name_on_land"]
    assert found and "Sundering Sea" in found[0]["detail"]
    at_sea = GOOD_LABELS + [
        {"text": "Sundering Sea", "x": 1500, "y": 900, "w": 200, "h": 30, "size": 60}
    ]
    assert "water_name_on_land" not in names(run(labels=at_sea))


def coasted(ratio, **kw):
    m = mass(**kw)
    m["coast_ratio"] = ratio
    return m


def test_a_smooth_coast_is_named_with_the_fix():
    report = run(land(coasted(1.01)))
    found = [f for f in report["findings"] if f["check"] == "smooth_coast"]
    assert found and "roughen_coast" in found[0]["detail"], report["findings"]
    assert found[0]["skill"] == "worldmap-landmass" and found[0]["landmass"] == 1


def test_a_crinkled_coast_passes():
    assert "smooth_coast" not in names(run(land(coasted(1.2))))


def test_coasts_too_small_or_cut_by_the_frame_are_not_judged():
    assert "smooth_coast" not in names(run(land(coasted(1.0, share=0.004))))
    assert "smooth_coast" not in names(run(land(coasted(1.0, bbox=(0, 200, 900, 500)))))
    assert "smooth_coast" not in names(run(land(coasted(0))))


def town(x, y, size=40):
    return {
        "texture": "res://sprites/symbols/towns/town_1",
        "type": "symbol",
        "x": x,
        "y": y,
        "cx": x,
        "cy": y,
        "w": size,
        "h": size,
    }


def inland(symbols=(), labels=GOOD_LABELS, is_fresh=lambda x, y: False, rivers=None, boxes=()):
    """A map that is land from edge to edge, with freshwater where asked."""
    return mapcheck.check(
        land(mass(share=0.99, bbox=(0, 0, W, H)), fraction=0.99),
        lambda x, y: True,
        list(symbols),
        list(labels),
        CLEAN_LAYOUT,
        {**FINISHED, "boxes": list(boxes)},
        W,
        H,
        is_fresh=is_fresh,
        rivers=rivers,
    )


def finding(report, check):
    return next((f for f in report["findings"] if f["check"] == check), None)


def name_beside(x, y, text="Aldwick", **kw):
    return {"text": text, "x": x, "y": y, "w": 90, "h": 24, "size": 18, **kw}


def river_at(x0, x1):
    return lambda x, y: x0 <= x <= x1


def test_a_settlement_name_across_a_river_is_named():
    report = inland([town(500, 500)], [*GOOD_LABELS, name_beside(575, 500)], river_at(570, 595))
    found = finding(report, "label_on_river")
    assert found and found["count"] == 1 and "Aldwick" in found["detail"]
    assert found["skill"] == "worldmap-labels"


def test_a_settlement_name_clear_of_the_river_passes():
    report = inland([town(500, 500)], [*GOOD_LABELS, name_beside(575, 500)], river_at(440, 465))
    assert finding(report, "label_on_river") is None


def test_a_rivers_own_name_may_lie_on_it():
    for label in (
        name_beside(575, 500, text="River Merrow"),
        name_beside(575, 500, text="The Merrow", rotation=60),
    ):
        report = inland([town(500, 500)], [*GOOD_LABELS, label], river_at(570, 595))
        assert finding(report, "label_on_river") is None, label


def test_a_name_far_from_any_settlement_is_not_judged_as_one():
    report = inland([town(500, 500)], [*GOOD_LABELS, name_beside(1400, 800)], river_at(1390, 1420))
    assert finding(report, "label_on_river") is None


def test_settlements_mostly_away_from_water_are_named():
    dry = [town(900 + 120 * i, 300) for i in range(6)]
    found = finding(inland(dry, is_fresh=river_at(90, 110)), "dry_settlements")
    assert found and found["count"] == 6 and found["skill"] == "worldmap-settlements"


def test_settlements_with_a_fair_share_on_water_pass():
    mixed = [town(130, 150 + 120 * i) for i in range(3)]
    mixed += [town(900 + 120 * i, 300) for i in range(4)]
    assert finding(inland(mixed, is_fresh=river_at(90, 110)), "dry_settlements") is None


def test_a_few_settlements_are_too_few_to_judge_for_water():
    few = [town(900 + 120 * i, 300) for i in range(4)]
    assert finding(inland(few, is_fresh=river_at(90, 110)), "dry_settlements") is None


def test_settlements_report_the_distance_to_the_next_one():
    rows = inland([town(500, 500), town(800, 900), town(530, 540)])["settlements"]
    assert [r["nearest_px"] for r in rows] == [50, 450, 50]
    assert inland([town(500, 500)])["settlements"][0]["nearest_px"] is None


def test_a_busy_map_counts_every_settlement_and_lists_the_driest():
    towns = [town(130, 20 + 20 * i, size=10) for i in range(40)] + [town(600, 500)]
    report = inland(towns, is_fresh=river_at(90, 110))
    assert report["settlements_total"] == 41 and len(report["settlements"]) == 40
    assert any(r["x"] == 600 for r in report["settlements"])


# Rows as read_map_layers gives them, 20 cells across a 1920 px map (96 px each).
MAIN = "....#####~##########"


def rows(*stream):
    """A river down column 9 from edge to edge, the sea on the left, and the
    given rows laid over it from row 3 on."""
    out = [MAIN] * 11
    for i, row in enumerate(stream):
        out[3 + i] = row
    return out


def test_a_stream_that_stops_short_of_its_river_is_named_with_the_gap():
    found = finding(inland(rivers=rows("....#####~###~~~~###")), "loose_rivers")
    assert found and found["count"] == 1 and found["skill"] == "worldmap-terrain"
    [loose] = found["rivers"]
    assert loose["end"] == [1296, 344] and loose["water"] == [912, 344]


def test_streams_that_join_a_river_the_sea_a_lake_or_the_map_edge_pass():
    for stream in (
        "....#####~~~~~~~~###",  # the river
        "....~~~~#~##########",  # the sea
        "....#####~##~~~oo###",  # a lake
        "....#####~######~~~~",  # off the map
    ):
        assert finding(inland(rivers=rows(stream)), "loose_rivers") is None, stream


def test_a_pond_too_short_to_be_a_stream_is_not_named():
    wide = ["#" * 120] * 60
    wide[30] = "#" * 60 + "~~" + "#" * 58
    assert finding(inland(rivers=wide), "loose_rivers") is None


def test_a_stream_too_thin_for_the_point_samples_still_waters_a_town():
    # land_grid samples points, so a 2 px stream can fall between them; the
    # averaged rows show it.
    [row] = inland([town(912 + 60, 500)], rivers=rows())["settlements"]
    assert row["water_px"] <= 20


def test_rivers_not_read_are_reported_as_not_checked():
    assert "rivers" in inland()["not_checked"]
    assert "rivers" not in inland(rivers=rows())["not_checked"]


def test_a_legends_symbols_are_not_settlements():
    key = [town(1500, 700 + 40 * i, size=20) for i in range(6)]
    box = {"x": 1450, "y": 650, "w": 300, "h": 300}
    report = inland([town(500, 500), *key], is_fresh=river_at(90, 110), boxes=[box])
    assert report["settlements_total"] == 1
    assert finding(report, "dry_settlements") is None
