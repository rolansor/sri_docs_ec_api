"""RIDE de factura (01): cliente, ítems paginados, formas de pago + totales e info adicional."""

from __future__ import annotations

from sri_docs_ec.modelos import DetalleBase, Factura

from .base import (
    P8_CEN,
    P8_DER,
    P8_IZQ,
    Paragraph,
    Ride,
    celda,
    descripcion_con_adicionales,
    encabezado_tabla,
    filas_totales,
    fmt_cantidad,
    fmt_monto,
    fmt_precio,
)

ETIQUETA_RECEPTOR = "RAZÓN SOCIAL / NOMBRES Y APELLIDOS"


def crear_tabla_detalles(
    detalles: list[DetalleBase], ancho: float, con_encabezado: bool = True
) -> tuple[list, list[float]]:
    """Tabla de ítems de factura, liquidación y nota de crédito."""
    col = ancho / 24.0
    anchos = [col * 2.6, col * 2.6, col * 9.4, col * 1.8, col * 2.8, col * 2, col * 2.8]
    data: list = []
    if con_encabezado:
        data.append(
            encabezado_tabla(
                "Cod. Principal",
                "Cod. Auxiliar",
                "Descripción",
                "Cant.",
                "Precio Unit.",
                "Dscto.",
                "Precio Total",
            )
        )
    for d in detalles:
        data.append(
            [
                celda(d.codigo_principal, P8_CEN),
                celda(d.codigo_auxiliar, P8_CEN),
                Paragraph(
                    descripcion_con_adicionales(d.descripcion, d.detalles_adicionales), P8_IZQ
                ),
                celda(fmt_cantidad(d.cantidad), P8_DER),
                celda(fmt_precio(d.precio_unitario), P8_DER),
                celda(fmt_monto(d.descuento), P8_DER),
                celda(fmt_monto(d.precio_total_sin_impuesto), P8_DER),
            ]
        )
    return data, anchos


def _lineas_comercio_exterior(f: Factura) -> list[tuple[str, str | None] | None]:
    ce = f.comercio_exterior
    if ce is None:
        return []
    lineas: list[tuple[str, str | None] | None] = [None]
    incoterm = " ".join(p for p in (ce.inco_term_factura, ce.lugar_inco_term) if p)
    lineas.append(
        (f"EXPORTACIÓN - INCOTERM: {incoterm or '-'}", f"PAÍS DESTINO: {ce.pais_destino or '-'}")
    )
    if ce.puerto_embarque or ce.puerto_destino:
        lineas.append(
            (
                f"PUERTO DE EMBARQUE: {ce.puerto_embarque or '-'}",
                f"PUERTO DE DESTINO: {ce.puerto_destino or '-'}",
            )
        )
    return lineas


def dibujar_factura(ride: Ride) -> None:
    f: Factura = ride.comprobante  # type: ignore[assignment]
    ride.encabezado()

    extra = f"GUÍA DE REMISIÓN: {f.guia_remision}" if f.guia_remision else None
    lineas_extra: list[tuple[str, str | None] | None] = []
    if f.placa:
        lineas_extra.append((f"PLACA: {f.placa}", None))
    lineas_extra.extend(_lineas_comercio_exterior(f))
    ride.bloque_receptor(ETIQUETA_RECEPTOR, f.comprador, f.fecha_emision, extra, lineas_extra)

    ride.tabla_paginada(list(f.detalles), crear_tabla_detalles)

    extras: list[tuple[str, object]] = []
    if f.total_subsidio:
        extras.append(("AHORRO POR SUBSIDIO", f.total_subsidio))
    if f.valor_ret_iva:
        extras.append(("RETENCIÓN IVA", f.valor_ret_iva))
    if f.valor_ret_renta:
        extras.append(("RETENCIÓN RENTA", f.valor_ret_renta))
    for r in f.retenciones:
        extras.append((f"RETENCIÓN ISD {fmt_cantidad(r.tarifa)}%", r.valor))
    gastos: list[tuple[str, object]] = []
    if ce := f.comercio_exterior:
        gastos = [
            ("FLETE INTERNACIONAL", ce.flete_internacional),
            ("SEGURO INTERNACIONAL", ce.seguro_internacional),
            ("GASTOS ADUANEROS", ce.gastos_aduaneros),
            ("GASTOS TRANSPORTE OTROS", ce.gastos_transporte_otros),
        ]
    filas = filas_totales(
        f.total_con_impuestos or [],
        f.total_sin_impuestos,
        f.importe_total,
        descuento=f.total_descuento,
        propina=f.propina,
        extras=extras,
        gastos=gastos,
    )
    ride.pagos_y_totales(f.pagos, filas)
    ride.info_adicional()
