from io import BytesIO

import geopandas as gpd
import trimesh  # type: ignore

from src.FileModule.exporters.meshExporter import MeshExporter
from src.FileModule.sheetBuilder import SheetBuilder


class ObjExporter(MeshExporter):
    """The flat sheet as one extruded mesh per part, holes included."""

    def export(self, geometries: gpd.GeoSeries) -> bytes:
        model = SheetBuilder().build(geometries)
        meshes: list[trimesh.Trimesh] = []
        for part in model.parts:
            mesh = self.polygonMesh(part.polygon)
            if mesh is not None:
                meshes.append(mesh)

        scene = trimesh.Scene(meshes)
        buffer = BytesIO()
        scene.export(buffer, file_type="obj")
        return buffer.getvalue()
