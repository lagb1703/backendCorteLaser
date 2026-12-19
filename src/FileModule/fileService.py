from src.FileModule.geometryAnalyzerCreator import (
    GeometryAnalyzerCreator,
    get_geometry_analyzer_creator,
)
from src.FileModule.storageService import StorageService, get_storage_service
from src.FileModule.enums import ExceptionsEnum, FileSql, FolderName
from src.FileModule.foldNodes import FoldNode
from src.FileModule.interfaces import PriceElements
from src.FileModule.costService import CostService, get_cost_service
from src.MaterialModule.materialService import MaterialService, get_material_service
from src.UserModule.dtos import UserToken
from fastapi import HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from typing import Any
from src.FileModule.dtos import BendInfo, BendsResponse, BendSelection, FileDb, PriceResponse
from src.utils.PostgresClient import PostgresClient, get_postgres_client
from io import BytesIO
from pathlib import PurePath
from starlette.concurrency import run_in_threadpool
import hashlib
import logging
from asyncpg.exceptions import UniqueViolationError  # type: ignore
from math import ceil


class FileService:

    def __init__(
        self,
        storage: StorageService,
        creator: GeometryAnalyzerCreator,
        postgres: PostgresClient,
        material_service: MaterialService,
        cost_service: CostService,
    ):
        self.__storage = storage
        self.__creator = creator
        self.__postgres = postgres
        self.__materialService = material_service
        self.__costService = cost_service
        self.__logger = logging.getLogger("FileService")

    def __single_result_or_http_error(
        self,
        rows: list[dict[str, Any]] | None,
        not_found_message: str = "Recurso no encontrado",
    ) -> dict[str, Any]:
        if rows is None or len(rows) == 0:
            raise HTTPException(status_code=404, detail=not_found_message)
        return rows[0]

    async def getFileInfo(self, id: str | int, user: UserToken) -> FileDb:
        try:
            rows = await self.__postgres.query(FileSql.getFileById.value, [int(id)])
            file = self.__single_result_or_http_error(
                rows, f"Archivo con id {id} no encontrado"
            )
            file["date"] = str(file["date"]) if file.get("date") is not None else None
            if file.get("userId") != user.id and not user.isAdmin:
                raise HTTPException(
                    status_code=403, detail=ExceptionsEnum.NOT_AUTHORIZED.value
                )
            return FileDb.model_validate(file)
        except HTTPException:
            raise
        except Exception as e:
            self.__logger.info(str(e))
            raise

    async def __saveFileInfo(self, fileDb: FileDb, user: UserToken) -> int | str:
        try:
            fileDb.userId = user.id
            return (
                await self.__postgres.save(FileSql.saveFile.value, fileDb.model_dump())
            )["p_id"]
        except Exception as e:
            self.__logger.info(str(e))
            raise

    async def __deleteFileInfo(self, id: str | int) -> None:
        try:
            await self.__postgres.delete(FileSql.deleteFile.value, id)
        except Exception as e:
            self.__logger.info(str(e))
            raise

    @staticmethod
    def extensionOf(name: str) -> str:
        """The file extension, lower case and without the dot ('PIEZA.v2.DXF' -> 'dxf')."""
        return PurePath(name).suffix.lower().lstrip(".")

    def __originalKeys(self, fileInfo: FileDb) -> list[str]:
        """Storage names of the original file, the current one first.

        Uploads before the extension fix were stored under the second dotted
        part of the name ('a.b.dxf' -> 'md5.b'); they are still looked up.
        """
        keys = [f"{fileInfo.md5}.{self.extensionOf(fileInfo.name)}"]
        parts = fileInfo.name.split(".")
        if len(parts) > 1:
            legacy = f"{fileInfo.md5}.{parts[1]}"
            if legacy not in keys:
                keys.append(legacy)
        return keys

    async def saveFile(self, file: UploadFile, user: UserToken) -> str | int:
        try:
            if file.filename is None:
                raise HTTPException(
                    400,
                    ExceptionsEnum.BAD_FILE.value.replace(":file", "").replace(
                        ":description", "Nombre no valido"
                    ),
                )
            extension = self.extensionOf(file.filename)
            fileBytes: bytes = await file.read()
            try:
                geo = await run_in_threadpool(
                    self.__creator.createGeometry, extension, fileBytes
                )
                geometryBytes: bytes = await run_in_threadpool(geo.save)
            except ValueError:
                raise
            except Exception as e:
                self.__logger.exception("No se pudo procesar %s", file.filename)
                raise ValueError(
                    ExceptionsEnum.UNREADABLE_DXF.value.replace(":description", str(e))
                ) from e
            fileInfo = FileDb(
                id=None,
                name=file.filename,
                date=None,
                md5=hashlib.md5(fileBytes).hexdigest(),
                bucket=FolderName.ORIGINAL.value,
                userId=user.id,
            )
            id = await self.__saveFileInfo(fileInfo, user)
            self.__storage.upload(
                fileBytes,
                f"{fileInfo.md5}.{extension}",
                FolderName.ORIGINAL.value,
            )
            self.__storage.upload(
                geometryBytes, f"{fileInfo.md5}.wkb", FolderName.WKB.value
            )
            return id
        except ValueError as e:
            raise HTTPException(400, str(e))
        except UniqueViolationError as e:
            self.__logger.info(str(e))
            raise HTTPException(
                status_code=409, detail=ExceptionsEnum.DUPLICATED_FILE.value
            )
        except HTTPException as e:
            raise

    async def getFile(self, id: str | int, user: UserToken) -> StreamingResponse:
        fileInfo = await self.getFileInfo(id, user)
        file: bytes | None = None
        keys = self.__originalKeys(fileInfo)
        for index, key in enumerate(keys):
            try:
                file = self.__storage.download(key, FolderName.ORIGINAL.value)
                break
            except HTTPException:
                if index == len(keys) - 1:
                    raise
        return StreamingResponse(
            BytesIO(file or b""),
            media_type="application/octet-stream",
            headers={"Content-Disposition": f"attachment; filename={fileInfo.name}"},
        )

    async def deleteFile(self, id: str | int, user: UserToken) -> None:
        fileInfo = await self.getFileInfo(id, user)
        await self.__deleteFileInfo(id)
        for key in self.__originalKeys(fileInfo):
            if self.__deleteBlob(key, FolderName.ORIGINAL.value):
                break
        self.__deleteBlob(f"{fileInfo.md5}.wkb", FolderName.WKB.value)

    def __deleteBlob(self, name: str, folder: str) -> bool:
        try:
            self.__storage.delete(name, folder)
            return True
        except Exception as e:
            self.__logger.warning("No se pudo borrar %s/%s: %s", folder, name, e)
            return False

    async def __geometry(self, fileInfo: FileDb):
        fileWBT: bytes = self.__storage.download(
            f"{fileInfo.md5}.wkb", FolderName.WKB.value
        )
        return await run_in_threadpool(self.__creator.createGeometry, "wkb", fileWBT)

    async def __export(
        self, id: str | int, user: UserToken, format: str, mediaType: str
    ) -> StreamingResponse:
        fileInfo = await self.getFileInfo(id, user)
        try:
            geo = await self.__geometry(fileInfo)
            content: bytes = await run_in_threadpool(geo.export, format)
        except HTTPException:
            raise
        except Exception:
            self.__logger.exception("No se pudo exportar %s a %s", fileInfo.name, format)
            raise HTTPException(
                422, ExceptionsEnum.EXPORT_FAILED.value.replace(":file", fileInfo.name)
            )
        return StreamingResponse(
            content=BytesIO(content),
            media_type=mediaType,
            headers={
                "Content-Disposition": f"attachment; filename={fileInfo.name}.{format}"
            },
        )

    async def getImage(self, id: str | int, user: UserToken) -> StreamingResponse:
        return await self.__export(id, user, "png", "image/png")

    async def getOBJ(self, id: str | int, user: UserToken) -> StreamingResponse:
        return await self.__export(id, user, "obj", "model/obj")

    async def getGbl(self, id: str | int, user: UserToken) -> StreamingResponse:
        return await self.__export(id, user, "glb", "model/gltf-binary")

    async def getAllUserInfoFiles(self, user: UserToken) -> list[FileDb]:
        try:
            rows = await self.__postgres.query(FileSql.getAllUserFiles.value, [user.id])
            result: list[FileDb] = []
            for r in rows:
                r["date"] = str(r["date"])
                result.append(FileDb.model_validate(r))
            return result
        except Exception as e:
            self.__logger.info(str(e))
            raise HTTPException(500, "")

    async def getBends(self, id: str | int, user: UserToken) -> BendsResponse:
        """Los dobleces del archivo, con la misma identidad que el GLB entrega."""
        fileInfo = await self.getFileInfo(id, user)
        geo = await self.__geometry(fileInfo)
        nodes: list[FoldNode] = await run_in_threadpool(geo.getFoldNodes)
        return BendsResponse(
            bends=[self.__bendInfo(node, 0.0) for node in nodes if not node.isRoot]
        )

    def __bendAngles(
        self, nodes: list[FoldNode], selections: list[BendSelection], fileName: str
    ) -> dict[tuple[int, int, int], float]:
        """Valida los ángulos contra los dobleces que el archivo realmente tiene."""
        catalog = {
            (node.part, node.bendLineIndex, node.occurrence)
            for node in nodes
            if not node.isRoot
        }
        angles: dict[tuple[int, int, int], float] = {}
        for selection in selections:
            key = selection.key
            if key not in catalog:
                raise HTTPException(
                    422,
                    ExceptionsEnum.UNKNOWN_BEND.value.replace(
                        ":bend", selection.label
                    ).replace(":file", fileName),
                )
            if key in angles:
                raise HTTPException(
                    422,
                    ExceptionsEnum.DUPLICATED_BEND.value.replace(":bend", selection.label),
                )
            angles[key] = selection.angle
        return angles

    @staticmethod
    def __bendInfo(node: FoldNode, angle: float) -> BendInfo:
        return BendInfo(
            part=node.part,
            bendLineIndex=node.bendLineIndex,
            occurrence=node.occurrence,
            nodeId=node.nodeId,
            parentId=node.parentId,
            start=node.start,
            end=node.end,
            bendPivot=[float(value) for value in node.pivot],
            axis=[float(value) for value in node.axis],
            length=node.length,
            angle=angle,
        )

    async def getPrice(
        self,
        id: str | int,
        materialId: str,
        thicknessId: str,
        amount: int,
        user: UserToken,
        bends: list[BendSelection] | None = None,
    ) -> PriceResponse:
        if amount < 1:
            raise HTTPException(422, ExceptionsEnum.INVALID_AMOUNT.value)
        fileInfo = await self.getFileInfo(id, user)
        geo = await self.__geometry(fileInfo)
        perimeter: float = await run_in_threadpool(geo.getPerimeter)
        blends: int = await run_in_threadpool(geo.getBendCount)
        nodes: list[FoldNode] = await run_in_threadpool(geo.getFoldNodes)
        angles = self.__bendAngles(nodes, bends or [], fileInfo.name)
        minX, minY, maxX, maxY = geo.getMinimumRectangle()
        area = (maxX - minX) * (maxY - minY)
        material = await self.__materialService.getMaterialById(materialId)
        thickness = await self.__materialService.getMtByMaterialIdAndThicknessId(
            thicknessId, materialId
        )
        if thickness.speed is None:
            thickness.speed = 1.0
        bendInfos: list[BendInfo] = []
        folds = 0
        foldDegrees = 0.0
        foldLength = 0.0
        for node in nodes:
            if node.isRoot:
                continue
            angle = angles.get((node.part, node.bendLineIndex, node.occurrence), 0.0)
            bendInfos.append(self.__bendInfo(node, angle))
            if angle != 0.0:
                folds += 1
                foldDegrees += abs(angle)
                foldLength += node.length
        p = PriceElements(
            materialPrice=material.price,
            thicknessPrice=thickness.price,
            area=area,
            weight=material.weight,
            perimeter=perimeter,
            speed=thickness.speed,
            amount=amount,
            blends=blends,
            mtPrice=thickness.mtPrice,
            folds=folds,
            foldDegrees=foldDegrees,
            foldLength=foldLength,
        )
        price = await self.__costService.getPrice(p)
        price = ceil(price * 100) / 100
        price = max(price, 1500)
        return PriceResponse(
            price=price,
            area=area,
            perimeter=perimeter,
            blends=blends,
            folds=folds,
            foldDegrees=foldDegrees,
            foldLength=foldLength,
            bends=bendInfos,
        )

    async def setPriceCalculator(self, exp: str) -> None:
        await self.__costService.setPriceCalculator(exp)

    async def getPriceEstimate(self) -> str:
        return await self.__costService.getPriceEstimate()


def get_file_service() -> FileService:
    return FileService(
        storage=get_storage_service(),
        creator=get_geometry_analyzer_creator(),
        postgres=get_postgres_client(),
        material_service=get_material_service(),
        cost_service=get_cost_service(),
    )
