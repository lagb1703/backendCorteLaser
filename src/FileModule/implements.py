from src.FileModule.geometriesAnalyzer import GeometriesAnalyzer
from src.FileModule.geometriesAdapter import GeometriesAdapter
from src.FileModule.dxfReader import DxfReader
from src.FileModule.foldNodes import FoldNode, buildFoldNodes
from src.FileModule.sheetBuilder import SheetBuilder, SheetModel
from shapely import (
    Polygon,
    touches,
    wkb,
    MultiPolygon,
    GeometryCollection,
    Geometry,
)
import geopandas as gpd
from shapely.geometry import LineString
from src.FileModule.exporters import (
    GeometryExporter,
    GlbExporter,
    ImageExporter,
    ObjExporter,
)


class ShapelyAnalyzer(GeometriesAnalyzer):

    def __init__(
        self,
        geometries: list[Geometry],
        exporters: dict[str, GeometryExporter] | None = None,
    ):
        self.__geometries = gpd.GeoSeries(geometries)
        self.__exporters = exporters if exporters is not None else {
            "png": ImageExporter(),
            "obj": ObjExporter(),
            "glb": GlbExporter(),
        }
        self.__model: SheetModel | None = None

    def model(self) -> SheetModel:
        """Parts, pieces and bends of the sheet, built once per analyzer."""
        if self.__model is None:
            self.__model = SheetBuilder().build(self.__geometries)
        return self.__model

    def checkGeometries(self) -> bool:
        validGeometry: bool = bool(
            self.__geometries.notna().all() and self.__geometries.is_valid.all()
        )
        gdf = gpd.GeoDataFrame({"geometry": self.__geometries})
        candidates = gpd.sjoin(gdf, gdf, how="inner", predicate="intersects")
        overlaps: list[tuple[int, int]] = []
        for _, row in candidates.iterrows():
            i = int(row.name)  # type: ignore
            j = int(row["index_right"])
            if i >= j:
                continue
            b1 = gdf.loc[i, "geometry"].boundary  # type: ignore
            b2 = gdf.loc[j, "geometry"].boundary  # type: ignore
            if touches(b1, b2):  # type: ignore
                overlaps.append((i, j))
        return validGeometry and len(overlaps) == 0

    def getMinimumRectangle(self) -> tuple[float, float, float, float]:
        union = self.__geometries.unary_union  # type: ignore
        rect = union.minimum_rotated_rectangle
        minx, miny, maxx, maxy = rect.bounds
        return (float(minx), float(miny), float(maxx), float(maxy))

    def getPerimeter(self) -> float:
        """Cut length: every outline and hole plus single-line cuts, no bends."""
        return self.model().cutLength

    def getBendCount(self) -> int:
        return self.model().bendCount

    def getFoldNodes(self) -> list[FoldNode]:
        """The same nodes the GLB ships, so an angle refers to a real flap."""
        return buildFoldNodes(self.model())

    def export(self, format: str) -> bytes:
        exporter = self.__exporters.get(format)
        if exporter is None:
            raise ValueError(f"Unsupported export format: {format}")
        return exporter.export(self.__geometries)

    def save(self) -> bytes:
        geometries_list = self.__geometries.tolist()
        geom_collection = GeometryCollection(geometries_list)
        return wkb.dumps(geom_collection)  # type: ignore


class DxfAdapter(GeometriesAdapter[Geometry]):

    unitsToMeters: dict[int, float] = DxfReader.unitsToMeters

    def makeGeometries(self, data: bytes) -> list[Geometry]:
        return DxfReader().read(data)


class WKBAdapter(GeometriesAdapter[Geometry]):

    def makeGeometries(self, data: bytes) -> list[Geometry]:
        try:
            if isinstance(data, (bytes, bytearray)):
                try:
                    data_str = data.decode("ascii").strip()
                    if all(c in "0123456789abcdefABCDEF" for c in data_str):
                        geom = wkb.loads(data_str)
                    else:
                        geom = wkb.loads(data)
                except (UnicodeDecodeError, Exception):
                    geom = wkb.loads(data)
            else:
                geom = wkb.loads(data)
            return self.__flatten(geom)
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(f"No se pudo decodificar WKB: {e}")

    def __flatten(self, geom: Geometry) -> list[Geometry]:
        if isinstance(geom, (Polygon, LineString)):
            return [geom]
        if isinstance(geom, (MultiPolygon,)):
            return list(geom.geoms)
        if isinstance(geom, GeometryCollection):
            result: list[Geometry] = []
            for g in geom.geoms:
                result.extend(self.__flatten(g))
            return result
        return [geom]
