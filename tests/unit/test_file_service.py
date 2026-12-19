import pytest
from unittest.mock import AsyncMock, MagicMock
from src.FileModule.fileService import FileService
from src.FileModule.storageService import StorageService
from src.FileModule.dtos import BendSelection, FileDb, PriceResponse
from src.FileModule.implements import ShapelyAnalyzer
from src.UserModule.dtos import UserToken
from fastapi import HTTPException, UploadFile
from io import BytesIO
from shapely.geometry import LineString, MultiLineString, Polygon


class TestFileService:
    @pytest.fixture
    def mock_storage(self):
        return MagicMock()

    @pytest.fixture
    def mock_creator(self):
        return MagicMock()

    @pytest.fixture
    def mock_postgres(self):
        return AsyncMock()

    @pytest.fixture
    def mock_material_service(self):
        return AsyncMock()

    @pytest.fixture
    def mock_cost_service(self):
        return AsyncMock()

    @pytest.fixture
    def file_service(self, mock_storage, mock_creator, mock_postgres, mock_material_service, mock_cost_service):
        return FileService(
            storage=mock_storage,
            creator=mock_creator,
            postgres=mock_postgres,
            material_service=mock_material_service,
            cost_service=mock_cost_service
        )

    @pytest.fixture
    def sample_user_token(self):
        return UserToken(id=1, email="test@example.com", isAdmin=False)

    @pytest.fixture
    def sample_file_db(self):
        return FileDb(
            id=1,
            name="test.dxf",
            date="2024-01-01",
            md5="abc123",
            bucket="original",
            userId=1
        )

    @pytest.mark.asyncio
    async def test_get_file_info_success(self, file_service, mock_postgres, sample_user_token):
        mock_postgres.query = AsyncMock(return_value=[{
            "id": 1,
            "name": "test.dxf",
            "date": "2024-01-01",
            "md5": "abc123",
            "bucket": "original",
            "userId": 1
        }])
        result = await file_service.getFileInfo("1", sample_user_token)
        assert result.id == 1
        assert result.name == "test.dxf"

    @pytest.mark.asyncio
    async def test_get_file_info_not_found(self, file_service, mock_postgres, sample_user_token):
        mock_postgres.query = AsyncMock(return_value=[])
        with pytest.raises(HTTPException) as exc_info:
            await file_service.getFileInfo("999", sample_user_token)
        assert exc_info.value.status_code == 404

    @pytest.mark.asyncio
    async def test_save_file_success(self, file_service, mock_postgres, mock_storage, mock_creator, sample_user_token):
        mock_postgres.save = AsyncMock(return_value={"p_id": 1})
        mock_creator.createGeometry = MagicMock()
        mock_creator.createGeometry.return_value.save = MagicMock(return_value=b"wkb_data")
        mock_storage.upload = MagicMock()

        file = MagicMock(spec=UploadFile)
        file.filename = "test.dxf"
        file.read = AsyncMock(return_value=b"file_content")

        result = await file_service.saveFile(file, sample_user_token)
        assert result == 1
        assert mock_storage.upload.call_count == 2

    @pytest.mark.asyncio
    async def test_save_file_no_filename(self, file_service, sample_user_token):
        file = MagicMock(spec=UploadFile)
        file.filename = None
        with pytest.raises(HTTPException) as exc_info:
            await file_service.saveFile(file, sample_user_token)
        assert exc_info.value.status_code == 400

    @pytest.mark.asyncio
    async def test_save_file_duplicate(self, file_service, mock_postgres, mock_creator, sample_user_token):
        from asyncpg.exceptions import UniqueViolationError
        mock_postgres.save = AsyncMock(side_effect=UniqueViolationError("duplicate key"))
        mock_creator.createGeometry = MagicMock()
        mock_creator.createGeometry.return_value.save = MagicMock(return_value=b"wkb_data")

        file = MagicMock(spec=UploadFile)
        file.filename = "test.dxf"
        file.read = AsyncMock(return_value=b"file_content")

        with pytest.raises(HTTPException) as exc_info:
            await file_service.saveFile(file, sample_user_token)
        assert exc_info.value.status_code == 409

    @pytest.mark.asyncio
    async def test_get_file(self, file_service, mock_postgres, mock_storage, sample_user_token):
        mock_postgres.query = AsyncMock(return_value=[{
            "id": 1,
            "name": "test.dxf",
            "date": "2024-01-01",
            "md5": "abc123",
            "bucket": "original",
            "userId": 1
        }])
        mock_storage.download = MagicMock(return_value=b"file_content")

        result = await file_service.getFile("1", sample_user_token)
        assert result is not None

    @pytest.mark.asyncio
    async def test_delete_file(self, file_service, mock_postgres, mock_storage, sample_user_token):
        mock_postgres.query = AsyncMock(return_value=[{
            "id": 1,
            "name": "test.dxf",
            "date": "2024-01-01",
            "md5": "abc123",
            "bucket": "original",
            "userId": 1
        }])
        mock_postgres.delete = AsyncMock()
        mock_storage.delete = MagicMock()

        await file_service.deleteFile("1", sample_user_token)
        mock_postgres.delete.assert_called_once()
        assert mock_storage.delete.call_count == 2

    @pytest.mark.asyncio
    async def test_get_image(self, file_service, mock_postgres, mock_storage, mock_creator, sample_user_token):
        mock_postgres.query = AsyncMock(return_value=[{
            "id": 1,
            "name": "test.dxf",
            "date": "2024-01-01",
            "md5": "abc123",
            "bucket": "original",
            "userId": 1
        }])
        mock_storage.download = MagicMock(return_value=b"wkb_data")
        mock_creator.createGeometry = MagicMock()
        mock_creator.createGeometry.return_value.export = MagicMock(return_value=b"image_data")

        result = await file_service.getImage("1", sample_user_token)
        assert result is not None

    @pytest.mark.asyncio
    async def test_get_gbl(self, file_service, mock_postgres, mock_storage, mock_creator, sample_user_token):
        mock_postgres.query = AsyncMock(return_value=[{
            "id": 1,
            "name": "test.dxf",
            "date": "2024-01-01",
            "md5": "abc123",
            "bucket": "original",
            "userId": 1
        }])
        mock_storage.download = MagicMock(return_value=b"wkb_data")
        mock_creator.createGeometry = MagicMock()
        mock_creator.createGeometry.return_value.export = MagicMock(return_value=b"glb_data")

        result = await file_service.getGbl("1", sample_user_token)

        assert result is not None
        mock_creator.createGeometry.return_value.export.assert_called_once_with(
            "glb"
        )

    @pytest.mark.asyncio
    async def test_get_all_user_info_files(self, file_service, mock_postgres, sample_user_token):
        mock_postgres.query = AsyncMock(return_value=[
            {"id": 1, "name": "test1.dxf", "date": "2024-01-01", "md5": "abc123", "bucket": "original", "userId": 1},
            {"id": 2, "name": "test2.dxf", "date": "2024-01-02", "md5": "def456", "bucket": "original", "userId": 1}
        ])
        result = await file_service.getAllUserInfoFiles(sample_user_token)
        assert len(result) == 2
        assert result[0].name == "test1.dxf"

    @pytest.mark.asyncio
    async def test_get_price(self, file_service, mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, sample_user_token):
        mock_postgres.query = AsyncMock(return_value=[{
            "id": 1,
            "name": "test.dxf",
            "date": "2024-01-01",
            "md5": "abc123",
            "bucket": "original",
            "userId": 1
        }])
        mock_storage.download = MagicMock(return_value=b"wkb_data")
        mock_creator.createGeometry = MagicMock()
        mock_creator.createGeometry.return_value.getPerimeter = MagicMock(return_value=100.0)
        mock_creator.createGeometry.return_value.getMinimumRectangle = MagicMock(return_value=(0, 0, 10, 10))
        mock_creator.createGeometry.return_value.getBendCount = MagicMock(return_value=2)
        mock_material_service.getMtIdByMaterialIdThicknessId = AsyncMock(return_value=1)
        mock_material_service.getMaterialById = AsyncMock(return_value=MagicMock(price=100, weight=1.5))
        mock_material_service.getThicknessById = AsyncMock(return_value=MagicMock(price=50, speed=10.0))
        mock_cost_service.getPrice = AsyncMock(return_value=1000.0)

        result = await file_service.getPrice("1", "1", "1", 1, sample_user_token)
        assert result.price >= 1500

    @pytest.mark.asyncio
    async def test_set_price_calculator(self, file_service, mock_cost_service):
        mock_cost_service.setPriceCalculator = AsyncMock()
        await file_service.setPriceCalculator("price + 100")
        mock_cost_service.setPriceCalculator.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_price_estimate(self, file_service, mock_cost_service):
        mock_cost_service.getPriceEstimate = AsyncMock(return_value="price + 100")
        result = await file_service.getPriceEstimate()
        assert result == "price + 100"

    def _file_row(self, name="test.dxf"):
        return [{
            "id": 1, "name": name, "date": "2024-01-01",
            "md5": "abc123", "bucket": "original", "userId": 1,
        }]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("filename, extension", [
        ("PIEZA.DXF", "dxf"),
        ("soporte.v2.dxf", "dxf"),
    ])
    async def test_save_file_uses_the_real_lower_case_extension(
        self, file_service, mock_postgres, mock_storage, mock_creator, sample_user_token, filename, extension
    ):
        mock_postgres.save = AsyncMock(return_value={"p_id": 1})
        mock_creator.createGeometry = MagicMock()
        mock_creator.createGeometry.return_value.save = MagicMock(return_value=b"wkb")
        file = MagicMock(spec=UploadFile)
        file.filename = filename
        file.read = AsyncMock(return_value=b"content")

        await file_service.saveFile(file, sample_user_token)

        mock_creator.createGeometry.assert_called_once_with(extension, b"content")
        original = mock_storage.upload.call_args_list[0].args
        assert original[1].endswith(f".{extension}")

    @pytest.mark.asyncio
    async def test_save_file_turns_parser_errors_into_400(
        self, file_service, mock_creator, sample_user_token
    ):
        mock_creator.createGeometry = MagicMock(side_effect=ValueError("El archivo no contiene contornos cerrados para cortar"))
        file = MagicMock(spec=UploadFile)
        file.filename = "vacio.dxf"
        file.read = AsyncMock(return_value=b"content")

        with pytest.raises(HTTPException) as exc_info:
            await file_service.saveFile(file, sample_user_token)
        assert exc_info.value.status_code == 400
        assert "contornos" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_save_file_turns_unexpected_parser_errors_into_400(
        self, file_service, mock_creator, sample_user_token
    ):
        mock_creator.createGeometry = MagicMock(side_effect=RuntimeError("boom"))
        file = MagicMock(spec=UploadFile)
        file.filename = "raro.dxf"
        file.read = AsyncMock(return_value=b"content")

        with pytest.raises(HTTPException) as exc_info:
            await file_service.saveFile(file, sample_user_token)
        assert exc_info.value.status_code == 400

    @pytest.mark.asyncio
    async def test_export_error_is_a_422(
        self, file_service, mock_postgres, mock_storage, mock_creator, sample_user_token
    ):
        mock_postgres.query = AsyncMock(return_value=self._file_row())
        mock_storage.download = MagicMock(return_value=b"wkb")
        mock_creator.createGeometry = MagicMock()
        mock_creator.createGeometry.return_value.export = MagicMock(side_effect=ValueError("Can't export empty scenes!"))

        with pytest.raises(HTTPException) as exc_info:
            await file_service.getGbl("1", sample_user_token)
        assert exc_info.value.status_code == 422

    @pytest.mark.asyncio
    async def test_delete_tolerates_a_missing_blob(
        self, file_service, mock_postgres, mock_storage, sample_user_token
    ):
        mock_postgres.query = AsyncMock(return_value=self._file_row())
        mock_postgres.delete = AsyncMock()
        mock_storage.delete = MagicMock(side_effect=Exception("404 Not Found"))

        await file_service.deleteFile("1", sample_user_token)
        mock_postgres.delete.assert_called_once()

    @pytest.mark.asyncio
    async def test_download_falls_back_to_the_legacy_key(
        self, file_service, mock_postgres, mock_storage, sample_user_token
    ):
        mock_postgres.query = AsyncMock(return_value=self._file_row("soporte.v2.dxf"))

        def download(name, folder):
            if name == "abc123.v2":
                return b"legacy"
            raise HTTPException(404, "no")

        mock_storage.download = MagicMock(side_effect=download)

        await file_service.getFile("1", sample_user_token)
        keys = [call.args[0] for call in mock_storage.download.call_args_list]
        assert keys == ["abc123.dxf", "abc123.v2"]

    @pytest.mark.asyncio
    async def test_get_price_sends_the_bend_count_and_cut_length(
        self, file_service, mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, sample_user_token
    ):
        mock_postgres.query = AsyncMock(return_value=self._file_row())
        mock_storage.download = MagicMock(return_value=b"wkb")
        geo = mock_creator.createGeometry.return_value
        geo.getPerimeter = MagicMock(return_value=1.56)
        geo.getBendCount = MagicMock(return_value=3)
        geo.getMinimumRectangle = MagicMock(return_value=(0, 0, 1, 1))
        mock_material_service.getMaterialById = AsyncMock(return_value=MagicMock(price=100.0, weight=1.5))
        mock_material_service.getMtByMaterialIdAndThicknessId = AsyncMock(
            return_value=MagicMock(price=50.0, speed=10.0, mtPrice=5)
        )
        mock_cost_service.getPrice = AsyncMock(return_value=2000.0)

        result = await file_service.getPrice("1", "1", "1", 1, sample_user_token)

        elements = mock_cost_service.getPrice.call_args.args[0]
        assert elements.blends == 3
        assert elements.perimeter == 1.56
        assert result.perimeter == 1.56

    # ------------------------------------------------------------------ dobleces

    def _foldedPlateNodes(self):
        """A 30x10 plate with two bend lines: father, son0 (line 0), son1 (line 1)."""
        analyzer = ShapelyAnalyzer(
            [
                Polygon([(0, 0), (30, 0), (30, 10), (0, 10)]),
                MultiLineString([LineString([(10, 0), (10, 10)])]),
                MultiLineString([LineString([(20, 0), (20, 10)])]),
            ]
        )
        return analyzer.getFoldNodes()

    def _mockPrice(
        self, mock_postgres, mock_storage, mock_creator, mock_material_service,
        mock_cost_service, nodes, blends=2, price=2000.0,
    ):
        mock_postgres.query = AsyncMock(return_value=self._file_row())
        mock_storage.download = MagicMock(return_value=b"wkb")
        geo = mock_creator.createGeometry.return_value
        geo.getPerimeter = MagicMock(return_value=1.56)
        geo.getBendCount = MagicMock(return_value=blends)
        geo.getFoldNodes = MagicMock(return_value=nodes)
        geo.getMinimumRectangle = MagicMock(return_value=(0, 0, 1, 1))
        mock_material_service.getMaterialById = AsyncMock(return_value=MagicMock(price=100.0, weight=1.5))
        mock_material_service.getMtByMaterialIdAndThicknessId = AsyncMock(
            return_value=MagicMock(price=50.0, speed=10.0, mtPrice=5)
        )
        mock_cost_service.getPrice = AsyncMock(return_value=price)
        return geo

    @pytest.mark.asyncio
    async def test_quote_sends_the_chosen_angles_to_the_price(
        self, file_service, mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, sample_user_token
    ):
        nodes = self._foldedPlateNodes()
        self._mockPrice(mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, nodes)
        bends = [
            BendSelection(part=0, bendLineIndex=0, occurrence=0, angle=90),
            BendSelection(part=0, bendLineIndex=1, occurrence=0, angle=-45),
        ]

        result = await file_service.getPrice("1", "1", "1", 1, sample_user_token, bends)

        elements = mock_cost_service.getPrice.call_args.args[0]
        assert elements.blends == 2
        assert elements.folds == 2
        assert elements.foldDegrees == 135.0
        assert elements.foldLength == pytest.approx(20.0)
        assert result.folds == 2
        assert [bend.angle for bend in result.bends] == [90.0, -45.0]
        assert [bend.nodeId for bend in result.bends] == ["son0", "son1"]

    @pytest.mark.asyncio
    async def test_quote_without_bends_does_not_charge_folds(
        self, file_service, mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, sample_user_token
    ):
        nodes = self._foldedPlateNodes()
        self._mockPrice(mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, nodes)

        result = await file_service.getPrice("1", "1", "1", 1, sample_user_token)

        elements = mock_cost_service.getPrice.call_args.args[0]
        assert elements.folds == 0
        assert elements.foldDegrees == 0.0
        assert elements.foldLength == 0.0
        assert [bend.angle for bend in result.bends] == [0.0, 0.0]

    @pytest.mark.asyncio
    async def test_quote_only_charges_the_folds_the_customer_picked(
        self, file_service, mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, sample_user_token
    ):
        nodes = self._foldedPlateNodes()
        self._mockPrice(mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, nodes)
        bends = [BendSelection(part=0, bendLineIndex=1, occurrence=0, angle=30)]

        result = await file_service.getPrice("1", "1", "1", 1, sample_user_token, bends)

        elements = mock_cost_service.getPrice.call_args.args[0]
        assert elements.folds == 1
        assert elements.foldDegrees == 30.0
        assert elements.foldLength == pytest.approx(10.0)
        assert [bend.angle for bend in result.bends] == [0.0, 30.0]

    @pytest.mark.asyncio
    async def test_quote_rejects_a_bend_the_file_does_not_have(
        self, file_service, mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, sample_user_token
    ):
        nodes = self._foldedPlateNodes()
        self._mockPrice(mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, nodes)
        bends = [BendSelection(part=0, bendLineIndex=9, occurrence=0, angle=90)]

        with pytest.raises(HTTPException) as exc_info:
            await file_service.getPrice("1", "1", "1", 1, sample_user_token, bends)
        assert exc_info.value.status_code == 422
        assert "no existe" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_quote_rejects_a_repeated_bend(
        self, file_service, mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, sample_user_token
    ):
        nodes = self._foldedPlateNodes()
        self._mockPrice(mock_postgres, mock_storage, mock_creator, mock_material_service, mock_cost_service, nodes)
        bends = [
            BendSelection(part=0, bendLineIndex=0, occurrence=0, angle=90),
            BendSelection(part=0, bendLineIndex=0, occurrence=0, angle=45),
        ]

        with pytest.raises(HTTPException) as exc_info:
            await file_service.getPrice("1", "1", "1", 1, sample_user_token, bends)
        assert exc_info.value.status_code == 422
        assert "repetido" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_quote_rejects_a_non_positive_amount(
        self, file_service, sample_user_token
    ):
        with pytest.raises(HTTPException) as exc_info:
            await file_service.getPrice("1", "1", "1", 0, sample_user_token)
        assert exc_info.value.status_code == 422

    @pytest.mark.asyncio
    async def test_get_bends_lists_the_folds_of_the_file(
        self, file_service, mock_postgres, mock_storage, mock_creator, sample_user_token
    ):
        mock_postgres.query = AsyncMock(return_value=self._file_row())
        mock_storage.download = MagicMock(return_value=b"wkb")
        mock_creator.createGeometry.return_value.getFoldNodes = MagicMock(
            return_value=self._foldedPlateNodes()
        )

        result = await file_service.getBends("1", sample_user_token)

        assert [bend.nodeId for bend in result.bends] == ["son0", "son1"]
        assert [bend.bendLineIndex for bend in result.bends] == [0, 1]
        assert [bend.angle for bend in result.bends] == [0.0, 0.0]
        assert result.bends[0].length == pytest.approx(10.0)
        assert result.bends[0].parentId == "father"

