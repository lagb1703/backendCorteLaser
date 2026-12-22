from abc import ABC
from math import hypot

import mapbox_earcut as earcut
import numpy as np
import trimesh  # type: ignore
from shapely import LinearRing, Polygon

from src.FileModule.exporters.geometryExporter import GeometryExporter


class MeshExporter(GeometryExporter, ABC):
    """Shared helpers to turn flat pieces into extruded meshes.

    Which pieces exist (parts, holes, bend pieces) is decided by
    ``SheetBuilder``; this class only builds the triangles.
    """

    # Below this distance two ring points are the same point.
    vertexEpsilon = 1e-9
    sheetThickness = 0.01

    def ringCoordinates(self, ring: LinearRing) -> list[tuple[float, ...]]:
        """The ring's points, without its closing copy or any repeated vertex.

        A zero length segment is valid for shapely but makes the triangulation
        emit degenerate faces, and the extrusion then raises walls on them,
        which leaves the mesh with a crack instead of a closed solid.
        """
        coordinates: list[tuple[float, ...]] = []
        for coordinate in list(ring.coords)[:-1]:
            if coordinates and self.__samePoint(coordinate, coordinates[-1]):
                continue
            coordinates.append(coordinate)
        while len(coordinates) > 1 and self.__samePoint(coordinates[0], coordinates[-1]):
            coordinates.pop()
        return coordinates

    def __samePoint(self, first: tuple[float, ...], second: tuple[float, ...]) -> bool:
        return hypot(first[0] - second[0], first[1] - second[1]) <= self.vertexEpsilon

    def polygonMesh(self, polygon: Polygon) -> trimesh.Trimesh | None:
        """An extruded mesh of the polygon, holes included."""
        vertices: list[tuple[float, ...]] = self.ringCoordinates(polygon.exterior)
        if len(vertices) < 3:
            return None
        ringEnds = [len(vertices)]
        for interior in polygon.interiors:
            hole = self.ringCoordinates(interior)
            if len(hole) < 3:
                continue
            vertices.extend(hole)
            ringEnds.append(len(vertices))
        return self.createExtrudedMesh(vertices, ringEnds)

    def createExtrudedMesh(
        self, vertices: list[tuple[float, ...]], holeIndices: list[int]
    ) -> trimesh.Trimesh:
        verticesFormat = np.array(vertices, dtype=np.float64)[:, :2]
        faces = earcut.triangulate_float64(
            verticesFormat, np.asarray(holeIndices, dtype=np.uint32)
        )
        faces = faces.reshape(int(faces.shape[0] / 3), 3)
        mesh = trimesh.creation.extrude_triangulation(
            verticesFormat, faces, self.sheetThickness
        )
        mesh.visual.face_colors = [0, 0, 255, 255]  # type: ignore
        return mesh
