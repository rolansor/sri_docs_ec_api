"""Respuestas del SRI: recepción y autorización."""

from __future__ import annotations

import datetime as dt

from pydantic import Field

from sri_docs_ec.catalogos.comprobantes import Ambiente
from sri_docs_ec.estados import EstadoAutorizacion, EstadoRecepcion

from .base import ModeloSRI


class MensajeSRI(ModeloSRI):
    """Un ``<mensaje>`` del SRI: identificador numérico, texto, detalle y tipo (ERROR/ADVERTENCIA)."""

    identificador: str
    mensaje: str
    informacion_adicional: str | None = None
    tipo: str = "ERROR"

    @property
    def es_error(self) -> bool:
        return self.tipo.upper() == "ERROR"

    def __str__(self) -> str:
        detalle = f" ({self.informacion_adicional})" if self.informacion_adicional else ""
        return f"[{self.identificador}] {self.mensaje}{detalle}"


class RespuestaRecepcion(ModeloSRI):
    estado: EstadoRecepcion
    clave_acceso: str | None = None
    mensajes: list[MensajeSRI] = Field(default_factory=list)

    @property
    def recibida(self) -> bool:
        return self.estado is EstadoRecepcion.RECIBIDA


class Autorizacion(ModeloSRI):
    """Resultado de ``autorizacionComprobante`` para una clave de acceso."""

    estado: EstadoAutorizacion
    clave_acceso: str
    numero_autorizacion: str | None = None
    fecha_autorizacion: dt.datetime | None = None
    ambiente: Ambiente | None = None
    mensajes: list[MensajeSRI] = Field(default_factory=list)
    # XML del comprobante tal como lo devuelve el SRI (dentro de <comprobante>).
    comprobante_xml: str | None = None

    @property
    def autorizado(self) -> bool:
        return self.estado is EstadoAutorizacion.AUTORIZADO

    @property
    def en_proceso(self) -> bool:
        return self.estado is EstadoAutorizacion.EN_PROCESO

    def xml_autorizado(self) -> str | None:
        """XML con envoltorio ``<autorizacion>`` listo para archivar y enviar al receptor."""
        if not self.autorizado or not self.comprobante_xml:
            return None
        fecha = self.fecha_autorizacion.isoformat() if self.fecha_autorizacion else ""
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<autorizacion>\n"
            f"  <estado>{self.estado.value}</estado>\n"
            f"  <numeroAutorizacion>{self.numero_autorizacion or self.clave_acceso}</numeroAutorizacion>\n"
            f"  <fechaAutorizacion>{fecha}</fechaAutorizacion>\n"
            f"  <ambiente>{self.ambiente.nombre if self.ambiente else ''}</ambiente>\n"
            f"  <comprobante><![CDATA[{self.comprobante_xml}]]></comprobante>\n"
            "  <mensajes/>\n"
            "</autorizacion>\n"
        )
