"""The folding nodes of a sheet, shared by the GLB, the bend list and the price.

``SheetBuilder`` says which pieces exist and which bend line joins each pair;
this module walks them the way the GLB does and gives every piece a node. The
front end reads those nodes out of the GLB ``extras``, picks an angle per fold
and sends it back keyed by ``part``, ``bendLineIndex`` and ``occurrence``, so the
price and the CRM always talk about the very same flap.

A son node's frame sits on the bend line it hangs from, at half the sheet
thickness, with local +X along that line and the piece itself on local +Y:
rotating a son around its own X folds it exactly on the bend line, a positive
angle always folds upwards, and its own sons follow because they live in its
frame.
"""

from dataclasses import dataclass
from math import atan2

import numpy as np
import trimesh  # type: ignore
from shapely import Point, Polygon

from src.FileModule.sheetBuilder import Hinge, SheetModel

# Thickness of the preview sheet, in metres. The pivot sits mid thickness so
# folding does not push the pieces apart.
sheetThickness = 0.01
pivotHeight = sheetThickness / 2


@dataclass
class FoldNode:
    """One piece of a part, as a node of the GLB scene."""

    part: int
    piece: int
    nodeId: str
    parentId: str | None
    # -1 on a root (a piece that hangs from nothing); otherwise the bend line.
    bendLineIndex: int
    occurrence: int
    pivot: np.ndarray
    axis: np.ndarray
    start: list[float]
    end: list[float]
    # Length of the stretch where both pieces really touch, in metres.
    length: float
    frame: np.ndarray
    parentFrame: np.ndarray
    hinge: Hinge | None = None

    @property
    def isRoot(self) -> bool:
        return self.bendLineIndex < 0

    def localMatrix(self) -> np.ndarray:
        """The node matrix relative to its father, as the GLB stores it."""
        return np.linalg.inv(self.parentFrame) @ self.frame

    def metadata(self) -> dict[str, object]:
        """The ``extras`` the GLB ships for this node (three.js ``userData``)."""
        if self.isRoot:
            return {
                "type": "part-root",
                "role": "father",
                "nodeId": self.nodeId,
                "part": int(self.part),
            }
        # The fold is always a rotation around the node's own X axis; `axis` is
        # that same direction read in the flat sheet, for the front end to show.
        # `start` and `end` span the whole bend line, while `bendPivot` sits on
        # the stretch of it where the two pieces really touch. It cannot be
        # called `pivot`: three.js reserves `userData.pivot` and, on any node
        # that has children, moves the node and zeroes its first child to
        # rebuild a pivot its own exporter writes, which tears the part apart.
        return {
            "type": "bend-node",
            "role": "son",
            "nodeId": self.nodeId,
            "parentId": self.parentId,
            "part": int(self.part),
            "bendLineIndex": int(self.bendLineIndex),
            "occurrence": int(self.occurrence),
            "start": self.start,
            "end": self.end,
            "bendPivot": [float(value) for value in self.pivot],
            "axis": [float(value) for value in self.axis],
        }


def buildFoldNodes(model: SheetModel) -> list[FoldNode]:
    """Every piece of every part, roots first, in GLB order."""
    nodes: list[FoldNode] = []
    counters = {"father": 0, "son": 0}
    for partIndex, part in enumerate(model.parts):
        if not part.pieces:
            continue
        nodes.extend(_partNodes(partIndex, part.pieces, part.hinges, counters))
    return nodes


def _partNodes(
    partIndex: int,
    pieces: list[Polygon],
    hinges: list[Hinge],
    counters: dict[str, int],
) -> list[FoldNode]:
    incident: dict[int, list[Hinge]] = {index: [] for index in range(len(pieces))}
    for hinge in hinges:
        incident[hinge.firstPiece].append(hinge)
        incident[hinge.secondPiece].append(hinge)

    nodes: list[FoldNode] = []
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
        rootName = "father" if counters["father"] == 0 else f"father{counters['father']}"
        counters["father"] += 1
        identity = np.eye(4, dtype=np.float64)
        frames[rootPiece] = identity
        nodeNames[rootPiece] = rootName
        visited.add(rootPiece)
        nodes.append(
            FoldNode(
                part=int(partIndex),
                piece=rootPiece,
                nodeId=rootName,
                parentId=None,
                bendLineIndex=-1,
                occurrence=0,
                pivot=np.zeros(3, dtype=np.float64),
                axis=np.array([1.0, 0.0, 0.0], dtype=np.float64),
                start=[0.0, 0.0, 0.0],
                end=[0.0, 0.0, 0.0],
                length=0.0,
                frame=identity,
                parentFrame=identity,
            )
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

                pivot = _pivot(hinge)
                axis = _orientAxis(hinge, pieces[childPiece])
                frame = _hingeFrame(pivot, axis)
                nodeName = f"son{counters['son']}"
                counters["son"] += 1
                occurrence = lineOccurrences.get(hinge.lineIndex, 0)
                lineOccurrences[hinge.lineIndex] = occurrence + 1
                start, end = _bendLineEnds(hinge)

                frames[childPiece] = frame
                nodeNames[childPiece] = nodeName
                visited.add(childPiece)
                nodes.append(
                    FoldNode(
                        part=int(partIndex),
                        piece=childPiece,
                        nodeId=nodeName,
                        parentId=nodeNames[parentPiece],
                        bendLineIndex=int(hinge.lineIndex),
                        occurrence=occurrence,
                        pivot=pivot,
                        axis=axis,
                        start=start,
                        end=end,
                        length=float(hinge.edge.length),
                        frame=frame,
                        parentFrame=frames[parentPiece],
                        hinge=hinge,
                    )
                )
                queue.append(childPiece)
    return nodes


def _pivot(hinge: Hinge) -> np.ndarray:
    return np.array(
        [float(hinge.pivot[0]), float(hinge.pivot[1]), pivotHeight],
        dtype=np.float64,
    )


def _hingeFrame(pivot: np.ndarray, axis: np.ndarray) -> np.ndarray:
    # Turn local +X onto the bend line, which puts the piece on local +Y,
    # so that folding is a plain rotation around the node's own X axis.
    frame = trimesh.transformations.rotation_matrix(
        atan2(float(axis[1]), float(axis[0])), [0.0, 0.0, 1.0]
    )
    frame[:3, 3] = pivot
    return frame


def _orientAxis(hinge: Hinge, childPiece: Polygon) -> np.ndarray:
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


def _bendLineEnds(hinge: Hinge) -> tuple[list[float], list[float]]:
    coordinates = list(hinge.axisLine.coords)
    return (
        [float(coordinates[0][0]), float(coordinates[0][1]), pivotHeight],
        [float(coordinates[-1][0]), float(coordinates[-1][1]), pivotHeight],
    )
