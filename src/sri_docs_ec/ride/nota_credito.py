"""RIDE de nota de crédito (04): cliente + comprobante modificado, ítems, info adicional y totales."""

from __future__ import annotations

from decimal import Decimal

from sri_docs_ec.catalogos.sustentos import DOCUMENTOS_SUSTENTO
from sri_docs_ec.modelos import NotaCredito

from .base import Ride, filas_totales, fmt_fecha
from .factura import ETIQUETA_RECEPTOR, crear_tabla_detalles


def nombre_documento(codigo: str) -> str:
    return DOCUMENTOS_SUSTENTO.get(codigo, f"COMPROBANTE {codigo}").upper()


def lineas_doc_modificado(
    cod_doc: str, num_doc: str, fecha, motivo: str | None = None
) -> list[tuple[str, str | None] | None]:
    """Separador + comprobante que se modifica (+ razón, en la nota de crédito)."""
    lineas: list[tuple[str, str | None] | None] = [
        None,
        (f"COMPROBANTE QUE SE MODIFICA: {nombre_documento(cod_doc)} {num_doc}", None),
        (f"FECHA DE EMISIÓN (COMPROBANTE A MODIFICAR): {fmt_fecha(fecha)}", None),
    ]
    if motivo:
        lineas.append((f"RAZÓN DE MODIFICACIÓN: {motivo}", None))
    return lineas


def dibujar_nota_credito(ride: Ride) -> None:
    nc: NotaCredito = ride.comprobante  # type: ignore[assignment]
    ride.encabezado()
    ride.bloque_receptor(
        ETIQUETA_RECEPTOR,
        nc.comprador,
        nc.fecha_emision,
        lineas_extra=lineas_doc_modificado(
            nc.cod_doc_modificado, nc.num_doc_modificado, nc.fecha_emision_doc_sustento, nc.motivo
        ),
    )
    ride.tabla_paginada(list(nc.detalles), crear_tabla_detalles)
    descuento = sum((d.descuento for d in nc.detalles), Decimal(0))
    filas = filas_totales(
        nc.total_con_impuestos or [],
        nc.total_sin_impuestos,
        nc.valor_modificacion,
        descuento=descuento if descuento else None,
        etiqueta_total="VALOR TOTAL",
    )
    ride.info_adicional_y_totales(filas)
