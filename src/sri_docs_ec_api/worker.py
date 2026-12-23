"""Worker de pendientes: reintenta envíos (SRI caído) y consulta autorizaciones EN PROCESO.

Corre como proceso aparte (``sri-docs-ec worker``) contra la misma base de
datos que la API. Cada pasada toma los comprobantes FIRMADO/ENVIADO cuyo
``proximo_intento`` ya venció y los avanza con el mismo ``Pipeline``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from .auth import Cifrador
from .config import Config
from .db import crear_engine, fabrica_sesiones, preparar_bd
from .servicios import webhooks as svc_webhooks
from .servicios.emision import Emision

logger = logging.getLogger(__name__)


def una_pasada(
    config: Config, sesiones, cifrador: Cifrador, enviar_webhook: Callable[..., int] | None = None
) -> int:
    """Comprobantes pendientes primero; después, entregas de webhook que fallaron.

    Devuelve cuántos comprobantes tocó (las entregas reintentadas se registran en el log).
    """
    with sesiones() as sesion:
        n = Emision(sesion, config, cifrador, enviar_webhook).procesar_pendientes()
        reenviadas = svc_webhooks.reintentar_pendientes(sesion, cifrador, enviar_webhook)
        if reenviadas:
            logger.info("Reintentadas %d entregas de webhook", reenviadas)
        return n


def ejecutar(
    config: Config | None = None,
    una_vez: bool = False,
    dormir: Callable[[float], None] = time.sleep,
    enviar_webhook: Callable[..., int] | None = None,
) -> int:
    config = (config or Config.desde_entorno()).preparar()
    engine = crear_engine(config.database_url)
    preparar_bd(engine)
    sesiones = fabrica_sesiones(engine)
    cifrador = Cifrador(config.master_key)
    logger.info("Worker iniciado (cada %.0f s)", config.worker_intervalo)
    total = 0
    while True:
        try:
            n = una_pasada(config, sesiones, cifrador, enviar_webhook)
            total += n
            if n:
                logger.info("Procesados %d comprobantes pendientes", n)
        except Exception:  # noqa: BLE001 (el worker no debe morir por un error aislado)
            logger.exception("Error en la pasada del worker")
        if una_vez:
            return total
        dormir(config.worker_intervalo)
