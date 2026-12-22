"""Read a DXF into the flat list of geometries the rest of the module stores.

Output, in metres and centred on the drawing:

- ``Polygon``: every closed cutting contour (exterior ring only; nesting is
  resolved later by ``SheetBuilder``).
- ``LineString``: single-line cuts left inside the material (lances, slits).
- ``MultiLineString``: one per bend; ``geoms[0]`` is the bend line and the rest
  are its bend zone (extent) lines.
"""

import logging
from collections import Counter
from io import BytesIO
from math import atan2, dist, pi, radians
from typing import Any, Iterable, Iterator

import numpy as np
import shapely
from ezdxf import path, recover  # type: ignore
from ezdxf.document import Drawing  # type: ignore
from ezdxf.lldxf.tagger import binary_tags_loader  # type: ignore
from ezdxf.math import Vec3  # type: ignore
from shapely import Geometry, LineString, MultiLineString, Point, Polygon, STRtree
from shapely.affinity import scale, translate
from shapely.ops import linemerge, unary_union

from src.FileModule.enums import DxfLayers, ExceptionsEnum
from src.FileModule.sheetBuilder import GRID

Coordinates = list[tuple[float, float]]


class DxfReader:

    unitsToMeters: dict[int, float] = {
        1: 0.0254,
        2: 0.3048,
        3: 1609.34,
        4: 0.001,
        5: 0.01,
        6: 1.0,
        7: 1000.0,
        8: 2.54e-08,
        9: 2.54e-05,
        10: 0.9144,
        11: 1e-10,
        12: 1e-09,
        13: 1e-06,
        14: 0.1,
        15: 10.0,
        16: 100.0,
        17: 1e09,
        18: 1.495978707e11,
        19: 9.461e15,
        20: 3.086e16,
    }
    # Drawings without units are read as millimetres.
    defaultUnitsToMeters = 0.001

    grid = GRID
    # Open ends closer than this are the same point.
    gapTolerance = 10 * GRID
    # Dangling ends this close are bridged (CAM micro-joints).
    bridgeTolerance = 1e-3
    # A zone line belongs to the nearest bend within these limits.
    extentMaxDistance = 0.025
    extentMaxAngle = radians(3)

    maxInsertDepth = 8
    maxEntities = 200_000
    maxVertices = 2_000_000

    profileTypes = {"LINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE", "LWPOLYLINE", "POLYLINE"}
    straightTypes = {"LINE", "LWPOLYLINE", "POLYLINE"}
    binarySentinel = b"AutoCAD Binary DXF\r\n\x1a\x00"

    def __init__(self) -> None:
        self.__logger = logging.getLogger("DxfReader")

    # ---------------------------------------------------------------- reading

    def read(self, data: bytes) -> list[Geometry]:
        doc = self.__load(data)
        factor = self.__unitFactor(doc)
        tolerance = self.grid / factor

        profiles: list[tuple[Coordinates, bool]] = []
        bendLines: list[Coordinates] = []
        extentLines: list[Coordinates] = []
        skipped: Counter[str] = Counter()
        vertexCount = 0

        for entity, layer, dashed in self.__walk(doc):
            kind = entity.dxftype()
            if layer in DxfLayers.IGNORED.value:
                continue
            isBend = layer in DxfLayers.BEND.value
            isExtent = layer in DxfLayers.BEND_EXTENT.value
            if isBend or isExtent:
                if kind not in self.straightTypes:
                    skipped[f"{kind}@{layer}"] += 1
                    continue
            elif kind not in self.profileTypes or dashed:
                skipped[kind if not dashed else f"{kind}(discontinua)"] += 1
                continue
            coordinates = self.__flatten(entity, tolerance)
            if coordinates is None:
                skipped[kind] += 1
                continue
            vertexCount += len(coordinates)
            if vertexCount > self.maxVertices:
                raise ValueError(ExceptionsEnum.TOO_COMPLEX.value)
            if isBend:
                bendLines.extend(self.__straightSegments(coordinates, tolerance))
            elif isExtent:
                extentLines.extend(self.__straightSegments(coordinates, tolerance))
            else:
                profiles.append((coordinates, self.__isClosedEntity(entity)))

        if skipped:
            self.__logger.info("Entidades ignoradas: %s", dict(skipped))
        if not profiles:
            raise ValueError(ExceptionsEnum.NO_CONTOURS.value)

        allPoints = np.array([point for coordinates, _ in profiles for point in coordinates])
        minx, miny = allPoints.min(axis=0)
        maxx, maxy = allPoints.max(axis=0)
        centre = ((minx + maxx) / 2, (miny + maxy) / 2)

        def toMetres(geometry: Geometry) -> Geometry:
            moved = translate(geometry, -centre[0], -centre[1])
            return scale(moved, xfact=factor, yfact=factor, origin=(0, 0))

        contours, slits = self.__contours(
            [toMetres(self.__ring(coordinates, closed)) for coordinates, closed in profiles]
        )
        if not contours:
            raise ValueError(ExceptionsEnum.NO_CONTOURS.value)

        bends = [toMetres(LineString(line)) for line in bendLines]
        extents = [toMetres(LineString(line)) for line in extentLines]
        result: list[Geometry] = list(contours)
        result.extend(slits)
        result.extend(self.__bendGroups(bends, extents))
        return result

    def __load(self, data: bytes) -> Drawing:
        if data.startswith(self.binarySentinel):
            try:
                return Drawing.load(binary_tags_loader(data))
            except Exception as e:
                raise ValueError(
                    ExceptionsEnum.UNREADABLE_DXF.value.replace(":description", str(e))
                ) from e
        if data[:4] == b"AC10":
            raise ValueError(ExceptionsEnum.DWG_FILE.value)
        try:
            doc, _ = recover.read(BytesIO(data))
            return doc
        except Exception as e:
            raise ValueError(
                ExceptionsEnum.UNREADABLE_DXF.value.replace(":description", str(e))
            ) from e

    def __unitFactor(self, doc: Drawing) -> float:
        units = int(doc.units or 0)
        if units == 0:
            self.__logger.warning("DXF sin unidades ($INSUNITS=0): se asumen milímetros")
            return self.defaultUnitsToMeters
        factor = self.unitsToMeters.get(units)
        if factor is None:
            raise ValueError(ExceptionsEnum.UNKNOWN_UNITS.value.replace(":units", str(units)))
        return factor

    # ---------------------------------------------------------------- walking

    def __walk(self, doc: Drawing) -> Iterator[tuple[Any, str, bool]]:
        """Modelspace entities with their effective layer, block references expanded."""
        hiddenLayers: set[str] = set()
        layerLinetypes: dict[str, str] = {}
        for layer in doc.layers:
            name = str(layer.dxf.name).upper()
            if layer.is_off() or layer.is_frozen():
                hiddenLayers.add(name)
            layerLinetypes[name] = str(layer.dxf.get("linetype", "CONTINUOUS")).upper()
        dashedLinetypes: set[str] = set()
        for linetype in doc.linetypes:
            try:
                if len(linetype.simplified_line_pattern()) > 0:
                    dashedLinetypes.add(str(linetype.dxf.name).upper())
            except Exception:
                continue
        counter = [0]

        def visit(
            entities: Iterable[Any], parentLayer: str | None, parentLinetype: str, depth: int
        ) -> Iterator[tuple[Any, str, bool]]:
            for entity in entities:
                counter[0] += 1
                if counter[0] > self.maxEntities:
                    raise ValueError(ExceptionsEnum.TOO_COMPLEX.value)
                if entity.dxf.get("invisible", 0):
                    continue
                layer = str(entity.dxf.get("layer", "0"))
                if parentLayer is not None and layer == "0":
                    layer = parentLayer
                layer = layer.upper()
                if layer in hiddenLayers:
                    continue
                linetype = str(entity.dxf.get("linetype", "BYLAYER")).upper()
                if linetype == "BYLAYER":
                    linetype = layerLinetypes.get(layer, "CONTINUOUS")
                elif linetype == "BYBLOCK":
                    linetype = parentLinetype
                if entity.dxftype() == "INSERT":
                    yield from self.__expand(doc, entity, layer, linetype, depth, visit)
                    continue
                if not self.__isFlat(entity):
                    continue
                yield entity, layer, linetype in dashedLinetypes

        yield from visit(doc.modelspace(), None, "CONTINUOUS", 0)

    def __expand(
        self, doc: Drawing, insert: Any, layer: str, linetype: str, depth: int, visit: Any
    ) -> Iterator[tuple[Any, str, bool]]:
        if depth >= self.maxInsertDepth:
            return
        block = doc.blocks.get(insert.dxf.name)
        if block is None or block.block_record.is_xref:
            return
        # title blocks and other annotation blocks carry attribute definitions
        if any(entity.dxftype() == "ATTDEF" for entity in block):
            return
        inserts = insert.multi_insert() if insert.mcount > 1 else [insert]
        for single in inserts:
            try:
                children = list(single.virtual_entities())
            except Exception:
                continue
            yield from visit(children, layer, linetype, depth + 1)

    def __isFlat(self, entity: Any) -> bool:
        """Only entities drawn in the XY plane (normal along ±Z) make sense here."""
        if not entity.dxf.hasattr("extrusion"):
            return True
        extrusion = Vec3(entity.dxf.extrusion)
        return abs(extrusion.x) < 1e-9 and abs(extrusion.y) < 1e-9

    def __isClosedEntity(self, entity: Any) -> bool:
        kind = entity.dxftype()
        if kind in ("LWPOLYLINE", "SPLINE"):
            return bool(entity.closed)
        if kind == "POLYLINE":
            return bool(entity.is_closed)
        return False

    def __flatten(self, entity: Any, tolerance: float) -> Coordinates | None:
        try:
            if entity.dxftype() == "POLYLINE" and (
                entity.is_polygon_mesh or entity.is_poly_face_mesh
            ):
                return None
            vertices = list(path.make_path(entity).flattening(distance=tolerance))
        except Exception:
            return None
        coordinates = [(float(vertex.x), float(vertex.y)) for vertex in vertices]
        if len(coordinates) < 2:
            return None
        return coordinates

    def __straightSegments(self, coordinates: Coordinates, tolerance: float) -> list[Coordinates]:
        """A bend or zone line as straight segments (one when collinear)."""
        start, end = coordinates[0], coordinates[-1]
        length = dist(start, end)
        if length > tolerance:
            direction = ((end[0] - start[0]) / length, (end[1] - start[1]) / length)
            if all(
                abs(direction[0] * (y - start[1]) - direction[1] * (x - start[0])) <= tolerance
                for x, y in coordinates
            ):
                return [[start, end]]
        return [
            [first, second]
            for first, second in zip(coordinates, coordinates[1:])
            if dist(first, second) > tolerance
        ]

    def __ring(self, coordinates: Coordinates, closedFlag: bool) -> Geometry:
        if closedFlag and coordinates[0] != coordinates[-1]:
            coordinates = coordinates + [coordinates[0]]
        return LineString(coordinates)

    # --------------------------------------------------------------- contours

    def __contours(self, lines: list[Geometry]) -> tuple[list[Polygon], list[LineString]]:
        closed: list[Polygon] = []
        opened: list[LineString] = []
        for line in lines:
            coordinates = list(line.coords)
            if len(coordinates) >= 4 and dist(coordinates[0][:2], coordinates[-1][:2]) <= self.grid:
                coordinates[-1] = coordinates[0]
                closed.append(Polygon(coordinates))
            else:
                opened.append(line)

        contours: list[Polygon] = []
        for polygon in closed:
            contours.extend(self.__validRings(polygon))

        slits: list[LineString] = []
        if opened:
            faces, leftovers = self.__closeOpenLines(opened)
            for face in faces:
                contours.extend(self.__validRings(Polygon(face.exterior)))
            if leftovers:
                material = unary_union(contours) if contours else None
                for line in leftovers:
                    if material is not None and line.intersects(material):
                        slits.append(line)
                self.__logger.info(
                    "Líneas abiertas: %d como cortes simples, %d descartadas",
                    len(slits),
                    len(leftovers) - len(slits),
                )
        return [contour for contour in contours if contour.area > self.grid**2], slits

    def __validRings(self, polygon: Polygon) -> list[Polygon]:
        """Every ring of the contour, valid and on the grid.

        A self-touching contour (outline, bridge and hole drawn in one go) comes
        back from make_valid with a hole, which must stay a contour.
        """
        geometry: Geometry = polygon
        if not geometry.is_valid:
            geometry = shapely.make_valid(geometry)
        geometry = shapely.set_precision(geometry, self.grid)
        rings: list[Polygon] = []
        for part in self.__polygons(geometry):
            rings.append(Polygon(part.exterior))
            rings.extend(Polygon(interior) for interior in part.interiors)
        return rings

    def __closeOpenLines(
        self, lines: list[LineString]
    ) -> tuple[list[Polygon], list[LineString]]:
        """Close loose linework into faces; what stays open comes back as lines."""
        lines = self.__clusterEnds(lines)
        noded = unary_union([shapely.set_precision(line, self.grid) for line in lines])
        segments = self.__lines(noded)
        segments.extend(self.__bridges(segments))
        noded = unary_union(segments)
        polygons, cuts, dangles, invalid = shapely.polygonize_full([noded])
        faces = [face for face in self.__polygons(polygons) if face.area > self.grid**2]
        leftovers = self.__lines(cuts) + self.__lines(dangles) + self.__lines(invalid)
        if leftovers:
            leftovers = self.__lines(linemerge(leftovers))
        return faces, leftovers

    def __clusterEnds(self, lines: list[LineString]) -> list[LineString]:
        """Move open ends that are within the gap tolerance onto one point."""
        ends = [Point(line.coords[index][:2]) for line in lines for index in (0, -1)]
        tree = STRtree(ends)
        pairs = tree.query(ends, predicate="dwithin", distance=self.gapTolerance)
        root = list(range(len(ends)))

        def find(index: int) -> int:
            while root[index] != index:
                root[index] = root[root[index]]
                index = root[index]
            return index

        for first, second in zip(pairs[0], pairs[1]):
            a, b = find(int(first)), find(int(second))
            if a != b:
                root[b] = a
        members: dict[int, list[int]] = {}
        for index in range(len(ends)):
            members.setdefault(find(index), []).append(index)
        target: dict[int, tuple[float, float]] = {}
        for group in members.values():
            x = sum(ends[index].x for index in group) / len(group)
            y = sum(ends[index].y for index in group) / len(group)
            for index in group:
                target[index] = (x, y)
        moved: list[LineString] = []
        for number, line in enumerate(lines):
            coordinates = [coordinate[:2] for coordinate in line.coords]
            coordinates[0] = target[2 * number]
            coordinates[-1] = target[2 * number + 1]
            if len(coordinates) >= 2 and LineString(coordinates).length > 0:
                moved.append(LineString(coordinates))
        return moved

    def __bridges(self, segments: list[LineString]) -> list[LineString]:
        """Join pairs of dangling ends a micro-joint apart."""
        degree: Counter[tuple[float, float]] = Counter()
        for segment in segments:
            degree[tuple(segment.coords[0][:2])] += 1  # type: ignore
            degree[tuple(segment.coords[-1][:2])] += 1  # type: ignore
        loose = [Point(point) for point, count in degree.items() if count == 1]
        if len(loose) < 2:
            return []
        tree = STRtree(loose)
        nearest: dict[int, int] = {}
        for index, point in enumerate(loose):
            candidates = [
                int(other)
                for other in tree.query(point, predicate="dwithin", distance=self.bridgeTolerance)
                if int(other) != index
            ]
            if candidates:
                nearest[index] = min(candidates, key=lambda other: point.distance(loose[other]))
        bridges: list[LineString] = []
        for index, other in nearest.items():
            if index < other and nearest.get(other) == index:
                bridges.append(LineString([loose[index], loose[other]]))
        return bridges

    # ------------------------------------------------------------------ bends

    def __bendGroups(
        self, bends: list[LineString], extents: list[LineString]
    ) -> list[MultiLineString]:
        groups: list[list[LineString]] = [[bend] for bend in bends]
        if not bends:
            if extents:
                self.__logger.info("%d líneas de zona de doblez sin doblez", len(extents))
            return []
        for extent in extents:
            best: tuple[float, int] | None = None
            for index, bend in enumerate(bends):
                angle = abs(self.__angle(bend) - self.__angle(extent)) % pi
                angle = min(angle, pi - angle)
                distance = bend.distance(extent)
                if angle > self.extentMaxAngle or distance > self.extentMaxDistance:
                    continue
                if best is None or distance < best[0]:
                    best = (distance, index)
            if best is not None:
                groups[best[1]].append(extent)
        return [MultiLineString(group) for group in groups]

    def __angle(self, line: LineString) -> float:
        (x0, y0), (x1, y1) = line.coords[0][:2], line.coords[-1][:2]
        return atan2(y1 - y0, x1 - x0) % pi

    # ---------------------------------------------------------------- helpers

    def __polygons(self, geometry: Geometry) -> list[Polygon]:
        if isinstance(geometry, Polygon):
            return [] if geometry.is_empty else [geometry]
        result: list[Polygon] = []
        for part in getattr(geometry, "geoms", []):
            result.extend(self.__polygons(part))
        return result

    def __lines(self, geometry: Geometry) -> list[LineString]:
        if geometry is None or geometry.is_empty:
            return []
        if isinstance(geometry, LineString):
            return [geometry]
        result: list[LineString] = []
        for part in getattr(geometry, "geoms", []):
            result.extend(self.__lines(part))
        return result
