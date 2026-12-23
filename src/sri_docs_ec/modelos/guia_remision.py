"""Guía de remisión (codDoc 06), esquema 1.1.0."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, ClassVar

from pydantic import Field, StringConstraints, ValidationInfo, model_validator

from sri_docs_ec.catalogos.comprobantes import TipoComprobante
from sri_docs_ec.catalogos.identificacion import TipoIdentificacion
from sri_docs_ec.validaciones.identificacion import coherente_con_tipo
from sri_docs_ec.validaciones.negocio import (
    MAX_DETALLES_ADICIONALES,
    validar_fechas_transporte,
    validar_no_consumidor_final,
)

from .base import (
    Cantidad,
    Codigo25,
    DetalleAdicional,
    Fecha,
    ModeloSRI,
    NumeroComprobante,
    Texto300,
    Texto300Opcional,
    es_estricto,
)
from .comprobante import Comprobante


class Transportista(ModeloSRI):
    tipo_identificacion: TipoIdentificacion
    identificacion: Annotated[str, StringConstraints(min_length=1, max_length=20)]
    razon_social: Texto300
    rise: Annotated[str, StringConstraints(min_length=1, max_length=40)] | None = None

    @model_validator(mode="after")
    def _coherencia(self, info: ValidationInfo) -> Transportista:
        if not es_estricto(info):
            return self
        ok, mensaje = coherente_con_tipo(self.identificacion, self.tipo_identificacion)
        if not ok:
            raise ValueError(mensaje)
        if validar_no_consumidor_final(self.tipo_identificacion, self.identificacion):
            raise ValueError("El transportista debe estar identificado")
        return self


class DetalleGuia(ModeloSRI):
    codigo_principal: Codigo25 = None
    codigo_auxiliar: Codigo25 = None
    descripcion: Texto300
    cantidad: Annotated[Cantidad, Field(ge=0)]
    detalles_adicionales: list[DetalleAdicional] = Field(
        default_factory=list, max_length=MAX_DETALLES_ADICIONALES
    )


class Destinatario(ModeloSRI):
    identificacion: Annotated[str, StringConstraints(min_length=1, max_length=20)]
    razon_social: Texto300
    direccion: Texto300
    motivo_traslado: Texto300
    doc_aduanero_unico: Annotated[str, StringConstraints(min_length=1, max_length=20)] | None = None
    cod_estab_destino: Annotated[str, StringConstraints(pattern=r"^\d{3}$")] | None = None
    ruta: Texto300Opcional = None
    # Documento que respalda el traslado (normalmente la factura).
    cod_doc_sustento: Annotated[str, StringConstraints(pattern=r"^\d{2}$")] | None = None
    num_doc_sustento: NumeroComprobante | None = None
    num_aut_doc_sustento: Annotated[str, StringConstraints(pattern=r"^\d{10,49}$")] | None = None
    fecha_emision_doc_sustento: Fecha | None = None
    detalles: list[DetalleGuia] = Field(min_length=1)


class GuiaRemision(Comprobante):
    tipo: ClassVar[TipoComprobante] = TipoComprobante.GUIA_REMISION

    dir_partida: Texto300
    transportista: Transportista
    fecha_ini_transporte: Fecha
    fecha_fin_transporte: Fecha
    placa: Annotated[str, StringConstraints(min_length=1, max_length=20)]
    destinatarios: list[Destinatario] = Field(min_length=1)

    @property
    def fecha_clave_acceso(self) -> dt.date:
        """La guía no lleva ``fechaEmision`` en el XML; la clave usa la fecha de emisión declarada."""
        return self.fecha_emision

    @model_validator(mode="after")
    def _fechas(self, info: ValidationInfo) -> GuiaRemision:
        if not es_estricto(info):
            return self
        error = validar_fechas_transporte(
            self.fecha_emision, self.fecha_ini_transporte, self.fecha_fin_transporte
        )
        if error:
            raise ValueError(error)
        return self
