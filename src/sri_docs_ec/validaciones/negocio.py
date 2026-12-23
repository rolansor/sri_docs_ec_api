"""Reglas de negocio de la ficha SRI que no están en el XSD.

Funciones puras sobre valores primitivos; los modelos las invocan. Las ``validar_*``
devuelven ``None`` si la regla se cumple o un texto con el motivo si no; el resto son
ayudantes de redondeo, comparación y formato que usan esas reglas.
"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Context, Decimal

from sri_docs_ec.catalogos.identificacion import (
    IDENTIFICACION_CONSUMIDOR_FINAL,
    MONTO_MAXIMO_CONSUMIDOR_FINAL,
    TipoIdentificacion,
)

TOLERANCIA = Decimal("0.01")
PORCENTAJE_MAXIMO_PROPINA = Decimal("10")
MAX_CAMPOS_ADICIONALES = 15
MAX_DETALLES_ADICIONALES = 3
# Dos números de 18 dígitos, el máximo del XSD, dan un producto de 36: no cabe en los 28 que
# Decimal trae por defecto y redondearlo lanzaría InvalidOperation.
_PRECISION = Context(prec=50)


def redondear(valor: Decimal | int | str, decimales: int = 2) -> Decimal:
    """Redondeo comercial (ROUND_HALF_UP), el que aplica el SRI."""
    cuanto = Decimal(1).scaleb(-decimales)
    return Decimal(str(valor)).quantize(cuanto, rounding=ROUND_HALF_UP, context=_PRECISION)


def iguales(a: Decimal, b: Decimal, tolerancia: Decimal = TOLERANCIA) -> bool:
    return (Decimal(a) - Decimal(b)).copy_abs() <= tolerancia


def validar_consumidor_final(
    tipo_identificacion: TipoIdentificacion, identificacion: str, importe_total: Decimal
) -> str | None:
    """Factura a consumidor final: tipo 07 solo con 9999999999999 y total hasta USD 50."""
    es_cf = tipo_identificacion is TipoIdentificacion.CONSUMIDOR_FINAL
    if es_cf != (identificacion == IDENTIFICACION_CONSUMIDOR_FINAL):
        return "El tipo 07 (consumidor final) y la identificación 9999999999999 van siempre juntos"
    if es_cf and importe_total > MONTO_MAXIMO_CONSUMIDOR_FINAL:
        return (
            f"Una factura a consumidor final no puede superar USD {MONTO_MAXIMO_CONSUMIDOR_FINAL} "
            f"(total {importe_total}); identifique al comprador"
        )
    return None


def validar_no_consumidor_final(
    tipo_identificacion: TipoIdentificacion, identificacion: str
) -> str | None:
    """Notas de crédito, notas de débito, liquidaciones y retenciones nunca van a consumidor final."""
    if (
        tipo_identificacion is TipoIdentificacion.CONSUMIDOR_FINAL
        or identificacion == IDENTIFICACION_CONSUMIDOR_FINAL
    ):
        return "Este comprobante no puede emitirse a consumidor final"
    return None


def validar_propina(propina: Decimal, subtotal: Decimal) -> str | None:
    """Tabla 21: la propina no supera el 10% del subtotal sin impuestos."""
    if propina <= 0:
        return None
    tope = redondear(subtotal * PORCENTAJE_MAXIMO_PROPINA / 100)
    if propina > tope:
        return f"La propina ({propina}) supera el {PORCENTAJE_MAXIMO_PROPINA}% del subtotal (tope {tope})"
    return None


def validar_fechas_transporte(
    fecha_emision: dt.date | None, fecha_inicio: dt.date, fecha_fin: dt.date
) -> str | None:
    """Guía de remisión: el transporte no empieza antes de emitir ni termina antes de empezar (error 82)."""
    if fecha_emision and fecha_inicio < fecha_emision:
        return f"El inicio del transporte ({fecha_inicio:%d/%m/%Y}) es anterior a la emisión ({fecha_emision:%d/%m/%Y})"
    if fecha_fin < fecha_inicio:
        return f"El fin del transporte ({fecha_fin:%d/%m/%Y}) es anterior a su inicio ({fecha_inicio:%d/%m/%Y})"
    return None


def validar_valor_retenido(base: Decimal, porcentaje: Decimal, valor: Decimal) -> str | None:
    """valorRetenido = baseImponible × porcentaje / 100 (tolerancia 0.01)."""
    esperado = redondear(base * porcentaje / 100)
    if not iguales(valor, esperado):
        return f"valorRetenido {valor} no corresponde a {base} × {porcentaje}% = {esperado}"
    return None


def validar_pagos_cuadran(total_pagos: Decimal, importe_total: Decimal) -> str | None:
    if not iguales(total_pagos, importe_total):
        return (
            f"Las formas de pago ({total_pagos}) no cuadran con el importe total ({importe_total})"
        )
    return None


def validar_periodo_fiscal(periodo: str) -> str | None:
    """``mm/aaaa``."""
    partes = (periodo or "").split("/")
    if len(partes) != 2 or not all(p.isdigit() for p in partes):
        return "El periodo fiscal debe tener el formato mm/aaaa"
    mes, anio = int(partes[0]), int(partes[1])
    if not 1 <= mes <= 12 or not 2000 <= anio <= 2099:
        return "El periodo fiscal debe tener el formato mm/aaaa"
    return None


def validar_num_doc_sustento(numero: str) -> str | None:
    """Retención 2.0.0: 15 dígitos sin guiones (estab + ptoEmi + secuencial)."""
    if len(numero) != 15 or not numero.isdigit():
        return f"numDocSustento debe tener 15 dígitos sin guiones: {numero!r}"
    return None


def normalizar_num_doc_sustento(numero: str) -> str:
    """Acepta ``001-001-000000123`` o ``001001000000123`` y devuelve los 15 dígitos."""
    return (numero or "").replace("-", "").strip()


def formatear_numero_comprobante(estab: str, pto_emi: str, secuencial: str | int) -> str:
    """``001-001-000000123`` (formato de ``numDocModificado`` y ``guiaRemision``)."""
    return f"{str(estab).zfill(3)}-{str(pto_emi).zfill(3)}-{str(int(secuencial)).zfill(9)}"
