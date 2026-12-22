"""Parts, pieces and hinges from stored geometries (metres)."""

import time

import pytest
from shapely import LineString, MultiLineString, Point, Polygon, box

from src.FileModule.sheetBuilder import SheetBuilder
from tests.unit.dxf_helpers import convert, newDoc, rect, toBytes

MM = 1e-3


def square(x0, y0, x1, y1):
    return box(x0 * MM, y0 * MM, x1 * MM, y1 * MM)


def bendLine(x0, y0, x1, y1, *extents):
    return MultiLineString(
        [LineString([(x0 * MM, y0 * MM), (x1 * MM, y1 * MM)])]
        + [LineString([(a * MM, b * MM), (c * MM, d * MM)]) for a, b, c, d in extents]
    )


def slit(*points):
    return LineString([(x * MM, y * MM) for x, y in points])


def build(*geometries):
    return SheetBuilder().build(list(geometries))


def areas(model):
    return [round(part.polygon.area / MM**2, 3) for part in model.parts]


class TestParts:
    def test_three_levels_of_nesting(self):
        model = build(
            square(0, 0, 100, 100),
            square(10, 10, 90, 90),  # window
            square(20, 20, 80, 80),  # island
            square(40, 40, 60, 60),  # island hole
        )
        assert areas(model) == [10000 - 6400, 3600 - 400]
        assert [len(part.polygon.interiors) for part in model.parts] == [1, 1]

    def test_chained_notches_both_cut_the_outline(self):
        model = build(
            square(0, 0, 100, 50),
            square(40, -5, 60, 10),
            square(55, -5, 70, 5),
        )
        assert len(model.parts) == 1
        notched = 5000 - (20 * 10 + 10 * 5)
        assert areas(model) == [notched]

    def test_cut_out_crossing_an_island_notches_it(self):
        model = build(
            square(0, 0, 100, 100),
            square(10, 10, 90, 90),
            square(20, 20, 80, 80),
            square(45, 15, 55, 30),  # crosses the island's bottom edge
        )
        island = model.parts[1].polygon
        assert len(model.parts) == 2
        assert island.area == pytest.approx((3600 - 10 * 10) * MM**2)

    def test_common_line_parts_with_a_hair_of_overlap_stay_two_parts(self):
        model = build(square(0, 0, 50, 50), square(49.995, 0, 100, 40))
        assert len(model.parts) == 2

    def test_keyhole_ring_keeps_its_hole(self):
        ring = Polygon(
            [(0, 0), (100, 0), (100, 50), (50, 50), (50, 30), (60, 30), (60, 20), (40, 20), (40, 30), (50, 30), (50, 50), (0, 50)]
        )
        scaled = Polygon([(x * MM, y * MM) for x, y in ring.exterior.coords])
        model = build(scaled)
        assert sum(part.polygon.area for part in model.parts) == pytest.approx((5000 - 200) * MM**2)

    def test_old_upload_with_a_split_hole_has_no_plugs(self):
        outer = Polygon(
            [(0, 0), (100 * MM, 0), (100 * MM, 50 * MM), (0, 50 * MM)],
            [[(40 * MM, 20 * MM), (60 * MM, 20 * MM), (60 * MM, 30 * MM), (40 * MM, 30 * MM)]],
        )
        model = build(outer, square(40, 20, 50, 30), square(50, 20, 60, 30))
        assert areas(model) == [5000 - 200]

    def test_feeding_built_parts_back_is_idempotent(self):
        first = build(square(0, 0, 100, 100), square(10, 10, 90, 90), square(20, 20, 80, 80))
        again = build(*[part.polygon for part in first.parts])
        assert areas(again) == areas(first)

    def test_many_holes_drawn_as_arc_pairs_are_fast(self):
        doc, msp = newDoc()
        rect(msp, 0, 0, 410, 410)
        for i in range(40):
            for j in range(40):
                center = (10 + 10 * i, 10 + 10 * j)
                msp.add_arc(center, 3, 0, 180)
                msp.add_arc(center, 3, 180, 360)
        started = time.perf_counter()
        model = convert(toBytes(doc)).model()
        assert len(model.parts[0].polygon.interiors) == 1600
        assert time.perf_counter() - started < 5


class TestBends:
    def test_short_bend_reaches_the_edge(self):
        model = build(square(0, 0, 100, 50), bendLine(50, 2, 50, 48))
        assert len(model.parts[0].pieces) == 2

    def test_overshooting_bend_only_cuts_the_part(self):
        model = build(square(0, 0, 100, 50), bendLine(50, -3, 50, 53))
        assert sorted(round(p.area / MM**2) for p in model.parts[0].pieces) == [2500, 2500]

    def test_stray_bend_outside_the_part_does_nothing(self):
        model = build(square(0, 0, 100, 50), bendLine(200, 0, 200, 50))
        assert len(model.parts[0].pieces) == 1
        assert model.bendCount == 0

    def test_lanced_tab_folds_without_cutting_the_plate(self):
        model = build(
            square(0, 0, 200, 100),
            slit((70, 40), (70, 80), (130, 80), (130, 40)),
            bendLine(70, 40, 130, 40),
        )
        pieces = sorted(round(p.area / MM**2) for p in model.parts[0].pieces)
        assert pieces == [60 * 40, 200 * 100 - 60 * 40]
        assert model.bendCount == 1

    def test_slit_counts_as_cut_length(self):
        model = build(square(0, 0, 100, 50), slit((20, 25), (80, 25)))
        assert model.cutLength == pytest.approx((300 + 60) * MM)

    def test_bend_lines_are_not_cut_length(self):
        model = build(square(0, 0, 100, 50), square(40, 20, 60, 30), bendLine(10, 0, 10, 50))
        assert model.cutLength == pytest.approx((300 + 60) * MM)

    def test_unrelieved_corner_has_no_extra_piece(self):
        model = build(
            square(0, 0, 100, 100),
            bendLine(0, 80, 80, 80),
            bendLine(80, 0, 80, 80),
        )
        # without a relief the two flanges stay joined through the corner square,
        # so it is the base plus one L-shaped flange, never a loose corner piece
        assert sorted(round(p.area / MM**2) for p in model.parts[0].pieces) == [3600, 6400]

    def test_bends_a_hair_apart_are_one_hinge(self):
        model = build(
            square(0, 0, 100, 50),
            bendLine(50, 0, 50, 50),
            MultiLineString([LineString([(50 * MM + 1e-8, 0), (50 * MM + 1e-8, 50 * MM)])]),
        )
        part = model.parts[0]
        assert len(part.pieces) == 2
        assert len(part.hinges) == 1
        assert len(model.bends) == 1

    def test_bend_drawn_as_two_touching_lines_is_one_bend(self):
        model = build(square(0, 0, 100, 50), bendLine(50, 0, 50, 25), bendLine(50, 25, 50, 50))
        assert len(model.bends) == 1
        assert model.bendCount == 1

    def test_bend_ending_on_a_neighbours_edge_leaves_it_alone(self):
        model = build(
            square(0, 0, 50, 50),
            square(50, 0, 100, 50),
            bendLine(0, 25, 50, 25),
        )
        neighbour = next(part for part in model.parts if part.polygon.centroid.x > 50 * MM)
        assert len(neighbour.pieces) == 1

    def test_bend_is_scoped_to_the_parts_its_extents_touch(self):
        model = build(
            square(0, 0, 240, 160),
            square(60, 40, 180, 120),
            square(80, 60, 160, 100),
            bendLine(0, 80, 240, 80, (0, 78, 60, 78), (180, 78, 240, 78)),
        )
        frame, island = model.parts
        assert len(frame.pieces) == 2
        assert len(island.pieces) == 1

    def test_bend_without_extents_cuts_every_part_it_crosses(self):
        model = build(
            square(0, 0, 240, 160),
            square(60, 40, 180, 120),
            square(80, 60, 160, 100),
            bendLine(0, 80, 240, 80),
        )
        assert [len(part.pieces) for part in model.parts] == [2, 2]

    def test_crossing_bends_make_four_pieces(self):
        model = build(square(0, 0, 100, 100), bendLine(50, 0, 50, 100), bendLine(0, 50, 100, 50))
        assert len(model.parts[0].pieces) == 4

    def test_bend_that_cannot_separate_anything_is_not_counted(self):
        model = build(square(0, 0, 100, 50), square(45, 10, 55, 40), bendLine(0, 25, 45, 25))
        assert len(model.parts[0].pieces) == 1
        assert model.bendCount == 0

    def test_hinge_pivot_sits_on_the_bend(self):
        model = build(square(0, 0, 100, 50), bendLine(30, 0, 30, 50))
        hinge = model.parts[0].hinges[0]
        assert Point(hinge.pivot).distance(model.bends[0].axis) < 1e-9
        assert hinge.pivot[1] == pytest.approx(25 * MM)
