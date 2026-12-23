"""Estados del ciclo de vida de un comprobante y respuestas del SRI.

Flujo normal::

    BORRADOR -> GENERADO -> FIRMADO -> ENVIADO -> AUTORIZADO
                               |         |
                               |         +-> DEVUELTO       (rechazado en recepción)
                               |         +-> NO_AUTORIZADO  (rechazado en autorización)
                               +-> DEVUELTO (la recepción rechazó el primer envío)

Un DEVUELTO con clave se puede consultar: si el SRI en realidad lo tenía (error 43),
pasa a AUTORIZADO o NO_AUTORIZADO. ``ANULADO`` es terminal y local: el SRI no anula
por web service; una factura se revierte con nota de crédito.

El ``Pipeline`` respeta esta tabla: ``Proceso._ir_a`` lanza :class:`TransicionInvalida`
ante un salto que no esté aquí.
"""

from __future__ import annotations

from enum import StrEnum


class Estado(StrEnum):
    BORRADOR = "BORRADOR"
    GENERADO = "GENERADO"
    FIRMADO = "FIRMADO"
    ENVIADO = "ENVIADO"
    AUTORIZADO = "AUTORIZADO"
    DEVUELTO = "DEVUELTO"
    NO_AUTORIZADO = "NO_AUTORIZADO"
    ANULADO = "ANULADO"

    @property
    def es_final(self) -> bool:
        return self in ESTADOS_FINALES

    @property
    def es_editable(self) -> bool:
        return self in ESTADOS_EDITABLES

    @property
    def es_reprocesable(self) -> bool:
        return self in ESTADOS_REPROCESABLES

    def puede_pasar_a(self, destino: Estado) -> bool:
        return destino in TRANSICIONES_PERMITIDAS[self]


TRANSICIONES_PERMITIDAS: dict[Estado, frozenset[Estado]] = {
    Estado.BORRADOR: frozenset({Estado.GENERADO, Estado.ANULADO}),
    Estado.GENERADO: frozenset({Estado.FIRMADO, Estado.BORRADOR, Estado.ANULADO}),
    Estado.FIRMADO: frozenset({Estado.ENVIADO, Estado.DEVUELTO, Estado.BORRADOR, Estado.ANULADO}),
    Estado.ENVIADO: frozenset({Estado.AUTORIZADO, Estado.DEVUELTO, Estado.NO_AUTORIZADO}),
    Estado.AUTORIZADO: frozenset({Estado.ANULADO}),
    Estado.DEVUELTO: frozenset(
        {Estado.BORRADOR, Estado.ANULADO, Estado.AUTORIZADO, Estado.NO_AUTORIZADO}
    ),
    Estado.NO_AUTORIZADO: frozenset({Estado.BORRADOR, Estado.ANULADO}),
    Estado.ANULADO: frozenset(),
}

ESTADOS_FINALES = frozenset({Estado.AUTORIZADO, Estado.ANULADO})
ESTADOS_EDITABLES = frozenset({Estado.BORRADOR, Estado.DEVUELTO, Estado.NO_AUTORIZADO})
# Estados que la cola de pendientes vuelve a procesar.
ESTADOS_REPROCESABLES = frozenset({Estado.GENERADO, Estado.FIRMADO, Estado.ENVIADO})


class EstadoRecepcion(StrEnum):
    """Respuesta del web service de recepción (``validarComprobante``)."""

    RECIBIDA = "RECIBIDA"
    DEVUELTA = "DEVUELTA"


class EstadoAutorizacion(StrEnum):
    """Respuesta del web service de autorización (``autorizacionComprobante``)."""

    AUTORIZADO = "AUTORIZADO"
    NO_AUTORIZADO = "NO AUTORIZADO"
    EN_PROCESO = "EN PROCESO"
    RECHAZADA = "RECHAZADA"


class TransicionInvalida(Exception):
    def __init__(self, origen: Estado, destino: Estado):
        super().__init__(f"No se puede pasar de {origen} a {destino}")
        self.origen = origen
        self.destino = destino
