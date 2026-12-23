"""Envío del comprobante al receptor con la configuración de correo del emisor."""

from __future__ import annotations

from sqlalchemy.orm import Session

from sri_docs_ec.correo import (
    CorreoNoEnviable,
    ErrorCorreo,
    ErrorPlantilla,
    TransporteBrevo,
    TransporteMemoria,
    TransporteSMTP,
    enviar_comprobante,
)
from sri_docs_ec.correo.transportes import Transporte

from ..auth import Cifrador
from ..db import Comprobante as ComprobanteFila
from ..esquemas import CorreoEnvioEntrada, CorreoEnvioSalida
from ..redes import Abrir, conexion_con_tope
from . import emisores as svc_emisores
from .emision import Emision
from .errores import ErrorServicio

#: Lo más que puede durar la conversación con el servidor de correo (segundos).
TOPE = 120.0


def transporte_desde(
    config: dict, conectar: Abrir, memoria: TransporteMemoria | None = None
) -> Transporte:
    """El transporte que configuró el emisor. El servidor SMTP lo elige el cliente de la API: la
    conexión la abre ``conectar``, que no deja ir a la red interna ni durar sin fin."""
    tipo = config.get("transporte")
    if tipo == "smtp":
        return TransporteSMTP(
            host=config["host"],
            puerto=int(config.get("puerto") or 587),
            usuario=config.get("usuario"),
            clave=config.get("clave"),
            seguridad=config.get("seguridad") or "starttls",
            conectar=conectar,
        )
    if tipo == "brevo":
        return TransporteBrevo(api_key=config["api_key"])
    if tipo == "memoria":
        return memoria or TransporteMemoria()
    raise ErrorServicio(409, f"Transporte de correo desconocido: {tipo!r}")


def enviar(
    sesion: Session,
    emision: Emision,
    fila: ComprobanteFila,
    entrada: CorreoEnvioEntrada,
    cifrador: Cifrador,
    memoria: TransporteMemoria | None = None,
) -> CorreoEnvioSalida:
    emisor = fila.emisor
    config = svc_emisores.config_correo(emisor, cifrador)
    destinatarios = entrada.destinatarios or ([fila.receptor_email] if fila.receptor_email else [])
    if not destinatarios:
        raise ErrorServicio(422, "El receptor no tiene correo; indique 'destinatarios'.")
    proceso, logo = emision.proceso_de(fila), emisor.logo
    sesion.commit()  # suelta la conexión: el servidor de correo puede tardar
    try:
        with conexion_con_tope(TOPE, emision.config.destinos_internos) as conectar:
            envio = enviar_comprobante(
                transporte_desde(config, conectar, memoria),
                proceso,
                destinatarios,
                remitente=config["remitente"],
                plantilla=svc_emisores.plantilla_de(config),
                cc=entrada.cc,
                bcc=entrada.bcc,
                responder_a=config.get("responder_a"),
                excluidos=config.get("excluidos") or (),
                logo=logo,
            )
    except (CorreoNoEnviable, ErrorPlantilla) as e:
        raise ErrorServicio(422, str(e)) from e
    except ErrorCorreo as e:
        raise ErrorServicio(502, str(e)) from e
    fila.correo_enviado = True
    sesion.commit()
    return CorreoEnvioSalida(
        destinatarios=envio.destinatarios, asunto=envio.asunto, adjuntos=envio.adjuntos
    )
