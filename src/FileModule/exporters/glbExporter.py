from io import BytesIO

import geopandas as gpd
import numpy as np
import trimesh  # type: ignore
from shapely import Polygon

import src.FileModule.foldNodes as foldNodes
from src.FileModule.exporters.meshExporter import MeshExporter
from src.FileModule.sheetBuilder import SheetBuilder


class GlbExporter(MeshExporter):
    """Create a GLB whose son nodes fold around their own bend line.

    Every piece becomes its own node. A son node's frame sits on the bend line
    it hangs from, at half the sheet thickness, with local +X along that line
    and the piece itself on local +Y; its mesh is baked into that frame.
    Rotating a son around its local X therefore folds it exactly on the bend
    line, a positive angle always folds upwards, and its own sons follow
    because they live in its frame.

    The nodes, their names and their ``extras`` come from ``foldNodes``, the
    same catalogue the bend list and the price read, so an angle the front end
    sends always refers to the flap this GLB showed.
    """

    sheetThickness = foldNodes.sheetThickness
    pivotHeight = foldNodes.pivotHeight

    def export(self, geometries: gpd.GeoSeries) -> bytes:
        model = SheetBuilder().build(geometries)
        scene = trimesh.Scene()

        for node in foldNodes.buildFoldNodes(model):
            piece = model.parts[node.part].pieces[node.piece]
            self.__addPieceNode(
                scene,
                piece,
                node.nodeId,
                node.parentId,
                node.localMatrix(),
                node.frame,
                node.metadata(),
            )

        buffer = BytesIO()
        scene.export(buffer, file_type="glb")
        return buffer.getvalue()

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
