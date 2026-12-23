"""RIDE de liquidación de compra (03): igual que la factura, con el proveedor como contraparte."""

from __future__ import annotations

from sri_docs_ec.modelos import LiquidacionCompra

from .base import Ride, filas_totales
from .factura import ETIQUETA_RECEPTOR, crear_tabla_detalles


def dibujar_liquidacion(ride: Ride) -> None:
    lq: LiquidacionCompra = ride.comprobante  # type: ignore[assignment]
    ride.encabezado()
    ride.bloque_receptor(ETIQUETA_RECEPTOR, lq.proveedor, lq.fecha_emision)
    ride.tabla_paginada(list(lq.detalles), crear_tabla_detalles)
    filas = filas_totales(
        lq.total_con_impuestos or [],
        lq.total_sin_impuestos,
        lq.importe_total,
        descuento=lq.total_descuento,
    )
    ride.pagos_y_totales(lq.pagos, filas)
    ride.info_adicional()
