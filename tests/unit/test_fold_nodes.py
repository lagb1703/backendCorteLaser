"""The fold catalogue must be exactly what the GLB ships to the front end.

The front end picks an angle per son node and sends it back keyed by ``part``,
``bendLineIndex`` and ``occurrence``; if the catalogue drifted from the GLB, the
price would charge for a flap the customer never saw.
"""

from io import BytesIO
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
import trimesh  # type: ignore
from shapely.geometry import LineString, MultiLineString, Polygon

from src.FileModule.exporters import GlbExporter
from src.FileModule.foldNodes import FoldNode, buildFoldNodes
from src.FileModule.sheetBuilder import SheetBuilder
from tests.unit.dxf_helpers import convert, loadGlb

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "dxf"


def notchedPlate() -> gpd.GeoSeries:
    """One bend line split by a notch, so it hinges two different flaps."""
    return gpd.GeoSeries(
        [
            Polygon(
                [(0, 0), (30, 0), (30, 20), (20, 20), (20, 10), (10, 10), (10, 20), (0, 20)]
            ),
            MultiLineString([LineString([(0, 15), (30, 15)])]),
        ]
    )


def foldedPlate() -> gpd.GeoSeries:
    return gpd.GeoSeries(
        [
            Polygon([(0, 0), (30, 0), (30, 10), (0, 10)]),
            MultiLineString([LineString([(10, 0), (10, 10)])]),
            MultiLineString([LineString([(20, 0), (20, 10)])]),
        ]
    )


def glbMetadata(scene: trimesh.Scene) -> dict[str, dict]:
    edges = scene.graph.transforms.edge_data
    result: dict[str, dict] = {}
    for node in scene.graph.nodes_geometry:
        parent = scene.graph.transforms.parents[node]
        result[node] = edges[(parent, node)]["metadata"]
    return result


def assertCatalogMatchesGlb(nodes: list[FoldNode], scene: trimesh.Scene) -> None:
    metadata = glbMetadata(scene)
    edges = scene.graph.transforms.edge_data

    assert sorted(node.nodeId for node in nodes) == sorted(metadata)
    for node in nodes:
        assert node.metadata() == metadata[node.nodeId], node.nodeId
        assert f"{node.nodeId}_mesh" in scene.geometry
        parent = scene.graph.transforms.parents[node.nodeId]
        assert node.parentId == (None if node.isRoot else parent)
        assert np.allclose(node.localMatrix(), edges[(parent, node.nodeId)]["matrix"])
        if not node.isRoot:
            assert node.length > 0


@pytest.mark.parametrize(
    "name",
    [
        "BR_phone.dxf",
        "bench.dxf",
        "edge_bracket.dxf",
        "edge_extents_no_bend.dxf",
        "edge_nested.dxf",
        "edge_parser_traps.dxf",
        "hex_tray.dxf",
        "roof_tile.dxf",
    ],
)
def test_catalog_matches_the_glb_of_every_fixture(name):
    path = FIXTURES / name
    if not path.exists():
        pytest.skip(f"{name} is not in the repository")
    analyzer = convert(path.read_bytes())

    assertCatalogMatchesGlb(buildFoldNodes(analyzer.model()), loadGlb(analyzer))


def test_catalog_matches_the_glb_of_a_chained_plate():
    geometries = foldedPlate()
    nodes = buildFoldNodes(SheetBuilder().build(geometries))
    scene = trimesh.load(BytesIO(GlbExporter().export(geometries)), file_type="glb")

    assertCatalogMatchesGlb(nodes, scene)
    assert [node.nodeId for node in nodes] == ["father", "son0", "son1"]
    assert [node.parentId for node in nodes] == [None, "father", "son0"]
    assert [node.bendLineIndex for node in nodes] == [-1, 0, 1]
    assert np.allclose(nodes[1].localMatrix()[:3, 3], [10.0, 5.0, 0.005])


def test_catalog_matches_the_glb_of_a_notched_bend_line():
    geometries = notchedPlate()
    nodes = buildFoldNodes(SheetBuilder().build(geometries))
    scene = trimesh.load(BytesIO(GlbExporter().export(geometries)), file_type="glb")

    assertCatalogMatchesGlb(nodes, scene)
    sons = [node for node in nodes if not node.isRoot]
    assert [node.bendLineIndex for node in sons] == [0, 0]
    assert sorted(node.occurrence for node in sons) == [0, 1]
    assert sons[0].start == sons[1].start
    assert sons[0].end == sons[1].end
    assert not np.allclose(sons[0].pivot, sons[1].pivot)


def test_every_fold_has_a_unique_identity():
    nodes = buildFoldNodes(SheetBuilder().build(notchedPlate()))
    keys = [
        (node.part, node.bendLineIndex, node.occurrence)
        for node in nodes
        if not node.isRoot
    ]

    assert len(keys) == len(set(keys))


def test_roots_are_not_bends():
    nodes = buildFoldNodes(SheetBuilder().build(foldedPlate()))
    root = nodes[0]

    assert root.isRoot
    assert root.bendLineIndex == -1
    assert root.length == 0.0
    assert root.metadata()["type"] == "part-root"
    assert np.allclose(root.frame, np.eye(4))


def test_catalog_is_deterministic():
    geometries = foldedPlate()
    first = buildFoldNodes(SheetBuilder().build(geometries))
    second = buildFoldNodes(SheetBuilder().build(geometries))

    assert [node.metadata() for node in first] == [node.metadata() for node in second]


def test_fold_length_is_the_shared_edge_not_the_whole_bend_line():
    nodes = buildFoldNodes(SheetBuilder().build(notchedPlate()))
    sons = [node for node in nodes if not node.isRoot]

    # the whole bend line is 30 long, but the notch leaves two 10 long arms
    assert sons[0].start == pytest.approx([0.0, 15.0, 0.005])
    assert sons[0].end == pytest.approx([30.0, 15.0, 0.005])
    assert sum(node.length for node in sons) == pytest.approx(20.0)


def test_a_sheet_without_bends_only_has_roots():
    nodes = buildFoldNodes(
        SheetBuilder().build(gpd.GeoSeries([Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])]))
    )

    assert [node.nodeId for node in nodes] == ["father"]
    assert all(node.isRoot for node in nodes)
