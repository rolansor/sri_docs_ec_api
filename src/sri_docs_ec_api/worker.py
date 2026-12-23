"""Worker de pendientes: reintenta envíos (SRI caído) y consulta autorizaciones EN PROCESO.

Corre como proceso aparte (``sri-docs-ec worker``) contra la misma base de
datos que la API. Cada pasada toma los comprobantes FIRMADO/ENVIADO cuyo
``proximo_intento`` ya venció, los avanza con el mismo ``Pipeline`` y entrega los avisos
pendientes. Puede haber varios workers: cada comprobante y cada aviso los toma uno solo.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from functools import partial

from .auth import Cifrador
from .config import Config
from .db import crear_engine, fabrica_sesiones, preparar_bd
from .redes import enviar_http
from .servicios import webhooks as svc_webhooks
from .servicios.emision import Emision

logger = logging.getLogger(__name__)


def una_pasada(
    config: Config, sesiones, cifrador: Cifrador, enviar_webhook: svc_webhooks.EnviarHTTP
) -> int:
    """Comprobantes pendientes primero; después, los avisos: los suyos y los que quedaron.

    Devuelve cuántos comprobantes tocó (los avisos se registran en el log).
    """
    with sesiones() as sesion:
        n = Emision(sesion, config, cifrador).procesar_pendientes()
        if avisos := svc_webhooks.entregar_pendientes(sesion, cifrador, enviar_webhook):
            logger.info("Entregas de webhook intentadas: %d", avisos)
        return n


def ejecutar(
    config: Config | None = None,
    una_vez: bool = False,
    dormir: Callable[[float], None] = time.sleep,
    enviar_webhook: svc_webhooks.EnviarHTTP | None = None,
) -> int:
    config = (config or Config.desde_entorno()).preparar()
    enviar_webhook = enviar_webhook or partial(enviar_http, permitidos=config.destinos_internos)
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
