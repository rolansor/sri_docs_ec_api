"""Web service de autorización: ``autorizacionComprobante(claveAccesoComprobante)``.

El SRI puede responder EN PROCESO las primeras consultas, o sin
autorizaciones para la clave (recién recibida, aún no la registra). Ambas
cuentan como "todavía no": se reintenta ``reintentos`` veces con ``intervalo``
segundos y solo al agotarlas se lanza :class:`SRISinAutorizacion`.
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable

from sri_docs_ec.catalogos.comprobantes import Ambiente
from sri_docs_ec.estados import EstadoAutorizacion
from sri_docs_ec.modelos import Autorizacion

from .excepciones import CODIGO_CLAVE_NO_CONSULTABLE, SRINoAutorizado, SRISinAutorizacion
from .soap import (
    TIMEOUT_RESPUESTA,
    OnEnvio,
    RegistroEnvio,
    atributo,
    cliente_soap,
    lista,
    mensajes_de,
)
from .urls import wsdl_autorizacion

REINTENTOS_DEFECTO = 10
INTERVALO_DEFECTO = 2.0


def _ambiente(valor: object) -> Ambiente | None:
    try:
        return Ambiente.desde_texto(str(valor))
    except ValueError:
        return None


def _fecha(valor: object) -> dt.datetime | None:
    if isinstance(valor, dt.datetime):
        return valor
    if valor:
        try:
            return dt.datetime.fromisoformat(str(valor))
        except ValueError:
            return None
    return None


def parsear_autorizacion(resultado: object, clave_acceso: str) -> Autorizacion | None:
    """Primera autorización de la respuesta (prefiere la AUTORIZADA), o ``None`` si no hay."""
    autorizaciones = lista(resultado, "autorizaciones", "autorizacion")
    if not autorizaciones:
        return None
    elegida = autorizaciones[0]
    for a in autorizaciones:
        if str(atributo(a, "estado", "") or "").upper() == EstadoAutorizacion.AUTORIZADO.value:
            elegida = a
            break
    estado_texto = str(atributo(elegida, "estado", "") or "").upper()
    try:
        estado = EstadoAutorizacion(estado_texto)
    except ValueError:
        estado = (
            EstadoAutorizacion.EN_PROCESO if not estado_texto else EstadoAutorizacion.NO_AUTORIZADO
        )
    comprobante = atributo(elegida, "comprobante", "")
    return Autorizacion(
        estado=estado,
        clave_acceso=str(atributo(resultado, "claveAccesoConsultada", "") or clave_acceso),
        numero_autorizacion=(str(atributo(elegida, "numeroAutorizacion", "") or "") or None),
        fecha_autorizacion=_fecha(atributo(elegida, "fechaAutorizacion")),
        ambiente=_ambiente(atributo(elegida, "ambiente", "")),
        mensajes=mensajes_de(elegida),
        comprobante_xml=str(comprobante) if comprobante else None,
    )


def consultar_autorizacion(
    clave_acceso: str,
    ambiente: Ambiente | str,
    reintentos: int = REINTENTOS_DEFECTO,
    intervalo: float = INTERVALO_DEFECTO,
    on_envio: OnEnvio | None = None,
    timeout: int = TIMEOUT_RESPUESTA,
    dormir: Callable[[float], None] = time.sleep,
) -> Autorizacion:
    """Consulta con polling. AUTORIZADO vuelve; NO AUTORIZADO lanza; sin resultado lanza :class:`SRISinAutorizacion`."""
    ambiente = Ambiente.desde_texto(ambiente)
    cliente = cliente_soap(wsdl_autorizacion(ambiente), timeout)
    ultima: Autorizacion | None = None
    for intento in range(1, max(1, reintentos) + 1):
        if intento > 1:
            dormir(intervalo)
        resultado, duracion = cliente.llamar(
            "autorizacionComprobante", claveAccesoComprobante=clave_acceso
        )
        ultima = parsear_autorizacion(resultado, clave_acceso)
        if on_envio is not None:
            on_envio(
                RegistroEnvio(
                    operacion="autorizacion",
                    ambiente=ambiente,
                    clave_acceso=clave_acceso,
                    estado=ultima.estado.value if ultima else "",
                    mensajes=ultima.mensajes if ultima else [],
                    duracion_ms=duracion,
                    request_xml=cliente.ultimo_envelope_enviado(),
                    response_xml=cliente.ultimo_envelope_recibido(),
                )
            )
        if ultima is None or ultima.estado is EstadoAutorizacion.EN_PROCESO:
            continue
        break

    if ultima is not None and ultima.estado is EstadoAutorizacion.AUTORIZADO:
        return ultima
    if ultima is not None and ultima.estado in (
        EstadoAutorizacion.NO_AUTORIZADO,
        EstadoAutorizacion.RECHAZADA,
    ):
        if any(m.identificador.strip() == CODIGO_CLAVE_NO_CONSULTABLE for m in ultima.mensajes):
            raise SRISinAutorizacion(  # rechaza la consulta: del comprobante no dice nada
                f"Autorización no concluyente: el SRI no deja consultar la clave {clave_acceso}. "
                "Búsquela en su portal.",
                ultima.mensajes,
            )
        raise SRINoAutorizado(f"El SRI no autorizó el comprobante {clave_acceso}.", ultima.mensajes)
    if ultima is None:
        raise SRISinAutorizacion(
            f"El SRI aún no registra el comprobante {clave_acceso} (sin autorizaciones tras {reintentos} consulta(s))."
        )
    raise SRISinAutorizacion(
        f"Autorización no concluyente tras {reintentos} consulta(s): el SRI sigue en proceso.",
        ultima.mensajes,
    )
