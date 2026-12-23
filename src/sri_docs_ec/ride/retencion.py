"""RIDE de comprobante de retención (07): una fila por retención de cada documento sustento."""

from __future__ import annotations

from sri_docs_ec.modelos import DetalleRetencion, DocSustento, Retencion

from .base import (
    P8_CEN,
    P8_DER,
    P8_IZQ,
    Ride,
    celda,
    encabezado_tabla,
    fmt_fecha,
    fmt_monto,
    fmt_numero_15,
    fmt_porcentaje,
)
from .factura import ETIQUETA_RECEPTOR
from .nota_credito import nombre_documento

Fila = tuple[DocSustento, DetalleRetencion, str]


def crear_tabla_retenciones(
    filas: list[Fila], ancho: float, con_encabezado: bool = True
) -> tuple[list, list[float]]:
    col = ancho / 13.0
    anchos = [
        col * 1.8, col * 2, col * 1.4, col * 1.2, col * 1.5, col * 1.2, col * 1.2, col * 1.2, col * 1.5,
    ]  # fmt: skip
    data: list = []
    if con_encabezado:
        data.append(
            encabezado_tabla(
                "Comprobante",
                "Número",
                "Fecha emisión",
                "Ejercicio fiscal",
                "Base imponible",
                "Impuesto",
                "Código",
                "% Retención",
                "Valor retenido",
            )
        )
    for doc, ret, periodo in filas:
        data.append(
            [
                celda(nombre_documento(doc.cod_doc_sustento), P8_IZQ),
                celda(fmt_numero_15(doc.num_doc_sustento), P8_CEN),
                celda(fmt_fecha(doc.fecha_emision_doc_sustento), P8_CEN),
                celda(periodo, P8_CEN),
                celda(fmt_monto(ret.base_imponible), P8_DER),
                celda(ret.impuesto.nombre, P8_CEN),
                celda(ret.codigo_retencion, P8_CEN),
                celda(fmt_porcentaje(ret.porcentaje), P8_DER),
                celda(fmt_monto(ret.valor_retenido), P8_DER),
            ]
        )
    return data, anchos


def dibujar_retencion(ride: Ride) -> None:
    r: Retencion = ride.comprobante  # type: ignore[assignment]
    ride.encabezado()
    ride.bloque_receptor(
        ETIQUETA_RECEPTOR, r.sujeto, r.fecha_emision, f"PERÍODO FISCAL: {r.periodo_fiscal}"
    )
    filas: list[Fila] = [
        (doc, ret, r.periodo_fiscal or "") for doc in r.docs_sustento for ret in doc.retenciones
    ]
    ride.tabla_paginada(filas, crear_tabla_retenciones)
    ride.pagos_y_totales([], [("TOTAL RETENIDO", r.total_retenido)])
    ride.info_adicional(ancho_completo=True)
