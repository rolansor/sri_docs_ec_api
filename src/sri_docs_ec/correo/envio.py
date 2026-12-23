"""Envío de un comprobante autorizado: valida destinatarios, genera el RIDE si falta y manda."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any

from sri_docs_ec.modelos import Autorizacion
from sri_docs_ec.ride import generar_ride
from sri_docs_ec.ride.base import Logo, desenvolver

from .destinatarios import CorreoNoEnviable, ErrorCorreo, comprobar_destinatario
from .mensaje import Plantilla, adjuntos, construir_mensaje
from .transportes import Transporte


@dataclass
class EnvioCorreo:
    destinatarios: list[str]
    asunto: str
    adjuntos: list[str]
    mensaje: EmailMessage


def enviar_comprobante(
    transporte: Transporte,
    documento: Any,
    destinatarios: str | Sequence[str],
    remitente: str,
    xml: bytes | str | None = None,
    pdf: bytes | None = None,
    autorizacion: Autorizacion | None = None,
    plantilla: Plantilla | None = None,
    cc: str | Sequence[str] | None = None,
    bcc: str | Sequence[str] | None = None,
    responder_a: str | None = None,
    excluidos: Iterable[str] = (),
    logo: Logo = None,
    exigir_autorizado: bool = True,
) -> EnvioCorreo:
    """Manda el comprobante con su XML autorizado y su RIDE.

    ``documento`` puede ser el modelo, un ``Proceso`` o un ``DocumentoLeido``:
    de ellos se toman la autorización y el XML autorizado si no se pasan.
    El PDF se genera con :func:`generar_ride` cuando no se proporciona.

    Lanza :class:`CorreoNoEnviable` si algún destinatario no es válido o está
    excluido, :class:`ErrorCorreo` si el comprobante no está autorizado (salvo
    ``exigir_autorizado=False``) o si el transporte falla. Las copias (``cc``,
    ``bcc``) inválidas o excluidas se descartan en silencio: no impiden el envío.
    """
    excluidos = {d for d in excluidos}  # una sola vez: puede ser un generador
    comprobante, autorizacion_doc, xml_doc = desenvolver(documento)
    autorizacion = autorizacion or autorizacion_doc
    if xml is None:
        xml = xml_doc
    if xml is None and autorizacion is not None:
        xml = autorizacion.xml_autorizado()
    if exigir_autorizado and (autorizacion is None or not autorizacion.autorizado):
        raise ErrorCorreo(
            f"El comprobante {comprobante.numero} no está autorizado; no se envía al receptor."
        )
    lista = [destinatarios] if isinstance(destinatarios, str) else list(destinatarios)
    validos = [comprobar_destinatario(d, excluidos) for d in lista]
    if not validos:
        raise ErrorCorreo("No hay destinatarios.")
    if pdf is None:
        pdf = generar_ride(comprobante, autorizacion, logo=logo)

    mensaje = construir_mensaje(
        comprobante,
        remitente,
        validos,
        xml=xml,
        pdf=pdf,
        autorizacion=autorizacion,
        plantilla=plantilla,
        cc=_copias(cc, excluidos),
        bcc=_copias(bcc, excluidos),
        responder_a=responder_a,
    )
    transporte.enviar(mensaje)
    return EnvioCorreo(validos, str(mensaje["Subject"]), adjuntos(mensaje), mensaje)


def _copias(valores: str | Sequence[str] | None, excluidos: set[str]) -> list[str] | None:
    """``cc``/``bcc`` normalizados; se omiten los inválidos y los excluidos (relleno)."""
    lista = [valores] if isinstance(valores, str) else list(valores or [])
    buenos: list[str] = []
    for valor in lista:
        try:
            buenos.append(comprobar_destinatario(valor, excluidos))
        except CorreoNoEnviable:
            continue
    return buenos or None
