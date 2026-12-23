"""Excepciones del cliente SRI.

Jerarquía::

    ErrorSRI
        SRIDevolvio            (recepción: el SRI devolvió el comprobante)
        SRINoAutorizado        (autorización: NO AUTORIZADO)
        SRINoDisponible        (timeout, 5xx, redirección, error de red o error interno del SRI)
        SRIRespuestaInvalida   (respuesta no parseable / Fault SOAP)
            SRISinAutorizacion (el SRI aún no tiene resultado para la clave)
"""

from __future__ import annotations

import datetime as dt

from sri_docs_ec.modelos import MensajeSRI

# Devoluciones del SRI que NO son un rechazo: el comprobante YA está en el SRI.
#   43 "CLAVE ACCESO REGISTRADA": lo recibió en un envío anterior.
#   70 "CLAVE DE ACCESO EN PROCESAMIENTO": lo tiene y aún lo procesa.
# En ambos lo correcto es consultar la autorización, nunca rehacer la clave.
CODIGO_CLAVE_REGISTRADA = "43"
CODIGO_EN_PROCESAMIENTO = "70"
CODIGOS_YA_LO_TIENE = (CODIGO_CLAVE_REGISTRADA, CODIGO_EN_PROCESAMIENTO)
TEXTOS_YA_LO_TIENE = ("CLAVE ACCESO REGISTRADA", "CLAVE DE ACCESO EN PROCESAMIENTO")

# Al consultar una autorización, el SRI responde RECHAZADA con el 80 «ERROR EN LA ESTRUCTURA DE LA
# CLAVE DE ACCESO» cuando no puede buscar esa clave: está mal formada o su fecha de emisión cae
# fuera del rango que admite la consulta. Rechaza la consulta: no dice nada del comprobante.
CODIGO_CLAVE_NO_CONSULTABLE = "80"

# Al recibir, el SRI contesta DEVUELTA con el 50 «ERROR INTERNO GENERAL» cuando falla su propio
# servidor (ficha técnica 2.34, sección 11, p. 37). No hay nada que corregir: se reenvía el mismo
# XML.
CODIGO_ERROR_INTERNO = "50"


class ErrorSRI(Exception):
    def __init__(self, mensaje: str, mensajes_sri: list[MensajeSRI] | None = None):
        super().__init__(mensaje)
        self.mensajes_sri = list(mensajes_sri or [])

    @property
    def detalle(self) -> str:
        return "; ".join(str(m) for m in self.mensajes_sri)

    def __str__(self) -> str:
        base = super().__str__()
        return f"{base} {self.detalle}".strip() if self.mensajes_sri else base


class SRIDevolvio(ErrorSRI):
    """Recepción: el SRI devolvió el comprobante con errores reales."""


class SRINoAutorizado(ErrorSRI):
    """Autorización: el SRI no autorizó el comprobante. ``fecha`` es la de ese rechazo."""

    def __init__(
        self,
        mensaje: str,
        mensajes_sri: list[MensajeSRI] | None = None,
        fecha: dt.datetime | None = None,
    ):
        super().__init__(mensaje, mensajes_sri)
        self.fecha = fecha


class SRINoDisponible(ErrorSRI):
    """El web service no responde (timeout, conexión, 5xx, redirección) o falla por dentro (50)."""


class SRIRespuestaInvalida(ErrorSRI):
    """La respuesta no es parseable o tiene un formato inesperado."""


class SRISinAutorizacion(SRIRespuestaInvalida):
    """El SRI respondió pero aún no tiene resultado para la clave (en proceso o sin registrar)."""


def clave_ya_registrada(mensajes: list[MensajeSRI]) -> bool:
    """True si los mensajes dicen que el SRI ya tiene el comprobante (43 o 70)."""
    for m in mensajes:
        if str(m.identificador).strip() in CODIGOS_YA_LO_TIENE:
            return True
        if any(t in (m.mensaje or "").upper() for t in TEXTOS_YA_LO_TIENE):
            return True
    return False
