"""sri_docs_ec: documentos electrónicos del SRI Ecuador en Python.

Ciclo completo: modelo -> XML -> validación XSD -> firma XAdES-BES ->
recepción/autorización SRI -> RIDE PDF -> lectura de XML autorizados.

Uso básico::

    from sri_docs_ec import Emisor, Factura, Persona, DetalleFactura, Firmador

    emisor = Emisor(ruc="0992345678001", razon_social="MI EMPRESA S.A.", dir_matriz="GUAYAQUIL")
    factura = Factura(emisor=emisor, establecimiento=1, punto_emision=1, secuencial=1,
                      fecha_emision="17/10/2026", comprador=Persona.consumidor_final(),
                      detalles=[DetalleFactura.simple("PRODUCTO", 1, "10.00", "4")])
    factura.generar_clave_acceso()
"""

from .catalogos import Ambiente, TipoComprobante, TipoIdentificacion
from .estados import Estado, EstadoAutorizacion, EstadoRecepcion
from .firma import CertificadoP12, ErrorFirma, Firmador
from .modelos import (
    Autorizacion,
    CampoAdicional,
    Comprobante,
    Destinatario,
    DetalleFactura,
    DetalleGuia,
    DetalleLiquidacion,
    DetalleNotaCredito,
    DetalleRetencion,
    DocSustento,
    Emisor,
    Factura,
    GuiaRemision,
    Impuesto,
    ImpuestoDocSustento,
    ImpuestoNotaDebito,
    LiquidacionCompra,
    MensajeSRI,
    MotivoNotaDebito,
    NotaCredito,
    NotaDebito,
    Pago,
    Persona,
    Retencion,
    Transportista,
    modelo_para,
)
from .pipeline import Pipeline, Proceso
from .ride import generar_ride
from .sri import ErrorSRI, SRIDevolvio, SRINoAutorizado, SRINoDisponible
from .xml import DocumentoLeido, generar_xml, leer_xml, validar_xsd

__version__ = "0.1.0.dev0"

__all__ = [
    "Ambiente",
    "Autorizacion",
    "CampoAdicional",
    "CertificadoP12",
    "Comprobante",
    "Destinatario",
    "DetalleFactura",
    "DetalleGuia",
    "DetalleLiquidacion",
    "DetalleNotaCredito",
    "DetalleRetencion",
    "DocSustento",
    "DocumentoLeido",
    "Emisor",
    "ErrorFirma",
    "ErrorSRI",
    "Estado",
    "EstadoAutorizacion",
    "EstadoRecepcion",
    "Factura",
    "Firmador",
    "GuiaRemision",
    "Impuesto",
    "ImpuestoDocSustento",
    "ImpuestoNotaDebito",
    "LiquidacionCompra",
    "MensajeSRI",
    "MotivoNotaDebito",
    "NotaCredito",
    "NotaDebito",
    "Pago",
    "Persona",
    "Pipeline",
    "Proceso",
    "Retencion",
    "SRIDevolvio",
    "SRINoAutorizado",
    "SRINoDisponible",
    "TipoComprobante",
    "TipoIdentificacion",
    "Transportista",
    "__version__",
    "generar_ride",
    "generar_xml",
    "leer_xml",
    "modelo_para",
    "validar_xsd",
]
