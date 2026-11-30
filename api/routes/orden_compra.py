"""
API Route: Orden de Compra (EK10 / Aryve)
Controla el bot Selenium de ORDEN_COMPRA/oc_bot.py para abrir el navegador
en Órdenes de Compra y ejecutar 'Agregar Orden de Compra a partir de Requisiciones'.
"""

from typing import List, Optional
from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel

from ORDEN_COMPRA.oc_bot import OrdenCompraBotService

router = APIRouter(prefix="/api/orden-compra", tags=["Orden de Compra"])


class OrdenCompraInsumoItem(BaseModel):
    insumo: str = ""
    cantidad: Optional[str] = ""


class OrdenCompraForm(BaseModel):
    centro_costo: Optional[str] = ""
    compania: Optional[str] = ""
    contratacion: Optional[str] = ""
    proveedor: Optional[str] = ""
    tipo_documento: Optional[str] = ""
    solicitante: Optional[str] = ""
    comercializadora: bool = True
    guardar_nube: bool = True
    folio_requisicion: Optional[str] = ""
    insumos: List[OrdenCompraInsumoItem] = []


@router.get("/estado")
def estado_orden_compra():
    """Devuelve el estado actual y bitácora del bot de Orden de Compra."""
    return {"ok": True, **OrdenCompraBotService.obtener_estado()}


@router.post("/abrir-desde-requisicion")
def abrir_agregar_oc_desde_requisicion(payload: Optional[OrdenCompraForm] = Body(default=None)):
    """Abre el navegador en EK10 Órdenes de Compra y pulsa Agregar OC a partir de Requisiciones."""
    datos = payload.model_dump() if payload else {}
    res = OrdenCompraBotService.abrir_agregar_oc_desde_requisicion(datos=datos)
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("mensaje", "Bot ocupado"))
    return res
