"""A qué servidores se conecta la API por encargo de un cliente.

El cliente elige la URL de sus webhooks y el servidor de su correo, y quien se conecta es este
servidor. Sin comprobarlo, podría apuntarlos a la red interna (``localhost``, ``db:5432``, los
metadatos de la nube) y usarlo como puente (SSRF).

Se comprueba dos veces: al guardar, el nombre; y al conectar, las direcciones que da. Se conecta a la
dirección comprobada y no al nombre, porque al volver a resolverlo podría dar otra.

``permitidos`` son los servidores internos que autoriza quien opera la API
(``SRI_DOCS_EC_DESTINOS_INTERNOS``).
"""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import socket
import ssl
import threading
import time
from collections.abc import Callable, Collection, Iterator
from urllib.parse import SplitResult, urlsplit

ESQUEMAS_PERMITIDOS = ("http", "https")
_SUFIJOS_INTERNOS = (".localhost", ".local", ".internal", ".lan", ".home", ".arpa")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _es_publica(direccion: str) -> bool:
    ip = ipaddress.ip_address(direccion.split("%")[0])  # fe80::1%eth0
    ip = getattr(ip, "ipv4_mapped", None) or ip  # ::ffff:10.0.0.1 es 10.0.0.1
    if ip in _NAT64:  # y 64:ff9b::10.0.0.1 también, donde hay traductor de IPv6 a IPv4
        ip = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast


def comprobar_servidor(servidor: str, permitidos: Collection[str] = ()) -> str:
    """El nombre en minúsculas, si puede ser público; si no, ``ValueError``. No consulta el DNS."""
    nombre = servidor.strip().lower()
    if nombre in permitidos:
        return nombre
    try:
        publica = _es_publica(nombre)
    except ValueError:  # no es una dirección: es un nombre
        publica = "." in nombre.rstrip(".") and not nombre.rstrip(".").endswith(_SUFIJOS_INTERNOS)
    if not publica:
        raise ValueError(f"{servidor!r} no es un servidor público: es de la red interna")
    return nombre


def _partes(url: str) -> SplitResult:
    partes = urlsplit(url)
    if partes.scheme not in ESQUEMAS_PERMITIDOS or not partes.hostname:
        raise ValueError("La URL debe tener la forma http(s)://servidor/ruta")
    if partes.username or partes.password:
        raise ValueError("La URL no puede llevar usuario ni contraseña")
    if not url.isascii() or not url.isprintable() or " " in url:
        raise ValueError("La URL no puede llevar espacios, tildes ni eñes: escríbala codificada")
    _ = partes.port  # ValueError si no es un puerto
    return partes


def comprobar_url_externa(url: str, permitidos: Collection[str] = ()) -> str:
    """``url`` sin espacios alrededor, si es http(s) y su servidor puede ser público."""
    url = url.strip()
    comprobar_servidor(_partes(url).hostname or "", permitidos)
    return url


def conectar(
    servidor: str, puerto: int, espera: float, permitidos: Collection[str] = ()
) -> socket.socket:
    """Abre la conexión, solo si todas las direcciones del servidor son públicas.

    ``espera`` es para todas juntas: un nombre con muchas direcciones que no contestan no la alarga.
    """
    try:
        opciones = socket.getaddrinfo(servidor, puerto, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as e:
        raise ValueError(f"No se pudo resolver {servidor}: {e}") from None
    if servidor.lower() not in permitidos:
        for *_, destino in opciones:
            if not _es_publica(str(destino[0])):
                raise ValueError(f"{servidor} resuelve a una dirección interna ({destino[0]})")
    fin = time.monotonic() + espera
    fallo: OSError | None = None
    for familia, tipo, protocolo, _, destino in opciones:
        enchufe = socket.socket(familia, tipo, protocolo)
        try:
            enchufe.settimeout(max(fin - time.monotonic(), 0.1))
            enchufe.connect(destino)
            enchufe.settimeout(espera)
            return enchufe
        except OSError as e:
            enchufe.close()
            fallo = e
    raise fallo or OSError(f"{servidor} no tiene ninguna dirección")


#: Abre la conexión con ``(servidor, puerto, segundos de espera)``.
Abrir = Callable[[str, int, float], socket.socket]


def _cortar(enchufe: socket.socket) -> None:
    with contextlib.suppress(OSError):
        enchufe.shutdown(socket.SHUT_RDWR)


@contextlib.contextmanager
def conexion_con_tope(tope: float, permitidos: Collection[str] = ()) -> Iterator[Abrir]:
    """Da una función que conecta como :func:`conectar`, y corta la conexión a los ``tope`` segundos.

    La espera de una conexión vale para cada paso: a un servidor que contesta letra a letra no lo
    para nunca, y tendría un hilo ocupado sin fin.
    """
    with contextlib.ExitStack() as al_salir:

        def abrir(servidor: str, puerto: int, espera: float) -> socket.socket:
            enchufe = conectar(servidor, puerto, espera, permitidos)
            # Una copia: el original cambia de dueño cuando la conexión se cifra.
            copia = al_salir.enter_context(enchufe.dup())
            corte = threading.Timer(tope, _cortar, [copia])
            corte.daemon = True
            corte.start()
            al_salir.callback(corte.join)
            al_salir.callback(corte.cancel)
            return enchufe

        yield abrir


class _Conexion(http.client.HTTPConnection):
    """La de ``http.client``, pero la abre ``abrir``; con ``https``, además la cifra."""

    def __init__(self, partes: SplitResult, espera: float, abrir: Abrir):
        self.cifrada = partes.scheme == "https"
        if self.cifrada:
            self.default_port = http.client.HTTPS_PORT
        # El puerto va siempre: sin él, http.client lo busca en el final de una dirección IPv6.
        super().__init__(partes.hostname or "", partes.port or self.default_port, timeout=espera)
        self.abrir = abrir

    def connect(self) -> None:
        self.sock = self.abrir(self.host, self.port, self.timeout)
        if self.cifrada:
            contexto = ssl.create_default_context()
            self.sock = contexto.wrap_socket(self.sock, server_hostname=self.host)


def enviar_http(
    url: str,
    cuerpo: bytes,
    cabeceras: dict[str, str],
    permitidos: Collection[str] = (),
    espera: float = 10.0,
) -> int:
    """POST a ``url``. Devuelve el código de la respuesta; no sigue redirecciones ni usa proxy.

    ``ValueError`` si la URL no es pública; ``OSError`` o ``HTTPException`` si falla la conexión.
    ``espera`` vale para cada paso: conectarse, cifrar y cada trozo de la respuesta. Una vez
    conectado, todo junto no pasa del doble.
    """
    partes = _partes(comprobar_url_externa(url, permitidos))
    ruta = (partes.path or "/") + (f"?{partes.query}" if partes.query else "")
    with (
        conexion_con_tope(2 * espera, permitidos) as abrir,
        contextlib.closing(_Conexion(partes, espera, abrir)) as conexion,
    ):
        conexion.request("POST", ruta, body=cuerpo, headers=cabeceras)
        return conexion.getresponse().status
