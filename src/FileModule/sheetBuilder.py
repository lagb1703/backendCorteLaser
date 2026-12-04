"""Turn the stored geometries of a sheet into parts, folding pieces and hinges.

The stored geometries (see ``dxfReader``) are a flat list of:

- ``Polygon``: a closed cutting contour, in metres. Old uploads may store
  polygons with holes, which are exploded back into contours.
- ``LineString``: a single-line cut (lance, slit relief) inside the material.
- ``MultiLineString``: a bend; ``geoms[0]`` is its axis and the rest are the
  lines that delimit its bend zone (extents).

Every exporter and the price use this one model, so they always agree.
"""

from dataclasses import dataclass, field
from math import hypot
from typing import Iterable

import geopandas as gpd
import numpy as np
import shapely
from shapely import (
    Geometry,
    LineString,
    MultiLineString,
    MultiPolygon,
    Polygon,
    STRtree,
)
from shapely.ops import linemerge, split, unary_union

# One tolerance for everything: 0.01 mm, in metres.
GRID = 1e-5


@dataclass
class Bend:
    axis: LineString
    extents: list[LineString] = field(default_factory=lambda: [])


@dataclass
class Hinge:
    """The edge two pieces share along a bend line."""

    firstPiece: int
    secondPiece: int
    # Middle of the shared edge, in the flat sheet (x, y).
    pivot: np.ndarray
    # Unit direction of the bend line (x, y, 0).
    axis: np.ndarray
    lineIndex: int
    # The whole bend line, as drawn.
    axisLine: LineString
    # The stretch of it where both pieces really touch.
    edge: LineString


@dataclass
class PartModel:
    polygon: Polygon
    pieces: list[Polygon]
    hinges: list[Hinge]


@dataclass
class SheetModel:
    parts: list[PartModel]
    bends: list[Bend]
    slits: list[LineString]

    @property
    def cutLength(self) -> float:
        """Length the laser cuts: every outline and hole plus single-line cuts.

        Shared edges are dissolved, so two parts touching along a line count
        it once, and bend lines never count.
        """
        lines: list[Geometry] = [part.polygon.boundary for part in self.parts]
        lines.extend(self.slits)
        if not lines:
            return 0.0
        return float(unary_union(lines).length)

    @property
    def bendCount(self) -> int:
        """Bend lines that actually fold some piece."""
        return len(
            {
                hinge.lineIndex
                for part in self.parts
                for hinge in part.hinges
                if hinge.lineIndex >= 0
            }
        )


class SheetBuilder:

    grid = GRID
    # Bends this close to parallel (radians) are merged when collinear.
    parallelTolerance = 1e-3
    # How far a split cut overshoots its ends, so the split always registers.
    overshoot = GRID / 10

    # ------------------------------------------------------------------ model

    def build(self, geometries: gpd.GeoSeries | Iterable[Geometry]) -> SheetModel:
        polygons, bends, slits = self.classify(geometries)
        parts = self.buildParts(polygons)
        partSlits = [
            slit
            for slit in slits
            if any(slit.intersects(part.buffer(-self.grid)) for part in parts)
        ]
        models: list[PartModel] = []
        for part in parts:
            pieces, cutters = self.splitPart(part, bends, partSlits)
            hinges = self.buildHinges(pieces, cutters, bends)
            models.append(PartModel(part, pieces, hinges))
        return SheetModel(models, bends, partSlits)

    def classify(
        self, geometries: gpd.GeoSeries | Iterable[Geometry]
    ) -> tuple[list[Polygon], list[Bend], list[LineString]]:
        polygons: list[Polygon] = []
        groups: list[MultiLineString] = []
        slits: list[LineString] = []
        for geometry in list(geometries):
            if geometry is None or geometry.is_empty:
                continue
            if isinstance(geometry, Polygon):
                polygons.append(geometry)
            elif isinstance(geometry, MultiPolygon):
                polygons.extend(geometry.geoms)
            elif isinstance(geometry, MultiLineString):
                groups.append(geometry)
            elif isinstance(geometry, LineString):
                slits.append(self.__flat(geometry))
        return polygons, self.mergeBends(groups), slits

    # ------------------------------------------------------------------ parts

    def buildParts(self, polygons: list[Polygon]) -> list[Polygon]:
        """Solid parts from closed contours, by even-odd nesting.

        A contour inside another one is its hole, a contour inside that hole is
        an island, and so on. A smaller contour that crosses a bigger one at the
        same level is a cut-out of it (a notch drawn over the edge).
        """
        rings = self.__dedupe(self.__rings(polygons))
        count = len(rings)
        if count == 0:
            return []
        areas = [ring.area for ring in rings]
        tree = STRtree(rings)
        grown: dict[int, Geometry] = {}

        def coverOf(index: int) -> Geometry:
            if index not in grown:
                cover = rings[index].buffer(self.grid)
                shapely.prepare(cover)
                grown[index] = cover
            return grown[index]

        # rings are sorted by decreasing area, so a parent always has a lower index
        parent: list[int | None] = [None] * count
        for index, ring in enumerate(rings):
            best: int | None = None
            for candidate in tree.query(ring):
                other = int(candidate)
                if other >= index or areas[other] <= areas[index]:
                    continue
                if coverOf(other).covers(ring) and (best is None or other > best):
                    best = other
            parent[index] = best

        depth: list[int] = [0] * count
        mergedInto: list[int | None] = [None] * count
        for index, ring in enumerate(rings):
            sibling = self.__overlappingSibling(index, rings, areas, parent, mergedInto, tree)
            if sibling is not None:
                if depth[sibling] % 2 == 0:
                    parent[index] = sibling
                else:
                    mergedInto[index] = sibling
                    for child in range(index + 1, count):
                        if parent[child] == index:
                            parent[child] = sibling
            ownParent = parent[index]
            if mergedInto[index] is not None:
                depth[index] = depth[mergedInto[index]]  # type: ignore
            else:
                depth[index] = 0 if ownParent is None else depth[ownParent] + 1

        regions: dict[int, list[Polygon]] = {index: [rings[index]] for index in range(count)}
        for index in range(count):
            target = mergedInto[index]
            if target is not None:
                regions[target].append(rings[index])

        holes: dict[int, list[Polygon]] = {}
        for index in range(count):
            owner = parent[index]
            if mergedInto[index] is None and owner is not None:
                holes.setdefault(owner, []).extend(regions[index])

        parts: list[Polygon] = []
        for index in range(count):
            if mergedInto[index] is not None or depth[index] % 2 != 0:
                continue
            solid: Geometry = rings[index]
            if index in holes:
                solid = rings[index].difference(unary_union(holes[index]))
            parts.extend(self.__polygons(shapely.make_valid(solid)))
        parts = [part for part in parts if part.area > self.grid**2]
        parts.sort(key=self.__orderKey)
        return parts

    def __orderKey(self, polygon: Polygon) -> tuple[float, float, float]:
        """Biggest first, then left to right and bottom to top: stable node names."""
        centroid = polygon.centroid
        return (-round(polygon.area, 12), round(centroid.x, 9), round(centroid.y, 9))

    def __overlappingSibling(
        self,
        index: int,
        rings: list[Polygon],
        areas: list[float],
        parent: list[int | None],
        mergedInto: list[int | None],
        tree: STRtree,
    ) -> int | None:
        """The biggest bigger contour at the same level that truly overlaps."""
        ring = rings[index]
        for candidate in sorted(int(value) for value in tree.query(ring)):
            if candidate >= index or mergedInto[candidate] is not None:
                continue
            if parent[candidate] != parent[index] or areas[candidate] <= areas[index]:
                continue
            overlap = ring.intersection(rings[candidate])
            if not overlap.is_empty and not overlap.buffer(-self.grid).is_empty:
                return candidate
        return None

    def __rings(self, polygons: list[Polygon]) -> list[Polygon]:
        cleaned: list[Polygon] = []
        for polygon in polygons:
            cleaned.extend(self.__polygons(self.__snap(polygon)))
        exteriors = [Polygon(polygon.exterior) for polygon in cleaned]
        exteriorTree = STRtree(exteriors) if exteriors else None
        rings: list[Polygon] = []
        for owner, polygon in enumerate(cleaned):
            rings.append(exteriors[owner])
            for interior in polygon.interiors:
                hole = Polygon(interior)
                if exteriorTree is not None and self.__isTiled(hole, owner, exteriors, exteriorTree):
                    continue
                rings.append(hole)
        return [ring for ring in rings if ring.is_valid and ring.area > self.grid**2]

    def __isTiled(
        self, hole: Polygon, owner: int, exteriors: list[Polygon], tree: STRtree
    ) -> bool:
        """Whether other contours exactly fill this hole.

        Old uploads stored polygonize faces: an outline whose hole was split by
        a loose line came back as the outline (with the hole) plus the halves of
        the hole. The halves already describe the hole, so the ring is dropped.
        """
        cover = hole.buffer(self.grid)
        inside = [
            exteriors[int(other)]
            for other in tree.query(hole)
            if int(other) != owner and cover.covers(exteriors[int(other)])
        ]
        if not inside:
            return False
        return abs(sum(polygon.area for polygon in inside) - hole.area) <= self.grid * hole.length

    def __dedupe(self, rings: list[Polygon]) -> list[Polygon]:
        unique: dict[bytes, Polygon] = {}
        for ring in rings:
            unique.setdefault(shapely.normalize(ring).wkb, ring)
        ordered = sorted(unique.values(), key=lambda ring: -ring.area)
        if not ordered:
            return []
        tree = STRtree(ordered)
        dropped = [False] * len(ordered)
        for index, ring in enumerate(ordered):
            if dropped[index]:
                continue
            for candidate in tree.query(ring):
                other = int(candidate)
                if other <= index or dropped[other]:
                    continue
                if abs(ordered[other].area - ring.area) > 2 * self.grid * ring.length:
                    continue
                if ring.hausdorff_distance(ordered[other]) <= 2 * self.grid:
                    dropped[other] = True
        return [ring for ring, isDropped in zip(ordered, dropped) if not isDropped]

    # ------------------------------------------------------------------ bends

    def mergeBends(self, groups: list[MultiLineString]) -> list[Bend]:
        """Bends from the stored groups, merging collinear duplicates.

        A bend drawn as two touching LINEs, or twice a hair apart, is one bend.
        """
        bends: list[Bend] = []
        for group in groups:
            lines = [self.__flat(line) for line in group.geoms]
            if not lines or lines[0].length <= self.grid:
                continue
            axis = LineString([lines[0].coords[0], lines[0].coords[-1]])
            merged = False
            for bend in bends:
                joined = self.__joinCollinear(bend.axis, axis)
                if joined is not None:
                    bend.axis = joined
                    bend.extents.extend(lines[1:])
                    merged = True
                    break
            if not merged:
                bends.append(Bend(axis, list(lines[1:])))
        return bends

    def __joinCollinear(self, first: LineString, second: LineString) -> LineString | None:
        origin, direction, length = self.__frame(first)
        offsets: list[float] = []
        for coordinate in (second.coords[0], second.coords[-1]):
            relative = np.asarray(coordinate[:2], dtype=np.float64) - origin
            if abs(direction[0] * relative[1] - direction[1] * relative[0]) > self.grid:
                return None
            offsets.append(float(np.dot(relative, direction)))
        low, high = min(offsets), max(offsets)
        if low > length + self.grid or high < -self.grid:
            return None
        start, end = min(0.0, low), max(length, high)
        return LineString(
            [tuple(origin + direction * start), tuple(origin + direction * end)]
        )

    def splitPart(
        self, part: Polygon, bends: list[Bend], slits: list[LineString]
    ) -> tuple[list[Polygon], list[tuple[int, LineString]]]:
        """Cut a part along the bends that apply to it.

        A bend applies when its line enters the material and, if it has extent
        lines, at least one of them does too. Its line is extended to the edge
        of the part (CAD often stops it a little short) but never past a hole,
        a single-line cut or another bend, so it only cuts what it reached.
        """
        inner = part.buffer(-self.grid)
        if inner.is_empty:
            return [part], []
        localSlits = [slit for slit in slits if slit.intersects(inner)]
        cutters: list[tuple[int, LineString]] = []
        for index, bend in enumerate(bends):
            if not bend.axis.intersects(inner):
                continue
            if bend.extents and not any(extent.intersects(inner) for extent in bend.extents):
                continue
            barriers = localSlits + [
                other.axis for otherIndex, other in enumerate(bends) if otherIndex != index
            ]
            for chunk in self.__chunks(part, bend.axis, barriers):
                cutters.append((index, chunk))
        if not cutters:
            return [part], []
        splitter = unary_union([chunk for _, chunk in cutters] + localSlits)
        try:
            result = split(part, splitter)
        except Exception:
            return [part], []
        pieces = [
            piece
            for geometry in getattr(result, "geoms", [result])
            for piece in self.__polygons(geometry)
            if piece.area > self.grid**2
        ]
        pieces.sort(key=self.__orderKey)
        return (pieces or [part]), cutters

    def __chunks(
        self, part: Polygon, axis: LineString, barriers: list[LineString]
    ) -> list[LineString]:
        """The stretches of the bend line, extended, that cross the material."""
        origin, direction, length = self.__frame(axis)
        minx, miny, maxx, maxy = part.bounds
        reach = hypot(maxx - minx, maxy - miny) + length
        line = LineString(
            [tuple(origin - direction * reach), tuple(origin + direction * (length + reach))]
        )

        def offset(point: tuple[float, ...]) -> float:
            return float(np.dot(np.asarray(point[:2], dtype=np.float64) - origin, direction))

        intervals: list[list[float]] = []
        for segment in self.__lines(part.intersection(line)):
            a, b = offset(segment.coords[0]), offset(segment.coords[-1])
            intervals.append([min(a, b), max(a, b)])
        intervals.sort()
        merged: list[list[float]] = []
        for interval in intervals:
            if merged and interval[0] <= merged[-1][1] + self.grid:
                merged[-1][1] = max(merged[-1][1], interval[1])
            else:
                merged.append(interval)

        stops: list[float] = []
        for barrier in barriers:
            crossing = line.intersection(barrier)
            for geometry in getattr(crossing, "geoms", [crossing]):
                if geometry.is_empty:
                    continue
                for coordinate in geometry.coords:
                    stops.append(offset(coordinate))
        stops.sort()

        chunks: list[LineString] = []
        for start, end in merged:
            cuts = [start] + [stop for stop in stops if start + self.grid < stop < end - self.grid] + [end]
            for low, high in zip(cuts, cuts[1:]):
                overlap = min(high, length) - max(low, 0.0)
                if high - low <= self.grid or overlap <= self.grid:
                    continue
                chunks.append(
                    LineString(
                        [
                            tuple(origin + direction * (low - self.overshoot)),
                            tuple(origin + direction * (high + self.overshoot)),
                        ]
                    )
                )
        return chunks

    # ----------------------------------------------------------------- hinges

    def buildHinges(
        self,
        pieces: list[Polygon],
        cutters: list[tuple[int, LineString]],
        bends: list[Bend],
    ) -> list[Hinge]:
        if len(pieces) < 2 or not cutters:
            return []
        zones: dict[int, Geometry] = {}
        for index, chunk in cutters:
            zones.setdefault(index, chunk.buffer(self.grid, cap_style="flat"))
            zones[index] = zones[index].union(chunk.buffer(self.grid, cap_style="flat"))

        tree = STRtree(pieces)
        hinges: list[Hinge] = []
        for first, piece in enumerate(pieces):
            for candidate in tree.query(piece):
                second = int(candidate)
                if second <= first:
                    continue
                shared = piece.boundary.intersection(pieces[second].boundary)
                if shared.is_empty or shared.length <= self.grid:
                    continue
                hinge = self.__hingeOn(first, second, shared, zones, bends)
                if hinge is not None:
                    hinges.append(hinge)
        return hinges

    def __hingeOn(
        self,
        first: int,
        second: int,
        shared: Geometry,
        zones: dict[int, Geometry],
        bends: list[Bend],
    ) -> Hinge | None:
        best: tuple[float, int, LineString] | None = None
        for index, zone in zones.items():
            _, direction, _ = self.__frame(bends[index].axis)
            pieces = self.__lines(shared.intersection(zone))
            if not pieces:
                continue
            runs = [
                run
                for run in self.__lines(linemerge(pieces))
                if run.length > 2 * self.grid and self.__isParallel(run, direction)
            ]
            if not runs:
                continue
            run = max(runs, key=lambda line: line.length)
            if best is None or run.length > best[0]:
                best = (run.length, index, run)
        if best is None:
            return None
        _, index, edge = best
        origin, direction, _ = self.__frame(bends[index].axis)
        middle = edge.interpolate(0.5, normalized=True)
        # put the pivot exactly on the bend line
        relative = np.array([middle.x, middle.y]) - origin
        pivot = origin + direction * float(np.dot(relative, direction))
        return Hinge(
            first,
            second,
            pivot,
            np.array([direction[0], direction[1], 0.0], dtype=np.float64),
            index,
            bends[index].axis,
            edge,
        )

    def __isParallel(self, line: LineString, direction: np.ndarray) -> bool:
        start = np.asarray(line.coords[0][:2], dtype=np.float64)
        end = np.asarray(line.coords[-1][:2], dtype=np.float64)
        vector = end - start
        size = float(np.linalg.norm(vector))
        if size <= self.grid:
            return False
        vector /= size
        return abs(vector[0] * direction[1] - vector[1] * direction[0]) <= 1e-3

    # ---------------------------------------------------------------- helpers

    def __frame(self, line: LineString) -> tuple[np.ndarray, np.ndarray, float]:
        origin = np.asarray(line.coords[0][:2], dtype=np.float64)
        end = np.asarray(line.coords[-1][:2], dtype=np.float64)
        vector = end - origin
        length = float(np.linalg.norm(vector))
        direction = vector / length if length > 0 else np.array([1.0, 0.0])
        return origin, direction, length

    def __snap(self, polygon: Polygon) -> Geometry:
        polygon = self.__flatPolygon(polygon)
        if not polygon.is_valid:
            polygon = shapely.make_valid(polygon)
        return shapely.set_precision(polygon, self.grid)

    def __flat(self, line: LineString) -> LineString:
        return LineString([(x[0], x[1]) for x in line.coords])

    def __flatPolygon(self, polygon: Polygon) -> Polygon:
        return Polygon(
            [(x[0], x[1]) for x in polygon.exterior.coords],
            [[(x[0], x[1]) for x in interior.coords] for interior in polygon.interiors],
        )

    def __polygons(self, geometry: Geometry) -> list[Polygon]:
        if isinstance(geometry, Polygon):
            return [] if geometry.is_empty else [geometry]
        result: list[Polygon] = []
        for part in getattr(geometry, "geoms", []):
            result.extend(self.__polygons(part))
        return result

    def __lines(self, geometry: Geometry | None) -> list[LineString]:
        if geometry is None or geometry.is_empty:
            return []
        if isinstance(geometry, LineString):
            return [geometry]
        result: list[LineString] = []
        for part in getattr(geometry, "geoms", []):
            result.extend(self.__lines(part))
        return result
