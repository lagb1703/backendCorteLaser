from pydantic import BaseModel, Field, model_validator
from typing import Annotated
from fastapi import HTTPException
from src.FileModule.enums import ExceptionsEnum

class FileDb(BaseModel):
    id: int | str | None = None
    name: str
    date: str | None = None
    md5: str
    bucket: str
    userId: str | int | None = None

class BendSelection(BaseModel):
    """El ángulo que el cliente eligió para un doblez de la lámina.

    La identidad del doblez es la misma que el GLB entrega en sus ``extras``
    (``part``, ``bendLineIndex``, ``occurrence``), así el precio y el CRM hablan
    siempre de la misma pestaña que el frente mostró.
    """
    part: Annotated[int, Field(ge=0, examples=[0])]
    bendLineIndex: Annotated[int, Field(ge=0, examples=[0])]
    occurrence: Annotated[int, Field(ge=0, examples=[0])]
    angle: Annotated[float, Field(allow_inf_nan=False, examples=[90.0])]

    @property
    def key(self) -> tuple[int, int, int]:
        return (self.part, self.bendLineIndex, self.occurrence)

    @property
    def label(self) -> str:
        return f"{self.part}-{self.bendLineIndex}-{self.occurrence}"

    @model_validator(mode="after")
    def check_angle(self):
        if not -180 <= self.angle <= 180:
            raise HTTPException(
                422,
                ExceptionsEnum.INVALID_BEND_ANGLE.value.replace(":bend", self.label),
            )
        # Media grado: se cobra y se guarda exactamente el ángulo que se devuelve.
        self.angle = round(self.angle * 2) / 2
        return self

class QuoteRequest(BaseModel):
    """Cotización de un archivo con los dobleces que el cliente eligió."""
    id: Annotated[str, Field(examples=["1"])]
    materialId: Annotated[str, Field(examples=["1"])]
    thicknessId: Annotated[str, Field(examples=["1"])]
    amount: Annotated[int, Field(ge=1, examples=[1])]
    bends: list[BendSelection] = []

class BendInfo(BaseModel):
    """Un doblez de la lámina, tal como el GLB lo muestra, con su ángulo."""
    part: int
    bendLineIndex: int
    occurrence: int
    nodeId: str
    parentId: str | None = None
    start: list[float]
    end: list[float]
    bendPivot: list[float]
    axis: list[float]
    length: float
    angle: float = 0.0

class BendsResponse(BaseModel):
    bends: list[BendInfo]

class PriceResponse(BaseModel):
    price: float
    area: float
    perimeter: float
    blends: int = 0
    folds: int = 0
    foldDegrees: float = 0.0
    foldLength: float = 0.0
    bends: list[BendInfo] = []
