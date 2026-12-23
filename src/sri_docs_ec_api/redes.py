"""Comprobaciones de red para las URL que el servidor va a llamar por encargo de un cliente.

Hoy solo los webhooks: un cliente con scope ``admin`` registra una URL y el servidor le
hace POST. Sin estas comprobaciones podría apuntarla a la red interna (``localhost``,
``db:5432``, metadatos de la nube) y usar al servidor como puente (SSRF).
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

ESQUEMAS_PERMITIDOS = ("http", "https")
_SUFIJOS_INTERNOS = (".localhost", ".local", ".internal", ".lan", ".home", ".arpa")


def _ip_publica(texto: str) -> bool | None:
    """True/False si ``texto`` es una IP (pública o no); ``None`` si no es una IP."""
    try:
        ip = ipaddress.ip_address(texto)
    except ValueError:
        return None
    return ip.is_global


def comprobar_url_externa(url: str) -> str:
    """Devuelve ``url`` si apunta a un servidor público; si no, lanza ``ValueError``.

    Comprobación sintáctica (sin resolver DNS): esquema http(s), sin usuario ni contraseña,
    nombre con dominio (no ``localhost`` ni nombres cortos de la red interna) o IP pública.
    """
    partes = urlsplit(url.strip())
    if partes.scheme not in ESQUEMAS_PERMITIDOS or not partes.hostname:
        raise ValueError("La URL debe tener la forma http(s)://servidor/ruta")
    if partes.username or partes.password:
        raise ValueError("La URL no puede llevar usuario ni contraseña")
    host = partes.hostname.lower()
    publica = _ip_publica(host)
    if publica is False:
        raise ValueError("La URL apunta a una dirección interna o reservada")
    if publica is None and (
        host == "localhost" or host.endswith(_SUFIJOS_INTERNOS) or "." not in host
    ):
        raise ValueError("La URL debe apuntar a un servidor público, no a la red interna")
    return url.strip()


def comprobar_destino_publico(url: str, timeout: float = 5.0) -> None:
    """Resuelve el nombre y exige que todas sus direcciones sean públicas.

    Se llama justo antes de conectar (la sintaxis se validó al registrar la URL): cubre
    nombres que resuelven a direcciones internas. Lanza ``ValueError``.
    """
    partes = urlsplit(url)
    host = partes.hostname or ""
    if _ip_publica(host) is not None:
        comprobar_url_externa(url)
        return
    puerto = partes.port or (443 if partes.scheme == "https" else 80)
    socket.setdefaulttimeout(timeout)
    try:
        direcciones = {
            info[4][0] for info in socket.getaddrinfo(host, puerto, proto=socket.IPPROTO_TCP)
        }
    except socket.gaierror as e:
        raise ValueError(f"No se pudo resolver {host}: {e}") from None
    finally:
        socket.setdefaulttimeout(None)
    for direccion in direcciones:
        if not _ip_publica(direccion):
            raise ValueError(f"{host} resuelve a una dirección interna ({direccion})")
