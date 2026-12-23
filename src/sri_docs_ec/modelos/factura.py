"""Factura (codDoc 01), esquema 2.1.0."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, ClassVar, Literal

from pydantic import Field, StringConstraints, ValidationInfo, model_validator

from sri_docs_ec.catalogos.comprobantes import MONEDA_DEFECTO, TipoComprobante
from sri_docs_ec.validaciones.negocio import (
    redondear,
    validar_consumidor_final,
    validar_pagos_cuadran,
    validar_propina,
)

from .base import (
    DetalleBase,
    ModeloSRI,
    Monto,
    MontoPositivo,
    NumeroComprobante,
    Pago,
    Persona,
    Texto300Opcional,
    TotalImpuesto,
    calcular_totales,
    conciliar_total_con_impuestos,
    conciliar_totales,
    es_estricto,
    pagos_por_defecto,
    suma_pagos,
)
from .comprobante import Comprobante


class DetalleFactura(DetalleBase):
    pass


class RetencionEnFactura(ModeloSRI):
    """``<retencion>`` dentro de la factura (ISD, anexo 9): ``codigo`` siempre 4."""

    codigo: Literal["4"] = "4"
    codigo_porcentaje: Annotated[str, StringConstraints(pattern=r"^\d{1,3}$")]
    # El XSD admite hasta 999.99 (totalDigits 5); no se acota a 100 para poder leer XML ajenos.
    tarifa: MontoPositivo
    valor: MontoPositivo


class ComercioExterior(ModeloSRI):
    """Bloque de exportación (anexo 4). Todos los campos van en ``infoFactura``."""

    comercio_exterior: Literal["EXPORTADOR"] = "EXPORTADOR"
    inco_term_factura: (
        Annotated[str, StringConstraints(min_length=1, max_length=10, pattern=r"^[A-Z]*$")] | None
    ) = None
    lugar_inco_term: Texto300Opcional = None
    pais_origen: Annotated[str, StringConstraints(pattern=r"^\d{3}$")] | None = None
    puerto_embarque: Texto300Opcional = None
    puerto_destino: Texto300Opcional = None
    pais_destino: Annotated[str, StringConstraints(pattern=r"^\d{3}$")] | None = None
    pais_adquisicion: Annotated[str, StringConstraints(pattern=r"^\d{3}$")] | None = None
    inco_term_total_sin_impuestos: (
        Annotated[str, StringConstraints(min_length=1, max_length=10, pattern=r"^[A-Z]*$")] | None
    ) = None
    flete_internacional: MontoPositivo | None = None
    seguro_internacional: MontoPositivo | None = None
    gastos_aduaneros: MontoPositivo | None = None
    gastos_transporte_otros: MontoPositivo | None = None

    @property
    def gastos(self) -> Decimal:
        """Lo que se suma al total además de los productos (ficha 2.34, anexo 4, p. 75)."""
        partes = (
            self.flete_internacional,
            self.seguro_internacional,
            self.gastos_aduaneros,
            self.gastos_transporte_otros,
        )
        return sum((p for p in partes if p is not None), Decimal("0.00"))


class Factura(Comprobante):
    tipo: ClassVar[TipoComprobante] = TipoComprobante.FACTURA

    comprador: Persona
    guia_remision: NumeroComprobante | None = None
    detalles: list[DetalleFactura] = Field(min_length=1)
    propina: MontoPositivo = Decimal("0.00")
    moneda: Annotated[str, StringConstraints(min_length=1, max_length=15)] = MONEDA_DEFECTO
    pagos: list[Pago] = Field(default_factory=list)
    placa: Annotated[str, StringConstraints(min_length=1, max_length=20)] | None = None
    comercio_exterior: ComercioExterior | None = None
    retenciones: list[RetencionEnFactura] = Field(default_factory=list)
    valor_ret_iva: MontoPositivo | None = None
    valor_ret_renta: MontoPositivo | None = None
    total_subsidio: MontoPositivo | None = None

    # Totales: se calculan si no vienen; si vienen, deben cuadrar.
    total_sin_impuestos: Monto | None = None
    total_descuento: Monto | None = None
    total_con_impuestos: list[TotalImpuesto] | None = None
    importe_total: Monto | None = None

    @property
    def receptor(self) -> Persona:
        return self.comprador

    @model_validator(mode="after")
    def _totales_y_reglas(self, info: ValidationInfo) -> Factura:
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
        importe = calc.importe_total + self.propina
        if self.comercio_exterior is not None:
            importe += self.comercio_exterior.gastos
        self.importe_total = conciliar_totales(
            "importeTotal", self.importe_total, redondear(importe), estricto
        )

        if not self.pagos:
            self.pagos = pagos_por_defecto(self.importe_total)
        if not estricto:
            return self
        errores = [
            validar_propina(self.propina, self.total_sin_impuestos),
            validar_consumidor_final(
                self.comprador.tipo_identificacion,
                self.comprador.identificacion,
                self.importe_total,
            ),
            validar_pagos_cuadran(suma_pagos(self.pagos), self.importe_total),
        ]
        errores = [e for e in errores if e]
        if errores:
            raise ValueError("; ".join(errores))
        return self
