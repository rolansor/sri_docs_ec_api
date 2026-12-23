"""Nota de crédito (codDoc 04), esquema 1.1.0."""

from __future__ import annotations

from typing import Annotated, ClassVar

from pydantic import Field, StringConstraints, ValidationInfo, model_validator

from sri_docs_ec.catalogos.comprobantes import MONEDA_DEFECTO, TipoComprobante
from sri_docs_ec.validaciones.negocio import validar_no_consumidor_final

from .base import (
    DetalleBase,
    Fecha,
    Monto,
    NumeroComprobante,
    Persona,
    Texto300,
    TotalImpuesto,
    calcular_totales,
    conciliar_total_con_impuestos,
    conciliar_totales,
    es_estricto,
)
from .comprobante import Comprobante


class DetalleNotaCredito(DetalleBase):
    """Igual que la línea de factura; en el XML los códigos van como ``codigoInterno``/``codigoAdicional``."""


class NotaCredito(Comprobante):
    tipo: ClassVar[TipoComprobante] = TipoComprobante.NOTA_CREDITO

    comprador: Persona
    rise: Annotated[str, StringConstraints(min_length=1, max_length=40)] | None = None
    # Documento que se modifica (normalmente una factura, 01).
    cod_doc_modificado: Annotated[str, StringConstraints(pattern=r"^\d{2}$")] = "01"
    num_doc_modificado: NumeroComprobante
    fecha_emision_doc_sustento: Fecha
    motivo: Texto300
    moneda: Annotated[str, StringConstraints(min_length=1, max_length=15)] = MONEDA_DEFECTO
    detalles: list[DetalleNotaCredito] = Field(min_length=1)

    total_sin_impuestos: Monto | None = None
    total_con_impuestos: list[TotalImpuesto] | None = None
    # Valor total de la nota (subtotal + impuestos).
    valor_modificacion: Monto | None = None

    @property
    def receptor(self) -> Persona:
        return self.comprador

    @property
    def importe_total(self):
        return self.valor_modificacion

    @model_validator(mode="after")
    def _totales_y_reglas(self, info: ValidationInfo) -> NotaCredito:
        estricto = es_estricto(info)
        calc = calcular_totales(self.detalles)
        self.total_sin_impuestos = conciliar_totales(
            "totalSinImpuestos", self.total_sin_impuestos, calc.total_sin_impuestos, estricto
        )
        self.total_con_impuestos = conciliar_total_con_impuestos(
            self.total_con_impuestos, calc.total_con_impuestos, estricto
        )
        self.valor_modificacion = conciliar_totales(
            "valorModificacion", self.valor_modificacion, calc.importe_total, estricto
        )
        if not estricto:
            return self
        error = validar_no_consumidor_final(
            self.comprador.tipo_identificacion, self.comprador.identificacion
        )
        if error:
            raise ValueError(error)
        if self.fecha_emision_doc_sustento > self.fecha_emision:
            raise ValueError("El documento modificado no puede ser posterior a la nota de crédito")
        return self
