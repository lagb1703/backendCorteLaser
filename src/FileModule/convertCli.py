"""Check that DXF files convert, the same way the API does, without DB or GCS.

    python -m src.FileModule.convertCli examples/ [--out salida/]

Each file goes DXF -> stored WKB -> PNG / OBJ / GLB. The GLB is loaded back and
checked: every mesh closed, pieces adding up to their part, every bend flap
folding upwards. Exits with 1 when any file fails.
"""

import argparse
import sys
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import numpy as np
import trimesh  # type: ignore

from src.FileModule.geometryAnalyzerCreator import GeometryAnalyzerCreator
from src.FileModule.implements import ShapelyAnalyzer


@dataclass
class ConversionReport:
    name: str
    parts: int = 0
    holes: int = 0
    nodes: int = 0
    bends: int = 0
    cutLength: float = 0.0
    seconds: float = 0.0
    problems: list[str] | None = None

    @property
    def ok(self) -> bool:
        return not self.problems


def checkFile(path: Path, outDir: Path | None = None) -> ConversionReport:
    report = ConversionReport(path.name, problems=[])
    problems: list[str] = report.problems  # type: ignore
    started = time.perf_counter()
    creator = GeometryAnalyzerCreator()
    try:
        stored = creator.createGeometry(path.suffix, path.read_bytes()).save()
        geo = creator.createGeometry("wkb", stored)
        assert isinstance(geo, ShapelyAnalyzer)
        model = geo.model()
        report.parts = len(model.parts)
        report.holes = sum(len(part.polygon.interiors) for part in model.parts)
        report.bends = model.bendCount
        report.cutLength = model.cutLength
        for part in model.parts:
            if abs(sum(piece.area for piece in part.pieces) - part.polygon.area) > 1e-9:
                problems.append("las piezas no suman el área de la parte")
        outputs = {fmt: geo.export(fmt) for fmt in ("png", "obj", "glb")}
        problems.extend(checkGlb(outputs["glb"], report))
        if outDir is not None:
            outDir.mkdir(parents=True, exist_ok=True)
            for fmt, content in outputs.items():
                (outDir / f"{path.stem}.{fmt}").write_bytes(content)
    except Exception as e:
        problems.append(f"{type(e).__name__}: {e}")
    report.seconds = time.perf_counter() - started
    return report


def checkGlb(content: bytes, report: ConversionReport) -> list[str]:
    problems: list[str] = []
    scene = trimesh.load(BytesIO(content), file_type="glb")
    nodes = scene.graph.nodes_geometry
    report.nodes = len(nodes)
    fold = trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0])
    for node in nodes:
        mesh = scene.geometry[scene.graph[node][1]]
        if not mesh.is_watertight or mesh.volume <= 0:
            problems.append(f"malla abierta en {node}")
        if node.startswith("son"):
            # the far edge of a flap must rise when it folds +90 degrees
            far = mesh.vertices[np.argmax(mesh.vertices[:, 1])]
            if (fold @ np.append(far, 1.0))[2] <= 0:
                problems.append(f"{node} se dobla hacia abajo")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", type=Path, help="archivos .dxf o carpetas")
    parser.add_argument("--out", type=Path, default=None, help="carpeta para PNG/OBJ/GLB")
    args = parser.parse_args(argv)

    files: list[Path] = []
    for path in args.paths:
        if path.is_dir():
            files.extend(sorted(p for p in path.iterdir() if p.suffix.lower() == ".dxf"))
        else:
            files.append(path)
    if not files:
        print("No se encontraron archivos .dxf")
        return 1

    header = f"{'archivo':32s} {'partes':>6s} {'huecos':>6s} {'nodos':>5s} {'dobleces':>8s} {'corte (m)':>10s} {'s':>6s}  estado"
    print(header)
    print("-" * len(header))
    failed = 0
    for path in files:
        report = checkFile(path, args.out)
        status = "OK" if report.ok else "FALLO: " + "; ".join(report.problems or [])
        failed += 0 if report.ok else 1
        print(
            f"{report.name[:32]:32s} {report.parts:6d} {report.holes:6d} {report.nodes:5d} "
            f"{report.bends:8d} {report.cutLength:10.4f} {report.seconds:6.2f}  {status}"
        )
    print(f"\n{len(files) - failed}/{len(files)} archivos convertidos correctamente")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
