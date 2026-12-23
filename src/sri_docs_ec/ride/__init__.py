"""RIDE: representación impresa (PDF A4) de los seis comprobantes.

Entrada: el modelo tipado (o un ``Proceso`` / ``DocumentoLeido``, de los que
se toma también la autorización). Salida: los bytes del PDF.

::

    from sri_docs_ec import leer_xml
    from sri_docs_ec.ride import generar_ride

    doc = leer_xml(open("factura_autorizada.xml", "rb").read())
    pdf = generar_ride(doc, logo="logo.png")

Sin autorización el RIDE sale con "SIN AUTORIZAR" en lugar de la fecha: sirve
como vista previa antes de enviar al SRI.

Si el ``DocumentoLeido`` trae datos que hubo que reparar al leer (``rellenos``), el pie
de cada página lo dice: el PDF no muestra exactamente lo que decía el XML.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from sri_docs_ec.catalogos.comprobantes import TipoComprobante
from sri_docs_ec.modelos import Autorizacion

from .base import ErrorRide, Logo, Ride, desenvolver, leyendas_emisor
from .factura import dibujar_factura
from .guia_remision import dibujar_guia_remision
from .liquidacion import dibujar_liquidacion
from .nota_credito import dibujar_nota_credito
from .nota_debito import dibujar_nota_debito
from .retencion import dibujar_retencion

#: Lo que dice el pie cuando el comprobante se leyó con datos reparados.
PIE_RELLENOS = "Hay datos del XML que no se pudieron leer"

DIBUJANTES: dict[TipoComprobante, Callable[[Ride], None]] = {
    TipoComprobante.FACTURA: dibujar_factura,
    TipoComprobante.LIQUIDACION_COMPRA: dibujar_liquidacion,
    TipoComprobante.NOTA_CREDITO: dibujar_nota_credito,
    TipoComprobante.NOTA_DEBITO: dibujar_nota_debito,
    TipoComprobante.GUIA_REMISION: dibujar_guia_remision,
    TipoComprobante.RETENCION: dibujar_retencion,
}


def generar_ride(
    documento: Any,
    autorizacion: Autorizacion | None = None,
    logo: Logo = None,
    pie: str | None = None,
) -> bytes:
    """PDF del RIDE de un comprobante, ``Proceso`` o ``DocumentoLeido``.

    Si se pasa ``autorizacion`` se usa esa; si no, la que traiga el documento
    (``Proceso`` o ``DocumentoLeido``). ``logo`` puede ser una ruta o los bytes de
    la imagen (PNG/JPG); ``pie`` es un texto opcional junto a la numeración de página.
    A un ``DocumentoLeido`` con ``rellenos`` se le añade al pie :data:`PIE_RELLENOS`.
    """
    comprobante, autorizacion_doc, _ = desenvolver(documento)
    if getattr(documento, "rellenos", None):
        pie = f"{pie} · {PIE_RELLENOS}" if pie else PIE_RELLENOS
    ride = Ride(comprobante, autorizacion or autorizacion_doc, logo=logo, pie=pie)
    DIBUJANTES[type(comprobante).tipo](ride)
    return ride.guardar()


def generar_ride_archivo(documento: Any, ruta: str | Path, **opciones: Any) -> Path:
    """Como :func:`generar_ride` pero escribe el PDF en ``ruta`` y la devuelve."""
    destino = Path(ruta)
    destino.write_bytes(generar_ride(documento, **opciones))
    return destino


__all__ = [
    "DIBUJANTES",
    "PIE_RELLENOS",
    "ErrorRide",
    "Ride",
    "desenvolver",
    "generar_ride",
    "generar_ride_archivo",
    "leyendas_emisor",
]
