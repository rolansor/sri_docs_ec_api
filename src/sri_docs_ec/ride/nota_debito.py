"""RIDE de nota de débito (05): motivos (razón y valor), formas de pago y totales."""

from __future__ import annotations

from sri_docs_ec.modelos import MotivoNotaDebito, NotaDebito

from .base import P8_DER, P8_IZQ, Ride, celda, encabezado_tabla, filas_totales, fmt_monto
from .factura import ETIQUETA_RECEPTOR
from .nota_credito import lineas_doc_modificado


def crear_tabla_motivos(
    motivos: list[MotivoNotaDebito], ancho: float, con_encabezado: bool = True
) -> tuple[list, list[float]]:
    col = ancho / 10.0
    anchos = [col * 7, col * 3]
    data: list = []
    if con_encabezado:
        data.append(encabezado_tabla("Razón de la modificación", "Valor de la modificación"))
    for m in motivos:
        data.append([celda(m.razon, P8_IZQ), celda(fmt_monto(m.valor), P8_DER)])
    return data, anchos


def dibujar_nota_debito(ride: Ride) -> None:
    nd: NotaDebito = ride.comprobante  # type: ignore[assignment]
    ride.encabezado()
    ride.bloque_receptor(
        ETIQUETA_RECEPTOR,
        nd.comprador,
        nd.fecha_emision,
        lineas_extra=lineas_doc_modificado(
            nd.cod_doc_modificado, nd.num_doc_modificado, nd.fecha_emision_doc_sustento
        ),
    )
    ride.tabla_paginada(list(nd.motivos), crear_tabla_motivos)
    filas = filas_totales(nd.impuestos, nd.total_sin_impuestos, nd.valor_total)
    ride.pagos_y_totales(nd.pagos, filas)
    ride.info_adicional()
