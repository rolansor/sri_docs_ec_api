"""Transporte SOAP (zeep) endurecido para el SRI intermitente.

Decisiones probadas en producción:

- El WSDL se lee de la copia local (``sri/wsdl/``), no del SRI: descargarlo
  en cada proceso era un punto de falla más. La dirección del servicio viene
  dentro del WSDL. Solo si no hay copia local se descarga.
- No se siguen redirecciones: cuando el SRI está caído responde 302 hacia una
  IP que no contesta y seguirla costaba otros 30 s por comprobante.
- Timeout de conexión corto (10 s) separado del de respuesta (30 s).
- Cada llamada deja un :class:`RegistroEnvio` (sobres SOAP enviados y
  recibidos, estado, mensajes, duración) que el integrador puede persistir
  con un callback ``on_envio``.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from lxml import etree
from requests import Session
from requests.exceptions import RequestException
from zeep import Client
from zeep.exceptions import Error as ErrorZeep
from zeep.exceptions import Fault, TransportError, XMLSyntaxError
from zeep.plugins import HistoryPlugin
from zeep.transports import Transport

from sri_docs_ec.catalogos.comprobantes import Ambiente
from sri_docs_ec.modelos import MensajeSRI

from .excepciones import SRINoDisponible, SRIRespuestaInvalida
from .urls import wsdl_local

logger = logging.getLogger(__name__)

TIMEOUT_RESPUESTA = 30
TIMEOUT_CONEXION = 10


@dataclass
class RegistroEnvio:
    """Bitácora de una llamada al SRI, para que el integrador la guarde."""

    operacion: str  # "recepcion" | "autorizacion"
    ambiente: Ambiente
    clave_acceso: str
    estado: str
    mensajes: list[MensajeSRI] = field(default_factory=list)
    duracion_ms: int = 0
    momento: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC))
    request_xml: str = field(default="", repr=False)
    response_xml: str = field(default="", repr=False)


OnEnvio = Callable[[RegistroEnvio], None]


class TransporteSRI(Transport):
    """No sigue redirecciones y separa el timeout de conexión del de respuesta."""

    def post(self, address, message, headers):
        response = self.session.post(
            address,
            data=message,
            headers=headers,
            timeout=(TIMEOUT_CONEXION, self.operation_timeout),
            allow_redirects=False,
        )
        if 300 <= response.status_code < 400:
            destino = response.headers.get("Location", "destino desconocido")
            raise SRINoDisponible(
                f"El SRI redirigió la petición a {destino} (HTTP {response.status_code}): "
                "su servicio no está disponible."
            )
        return response


class ClienteSOAP:
    """Un servicio del SRI, con historial de sobres y conversión de errores.

    Se comparte entre hilos y las llamadas no hacen cola: un cliente zeep atiende una a la vez,
    así que cada llamada toma uno libre, o crea otro, y al terminar lo deja para la siguiente.
    """

    def __init__(self, wsdl_url: str, timeout: int = TIMEOUT_RESPUESTA):
        self.wsdl_url = wsdl_url
        self.timeout = timeout
        # Los sobres de cada llamada se guardan por hilo, para que la bitácora de un envío no se
        # lleve los de otro.
        self._local = threading.local()
        self._libres = [self._nuevo()]

    def _nuevo(self) -> tuple[Client, HistoryPlugin]:
        historial = HistoryPlugin(maxlen=1)
        transporte = TransporteSRI(
            timeout=self.timeout, operation_timeout=self.timeout, session=Session()
        )
        origen = str(wsdl_local(self.wsdl_url) or self.wsdl_url)
        try:
            return Client(origen, transport=transporte, plugins=[historial]), historial
        except (RequestException, XMLSyntaxError, OSError) as e:
            raise SRINoDisponible(
                f"No se pudo cargar WSDL desde {self.wsdl_url}: {type(e).__name__}: {e}"
            ) from None

    def llamar(self, operacion: str, **kwargs: Any) -> tuple[Any, int]:
        """Invoca una operación SOAP. Devuelve ``(resultado, duracion_ms)``."""
        try:
            cliente, historial = self._libres.pop()  # sacar y poner en una lista es atómico
        except IndexError:  # todos ocupados
            cliente, historial = self._nuevo()
        inicio = time.monotonic()
        try:
            resultado = getattr(cliente.service, operacion)(**kwargs)
        except Fault as e:
            raise SRIRespuestaInvalida(f"Fault SOAP: {e}") from None
        except TransportError as e:
            raise SRINoDisponible(f"Error de transporte SRI: {e}") from None
        except RequestException as e:
            raise SRINoDisponible(f"Error de red SRI: {type(e).__name__}: {e}") from None
        except ErrorZeep as e:
            # El SRI respondió algo que no es SOAP (HTML de mantenimiento con HTTP 200,
            # cuerpo vacío, XML truncado): respuesta inválida, no error del programa.
            raise SRIRespuestaInvalida(
                f"Respuesta no válida del SRI: {type(e).__name__}: {e}"
            ) from None
        finally:
            self._local.enviado = self._envelope(self._ultimo(historial, "last_sent"))
            self._local.recibido = self._envelope(self._ultimo(historial, "last_received"))
            self._libres.append((cliente, historial))
        return resultado, int((time.monotonic() - inicio) * 1000)

    @staticmethod
    def _ultimo(historial: HistoryPlugin, nombre: str) -> Any:
        try:
            return getattr(historial, nombre)
        except (IndexError, AttributeError):  # sin llamadas aún (zeep indexa un deque vacío)
            return None

    def ultimo_envelope_enviado(self) -> str:
        """Sobre SOAP de la última llamada hecha desde este hilo (``""`` si no hay)."""
        return getattr(self._local, "enviado", "")

    def ultimo_envelope_recibido(self) -> str:
        """Sobre SOAP recibido en la última llamada hecha desde este hilo (``""`` si no hay)."""
        return getattr(self._local, "recibido", "")

    @staticmethod
    def _envelope(entrada: Any) -> str:
        if not entrada or entrada.get("envelope") is None:
            return ""
        try:
            return etree.tostring(entrada["envelope"], encoding="unicode")
        except Exception:  # noqa: BLE001
            return ""


_cache: dict[tuple[str, int], ClienteSOAP] = {}
_cache_lock = threading.Lock()


def cliente_soap(wsdl_url: str, timeout: int = TIMEOUT_RESPUESTA) -> ClienteSOAP:
    """Cliente cacheado por (WSDL, timeout)."""
    llave = (wsdl_url, timeout)
    with _cache_lock:
        cliente = _cache.get(llave)
        if cliente is None:
            cliente = ClienteSOAP(wsdl_url, timeout)
            _cache[llave] = cliente
    return cliente


def limpiar_cache_clientes() -> None:
    with _cache_lock:
        _cache.clear()


# --------------------------------------------------------------------------
# Lectura tolerante de las respuestas de zeep (objetos o dicts)
# --------------------------------------------------------------------------


def atributo(obj: Any, nombre: str, defecto: Any = None) -> Any:
    if obj is None:
        return defecto
    if isinstance(obj, dict):
        valor = obj.get(nombre, defecto)
    else:
        valor = getattr(obj, nombre, defecto)
    return defecto if valor is None else valor


def lista(obj: Any, contenedor: str, elemento: str) -> list:
    """``obj.<contenedor>.<elemento>`` como lista (``[]`` si falta algo)."""
    envoltorio = atributo(obj, contenedor)
    if envoltorio is None:
        return []
    valores = atributo(envoltorio, elemento, [])
    if valores is None:
        return []
    return list(valores) if isinstance(valores, list | tuple) else [valores]


def mensajes_de(obj: Any) -> list[MensajeSRI]:
    """Lista de :class:`MensajeSRI` desde ``obj.mensajes.mensaje``."""
    salida = []
    for m in lista(obj, "mensajes", "mensaje"):
        salida.append(
            MensajeSRI(
                identificador=str(atributo(m, "identificador", "") or ""),
                mensaje=str(atributo(m, "mensaje", "") or ""),
                informacion_adicional=(str(atributo(m, "informacionAdicional", "") or "") or None),
                tipo=str(atributo(m, "tipo", "") or "ERROR"),
            )
        )
    return salida
