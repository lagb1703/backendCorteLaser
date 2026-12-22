from abc import ABC, abstractmethod
from typing import Any, Dict
from src.UserModule.dtos import User
import httpx
from datetime import datetime
from json import dumps, loads


class CmrApi(ABC):

    def __init__(self, base_url: str):
        self._baseUrl: str = base_url

    @abstractmethod
    async def createNewCustomer(self, user: User) -> str:
        pass

    @abstractmethod
    async def searchCustomerByDocument(self, document: str) -> User | None:
        pass

    @abstractmethod
    async def updateCustomer(self, user: User, document: str) -> None:
        pass

    @abstractmethod
    async def addTask(self, payments: Dict[str, Any]) -> None:
        pass


class Bitrix24(CmrApi):

    def __init__(self, base_url: str, custom_id_field: str):
        super().__init__(base_url)
        self.__customIdField: str = custom_id_field

    async def createNewCustomer(self, user: User) -> str:
        url: str = self._baseUrl + "crm.contact.add"
        data: dict[str, Any] = {
            "fields": {
                "NAME": user.names,
                "LAST_NAME": user.lastNames,
                "PHONE": [{"VALUE": user.phone, "VALUE_TYPE": "WORK"}],
                "EMAIL": [{"VALUE": user.email, "VALUE_TYPE": "WORK"}],
                self.__customIdField: user.identification,
            }
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(url, json=data)
            if response.status_code == 200:
                respData = response.json()
                return str(respData.get("result", ""))
        return ""

    async def searchCustomerByDocument(self, document: str) -> User | None:
        url: str = self._baseUrl + "crm.contact.list"
        data: dict[str, Any] = {
            "filter": {self.__customIdField: document},
            "select": ["ID", "NAME", "LAST_NAME", "PHONE", "EMAIL"],
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(url, json=data)
            if response.status_code == 200:
                respData = response.json()
                results = respData.get("result", [])
                if results:
                    contact = results[0]
                    return User(
                        id=int(contact.get("ID", 0)),
                        names=contact.get("NAME", ""),
                        lastNames=contact.get("LAST_NAME", ""),
                        email=contact.get("EMAIL", [{}])[0].get("VALUE", ""),
                        address="",
                        password="",
                        phone=contact.get("PHONE", [{}])[0].get("VALUE", 0),
                        isAdmin=False,
                        identification=document,
                        identificationTypeId="",
                        identificationType="",
                    )

    async def updateCustomer(self, user: User, document: str) -> None:
        url: str = self._baseUrl + "crm.contact.update"
        data: dict[str, Any] = {
            "fields": {
                "NAME": user.names,
                "LAST_NAME": user.lastNames,
                "PHONE": [{"VALUE": user.phone, "VALUE_TYPE": "WORK"}],
                "EMAIL": [{"VALUE": user.email, "VALUE_TYPE": "WORK"}],
                self.__customIdField: user.identification,
            }
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            await client.post(url, json=data)

    async def addTask(self, payments: dict[str, Any]) -> None:
        url: str = self._baseUrl + "crm.deal.add"
        users: list[dict[str, Any]] = payments.get("user") or []
        customer: dict[str, Any] = users[0] if users else {}
        user = await self.searchCustomerByDocument(
            customer.get("identification", "")
        )
        # El webhook solo conoce al usuario y los items del pago; la facturación
        # y la dirección llegan cuando el frente las envía, así que se completan
        # con los datos del cliente para que el deal siempre se pueda crear.
        billing: dict[str, Any] = payments.get("billing") or {}
        billingName = billing.get("name") or (
            f"{customer.get('names', '')} {customer.get('lastNames', '')}".strip()
        )
        billingEmail = billing.get("email") or customer.get("email", "")
        billingIdentification = billing.get("identification") or customer.get("identification", "")
        address = payments.get("address") or customer.get("address") or ""
        details: str = "Detalles de la compra:\n"
        items: list[dict[str, Any]] = payments.get("items", [])
        amount_in_cents = payments["amount_in_cents"]
        reference = payments["reference"]
        for info in items:
            name = info.get("name")
            fileId = info.get("fileId")
            materialName = info.get("materialName")
            thicknessName = info.get("thicknessName")
            amount_i = info.get("amount")
            details += f'- Archivo: {name} (ID: {fileId}) (material: {materialName}) (espesor: {thicknessName}) (cantidad: {amount_i}){self.__bendDetails(info)}\n'
        details += f"información sobre facturación:\nNombre: {billingName}\nEmail: {billingEmail}\nIdentificación: {billingIdentification}\n"
        if address:
            details += f"información sobre envío:\nDirección: {address}"
        else:
            details += "información sobre envío:\nSe recogerá en tienda"
        data: dict[str, Any] = {
            "fields": {
                "UF_CRM_1705079121953": reference,
                "UF_CRM_1705082852859": customer.get("address", ""),
                "UF_CRM_1707322834825": "213",
                "TITLE": "(Ignorar prueba desde API) Nueva venta desde la web",
                "TYPE_ID": "COMPLEX",
                "CATEGORY_ID": "0",
                "STAGE_ID": "PREPAYMENT_INVOICE",
                "IS_RECURRING": "N",
                "IS_RETURN_CUSTOMER": "N",
                "IS_REPEATED_APPROACH": "N",
                "PROBABILITY": "0",
                "CURRENCY_ID": "COP",
                "OPPORTUNITY": f"{amount_in_cents / 100:.2f}",
                "IS_MANUAL_OPPORTUNITY": "Y",
                "TAX_VALUE": "0.00",
                "CONTACT_ID": user.id if user else None,
                "BEGINDATE": datetime.now().astimezone().isoformat(timespec="seconds"),
                "CLOSEDATE": datetime.now().astimezone().isoformat(timespec="seconds"),
                "OPENED": "Y",
                "COMMENTS": f"{details}",
                "SOURCE_ID": "STORE",
                "SOURCE_DESCRIPTION": "Venta desde la plataforma de Corte Laser",
                "ADDITIONAL_INFO": dumps(payments),
            },
            "params": {"REGISTER_SONET_EVENT": "Y"},
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(url, json=data)

    @staticmethod
    def __bendDetails(info: dict[str, Any]) -> str:
        """Los ángulos de los dobleces del item, para que producción los vea."""
        bends: Any = info.get("bends") or []
        if isinstance(bends, str):
            try:
                bends = loads(bends)
            except Exception:
                bends = []
        if isinstance(bends, dict):
            bends = [bends]
        angles: list[float] = []
        for bend in bends:
            if not isinstance(bend, dict):
                continue
            try:
                angle = float(bend.get("angle", 0))
            except (TypeError, ValueError):
                continue
            if angle != 0.0:
                angles.append(angle)
        if not angles:
            return ""
        return " (dobleces: " + ", ".join(f"{angle:g}°" for angle in angles) + ")"
