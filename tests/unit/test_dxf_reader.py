"""Real-world DXF traps: each one used to crash, lose geometry or render wrong."""

import pytest
from shapely import LineString, MultiLineString, Polygon

from src.FileModule.dxfReader import DxfReader
from src.FileModule.enums import ExceptionsEnum
from tests.unit.dxf_helpers import bend, convert, lines, newDoc, rect, summary, toBytes


def outline(space, layer="OUTER_PROFILES"):
    return rect(space, 0, 0, 100, 50, layer)


class TestContours:
    def test_duplicate_outline_is_one_part(self):
        doc, msp = newDoc()
        outline(msp)
        outline(msp)
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_closed_outline_and_its_exploded_copy_are_one_part(self):
        doc, msp = newDoc()
        msp.add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
        lines(msp, [(0, 0), (100, 0), (100, 50), (0, 50), (0, 0)])
        msp.add_circle((50, 25), 5)
        assert summary(convert(toBytes(doc))) == (1, [1], 1)

    def test_hatch_over_the_outline_is_ignored(self):
        doc, msp = newDoc()
        outline(msp)
        hatch = msp.add_hatch()
        hatch.paths.add_polyline_path([(0, 0), (100, 0), (100, 50), (0, 50)], is_closed=True)
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_geometry_inside_a_block_is_read(self):
        doc, msp = newDoc()
        block = doc.blocks.new("PART")
        rect(block, 0, 0, 100, 50, "0")
        block.add_circle((50, 25), 5, dxfattribs={"layer": "0"})
        msp.add_blockref("PART", (10, 10))
        assert summary(convert(toBytes(doc))) == (1, [1], 1)

    def test_bend_inside_a_block_on_layer_zero_inherits_the_bend_layer(self):
        doc, msp = newDoc()
        block = doc.blocks.new("FLAP")
        block.add_line((50, 0), (50, 50), dxfattribs={"layer": "0"})
        outline(msp)
        msp.add_blockref("FLAP", (0, 0), dxfattribs={"layer": "BEND"})
        assert summary(convert(toBytes(doc))) == (1, [0], 2)

    def test_title_block_with_attributes_is_skipped(self):
        doc, msp = newDoc()
        title = doc.blocks.new("TITLE")
        rect(title, -50, -50, 300, 200, "0")
        title.add_attdef("PLANO", (0, 0))
        outline(msp)
        msp.add_blockref("TITLE", (0, 0))
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_unitless_drawing_is_read_as_millimetres(self):
        doc, msp = newDoc(units=0)
        outline(msp)
        part = convert(toBytes(doc)).model().parts[0].polygon
        minx, miny, maxx, maxy = part.bounds
        assert maxx - minx == pytest.approx(0.1)
        assert maxy - miny == pytest.approx(0.05)

    def test_inches_are_converted(self):
        doc, msp = newDoc(units=1)
        rect(msp, 0, 0, 4, 2)
        part = convert(toBytes(doc)).model().parts[0].polygon
        assert part.bounds[2] - part.bounds[0] == pytest.approx(4 * 0.0254)

    @pytest.mark.parametrize("gap", [1e-6, 0.005, 0.05])
    def test_loose_lines_with_small_gaps_close(self, gap):
        doc, msp = newDoc()
        msp.add_line((0, 0), (100, 0))
        msp.add_line((100, gap), (100, 50))
        msp.add_line((100, 50), (0, 50))
        msp.add_line((0, 50), (0, 0))
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_micro_joints_are_bridged(self):
        doc, msp = newDoc()
        msp.add_line((0, 0), (99.5, 0))
        msp.add_line((100, 0.5), (100, 50))
        msp.add_line((100, 50), (0, 50))
        msp.add_line((0, 50), (0, 0))
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_overshooting_corners_close(self):
        doc, msp = newDoc()
        for start, end in [((-1, 0), (101, 0)), ((100, -1), (100, 51)), ((101, 50), (-1, 50)), ((0, 51), (0, -1))]:
            msp.add_line(start, end)
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_hole_drawn_as_loose_lines_stays_a_hole(self):
        doc, msp = newDoc()
        lines(msp, [(0, 0), (100, 0), (100, 50), (0, 50), (0, 0)])
        lines(msp, [(40, 20), (60, 20), (60, 30), (40, 30), (40, 20)])
        analyzer = convert(toBytes(doc))
        assert summary(analyzer) == (1, [1], 1)
        assert analyzer.model().parts[0].polygon.area == pytest.approx((100 * 50 - 20 * 10) * 1e-6)

    def test_outline_from_lines_and_an_arc(self):
        doc, msp = newDoc()
        lines(msp, [(140, 140), (0, 140), (0, 0), (150, 0), (150, 130)])
        msp.add_arc((140, 130), 10, 0, 90)
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_closed_flag_spline_is_closed(self):
        doc, msp = newDoc()
        spline = msp.add_spline([(0, 0), (50, -20), (100, 0), (120, 40), (50, 60), (-20, 40)])
        spline.closed = True
        assert summary(convert(toBytes(doc)))[0] == 1

    def test_spline_outline_with_an_ellipse_hole(self):
        doc, msp = newDoc()
        msp.add_spline([(0, 0), (50, -20), (100, 0), (120, 40), (50, 60), (-20, 40), (0, 0)])
        msp.add_ellipse((50, 20), major_axis=(15, 0), ratio=0.5)
        assert summary(convert(toBytes(doc))) == (1, [1], 1)

    def test_self_intersecting_outline_becomes_valid(self):
        doc, msp = newDoc()
        msp.add_lwpolyline([(0, 0), (100, 50), (100, 0), (0, 50)], close=True)
        parts, _, _ = summary(convert(toBytes(doc)))
        assert parts == 2

    def test_notch_touching_the_outline(self):
        doc, msp = newDoc()
        outline(msp)
        rect(msp, 40, 0, 60, 10, "INTERIOR_PROFILES")
        analyzer = convert(toBytes(doc))
        assert summary(analyzer) == (1, [0], 1)
        assert analyzer.model().parts[0].polygon.area == pytest.approx((5000 - 200) * 1e-6)

    def test_cut_out_crossing_the_outline_is_a_notch(self):
        doc, msp = newDoc()
        outline(msp)
        rect(msp, 40, -5, 60, 10, "INTERIOR_PROFILES")
        analyzer = convert(toBytes(doc))
        assert summary(analyzer) == (1, [0], 1)
        assert analyzer.model().parts[0].polygon.area == pytest.approx((5000 - 200) * 1e-6)

    def test_annotations_and_frames_are_not_parts(self):
        doc, msp = newDoc()
        outline(msp)
        msp.add_text("HOLA").set_placement((10, 10))
        msp.add_mtext("nota")
        msp.add_point((5, 5))
        msp.add_wipeout([(200, 200), (300, 200), (300, 300)])
        dimension = msp.add_linear_dim(base=(0, 60), p1=(0, 50), p2=(100, 50))
        dimension.render()
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_center_linetype_lines_are_not_cuts(self):
        doc, msp = newDoc()
        doc.linetypes.add("CENTER", pattern=[2.0, 1.25, -0.25, 0.25, -0.25])
        lines(msp, [(0, 0), (100, 0), (100, 50), (0, 50), (0, 0)])
        msp.add_line((50, -5), (50, 55), dxfattribs={"linetype": "CENTER"})
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_layers_that_are_off_are_skipped(self):
        doc, msp = newDoc()
        doc.layers.add("REFERENCIA").off()
        outline(msp)
        rect(msp, 200, 0, 300, 50, "REFERENCIA")
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_binary_dxf(self):
        doc, msp = newDoc()
        outline(msp)
        assert summary(convert(toBytes(doc, binary=True))) == (1, [0], 1)

    def test_upper_case_extension(self):
        doc, msp = newDoc()
        outline(msp)
        assert summary(convert(toBytes(doc), extension="DXF")) == (1, [0], 1)


class TestBendLayers:
    def test_extents_without_bends_do_not_crash(self):
        doc, msp = newDoc()
        outline(msp)
        msp.add_line((0, 27), (100, 27), dxfattribs={"layer": "BEND_EXTENT"})
        msp.add_line((0, 60), (100, 60), dxfattribs={"layer": "Defpoints"})
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_text_and_points_on_bend_layers_are_ignored(self):
        doc, msp = newDoc()
        outline(msp)
        msp.add_text("UP 90", dxfattribs={"layer": "BEND"})
        msp.add_mtext("nota", dxfattribs={"layer": "BEND_EXTENT"})
        msp.add_point((5, 5), dxfattribs={"layer": "Defpoints"})
        bend(msp, (50, 0), (50, 50))
        assert summary(convert(toBytes(doc))) == (1, [0], 2)

    @pytest.mark.parametrize("layer", ["bend", "Bend", "IV_BEND", "DOBLEZ"])
    def test_bend_layer_names_are_case_insensitive_with_aliases(self, layer):
        doc, msp = newDoc()
        outline(msp)
        bend(msp, (50, 0), (50, 50), layer)
        assert summary(convert(toBytes(doc))) == (1, [0], 2)

    def test_circle_on_the_bend_layer_is_ignored(self):
        doc, msp = newDoc()
        outline(msp)
        msp.add_circle((50, 25), 3, dxfattribs={"layer": "BEND"})
        assert summary(convert(toBytes(doc))) == (1, [0], 1)

    def test_mirrored_bend_polyline_is_read_in_world_coordinates(self):
        doc, msp = newDoc()
        rect(msp, -100, 0, 0, 50)
        # OCS x=+30 with extrusion -Z is world x=-30
        msp.add_lwpolyline(
            [(30, 0), (30, 50)],
            dxfattribs={"layer": "BEND", "extrusion": (0, 0, -1)},
        )
        analyzer = convert(toBytes(doc))
        axis = analyzer.model().bends[0].axis
        assert axis.coords[0][0] == pytest.approx(0.02)  # -30 mm, centred on -50 mm
        assert summary(analyzer) == (1, [0], 2)

    def test_extents_join_their_nearest_parallel_bend(self):
        doc, msp = newDoc()
        outline(msp)
        bend(msp, (30, 0), (30, 50))
        bend(msp, (0, 25), (20, 25))
        msp.add_line((28, 0), (28, 50), dxfattribs={"layer": "BEND_EXTENT"})
        msp.add_line((32, 0), (32, 50), dxfattribs={"layer": "Defpoints"})
        geometries = DxfReader().read(toBytes(doc))
        groups = [g for g in geometries if isinstance(g, MultiLineString)]
        assert [len(group.geoms) for group in groups] == [3, 1]


class TestRejectedFiles:
    def test_corrupt_file(self):
        with pytest.raises(ValueError):
            DxfReader().read(b"esto no es un dxf")

    def test_dwg_renamed_to_dxf(self):
        with pytest.raises(ValueError, match="DWG"):
            DxfReader().read(b"AC1032\x00\x00\x00binary")

    def test_only_paperspace_geometry(self):
        doc, _ = newDoc()
        doc.paperspace().add_lwpolyline([(0, 0), (10, 0), (10, 10)], close=True)
        with pytest.raises(ValueError, match=ExceptionsEnum.NO_CONTOURS.value):
            DxfReader().read(toBytes(doc))

    def test_only_open_lines(self):
        doc, msp = newDoc()
        msp.add_line((0, 0), (10, 0))
        msp.add_line((0, 5), (10, 5))
        with pytest.raises(ValueError, match=ExceptionsEnum.NO_CONTOURS.value):
            DxfReader().read(toBytes(doc))

    def test_too_many_entities(self, monkeypatch):
        monkeypatch.setattr(DxfReader, "maxEntities", 10)
        doc, msp = newDoc()
        for index in range(20):
            msp.add_circle((index * 10, 0), 2)
        with pytest.raises(ValueError, match=ExceptionsEnum.TOO_COMPLEX.value):
            DxfReader().read(toBytes(doc))


class TestStoredGeometry:
    def test_output_is_contours_slits_and_bend_groups_in_metres(self):
        doc, msp = newDoc()
        outline(msp)
        bend(msp, (50, 0), (50, 50))
        msp.add_line((50, 50), (52, 50), dxfattribs={"layer": "BEND_EXTENT"})
        geometries = DxfReader().read(toBytes(doc))
        assert all(isinstance(g, (Polygon, LineString, MultiLineString)) for g in geometries)
        polygon = next(g for g in geometries if isinstance(g, Polygon))
        assert polygon.area == pytest.approx(5000 * 1e-6)
        # centred on the drawing
        assert polygon.centroid.x == pytest.approx(0, abs=1e-9)
