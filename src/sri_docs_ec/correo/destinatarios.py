"""A quién SÍ se le manda un comprobante.

Regla aprendida en producción: cuando el cliente no da su correo, en el
mostrador se carga una dirección de relleno (la de la propia empresa,
``noreply@...``). Mandar ahí gasta cuota del proveedor y no llega a nadie, así
que el integrador puede pasar una lista de ``excluidos`` y aquí se aplica
tanto al envío automático como al manual.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

PATRON_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ErrorCorreo(Exception):
    """Fallo al construir o enviar el correo (SMTP, API del proveedor...)."""


class CorreoNoEnviable(ErrorCorreo):
    """El destinatario está vacío, mal formado o excluido. Es regla de negocio, no fallo de envío."""


def normalizar(correo: str | None) -> str:
    return (correo or "").strip().lower()


def correo_valido(correo: str | None) -> bool:
    return bool(PATRON_CORREO.match(normalizar(correo)))


def comprobar_destinatario(correo: str | None, excluidos: Iterable[str] = ()) -> str:
    """Devuelve el correo normalizado o lanza :class:`CorreoNoEnviable` con el motivo."""
    normalizado = normalizar(correo)
    if not normalizado:
        raise CorreoNoEnviable("El destinatario no tiene correo registrado.")
    if not correo_valido(normalizado):
        raise CorreoNoEnviable(f"{correo!r} no es una dirección de correo válida.")
    if normalizado in {normalizar(e) for e in excluidos}:
        raise CorreoNoEnviable(
            f"{normalizado!r} está en la lista de correos excluidos: es una dirección de relleno, "
            "no la de un cliente."
        )
    return normalizado
