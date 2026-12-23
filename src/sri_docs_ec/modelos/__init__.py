"""Modelos tipados (pydantic v2) de los seis comprobantes y de las respuestas del SRI.

Son el contrato único de la librería: la entrada del generador de XML, la
salida del lector de XML y la entrada del RIDE. El mismo JSON que acepta
``Factura.model_validate(datos)`` es el que recibe la API REST.
"""

from sri_docs_ec.catalogos.comprobantes import TipoComprobante

from .autorizacion import Autorizacion, MensajeSRI, RespuestaRecepcion
from .base import (
    CampoAdicional,
    DetalleAdicional,
    DetalleBase,
    Emisor,
    Impuesto,
    ModeloSRI,
    Pago,
    Persona,
    Totales,
    TotalImpuesto,
    agregar_impuestos,
    calcular_totales,
)
from .comprobante import Comprobante
from .factura import ComercioExterior, DetalleFactura, Factura, RetencionEnFactura
from .guia_remision import Destinatario, DetalleGuia, GuiaRemision, Transportista
from .liquidacion import DetalleLiquidacion, LiquidacionCompra
from .nota_credito import DetalleNotaCredito, NotaCredito
from .nota_debito import ImpuestoNotaDebito, MotivoNotaDebito, NotaDebito
from .retencion import (
    CompraCajasBanano,
    DetalleRetencion,
    Dividendos,
    DocSustento,
    ImpuestoDocSustento,
    Retencion,
)

MODELO_POR_TIPO: dict[TipoComprobante, type[Comprobante]] = {
    TipoComprobante.FACTURA: Factura,
    TipoComprobante.LIQUIDACION_COMPRA: LiquidacionCompra,
    TipoComprobante.NOTA_CREDITO: NotaCredito,
    TipoComprobante.NOTA_DEBITO: NotaDebito,
    TipoComprobante.GUIA_REMISION: GuiaRemision,
    TipoComprobante.RETENCION: Retencion,
}


def modelo_para(tipo: TipoComprobante | str) -> type[Comprobante]:
    """Clase de modelo para un ``codDoc`` (``'01'`` -> :class:`Factura`)."""
    return MODELO_POR_TIPO[TipoComprobante(str(tipo))]


__all__ = [
    "MODELO_POR_TIPO",
    "Autorizacion",
    "CampoAdicional",
    "ComercioExterior",
    "CompraCajasBanano",
    "Comprobante",
    "Destinatario",
    "DetalleAdicional",
    "DetalleBase",
    "DetalleFactura",
    "DetalleGuia",
    "DetalleLiquidacion",
    "DetalleNotaCredito",
    "DetalleRetencion",
    "Dividendos",
    "DocSustento",
    "Emisor",
    "Factura",
    "GuiaRemision",
    "Impuesto",
    "ImpuestoDocSustento",
    "ImpuestoNotaDebito",
    "LiquidacionCompra",
    "MensajeSRI",
    "ModeloSRI",
    "MotivoNotaDebito",
    "NotaCredito",
    "NotaDebito",
    "Pago",
    "Persona",
    "RespuestaRecepcion",
    "Retencion",
    "RetencionEnFactura",
    "TotalImpuesto",
    "Totales",
    "Transportista",
    "agregar_impuestos",
    "calcular_totales",
    "modelo_para",
]
