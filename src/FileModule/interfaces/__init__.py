from pydantic import BaseModel

class PriceElements(BaseModel):
    materialPrice: float
    thicknessPrice: float
    area: float
    weight: float
    perimeter: float
    speed: float
    amount: int
    mtPrice: int
    # Líneas de doblez que doblan alguna pieza (las que el archivo trae).
    blends: int
    # Dobleces que el cliente pidió (ángulo distinto de 0).
    folds: int = 0
    # Suma de los valores absolutos de esos ángulos, en grados.
    foldDegrees: float = 0.0
    # Longitud doblada de esos dobleces, en metros.
    foldLength: float = 0.0
