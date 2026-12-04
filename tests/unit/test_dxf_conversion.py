"""Every fixture DXF must convert to a correct, foldable 3D model."""

from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
import trimesh  # type: ignore

from tests.unit.dxf_helpers import convert, loadGlb, sonsFoldUp

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "dxf"

# file, parts, GLB nodes (one per folding piece), bends that fold, cut length (m)
EXPECTED = [
    ("BR_phone.dxf", 1, 5, 4, 1.6951),
    ("bench.dxf", 1, 7, 6, 15.7288),
    ("edge_bracket.dxf", 1, 4, 3, 1.1846),
    ("edge_extents_no_bend.dxf", 1, 1, 0, 0.4314),
    ("edge_nested.dxf", 2, 3, 1, 1.5576),
    ("edge_parser_traps.dxf", 1, 3, 2, 0.6134),
    ("hex_tray.dxf", 1, 7, 6, 1.8900),
    ("roof_tile.dxf", 1, 17, 16, 4.9690),
]


@pytest.mark.parametrize("name, parts, nodes, bends, cutLength", EXPECTED)
def test_fixture_converts_to_a_foldable_model(name, parts, nodes, bends, cutLength):
    path = FIXTURES / name
    if not path.exists():
        pytest.skip(f"{name} is not in the repository")

    analyzer = convert(path.read_bytes())
    model = analyzer.model()

    assert len(model.parts) == parts
    assert sum(len(part.pieces) for part in model.parts) == nodes
    assert model.bendCount == bends
    assert analyzer.getBendCount() == bends
    assert analyzer.getPerimeter() == pytest.approx(cutLength, abs=1e-4)
    for part in model.parts:
        assert sum(piece.area for piece in part.pieces) == pytest.approx(part.polygon.area, abs=1e-12)

    scene = loadGlb(analyzer)
    assert len(scene.graph.nodes_geometry) == nodes
    for node in scene.graph.nodes_geometry:
        mesh = scene.geometry[scene.graph[node][1]]
        assert mesh.is_watertight, node
        assert mesh.volume > 0, node
    assert sonsFoldUp(scene)

    # every son pivots on the bend line it hangs from
    edges = scene.graph.transforms.edge_data
    for node in scene.graph.nodes_geometry:
        if not node.startswith("son"):
            continue
        extras = edges[(scene.graph.transforms.parents[node], node)]["metadata"]
        start = np.asarray(extras["start"][:2])
        end = np.asarray(extras["end"][:2])
        pivot = np.asarray(extras["bendPivot"][:2])
        direction = (end - start) / np.linalg.norm(end - start)
        offset = pivot - start
        assert abs(direction[0] * offset[1] - direction[1] * offset[0]) < 1e-7

    obj = trimesh.load(BytesIO(analyzer.export("obj")), file_type="obj", force="mesh")
    assert obj.is_watertight
    assert analyzer.export("png").startswith(b"\x89PNG")

