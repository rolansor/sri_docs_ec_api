"""Sustentos tributarios y documentos sustento (tablas 4 y 5 del ATS) usados en la retención 2.0.0."""

from __future__ import annotations

from enum import StrEnum

# Tabla 5 del ATS: ``codSustento`` del docSustento de la retención.
SUSTENTOS_TRIBUTARIOS: dict[str, str] = {
    # Caducó el 28/02/2015: se queda para nombrarlo al leer, pero ningún documento lo admite.
    "00": "Casos especiales cuyo sustento no aplica a las opciones anteriores",
    "01": "Crédito tributario para declaración de IVA (servicios y bienes distintos de inventarios y activos fijos)",
    "02": "Costo o gasto para declaración de IR (servicios y bienes distintos de inventarios y activos fijos)",
    "03": "Activo fijo - crédito tributario para declaración de IVA",
    "04": "Activo fijo - costo o gasto para declaración de IR",
    "05": "Liquidación de gastos de viaje, hospedaje y alimentación (a nombre de empleados y no de la empresa)",
    "06": "Inventario - crédito tributario para declaración de IVA",
    "07": "Inventario - costo o gasto para declaración de IR",
    "08": "Valor pagado para solicitar reembolso de gasto (intermediario)",
    "09": "Reembolso por siniestros",
    "10": "Distribución de dividendos, beneficios o utilidades",
    "11": "Convenios de débito o recaudación para IFI's",
    "12": "Impuestos y retenciones presuntivos",
    "13": "Valores reconocidos por entidades del sector público a favor de sujetos pasivos",
    "14": "Valores facturados por socios a operadoras de transporte (que no constituyen gasto de dicha operadora)",
    "15": "Pagos efectuados por consumos propios y de terceros de servicios digitales",
}

SUSTENTO_DEFECTO = "01"

# Tabla 4 del ATS: ``codDocSustento`` (comprobantes de compra que pueden sustentar una retención).
DOCUMENTOS_SUSTENTO: dict[str, str] = {
    "01": "Factura",
    "02": "Nota o boleta de venta",
    "03": "Liquidación de compra de bienes o prestación de servicios",
    "04": "Nota de crédito",
    "05": "Nota de débito",
    "09": "Tiquetes o vales emitidos por máquinas registradoras",
    "11": "Pasajes expedidos por empresas de aviación",
    "12": "Documentos emitidos por instituciones financieras",
    "15": "Comprobante de venta emitido en el exterior",
    "19": "Comprobantes de pago de cuotas o aportes",
    "20": "Documentos por servicios administrativos emitidos por instituciones del Estado",
    "21": "Carta de porte aéreo",
    "41": "Comprobante de venta emitido por reembolso",
    "42": "Documento retención presuntiva y retención emitida por propio vendedor o por intermediario",
    "43": "Liquidación para explotación y exploración de hidrocarburos",
    "45": "Liquidación por reclamos de aseguradoras",
    "47": "Nota de crédito por reembolso emitida por intermediario",
    "48": "Nota de débito por reembolso emitida por intermediario",
    "294": "Liquidación de compra de bienes muebles usados",
    "344": "Liquidación de compra de vehículos usados",
    "364": "Acta entrega-recepción PET",
    # Se queda el 375 (Rolando, 2026-12-06). El programa del ATS (DIMM 1.19.0) la trae con
    # el 374: docs/suite/decisiones.md.
    "375": "Liquidación de compra RISE de bienes o prestación de servicios",
}

# Otros tipos de comprobante del catálogo del ATS (tabla ADM_TIPOS_DOCUMENTOS del aplicativo
# DIMM, plugin ATS 1.19.0; docs/suite/fuentes.md) que llegan como ``codDocSustento`` en
# retenciones reales: los bancos los usan en las retenciones por cobros con tarjeta. Solo sirven
# para nombrarlos; la validación de la librería sigue con ``DOCUMENTOS_SUSTENTO``.
OTROS_DOCUMENTOS_ATS: dict[str, str] = {
    "22": "RECAP (resumen de cobros con tarjeta)",
    "23": "Nota de crédito de tarjeta de crédito",
    "24": "Nota de débito de tarjeta de crédito",
}

# Tabla 4, columna "sustento tributario": qué sustentos admite cada documento.
SUSTENTOS_POR_DOCUMENTO: dict[str, tuple[str, ...]] = {
    "01": ("01", "02", "03", "04", "05", "06", "07", "08", "09", "14", "15"),
    "02": ("02", "04", "05", "07", "08", "14", "15"),
    "03": ("01", "02", "03", "04", "05", "06", "07", "08", "14", "15"),
    "04": ("01", "02", "03", "04", "05", "06", "07", "08", "09", "14", "15"),
    "05": ("01", "02", "03", "04", "05", "06", "07", "08", "09", "14", "15"),
    "09": ("02",),
    "11": ("01", "02", "05"),
    "12": ("01", "02", "11", "15"),
    "15": ("02", "04", "05", "07", "15"),
    "19": ("02", "10", "13"),
    "20": ("02",),
    "21": ("01", "02", "08"),
    "41": ("01", "02", "03", "04", "05", "06", "07"),
    "42": ("12",),
    "43": ("01", "02", "06", "07"),
    "45": ("09",),
    "47": ("01", "02", "03", "04", "06", "07"),
    "48": ("01", "02", "03", "04", "06", "07"),
    "294": ("01", "02", "03", "04", "05", "06", "07", "08"),
    "344": ("01", "02", "03", "04", "05", "06", "07", "08"),
    "364": ("02", "07"),
    "375": ("01", "02", "03", "04", "05", "06", "07", "08"),
}


class PagoLocalExterior(StrEnum):
    """``pagoLocExt`` del docSustento: 01 residente, 02 no residente."""

    LOCAL = "01"
    EXTERIOR = "02"


# Tabla 19 del ATS: ``tipoRegi`` del pago al exterior.
TIPOS_REGIMEN_FISCAL_EXTERIOR: dict[str, str] = {
    "01": "Régimen general",
    "02": "Paraíso fiscal",
    "03": "Régimen fiscal preferente o jurisdicción de menor imposición",
}


def sustento_valido_para(cod_doc_sustento: str, cod_sustento: str) -> bool:
    """True si la tabla 4 admite ese ``codSustento`` para ese ``codDocSustento``."""
    return cod_sustento in SUSTENTOS_POR_DOCUMENTO.get(cod_doc_sustento, ())
