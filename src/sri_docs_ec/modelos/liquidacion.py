"""Liquidación de compra de bienes y prestación de servicios (codDoc 03), esquema 1.1.0.

La emite el comprador a un proveedor que no puede emitir comprobantes; por eso
la contraparte es ``proveedor`` y el XSD solo admite IVA (``codigo`` 2) en las líneas.
"""

from __future__ import annotations

from typing import Annotated, ClassVar

from pydantic import Field, StringConstraints, ValidationInfo, model_validator

from sri_docs_ec.catalogos.comprobantes import MONEDA_DEFECTO, TipoComprobante
from sri_docs_ec.catalogos.impuestos import CodigoImpuesto
from sri_docs_ec.validaciones.negocio import validar_no_consumidor_final, validar_pagos_cuadran

from .base import (
    DetalleBase,
    Monto,
    Pago,
    Persona,
    TotalImpuesto,
    calcular_totales,
    conciliar_total_con_impuestos,
    conciliar_totales,
    es_estricto,
    pagos_por_defecto,
    suma_pagos,
)
from .comprobante import Comprobante


class DetalleLiquidacion(DetalleBase):
    @model_validator(mode="after")
    def _solo_iva(self, info: ValidationInfo) -> DetalleLiquidacion:
        if es_estricto(info):
            for imp in self.impuestos:
                if imp.codigo is not CodigoImpuesto.IVA:
                    raise ValueError("La liquidación de compra solo admite IVA en sus líneas")
        return self


class LiquidacionCompra(Comprobante):
    tipo: ClassVar[TipoComprobante] = TipoComprobante.LIQUIDACION_COMPRA

    proveedor: Persona
    detalles: list[DetalleLiquidacion] = Field(min_length=1)
    moneda: Annotated[str, StringConstraints(min_length=1, max_length=15)] = MONEDA_DEFECTO
    pagos: list[Pago] = Field(default_factory=list)

    total_sin_impuestos: Monto | None = None
    total_descuento: Monto | None = None
    total_con_impuestos: list[TotalImpuesto] | None = None
    importe_total: Monto | None = None

    @property
    def receptor(self) -> Persona:
        return self.proveedor

    @model_validator(mode="after")
    def _totales_y_reglas(self, info: ValidationInfo) -> LiquidacionCompra:
        estricto = es_estricto(info)
        calc = calcular_totales(self.detalles, self.total_con_impuestos)
        self.total_sin_impuestos = conciliar_totales(
            "totalSinImpuestos", self.total_sin_impuestos, calc.total_sin_impuestos, estricto
        )
        self.total_descuento = conciliar_totales(
            "totalDescuento", self.total_descuento, calc.total_descuento, estricto
        )
        self.total_con_impuestos = conciliar_total_con_impuestos(
            self.total_con_impuestos, calc.total_con_impuestos, estricto
        )
        self.importe_total = conciliar_totales(
            "importeTotal", self.importe_total, calc.importe_total, estricto
        )
        if not self.pagos:
            self.pagos = pagos_por_defecto(self.importe_total)
        if not estricto:
            return self
        errores = [
            validar_no_consumidor_final(
                self.proveedor.tipo_identificacion, self.proveedor.identificacion
            ),
            validar_pagos_cuadran(suma_pagos(self.pagos), self.importe_total),
        ]
        errores = [e for e in errores if e]
        if errores:
            raise ValueError("; ".join(errores))
        return self
