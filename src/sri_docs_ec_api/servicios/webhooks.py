"""Webhooks: POST JSON firmado con HMAC-SHA256 al cambiar el estado de un comprobante.

Cabeceras: ``X-SriDocs-Evento``, ``X-SriDocs-Firma`` (``sha256=<hex>`` del cuerpo con el secreto
del webhook), ``X-SriDocs-Entrega`` (id) y ``X-SriDocs-Intento`` (1 en el primer envío). El secreto
se guarda cifrado con la clave maestra (Fernet), como el ``.p12``.

El aviso se **anota** en la misma transacción que el cambio de estado y se **entrega** después, sin
ninguna abierta: no se pierde si el proceso muere, ni deja la base tomada mientras contesta el
servidor del cliente. Quien lo entrega lo reserva antes, así que con varios workers sale una vez.

Solo un 2xx es una entrega. Lo demás, también una redirección (que no se sigue), se reintenta a los
1, 5, 30 y 120 minutos: cinco intentos en total.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import logging
import threading
from collections.abc import Callable, Iterable

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from ..auth import Cifrador, ErrorCifrado
from ..db import Comprobante as ComprobanteFila
from ..db import EntregaWebhook, Webhook, ahora
from .errores import ErrorServicio

logger = logging.getLogger(__name__)

#: Hace el POST de ``(url, cuerpo, cabeceras)`` y devuelve el código HTTP (``redes.enviar_http``).
EnviarHTTP = Callable[[str, bytes, dict[str, str]], int]

MAX_INTENTOS = 5
# Espera tras el 1.º, 2.º, 3.º y 4.º fallo (segundos).
ESPERAS = (60, 300, 1800, 7200)
# Lo que dura la reserva de una entrega: más de lo que puede tardar un POST (segundos).
RESERVA = 120
# Cuántas entregas hace la API a la vez: que unos servidores lentos no la dejen sin hilos para
# contestar. Las que no quepan las hace el worker.
EN_LA_API = threading.BoundedSemaphore(8)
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


def cuerpo_evento(fila: ComprobanteFila, evento: str) -> dict:
    """Cuerpo JSON del aviso: el evento y un resumen del comprobante."""
    autorizacion = fila.datos_autorizacion
    return {
        "evento": evento,
        "fecha": ahora().isoformat() + "Z",
        "comprobante": {
            "id": fila.id,
            "tipo": fila.tipo,
            "emisor": fila.emisor.ruc,
            "ambiente": "produccion" if fila.ambiente == "2" else "pruebas",
            "numero": fila.numero,
            "clave_acceso": fila.clave_acceso,
            "estado": fila.estado,
            "numero_autorizacion": autorizacion.get("numero_autorizacion"),
            "fecha_autorizacion": autorizacion.get("fecha_autorizacion"),
            "ultimo_error": fila.ultimo_error,
            "receptor_email": fila.receptor_email,
        },
    }


def anotar(sesion: Session, fila: ComprobanteFila, evento: str) -> list[int]:
    """Anota el aviso para cada webhook activo del cliente que escucha ``evento``.

    No confirma: va en la misma transacción que el cambio de estado. Devuelve las entregas.
    """
    webhooks = sesion.scalars(
        select(Webhook).where(Webhook.cliente_id == fila.cliente_id, Webhook.activo.is_(True))
    )
    entregas = [
        EntregaWebhook(
            webhook_id=w.id, comprobante_id=fila.id, evento=evento, proximo_intento=ahora()
        )
        for w in webhooks
        if evento in w.conjunto_eventos
    ]
    sesion.add_all(entregas)
    sesion.flush()
    return [e.id for e in entregas]


def entregar(
    sesiones: sessionmaker[Session], ids: Iterable[int], cifrador: Cifrador, enviar: EnviarHTTP
) -> None:
    """Entrega lo recién anotado. La API la llama después de responder, con una sesión aparte."""
    if not EN_LA_API.acquire(blocking=False):
        return
    try:
        with sesiones() as sesion:
            for entrega_id in ids:
                entrega = sesion.get(EntregaWebhook, entrega_id)
                if entrega is not None:
                    _entregar(sesion, entrega, cifrador, enviar)
    except Exception:  # noqa: BLE001 (lo que quede lo entrega el worker)
        logger.exception("No se pudieron entregar los avisos")
    finally:
        EN_LA_API.release()


def entregar_pendientes(
    sesion: Session, cifrador: Cifrador, enviar: EnviarHTTP, limite: int = 50
) -> int:
    """Una pasada del worker sobre las entregas a las que ya les toca. Devuelve cuántas intentó.

    Si un servidor falla, sus demás avisos esperan a la pasada siguiente: uno que no contesta no
    retrasa los de los otros.
    """
    caidos: set[int] = set()
    for hechas in range(limite):
        entrega = sesion.scalar(
            select(EntregaWebhook)
            .where(
                EntregaWebhook.proximo_intento <= ahora(), EntregaWebhook.webhook_id.not_in(caidos)
            )
            .order_by(EntregaWebhook.proximo_intento, EntregaWebhook.id)
            .limit(1)
        )
        if entrega is None:
            return hechas
        if not _entregar(sesion, entrega, cifrador, enviar):
            caidos.add(entrega.webhook_id)
    return limite


def _reservar(sesion: Session, entrega: EntregaWebhook) -> bool:
    """Cuenta el intento y aplaza la entrega, si nadie lo hizo antes: así la toma uno solo."""
    momento = ahora()
    tomada = sesion.execute(
        update(EntregaWebhook)
        .where(EntregaWebhook.id == entrega.id, EntregaWebhook.proximo_intento <= momento)
        .values(
            intentos=EntregaWebhook.intentos + 1,
            proximo_intento=momento + dt.timedelta(seconds=RESERVA),
        )
        .execution_options(synchronize_session=False)
    )
    sesion.commit()
    sesion.refresh(entrega)
    return tomada.rowcount == 1


def _entregar(
    sesion: Session, entrega: EntregaWebhook, cifrador: Cifrador, enviar: EnviarHTTP
) -> bool:
    """Un intento de entrega. ``False`` si el servidor del cliente no lo aceptó."""
    if not _reservar(sesion, entrega):
        return True  # la tiene otro, o ya salió
    webhook = sesion.get(Webhook, entrega.webhook_id, populate_existing=True)
    fila = sesion.get(ComprobanteFila, entrega.comprobante_id, populate_existing=True)
    if webhook is None or fila is None or not webhook.activo:
        entrega.proximo_intento = None  # dado de baja: no insistir
        entrega.error = "El webhook se dio de baja antes de entregarlo."
        sesion.commit()
        return True
    cuerpo = json.dumps(cuerpo_evento(fila, entrega.evento), ensure_ascii=False).encode("utf-8")
    sesion.commit()  # suelta la conexión: el servidor del cliente puede tardar
    try:
        secreto = secreto_en_claro(webhook.secreto, cifrador)
        cabeceras = {
            "Content-Type": "application/json",
            "User-Agent": "sri-docs-ec",
            "X-SriDocs-Evento": entrega.evento,
            "X-SriDocs-Firma": firmar_cuerpo(secreto, cuerpo),
            "X-SriDocs-Entrega": str(entrega.id),
            "X-SriDocs-Intento": str(entrega.intentos),
        }
        entrega.estado_http = enviar(webhook.url, cuerpo, cabeceras)
        entrega.error = "" if 200 <= entrega.estado_http < 300 else f"HTTP {entrega.estado_http}"
    except Exception as e:  # noqa: BLE001 (cualquier fallo queda anotado y se reintenta)
        entrega.estado_http = None
        entrega.error = f"{type(e).__name__}: {e}"
    entrega.proximo_intento = None
    if entrega.error and entrega.intentos < MAX_INTENTOS:
        espera = ESPERAS[min(entrega.intentos, len(ESPERAS)) - 1]
        entrega.proximo_intento = ahora() + dt.timedelta(seconds=espera)
    sesion.commit()
    if entrega.error:
        logger.warning(
            "El webhook %s no aceptó la entrega %s (intento %d): %s",
            webhook.id, entrega.id, entrega.intentos, entrega.error,
        )  # fmt: skip
    return not entrega.error
