"""Web service de recepción: ``validarComprobante(xml)``.

Respuesta (:class:`RespuestaRecepcionSRI`): ``estado`` RECIBIDA o DEVUELTA y, en la devolución, los mensajes
por comprobante. Las devoluciones 43 (clave registrada) y 70 (en
procesamiento) no son rechazos: el SRI ya tiene el comprobante, y
:func:`enviar_recepcion` las devuelve como ``RespuestaRecepcionSRI`` con
``ya_registrada=True`` en lugar de lanzar :class:`SRIDevolvio`. La 50 (error
interno del SRI) tampoco: lanza :class:`SRINoDisponible`, para reintentar.
"""

from __future__ import annotations

from sri_docs_ec.catalogos.comprobantes import Ambiente
from sri_docs_ec.estados import EstadoRecepcion
from sri_docs_ec.modelos import RespuestaRecepcion

from .excepciones import (
    CODIGO_ERROR_INTERNO,
    SRIDevolvio,
    SRINoDisponible,
    SRIRespuestaInvalida,
    clave_ya_registrada,
)
from .soap import (
    TIMEOUT_RESPUESTA,
    OnEnvio,
    RegistroEnvio,
    atributo,
    cliente_soap,
    lista,
    mensajes_de,
)
from .urls import wsdl_recepcion


class RespuestaRecepcionSRI(RespuestaRecepcion):
    """Respuesta de recepción con la marca de "el SRI ya lo tenía" (43/70)."""

    ya_registrada: bool = False


def parsear_recepcion(resultado: object) -> RespuestaRecepcionSRI:
    estado_texto = str(atributo(resultado, "estado", "") or "").upper()
    mensajes = []
    clave = None
    for comp in lista(resultado, "comprobantes", "comprobante"):
        clave = clave or (str(atributo(comp, "claveAcceso", "") or "") or None)
        mensajes.extend(mensajes_de(comp))
    try:
        estado = EstadoRecepcion(estado_texto)
    except ValueError:
        raise SRIRespuestaInvalida(
            f"Estado de recepción inesperado: {estado_texto!r}", mensajes
        ) from None
    return RespuestaRecepcionSRI(
        estado=estado,
        clave_acceso=clave,
        mensajes=mensajes,
        ya_registrada=estado is EstadoRecepcion.DEVUELTA and clave_ya_registrada(mensajes),
    )


def enviar_recepcion(
    xml_firmado: bytes | str,
    ambiente: Ambiente | str,
    clave_acceso: str = "",
    on_envio: OnEnvio | None = None,
    timeout: int = TIMEOUT_RESPUESTA,
) -> RespuestaRecepcionSRI:
    """Envía el XML firmado. RECIBIDA (o devuelto por 43/70) vuelve; otra DEVUELTA lanza :class:`SRIDevolvio`."""
    ambiente = Ambiente.desde_texto(ambiente)
    datos = xml_firmado.encode("utf-8") if isinstance(xml_firmado, str) else bytes(xml_firmado)
    cliente = cliente_soap(wsdl_recepcion(ambiente), timeout)
    resultado, duracion = cliente.llamar("validarComprobante", xml=datos)
    respuesta = parsear_recepcion(resultado)
    if on_envio is not None:
        on_envio(
            RegistroEnvio(
                operacion="recepcion",
                ambiente=ambiente,
                clave_acceso=clave_acceso or respuesta.clave_acceso or "",
                estado=respuesta.estado.value,
                mensajes=respuesta.mensajes,
                duracion_ms=duracion,
                request_xml=cliente.ultimo_envelope_enviado(),
                response_xml=cliente.ultimo_envelope_recibido(),
            )
        )
    if respuesta.estado is EstadoRecepcion.DEVUELTA and not respuesta.ya_registrada:
        if {str(m.identificador).strip() for m in respuesta.mensajes} == {CODIGO_ERROR_INTERNO}:
            raise SRINoDisponible(
                f"Error interno del SRI al recibir el comprobante {clave_acceso}.",
                respuesta.mensajes,
            )
        raise SRIDevolvio(f"El SRI devolvió el comprobante {clave_acceso}.", respuesta.mensajes)
    return respuesta
