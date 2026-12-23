"""Webhooks: POST JSON firmado con HMAC-SHA256 al cambiar el estado de un comprobante.

Cabeceras: ``X-SriDocs-Evento`` (estado), ``X-SriDocs-Firma`` (``sha256=<hex>``
del cuerpo con el secreto del webhook), ``X-SriDocs-Entrega`` (id) y
``X-SriDocs-Intento`` (1 en el primer envío).

El secreto se guarda cifrado con la clave maestra (Fernet), como el ``.p12``. Si el
servidor del cliente responde 4xx o 5xx, o no se puede conectar, el worker reintenta la
entrega con espera creciente (1, 5, 30 y 120 minutos; cinco intentos en total). Un 3xx
cuenta como entregado: las redirecciones no se siguen.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import Cifrador, ErrorCifrado
from ..db import Comprobante as ComprobanteFila
from ..db import EntregaWebhook, Webhook, ahora
from ..redes import comprobar_destino_publico
from .errores import ErrorServicio

logger = logging.getLogger(__name__)

EnviarHTTP = Callable[[str, bytes, dict[str, str]], int]

MAX_INTENTOS = 5
# Espera tras el 1.º, 2.º, 3.º y 4.º fallo (segundos).
ESPERAS = (60, 300, 1800, 7200)
# Todo token Fernet empieza así (versión 0x80 + marca de tiempo); distingue un secreto
# cifrado de uno registrado en claro antes de la migración 0002.
PREFIJO_FERNET = "gAAAA"


def firmar_cuerpo(secreto: str, cuerpo: bytes) -> str:
    return "sha256=" + hmac.new(secreto.encode("utf-8"), cuerpo, hashlib.sha256).hexdigest()


def verificar_firma(secreto: str, cuerpo: bytes, firma: str) -> bool:
    """Para el receptor del webhook (también documentado en la guía de integración)."""
    return hmac.compare_digest(firmar_cuerpo(secreto, cuerpo), firma or "")


def cifrar_secreto(secreto: str, cifrador: Cifrador) -> str:
    """Secreto listo para guardar. Sin clave maestra no se registran webhooks (503)."""
    try:
        return cifrador.cifrar_texto(secreto)
    except ErrorCifrado as e:
        raise ErrorServicio(503, str(e)) from e


def secreto_en_claro(guardado: str, cifrador: Cifrador) -> str:
    """Secreto utilizable para firmar. Los anteriores a la migración 0002 están en claro."""
    if guardado.startswith(PREFIJO_FERNET):
        return cifrador.descifrar_texto(guardado)
    return guardado


class _SinRedirecciones(urllib.request.HTTPRedirectHandler):
    """Una redirección podría llevar el POST firmado a la red interna: no se sigue."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_abridor = urllib.request.build_opener(_SinRedirecciones)


def enviar_http(url: str, cuerpo: bytes, cabeceras: dict[str, str], timeout: float = 10.0) -> int:
    """POST a la URL del webhook. Devuelve el código HTTP (una redirección cuenta como 3xx).

    Antes de conectar comprueba que el nombre resuelve a direcciones públicas
    (:func:`comprobar_destino_publico`); si no, lanza ``ValueError`` y la entrega queda
    registrada como fallida.
    """
    comprobar_destino_publico(url)
    peticion = urllib.request.Request(url, data=cuerpo, method="POST", headers=cabeceras)
    try:
        with _abridor.open(peticion, timeout=timeout) as respuesta:  # noqa: S310
            return int(respuesta.status)
    except urllib.error.HTTPError as e:
        return int(e.code)


def cuerpo_evento(fila: ComprobanteFila, evento: str) -> dict:
    """Cuerpo JSON del aviso: el evento y un resumen del comprobante."""
    autorizacion = fila.autorizacion or {}
    return {
        "evento": evento,
        "fecha": ahora().isoformat() + "Z",
        "comprobante": {
            "id": fila.id,
            "tipo": fila.tipo,
            "emisor": fila.emisor.ruc,
            "numero": fila.numero,
            "clave_acceso": fila.clave_acceso,
            "estado": fila.estado,
            "numero_autorizacion": autorizacion.get("numero_autorizacion"),
            "fecha_autorizacion": autorizacion.get("fecha_autorizacion"),
            "ultimo_error": fila.ultimo_error,
            "receptor_email": fila.receptor_email,
        },
    }


def _programar_reintento(entrega: EntregaWebhook) -> None:
    if entrega.intentos < MAX_INTENTOS:
        espera = ESPERAS[min(entrega.intentos, len(ESPERAS)) - 1]
        entrega.proximo_intento = ahora() + dt.timedelta(seconds=espera)
    else:
        entrega.proximo_intento = None


def _entregar(
    entrega: EntregaWebhook,
    url: str,
    secreto: str,
    cuerpo: bytes,
    enviar: EnviarHTTP,
) -> None:
    """Un intento de entrega; deja estado, error y, si falló, el próximo intento."""
    cabeceras = {
        "Content-Type": "application/json",
        "User-Agent": "sri-docs-ec",
        "X-SriDocs-Evento": entrega.evento,
        "X-SriDocs-Firma": firmar_cuerpo(secreto, cuerpo),
        "X-SriDocs-Entrega": str(entrega.id),
        "X-SriDocs-Intento": str(entrega.intentos),
    }
    try:
        entrega.estado_http = enviar(url, cuerpo, cabeceras)
        entrega.error = f"HTTP {entrega.estado_http}" if entrega.estado_http >= 400 else ""
    except Exception as e:  # noqa: BLE001 (cualquier fallo de red queda anotado)
        entrega.estado_http = None
        entrega.error = f"{type(e).__name__}: {e}"
    if entrega.error:
        logger.warning("Webhook %s (intento %d) falló: %s", url, entrega.intentos, entrega.error)
        _programar_reintento(entrega)
    else:
        entrega.proximo_intento = None


def notificar(
    sesion: Session,
    fila: ComprobanteFila,
    evento: str,
    enviar: EnviarHTTP | None = None,
    cifrador: Cifrador | None = None,
) -> list[EntregaWebhook]:
    """Envía el evento a los webhooks activos del cliente que lo escuchan y registra cada entrega.

    Las entregas se registran y confirman en la base **antes** de salir a la red, y el
    resultado se guarda después: así ninguna transacción (ni conexión del pool) queda
    abierta durante los POST, que pueden tardar hasta ``timeout`` segundos cada uno.
    """
    enviar = enviar or enviar_http
    cifrador = cifrador or Cifrador(None)
    webhooks = sesion.scalars(
        select(Webhook).where(Webhook.cliente_id == fila.cliente_id, Webhook.activo.is_(True))
    )
    cuerpo = json.dumps(cuerpo_evento(fila, evento), ensure_ascii=False).encode("utf-8")
    pendientes: list[tuple[EntregaWebhook, str, str]] = []
    for wh in webhooks:
        if evento not in wh.conjunto_eventos:
            continue
        entrega = EntregaWebhook(webhook_id=wh.id, comprobante_id=fila.id, evento=evento)
        sesion.add(entrega)
        pendientes.append((entrega, wh.url, wh.secreto))
    if not pendientes:
        return []
    sesion.commit()  # ids asignados; nada queda abierto mientras se habla con el exterior
    for entrega, url, guardado in pendientes:
        try:
            secreto = secreto_en_claro(guardado, cifrador)
        except ErrorCifrado as e:  # sin clave maestra o rotada: se reintentará más tarde
            entrega.error = str(e)
            _programar_reintento(entrega)
            continue
        _entregar(entrega, url, secreto, cuerpo, enviar)
    sesion.commit()
    return [entrega for entrega, _, _ in pendientes]


def reintentar_pendientes(
    sesion: Session,
    cifrador: Cifrador,
    enviar: EnviarHTTP | None = None,
    limite: int = 50,
) -> int:
    """Una pasada del worker sobre las entregas fallidas cuyo ``proximo_intento`` venció."""
    enviar = enviar or enviar_http
    entregas = list(
        sesion.scalars(
            select(EntregaWebhook)
            .where(EntregaWebhook.proximo_intento.is_not(None))
            .where(EntregaWebhook.proximo_intento <= ahora())
            .order_by(EntregaWebhook.proximo_intento)
            .limit(limite)
        )
    )
    if not entregas:
        return 0
    trabajos: list[tuple[EntregaWebhook, str, str, bytes]] = []
    for entrega in entregas:
        webhook = sesion.get(Webhook, entrega.webhook_id)
        fila = sesion.get(ComprobanteFila, entrega.comprobante_id)
        if webhook is None or fila is None or not webhook.activo:
            entrega.proximo_intento = None  # dado de baja: no insistir
            continue
        entrega.intentos += 1
        cuerpo = json.dumps(cuerpo_evento(fila, entrega.evento), ensure_ascii=False)
        trabajos.append((entrega, webhook.url, webhook.secreto, cuerpo.encode("utf-8")))
    sesion.commit()
    for entrega, url, guardado, cuerpo in trabajos:
        try:
            secreto = secreto_en_claro(guardado, cifrador)
        except ErrorCifrado as e:
            entrega.error = str(e)
            _programar_reintento(entrega)
            continue
        _entregar(entrega, url, secreto, cuerpo, enviar)
    sesion.commit()
    return len(entregas)
