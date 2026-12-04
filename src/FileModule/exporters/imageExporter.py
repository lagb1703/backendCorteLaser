from io import BytesIO

import geopandas as gpd
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from src.FileModule.exporters.geometryExporter import GeometryExporter


class ImageExporter(GeometryExporter):
    """A PNG of the cut contours (black) and bend lines (red).

    Uses a bare ``Figure`` instead of pyplot: exports run in a thread pool and
    pyplot keeps global state that is not thread safe.
    """

    def export(self, geometries: gpd.GeoSeries) -> bytes:
        fig = Figure(figsize=(6, 6))
        FigureCanvasAgg(fig)
        ax = fig.subplots()
        for kinds, color in (
            (("Polygon", "MultiPolygon", "LineString"), "black"),
            (("MultiLineString",), "red"),
        ):
            selection = geometries[geometries.geom_type.isin(kinds)]
            if not selection.empty:
                selection.plot(ax=ax, facecolor="none", edgecolor=color)  # type: ignore
        ax.set_aspect("equal")
        ax.axis("off")
        buffer = BytesIO()
        fig.savefig(buffer, format="png", bbox_inches="tight", pad_inches=0)  # type: ignore
        imageBytes = buffer.getvalue()
        buffer.close()
        return imageBytes
