from io import BytesIO
from math import atan2

import geopandas as gpd
import numpy as np
import trimesh  # type: ignore
from shapely import Point, Polygon

from src.FileModule.exporters.meshExporter import MeshExporter
from src.FileModule.sheetBuilder import Hinge, SheetBuilder


class GlbExporter(MeshExporter):
    """Create a GLB whose son nodes fold around their own bend line.

    Every piece becomes its own node. A son node's frame sits on the bend line
    it hangs from, at half the sheet thickness, with local +X along that line
    and the piece itself on local +Y; its mesh is baked into that frame.
    Rotating a son around its local X therefore folds it exactly on the bend
    line, a positive angle always folds upwards, and its own sons follow
    because they live in its frame.
    """

    sheetThickness = 0.01
    pivotHeight = sheetThickness / 2

    def export(self, geometries: gpd.GeoSeries) -> bytes:
        model = SheetBuilder().build(geometries)
        scene = trimesh.Scene()
        counters = {"father": 0, "son": 0}

        for partIndex, part in enumerate(model.parts):
            if not part.pieces:
                continue
            self.__addPartNodes(scene, partIndex, part.pieces, part.hinges, counters)

        buffer = BytesIO()
        scene.export(buffer, file_type="glb")
        return buffer.getvalue()

    def __addPartNodes(
        self,
        scene: trimesh.Scene,
        partIndex: int,
        pieces: list[Polygon],
        hinges: list[Hinge],
        counters: dict[str, int],
    ) -> None:
        incident: dict[int, list[Hinge]] = {
            index: [] for index in range(len(pieces))
        }
        for hinge in hinges:
            incident[hinge.firstPiece].append(hinge)
            incident[hinge.secondPiece].append(hinge)

        frames: dict[int, np.ndarray] = {}
        nodeNames: dict[int, str] = {}
        # A slot can interrupt one bend line, so it hinges more than one pair.
        lineOccurrences: dict[int, int] = {}
        visited: set[int] = set()
        pieceOrder = sorted(
            range(len(pieces)), key=lambda index: pieces[index].area, reverse=True
        )

        for rootPiece in pieceOrder:
            if rootPiece in visited:
                continue
            rootName = (
                "father" if counters["father"] == 0 else f"father{counters['father']}"
            )
            counters["father"] += 1
            identity = np.eye(4, dtype=np.float64)
            frames[rootPiece] = identity
            nodeNames[rootPiece] = rootName
            visited.add(rootPiece)
            self.__addPieceNode(
                scene,
                pieces[rootPiece],
                rootName,
                None,
                identity,
                identity,
                {
                    "type": "part-root",
                    "role": "father",
                    "nodeId": rootName,
                    "part": int(partIndex),
                },
            )

            queue = [rootPiece]
            while queue:
                parentPiece = queue.pop(0)
                for hinge in incident[parentPiece]:
                    childPiece = (
                        hinge.secondPiece
                        if hinge.firstPiece == parentPiece
                        else hinge.firstPiece
                    )
                    if childPiece in visited:
                        continue

                    pivot = self.__pivot(hinge)
                    axis = self.__orientAxis(hinge, pieces[childPiece])
                    frame = self.__hingeFrame(pivot, axis)
                    # Both frames are expressed in world space, so cancelling
                    # the parent's leaves the child's matrix relative to it.
                    localMatrix = np.linalg.inv(frames[parentPiece]) @ frame
                    nodeName = f"son{counters['son']}"
                    counters["son"] += 1
                    occurrence = lineOccurrences.get(hinge.lineIndex, 0)
                    lineOccurrences[hinge.lineIndex] = occurrence + 1

                    frames[childPiece] = frame
                    nodeNames[childPiece] = nodeName
                    visited.add(childPiece)
                    self.__addPieceNode(
                        scene,
                        pieces[childPiece],
                        nodeName,
                        nodeNames[parentPiece],
                        localMatrix,
                        frame,
                        self.__bendExtras(
                            hinge,
                            pivot,
                            axis,
                            partIndex,
                            occurrence,
                            nodeName,
                            nodeNames[parentPiece],
                        ),
                    )
                    queue.append(childPiece)

    def __addPieceNode(
        self,
        scene: trimesh.Scene,
        piece: Polygon,
        nodeName: str,
        parentNodeName: str | None,
        localMatrix: np.ndarray,
        frame: np.ndarray,
        extras: dict[str, object],
    ) -> None:
        mesh = self.polygonMesh(piece)
        if mesh is None:
            return
        # Bake the mesh into its own frame, so that localMatrix @ meshLocal
        # puts every vertex back where the flat sheet had it.
        mesh.apply_transform(np.linalg.inv(frame))
        scene.add_geometry(
            mesh,
            node_name=nodeName,
            geom_name=f"{nodeName}_mesh",
            parent_node_name=parentNodeName,
            transform=localMatrix,
            metadata=extras,
        )

    def __pivot(self, hinge: Hinge) -> np.ndarray:
        return np.array(
            [float(hinge.pivot[0]), float(hinge.pivot[1]), self.pivotHeight],
            dtype=np.float64,
        )

    def __hingeFrame(self, pivot: np.ndarray, axis: np.ndarray) -> np.ndarray:
        # Turn local +X onto the bend line, which puts the piece on local +Y,
        # so that folding is a plain rotation around the node's own X axis.
        frame = trimesh.transformations.rotation_matrix(
            atan2(float(axis[1]), float(axis[0])), [0.0, 0.0, 1.0]
        )
        frame[:3, 3] = pivot
        return frame

    def __orientAxis(self, hinge: Hinge, childPiece: Polygon) -> np.ndarray:
        """Keep the folded piece on the left of the axis.

        Then a positive angle always folds upwards whatever direction the DXF
        drew the line. The side is read just off the hinge, because a piece can
        wrap around and have most of its area on the other side of the line.
        """
        axis = hinge.axis
        normal = np.array([-axis[1], axis[0]], dtype=np.float64)
        step = min(1e-4, max(hinge.edge.length / 4, 1e-7))
        middle = hinge.edge.interpolate(0.5, normalized=True)
        left = Point(middle.x + normal[0] * step, middle.y + normal[1] * step)
        right = Point(middle.x - normal[0] * step, middle.y - normal[1] * step)
        if childPiece.contains(left):
            return axis
        if childPiece.contains(right):
            return -axis
        reference = childPiece.representative_point()
        crossProduct = axis[0] * (reference.y - middle.y) - axis[1] * (reference.x - middle.x)
        return -axis if crossProduct < 0 else axis

    def __bendExtras(
        self,
        hinge: Hinge,
        pivot: np.ndarray,
        axis: np.ndarray,
        partIndex: int,
        occurrence: int,
        nodeName: str,
        parentNodeName: str,
    ) -> dict[str, object]:
        # The fold is always a rotation around the node's own X axis; `axis` is
        # that same direction read in the flat sheet, for the front end to show.
        # `start` and `end` span the whole bend line, while `bendPivot` sits on
        # the stretch of it where the two pieces really touch. It cannot be
        # called `pivot`: three.js reserves `userData.pivot` and, on any node
        # that has children, moves the node and zeroes its first child to
        # rebuild a pivot its own exporter writes, which tears the part apart.
        start, end = self.__bendLineEnds(hinge)
        return {
            "type": "bend-node",
            "role": "son",
            "nodeId": nodeName,
            "parentId": parentNodeName,
            "part": int(partIndex),
            "bendLineIndex": int(hinge.lineIndex),
            "occurrence": int(occurrence),
            "start": start,
            "end": end,
            "bendPivot": [float(value) for value in pivot],
            "axis": [float(value) for value in axis],
        }

    def __bendLineEnds(self, hinge: Hinge) -> tuple[list[float], list[float]]:
        coordinates = list(hinge.axisLine.coords)
        return (
            [float(coordinates[0][0]), float(coordinates[0][1]), self.pivotHeight],
            [float(coordinates[-1][0]), float(coordinates[-1][1]), self.pivotHeight],
        )
