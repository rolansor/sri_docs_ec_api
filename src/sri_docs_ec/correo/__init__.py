"""Correo al receptor con el XML autorizado y el RIDE adjuntos.

::

    from sri_docs_ec.correo import TransporteSMTP, enviar_comprobante

    smtp = TransporteSMTP("smtp.gmail.com", 587, usuario="yo@empresa.com", clave="...")
    envio = enviar_comprobante(smtp, proceso, "cliente@correo.com", remitente="yo@empresa.com")
    envio.asunto, envio.adjuntos   # 'FACTURA 001-001-000000123 - MI EMPRESA', ['<clave>.xml', '<clave>.pdf']

Transportes: :class:`TransporteSMTP`, :class:`TransporteBrevo` (API) y
:class:`TransporteMemoria` (pruebas). Las plantillas de asunto y cuerpo se
personalizan con :class:`Plantilla`.
"""

from .destinatarios import CorreoNoEnviable, ErrorCorreo, comprobar_destinatario, correo_valido
from .envio import EnvioCorreo, enviar_comprobante
from .mensaje import (
    ASUNTO_DEFECTO,
    CAMPOS_PLANTILLA,
    CUERPO_DEFECTO,
    ErrorPlantilla,
    Plantilla,
    construir_mensaje,
    datos_plantilla,
    nombre_base_adjuntos,
)
from .transportes import Transporte, TransporteBrevo, TransporteMemoria, TransporteSMTP

__all__ = [
    "ASUNTO_DEFECTO",
    "CAMPOS_PLANTILLA",
    "CUERPO_DEFECTO",
    "CorreoNoEnviable",
    "EnvioCorreo",
    "ErrorCorreo",
    "ErrorPlantilla",
    "Plantilla",
    "Transporte",
    "TransporteBrevo",
    "TransporteMemoria",
    "TransporteSMTP",
    "comprobar_destinatario",
    "construir_mensaje",
    "correo_valido",
    "datos_plantilla",
    "enviar_comprobante",
    "nombre_base_adjuntos",
]
