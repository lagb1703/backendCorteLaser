from enum import Enum

class ExceptionsEnum(Enum):
    BAD_FILE = "El archivo :file no es aceptable por ':description'"
    FILE_NOT_FOUND = "El archivo :file no fue encontrado"
    DUPLICATED_FILE = "El archivo ya ha sido subido anteriormente"
    NOT_AUTHORIZED = "No tienes permiso para acceder a este recurso"
    NO_CONTOURS = "El archivo no contiene contornos cerrados para cortar"
    UNREADABLE_DXF = "No se pudo leer el archivo DXF: :description"
    DWG_FILE = "El archivo es un DWG renombrado; expórtalo como DXF"
    UNKNOWN_UNITS = "El archivo usa una unidad de medida desconocida (:units)"
    TOO_COMPLEX = "El archivo es demasiado complejo para procesarlo"
    UNSUPPORTED_EXTENSION = "Formato de archivo no soportado: :extension"
    EXPORT_FAILED = "No se pudo generar la vista del archivo :file"
    UNKNOWN_BEND = "El doblez :bend no existe en el archivo :file"
    DUPLICATED_BEND = "El doblez :bend está repetido"
    INVALID_BEND_ANGLE = "El ángulo del doblez :bend debe estar entre -180 y 180 grados"
    INVALID_AMOUNT = "La cantidad debe ser mayor a 0"


class DxfLayers(Enum):
    """Layer names, upper-cased, that carry bend information.

    Every other layer holds cutting profiles. Fusion 360 writes BEND and
    BEND_EXTENT, Inventor writes the IV_* names, and some exporters put the bend
    zone lines on Defpoints.
    """

    BEND = ("BEND", "IV_BEND", "IV_BEND_DOWN", "DOBLEZ", "DOBLECES", "PLIEGUE", "PLIEGUES")
    BEND_EXTENT = ("BEND_EXTENT", "IV_TANGENT", "DEFPOINTS")
    IGNORED = ("IV_ARC_CENTERS",)


class FolderName(Enum):
    ORIGINAL = "original"
    WKB = "WKB"
    
class CostSql(Enum):
    getPrice="""
        SELECT 
            PTPC."costId" as "costId",
            PTPC."estimatec" as "estimatic"
        FROM "PAYMENT"."TB_PAYMENT_COST" PTPC
        ORDER BY date DESC LIMIT 1
    """
    
    newEstimate="""
        call "PAYMENT"."SP_PA_PAYMENTPKG_AGREGARNUEVOCOSTO"($1, $2)
    """
    
class FileSql(Enum):
    getFileById="""
        SELECT 
            ftff.name as "name",
            ftff.md5 as "md5",
            ftff.bucket as "bucket",
            ftff.date as "date",
            ftff."userId" as "userId"
        FROM "FILE"."TB_FILE_FILES" ftff
        WHERE ftff."fileId" = $1
    """
    getAllUserFiles="""
        SELECT 
            ftff."fileId" as "id",
            ftff.name as "name",
            ftff.md5 as "md5",
            ftff.bucket as "bucket",
            ftff.date as "date"
        FROM "FILE"."TB_FILE_FILES" ftff
        WHERE ftff."userId" = $1
    """
    saveFile="""
        call "FILE"."SP_FI_FILEPKG_AGREGARARCHIVO"($1, $2)
    """
    deleteFile="""
        call "FILE"."SP_FI_FILEPKG_ELIMINARARCHIVO"($1)
    """