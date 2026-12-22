"""Build small DXF files in memory for the conversion tests."""

import io
from typing import Any

import ezdxf
import numpy as np
import trimesh  # type: ignore

from src.FileModule.geometryAnalyzerCreator import GeometryAnalyzerCreator
from src.FileModule.implements import ShapelyAnalyzer


def newDoc(units: int = 4) -> tuple[Any, Any]:
    doc = ezdxf.new("R2010")
    doc.units = units
    return doc, doc.modelspace()


def rect(space: Any, x0: float, y0: float, x1: float, y1: float, layer: str = "OUTER_PROFILES") -> Any:
    return space.add_lwpolyline(
        [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": layer}
    )


def lines(space: Any, points: list[tuple[float, float]], layer: str = "0") -> None:
    for start, end in zip(points, points[1:]):
        space.add_line(start, end, dxfattribs={"layer": layer})


def bend(space: Any, start: tuple[float, float], end: tuple[float, float], layer: str = "BEND") -> None:
    space.add_line(start, end, dxfattribs={"layer": layer})


def toBytes(doc: Any, binary: bool = False) -> bytes:
    if binary:
        buffer = io.BytesIO()
        doc.write(buffer, fmt="bin")
        return buffer.getvalue()
    text = io.StringIO()
    doc.write(text)
    return text.getvalue().encode("utf-8")


def convert(data: bytes, extension: str = "dxf") -> ShapelyAnalyzer:
    """DXF bytes through the stored WKB, exactly as the API does."""
    creator = GeometryAnalyzerCreator()
    stored = creator.createGeometry(extension, data).save()
    analyzer = creator.createGeometry("wkb", stored)
    assert isinstance(analyzer, ShapelyAnalyzer)
    return analyzer


def summary(analyzer: ShapelyAnalyzer) -> tuple[int, list[int], int]:
    """(parts, holes per part, GLB nodes) of a converted file."""
    model = analyzer.model()
    nodes = sum(len(part.pieces) for part in model.parts)
    return len(model.parts), [len(part.polygon.interiors) for part in model.parts], nodes


def loadGlb(analyzer: ShapelyAnalyzer) -> trimesh.Scene:
    return trimesh.load(io.BytesIO(analyzer.export("glb")), file_type="glb")


def sonsFoldUp(scene: trimesh.Scene) -> bool:
    fold = trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0])
    for node in scene.graph.nodes_geometry:
        if not node.startswith("son"):
            continue
        mesh = scene.geometry[scene.graph[node][1]]
        far = mesh.vertices[np.argmax(mesh.vertices[:, 1])]
        if (fold @ np.append(far, 1.0))[2] <= 0:
            return False
    return True
