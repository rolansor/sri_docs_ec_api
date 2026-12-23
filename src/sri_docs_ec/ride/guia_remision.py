"""RIDE de guía de remisión (06): transporte, un bloque por destinatario con sus bienes, info adicional."""

from __future__ import annotations

from sri_docs_ec.modelos import DetalleGuia, GuiaRemision

from .base import (
    P8_CEN,
    P8_DER,
    P8_IZQ,
    Paragraph,
    Ride,
    celda,
    descripcion_con_adicionales,
    encabezado_tabla,
    fmt_cantidad,
    fmt_fecha,
)
from .nota_credito import nombre_documento


def crear_tabla_bienes(
    detalles: list[DetalleGuia], ancho: float, con_encabezado: bool = True
) -> tuple[list, list[float]]:
    col = ancho / 10.0
    anchos = [col * 2, col * 2, col * 4.5, col * 1.5]
    data: list = []
    if con_encabezado:
        data.append(encabezado_tabla("Cod. Principal", "Cod. Auxiliar", "Descripción", "Cantidad"))
    for d in detalles:
        data.append(
            [
                celda(d.codigo_principal, P8_CEN),
                celda(d.codigo_auxiliar, P8_CEN),
                Paragraph(
                    descripcion_con_adicionales(d.descripcion, d.detalles_adicionales), P8_IZQ
                ),
                celda(fmt_cantidad(d.cantidad), P8_DER),
            ]
        )
    return data, anchos


def dibujar_guia_remision(ride: Ride) -> None:
    g: GuiaRemision = ride.comprobante  # type: ignore[assignment]
    ride.encabezado()
    t = g.transportista
    ride.bloque(
        [
            (f"TRANSPORTISTA: {t.razon_social}", f"IDENTIFICACIÓN: {t.identificacion}"),
            (f"PLACA: {g.placa}", f"FECHA INICIO TRANSPORTE: {fmt_fecha(g.fecha_ini_transporte)}"),
            (f"PUNTO DE PARTIDA: {g.dir_partida}", f"FECHA FIN TRANSPORTE: {fmt_fecha(g.fecha_fin_transporte)}"),
            (f"FECHA DE EMISIÓN: {fmt_fecha(g.fecha_emision)}", None),
        ]
    )  # fmt: skip
    for dest in g.destinatarios:
        lineas: list[tuple[str, str | None] | None] = [
            (f"DESTINATARIO: {dest.razon_social}", f"IDENTIFICACIÓN: {dest.identificacion}"),
            (f"DIRECCIÓN: {dest.direccion}", None),
            (f"MOTIVO TRASLADO: {dest.motivo_traslado}", None),
        ]
        if dest.num_doc_sustento:
            nombre = nombre_documento(dest.cod_doc_sustento or "01")
            fecha = fmt_fecha(dest.fecha_emision_doc_sustento)
            lineas.append(
                (
                    f"DOC. SUSTENTO: {nombre} {dest.num_doc_sustento}",
                    f"FECHA: {fecha}" if fecha else None,
                )
            )
        if dest.ruta:
            lineas.append((f"RUTA: {dest.ruta}", None))
        if dest.doc_aduanero_unico or dest.cod_estab_destino:
            lineas.append(
                (
                    f"DOC. ADUANERO ÚNICO: {dest.doc_aduanero_unico or '-'}",
                    f"COD. ESTAB. DESTINO: {dest.cod_estab_destino}"
                    if dest.cod_estab_destino
                    else None,
                )
            )
        ride.bloque(lineas)
        ride.tabla_paginada(list(dest.detalles), crear_tabla_bienes)
    ride.info_adicional(ancho_completo=True)
