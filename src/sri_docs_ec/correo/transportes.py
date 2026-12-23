"""Transportes intercambiables: SMTP, API de Brevo y memoria (para pruebas).

Todos reciben un ``EmailMessage`` ya construido (:func:`construir_mensaje`) y
lanzan :class:`ErrorCorreo` si el envío falla.
"""

from __future__ import annotations

import base64
import json
import smtplib
import socket
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import getaddresses
from typing import Literal, Protocol

from .destinatarios import ErrorCorreo


class Transporte(Protocol):
    """Lo único que necesita :func:`enviar_comprobante`: mandar un mensaje ya construido.

    Debe lanzar :class:`ErrorCorreo` si el envío falla.
    """

    def enviar(self, mensaje: EmailMessage) -> None: ...


def _direcciones(mensaje: EmailMessage, cabecera: str) -> list[dict[str, str]]:
    valores = mensaje.get_all(cabecera) or []
    return [
        {"email": correo, **({"name": nombre} if nombre else {})}
        for nombre, correo in getaddresses(valores)
        if correo
    ]


#: Abre la conexión con ``(servidor, puerto, segundos de espera)``.
Conectar = Callable[[str, int, float], socket.socket]


def _que_conecte_con(conectar: Conectar) -> tuple[type[smtplib.SMTP], type[smtplib.SMTP_SSL]]:
    """``smtplib.SMTP`` y ``SMTP_SSL``, pero la conexión la abre ``conectar``."""

    class SMTP(smtplib.SMTP):
        def _get_socket(self, host, port, timeout):
            return conectar(host, port, timeout)

    class SMTPSSL(smtplib.SMTP_SSL, SMTP):  # cifra lo que abre la de arriba
        pass

    return SMTP, SMTPSSL


@dataclass
class TransporteSMTP:
    """SMTP clásico. ``seguridad``: ``starttls`` (587, por defecto), ``ssl`` (465) o ``ninguna``.

    ``conectar`` es para quien tenga que decidir a qué direcciones se puede ir, como un servicio
    en el que el servidor de correo lo elige otro. Sin él, se conecta a la que diga el nombre.
    """

    host: str
    puerto: int = 587
    usuario: str | None = None
    clave: str | None = None
    seguridad: Literal["starttls", "ssl", "ninguna"] = "starttls"
    timeout: float = 30.0
    conectar: Conectar | None = None

    def _servidor(self) -> smtplib.SMTP:
        simple, con_ssl = smtplib.SMTP, smtplib.SMTP_SSL
        if self.conectar is not None:
            simple, con_ssl = _que_conecte_con(self.conectar)
        if self.seguridad == "ssl":
            contexto = ssl.create_default_context()
            return con_ssl(self.host, self.puerto, timeout=self.timeout, context=contexto)
        return simple(self.host, self.puerto, timeout=self.timeout)

    def enviar(self, mensaje: EmailMessage) -> None:
        try:
            with self._servidor() as servidor:
                if self.seguridad == "starttls":
                    servidor.starttls(context=ssl.create_default_context())
                if self.usuario:
                    servidor.login(self.usuario, self.clave or "")
                servidor.send_message(mensaje)
        # ValueError: el servidor, el usuario o la clave llevan algo que SMTP no admite.
        except (smtplib.SMTPException, OSError, ValueError) as e:
            raise ErrorCorreo(f"SMTP {self.host}:{self.puerto}: {type(e).__name__}: {e}") from e


@dataclass
class TransporteBrevo:
    """API transaccional de Brevo (``POST /v3/smtp/email``). Solo biblioteca estándar.

    El remitente debe estar verificado en la cuenta de Brevo; use ``Reply-To``
    en el mensaje para que el cliente responda a la empresa emisora.
    """

    api_key: str
    url: str = "https://api.brevo.com/v3/smtp/email"
    timeout: float = 30.0

    def carga(self, mensaje: EmailMessage) -> dict:
        remitente = _direcciones(mensaje, "From")
        if not remitente:
            raise ErrorCorreo("El mensaje no tiene remitente (From).")
        cuerpo = mensaje.get_body(preferencelist=("plain",))
        carga: dict = {
            "sender": remitente[0],
            "to": _direcciones(mensaje, "To"),
            "subject": str(mensaje["Subject"] or ""),
            "textContent": cuerpo.get_content() if cuerpo is not None else "",
        }
        for cabecera, clave in (("Cc", "cc"), ("Bcc", "bcc"), ("Reply-To", "replyTo")):
            direcciones = _direcciones(mensaje, cabecera)
            if direcciones:
                carga[clave] = direcciones[0] if clave == "replyTo" else direcciones
        adjuntos = [
            {
                "name": parte.get_filename() or "adjunto",
                "content": base64.b64encode(parte.get_payload(decode=True) or b"").decode("ascii"),
            }
            for parte in mensaje.iter_attachments()
        ]
        if adjuntos:
            carga["attachment"] = adjuntos
        return carga

    def enviar(self, mensaje: EmailMessage) -> None:
        datos = json.dumps(self.carga(mensaje)).encode("utf-8")
        peticion = urllib.request.Request(
            self.url,
            data=datos,
            method="POST",
            headers={
                "api-key": self.api_key,
                "content-type": "application/json",
                "accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(peticion, timeout=self.timeout) as respuesta:  # noqa: S310
                respuesta.read()
        except urllib.error.HTTPError as e:
            detalle = e.read().decode("utf-8", "replace")[:500]
            raise ErrorCorreo(f"Brevo respondió {e.code}: {detalle}") from e
        except (urllib.error.URLError, OSError) as e:
            raise ErrorCorreo(f"No se pudo conectar con Brevo: {e}") from e


@dataclass
class TransporteMemoria:
    """Guarda los mensajes en lugar de enviarlos (pruebas y modo simulación).

    Con ``maximo`` recuerda solo los últimos: un servicio que lo tenga abierto no crece sin fin.
    """

    enviados: list[EmailMessage] = field(default_factory=list)
    fallar_con: str | None = None
    maximo: int | None = None

    def enviar(self, mensaje: EmailMessage) -> None:
        if self.fallar_con:
            raise ErrorCorreo(self.fallar_con)
        self.enviados.append(mensaje)
        if self.maximo is not None and len(self.enviados) > self.maximo:
            del self.enviados[: len(self.enviados) - self.maximo]
