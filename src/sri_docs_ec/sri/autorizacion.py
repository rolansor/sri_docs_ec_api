"""Web service de autorización: ``autorizacionComprobante(claveAccesoComprobante)``.

El SRI puede responder EN PROCESO las primeras consultas, o sin
autorizaciones para la clave (recién recibida, aún no la registra). Ambas
cuentan como "todavía no": se reintenta ``reintentos`` veces con ``intervalo``
segundos y solo al agotarlas se lanza :class:`SRISinAutorizacion`.

De una clave no autorizada varias veces el SRI devuelve solo el último estado (ficha técnica
2.34, sección 5.11). Al reenviar un comprobante corregido, el rechazo de antes puede seguir
saliendo mientras procesa el envío nuevo: con ``rechazo_anterior`` se reconoce por su fecha y
también cuenta como "todavía no".
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable

from sri_docs_ec.catalogos.comprobantes import Ambiente
from sri_docs_ec.estados import EstadoAutorizacion
from sri_docs_ec.firma.xades import ZONA_ECUADOR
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
# Lo que el SRI puede tardar en responder desde que recibe un comprobante (ficha técnica 2.34,
# secciones 5.12 y 7.5). Si se cumple sin respuesta, lo que toca es reenviar el mismo XML.
PLAZO_RESPUESTA = dt.timedelta(hours=24)
# Lo que anota quien lleva la cuenta de ese plazo; ``clasificar_error`` lo reconoce.
SIN_RESPUESTA = "El SRI recibió el comprobante y no respondió en 24 horas."


def _ambiente(valor: object) -> Ambiente | None:
    try:
        return Ambiente.desde_texto(str(valor))
    except ValueError:
        return None


def _con_zona(fecha: dt.datetime) -> dt.datetime:
    """Las del SRI vienen con su zona; si faltara, es la de Ecuador. Sin ella no se comparan."""
    return fecha if fecha.tzinfo else fecha.replace(tzinfo=ZONA_ECUADOR)


def _fecha(valor: object) -> dt.datetime | None:
    if isinstance(valor, dt.datetime):
        return _con_zona(valor)
    if valor:
        try:
            return _con_zona(dt.datetime.fromisoformat(str(valor)))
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
    rechazo_anterior: dt.datetime | None = None,
) -> Autorizacion:
    """Consulta con polling. AUTORIZADO vuelve; NO AUTORIZADO lanza; sin resultado lanza :class:`SRISinAutorizacion`.

    ``rechazo_anterior`` es la fecha del último rechazo de esa clave, si se corrigió y se reenvió:
    un NO AUTORIZADO de esa fecha o de antes no es la respuesta al envío nuevo.
    """

    def es_el_anterior(a: Autorizacion) -> bool:
        return (
            rechazo_anterior is not None
            and not a.autorizado
            and a.fecha_autorizacion is not None
            and a.fecha_autorizacion <= _con_zona(rechazo_anterior)
        )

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
        en_proceso = ultima is None or ultima.estado is EstadoAutorizacion.EN_PROCESO
        if en_proceso or es_el_anterior(ultima):
            continue
        break

    if ultima is not None and ultima.estado is EstadoAutorizacion.AUTORIZADO:
        return ultima
    if ultima is not None and es_el_anterior(ultima):
        raise SRISinAutorizacion(  # sin sus mensajes: son del envío que ya se corrigió
            f"Autorización no concluyente tras {reintentos} consulta(s): el SRI todavía devuelve "
            f"el rechazo anterior del comprobante {clave_acceso}."
        )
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
        raise SRINoAutorizado(
            f"El SRI no autorizó el comprobante {clave_acceso}.",
            ultima.mensajes,
            ultima.fecha_autorizacion,
        )
    if ultima is None:
        raise SRISinAutorizacion(
            f"El SRI aún no registra el comprobante {clave_acceso} (sin autorizaciones tras {reintentos} consulta(s))."
        )
    raise SRISinAutorizacion(
        f"Autorización no concluyente tras {reintentos} consulta(s): el SRI sigue en proceso.",
        ultima.mensajes,
    )
