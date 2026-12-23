"""Nota de débito (codDoc 05), esquema 1.0.0.

La nota de débito no tiene líneas de detalle: lleva ``motivos`` (razón y
valor) y los impuestos directamente en la cabecera.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, ClassVar

from pydantic import Field, StringConstraints, ValidationInfo, model_validator

from sri_docs_ec.catalogos.comprobantes import TipoComprobante
from sri_docs_ec.catalogos.impuestos import TARIFAS_IVA, CodigoImpuesto
from sri_docs_ec.validaciones.negocio import (
    iguales,
    redondear,
    validar_no_consumidor_final,
    validar_pagos_cuadran,
)

from .base import (
    Fecha,
    ModeloSRI,
    Monto,
    MontoPositivo,
    NumeroComprobante,
    Pago,
    Persona,
    Porcentaje,
    Texto300,
    es_estricto,
    pagos_por_defecto,
    suma_pagos,
)
from .comprobante import Comprobante


class MotivoNotaDebito(ModeloSRI):
    razon: Texto300
    valor: MontoPositivo


class ImpuestoNotaDebito(ModeloSRI):
    """``<impuesto>`` de cabecera de la nota de débito (base, tarifa y valor)."""

    codigo: CodigoImpuesto = CodigoImpuesto.IVA
    codigo_porcentaje: Annotated[
        str, StringConstraints(min_length=1, max_length=4, pattern=r"^\d+$")
    ]
    tarifa: Porcentaje | None = None
    base_imponible: MontoPositivo
    valor: MontoPositivo | None = None
    valor_devolucion_iva: MontoPositivo | None = None

    @model_validator(mode="after")
    def _completar(self, info: ValidationInfo) -> ImpuestoNotaDebito:
        estricto = es_estricto(info)
        if self.codigo is CodigoImpuesto.IVA:
            tarifa = TARIFAS_IVA.get(self.codigo_porcentaje)
            if tarifa is None and estricto:
                raise ValueError(f"codigoPorcentaje de IVA desconocido: {self.codigo_porcentaje!r}")
            if self.tarifa is None and tarifa is not None:
                self.tarifa = tarifa.porcentaje
            if self.tarifa is not None:
                esperado = redondear(self.base_imponible * self.tarifa / 100)
                if self.valor is None:
                    self.valor = esperado
                elif estricto and not iguales(self.valor, esperado):
                    raise ValueError(
                        f"valor de IVA {self.valor} no corresponde a {self.base_imponible} × {self.tarifa}%"
                    )
        if estricto and (self.tarifa is None or self.valor is None):
            raise ValueError(f"tarifa y valor son obligatorios para {self.codigo.nombre}")
        if self.valor is None:
            self.valor = Decimal("0.00")
        return self


class NotaDebito(Comprobante):
    tipo: ClassVar[TipoComprobante] = TipoComprobante.NOTA_DEBITO

    comprador: Persona
    rise: Annotated[str, StringConstraints(min_length=1, max_length=40)] | None = None
    cod_doc_modificado: Annotated[str, StringConstraints(pattern=r"^\d{2}$")] = "01"
    num_doc_modificado: NumeroComprobante
    fecha_emision_doc_sustento: Fecha
    motivos: list[MotivoNotaDebito] = Field(min_length=1)
    impuestos: list[ImpuestoNotaDebito] = Field(min_length=1)
    pagos: list[Pago] = Field(default_factory=list)

    total_sin_impuestos: Monto | None = None
    valor_total: Monto | None = None

    @property
    def receptor(self) -> Persona:
        return self.comprador

    @property
    def importe_total(self):
        return self.valor_total

    @model_validator(mode="after")
    def _totales_y_reglas(self, info: ValidationInfo) -> NotaDebito:
        estricto = es_estricto(info)
        subtotal = redondear(sum((m.valor for m in self.motivos), Decimal(0)))
        if self.total_sin_impuestos is None:
            self.total_sin_impuestos = subtotal
        elif estricto and not iguales(self.total_sin_impuestos, subtotal):
            raise ValueError(
                f"totalSinImpuestos {self.total_sin_impuestos} no cuadra con la suma de motivos {subtotal}"
            )
        bases = redondear(sum((i.base_imponible for i in self.impuestos), Decimal(0)))
        if estricto and not iguales(bases, subtotal):
            raise ValueError(
                f"La suma de bases imponibles ({bases}) no cuadra con totalSinImpuestos ({subtotal})"
            )
        total = redondear(
            self.total_sin_impuestos + sum((i.valor or 0 for i in self.impuestos), Decimal(0))
        )
        if self.valor_total is None:
            self.valor_total = total
        elif estricto and not iguales(self.valor_total, total):
            raise ValueError(
                f"valorTotal {self.valor_total} no cuadra con subtotal + impuestos = {total}"
            )
        if not self.pagos:
            self.pagos = pagos_por_defecto(self.valor_total)
        if not estricto:
            return self
        errores = [
            validar_no_consumidor_final(
                self.comprador.tipo_identificacion, self.comprador.identificacion
            ),
            validar_pagos_cuadran(suma_pagos(self.pagos), self.valor_total),
        ]
        errores = [e for e in errores if e]
        if errores:
            raise ValueError("; ".join(errores))
        return self
