"""Comprobante de retención (codDoc 07), esquema 2.0.0 (anexo 10 de la ficha).

Un ``docSustento`` por documento retenido, con el desglose de impuestos del
sustento, las retenciones aplicadas y las formas de pago.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, ClassVar

from pydantic import (
    BeforeValidator,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

from sri_docs_ec.catalogos.comprobantes import TipoComprobante
from sri_docs_ec.catalogos.identificacion import TipoSujetoRetenido
from sri_docs_ec.catalogos.impuestos import TARIFAS_IVA, CodigoImpuesto
from sri_docs_ec.catalogos.retenciones import ImpuestoRetencion, codigo_retencion
from sri_docs_ec.catalogos.sustentos import (
    DOCUMENTOS_SUSTENTO,
    SUSTENTO_DEFECTO,
    SUSTENTOS_TRIBUTARIOS,
    PagoLocalExterior,
    sustento_valido_para,
)
from sri_docs_ec.validaciones.negocio import (
    iguales,
    normalizar_num_doc_sustento,
    redondear,
    validar_no_consumidor_final,
    validar_num_doc_sustento,
    validar_periodo_fiscal,
    validar_valor_retenido,
)

from .base import (
    Fecha,
    ModeloSRI,
    MontoPositivo,
    Pago,
    Persona,
    Porcentaje,
    SiNo,
    es_estricto,
    pagos_por_defecto,
)
from .comprobante import Comprobante


class ImpuestoDocSustento(ModeloSRI):
    """``<impuestoDocSustento>``: desglose de impuestos del documento retenido."""

    codigo: CodigoImpuesto = CodigoImpuesto.IVA
    codigo_porcentaje: Annotated[
        str, StringConstraints(min_length=1, max_length=4, pattern=r"^\d+$")
    ]
    base_imponible: MontoPositivo
    tarifa: Porcentaje | None = None
    valor: MontoPositivo | None = None

    @model_validator(mode="after")
    def _completar(self, info: ValidationInfo) -> ImpuestoDocSustento:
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
                        f"valorImpuesto {self.valor} no corresponde a {self.base_imponible} × {self.tarifa}%"
                    )
        if estricto and (self.tarifa is None or self.valor is None):
            raise ValueError(f"tarifa y valor son obligatorios para {self.codigo.nombre}")
        if self.valor is None:
            self.valor = Decimal("0.00")
        return self


class Dividendos(ModeloSRI):
    fecha_pago_div: Fecha
    im_renta_soc: MontoPositivo
    ejer_fis_ut_div: Annotated[str, StringConstraints(pattern=r"^(19|20)\d{2}$")]


class CompraCajasBanano(ModeloSRI):
    num_caj_ban: Annotated[int, Field(ge=0, le=9_999_999)]
    prec_caj_ban: MontoPositivo


class DetalleRetencion(ModeloSRI):
    """``<retencion>``: impuesto (1 renta, 2 IVA, 6 ISD), código del catálogo, base y porcentaje."""

    impuesto: ImpuestoRetencion
    codigo_retencion: Annotated[str, StringConstraints(min_length=1, max_length=5)]
    base_imponible: MontoPositivo
    porcentaje: Porcentaje | None = None
    valor_retenido: MontoPositivo | None = None
    dividendos: Dividendos | None = None
    compra_cajas_banano: CompraCajasBanano | None = None

    @model_validator(mode="after")
    def _completar(self, info: ValidationInfo) -> DetalleRetencion:
        estricto = es_estricto(info)
        fila = None
        try:
            fila = codigo_retencion(self.impuesto, self.codigo_retencion)
        except KeyError as e:
            if estricto:
                raise ValueError(str(e)) from None
        if self.porcentaje is None:
            if fila is None or fila.porcentaje is None:
                if estricto:
                    nota = fila.nota if fila else "código desconocido"
                    raise ValueError(
                        f"El código {self.codigo_retencion} no tiene porcentaje fijo ({nota}); "
                        "indique porcentaje"
                    )
                self.porcentaje = Decimal("0")
            else:
                self.porcentaje = fila.porcentaje
        esperado = redondear(self.base_imponible * self.porcentaje / 100)
        if self.valor_retenido is None:
            self.valor_retenido = esperado
        elif estricto:
            error = validar_valor_retenido(
                self.base_imponible, self.porcentaje, self.valor_retenido
            )
            if error:
                raise ValueError(error)
        return self


class DocSustento(ModeloSRI):
    cod_sustento: Annotated[str, StringConstraints(pattern=r"^\d{2}$")] = SUSTENTO_DEFECTO
    cod_doc_sustento: Annotated[str, StringConstraints(pattern=r"^\d{1,3}$")] = "01"
    # Acepta 001-001-000000123 o 001001000000123; se guarda sin guiones.
    num_doc_sustento: Annotated[str, BeforeValidator(normalizar_num_doc_sustento)]
    fecha_emision_doc_sustento: Fecha
    fecha_registro_contable: Fecha | None = None
    num_aut_doc_sustento: Annotated[str, StringConstraints(pattern=r"^\d{10,49}$")] | None = None
    pago_loc_ext: PagoLocalExterior = PagoLocalExterior.LOCAL
    tipo_regi: Annotated[str, StringConstraints(pattern=r"^\d{2}$")] | None = None
    pais_efec_pago: Annotated[str, StringConstraints(pattern=r"^\d{3,4}$")] | None = None
    aplic_conv_dob_trib: SiNo | None = None
    pag_ext_suj_ret_nor_leg: SiNo | None = None
    pago_reg_fis: SiNo | None = None
    # Obligatorios para emitir (2.0.0); opcionales al leer retenciones 1.0.0.
    total_sin_impuestos: MontoPositivo | None = None
    importe_total: MontoPositivo | None = None
    impuestos: list[ImpuestoDocSustento] = Field(default_factory=list)
    retenciones: list[DetalleRetencion] = Field(min_length=1)
    pagos: list[Pago] = Field(default_factory=list)

    @field_validator("cod_sustento")
    @classmethod
    def _sustento(cls, v: str, info: ValidationInfo) -> str:
        if v not in SUSTENTOS_TRIBUTARIOS and es_estricto(info):
            raise ValueError(f"codSustento desconocido (tabla 5 del ATS): {v!r}")
        return v

    @field_validator("cod_doc_sustento")
    @classmethod
    def _doc(cls, v: str, info: ValidationInfo) -> str:
        if v not in DOCUMENTOS_SUSTENTO and es_estricto(info):
            raise ValueError(f"codDocSustento desconocido (tabla 4 del ATS): {v!r}")
        return v

    @property
    def iva_sustento(self) -> Decimal:
        return redondear(
            sum(
                (i.valor or 0 for i in self.impuestos if i.codigo is CodigoImpuesto.IVA), Decimal(0)
            )
        )

    @property
    def total_retenido(self) -> Decimal:
        return redondear(sum((r.valor_retenido or 0 for r in self.retenciones), Decimal(0)))

    @model_validator(mode="after")
    def _reglas(self, info: ValidationInfo) -> DocSustento:
        if self.fecha_registro_contable is None:
            self.fecha_registro_contable = self.fecha_emision_doc_sustento
        if not es_estricto(info):
            return self
        errores = [validar_num_doc_sustento(self.num_doc_sustento)]
        if self.total_sin_impuestos is None or self.importe_total is None:
            errores.append("totalSinImpuestos e importeTotal del sustento son obligatorios")
        if not self.impuestos:
            errores.append("impuestosDocSustento necesita al menos un impuesto del sustento")
        if not sustento_valido_para(self.cod_doc_sustento, self.cod_sustento):
            errores.append(
                f"El sustento {self.cod_sustento} no aplica al documento {self.cod_doc_sustento} (tabla 4)"
            )
        if self.pago_loc_ext is PagoLocalExterior.EXTERIOR and self.pais_efec_pago is None:
            errores.append("Un pago al exterior exige paisEfecPago")
        base_iva = redondear(
            sum(
                (r.base_imponible for r in self.retenciones if r.impuesto is ImpuestoRetencion.IVA),
                Decimal(0),
            )
        )
        base_renta = redondear(
            sum(
                (
                    r.base_imponible
                    for r in self.retenciones
                    if r.impuesto is ImpuestoRetencion.RENTA
                ),
                Decimal(0),
            )
        )
        if base_iva > self.iva_sustento + Decimal("0.01"):
            errores.append(
                f"La base de retención de IVA ({base_iva}) supera el IVA del sustento ({self.iva_sustento})"
            )
        if self.total_sin_impuestos is not None:
            if base_renta > self.total_sin_impuestos + Decimal("0.01"):
                errores.append(
                    f"La base de retención de renta ({base_renta}) supera el subtotal del sustento "
                    f"({self.total_sin_impuestos})"
                )
            bases = redondear(sum((i.base_imponible for i in self.impuestos), Decimal(0)))
            if self.impuestos and not iguales(bases, self.total_sin_impuestos):
                errores.append(
                    f"Las bases de impuestosDocSustento ({bases}) no cuadran con totalSinImpuestos "
                    f"({self.total_sin_impuestos})"
                )
        errores = [e for e in errores if e]
        if errores:
            raise ValueError("; ".join(errores))
        if not self.pagos:
            self.pagos = pagos_por_defecto(self.importe_total)
        return self


class Retencion(Comprobante):
    tipo: ClassVar[TipoComprobante] = TipoComprobante.RETENCION

    sujeto: Persona
    tipo_sujeto_retenido: TipoSujetoRetenido | None = None
    parte_relacionada: SiNo = False
    # mm/aaaa; por defecto el mes de la fecha de emisión.
    periodo_fiscal: str | None = None
    docs_sustento: list[DocSustento] = Field(min_length=1)

    @property
    def receptor(self) -> Persona:
        return self.sujeto

    @property
    def total_retenido(self) -> Decimal:
        return redondear(sum((d.total_retenido for d in self.docs_sustento), Decimal(0)))

    @property
    def importe_total(self) -> Decimal:
        return self.total_retenido

    @model_validator(mode="after")
    def _reglas(self, info: ValidationInfo) -> Retencion:
        if self.periodo_fiscal is None:
            self.periodo_fiscal = f"{self.fecha_emision:%m/%Y}"
        if not es_estricto(info):
            return self
        errores = [
            validar_periodo_fiscal(self.periodo_fiscal),
            validar_no_consumidor_final(
                self.sujeto.tipo_identificacion, self.sujeto.identificacion
            ),
        ]
        for doc in self.docs_sustento:
            if doc.fecha_emision_doc_sustento > self.fecha_emision:
                errores.append(f"El sustento {doc.num_doc_sustento} es posterior a la retención")
        errores = [e for e in errores if e]
        if errores:
            raise ValueError("; ".join(errores))
        return self
