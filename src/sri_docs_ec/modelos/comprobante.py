"""Base común de los seis comprobantes: emisor, serie, clave de acceso e info adicional."""

from __future__ import annotations

import datetime as dt
from typing import ClassVar

from pydantic import Field, ValidationInfo, model_validator

from sri_docs_ec.catalogos.comprobantes import Ambiente, TipoComprobante, TipoEmision
from sri_docs_ec.validaciones.clave_acceso import (
    descomponer_clave_acceso,
    generar_clave_acceso,
    validar_clave_acceso,
)
from sri_docs_ec.validaciones.negocio import MAX_CAMPOS_ADICIONALES

from .base import CampoAdicional, Emisor, Fecha, ModeloSRI, Serie, es_estricto


class Comprobante(ModeloSRI):
    """Campos comunes. Las subclases fijan ``tipo`` y agregan su cabecera y detalle."""

    tipo: ClassVar[TipoComprobante]

    emisor: Emisor
    ambiente: Ambiente = Ambiente.PRUEBAS
    tipo_emision: TipoEmision = TipoEmision.NORMAL
    establecimiento: Serie
    punto_emision: Serie
    secuencial: int = Field(ge=1, le=999_999_999)
    fecha_emision: Fecha
    clave_acceso: str | None = None
    info_adicional: list[CampoAdicional] = Field(default_factory=list)

    # -- identificación ---------------------------------------------------------

    @property
    def secuencial_str(self) -> str:
        return f"{self.secuencial:09d}"

    @property
    def numero(self) -> str:
        """``001-001-000000123``."""
        return f"{self.establecimiento}-{self.punto_emision}-{self.secuencial_str}"

    @property
    def fecha_clave_acceso(self) -> dt.date:
        """Fecha que va en la clave de acceso (las subclases pueden redefinirla)."""
        return self.fecha_emision

    # -- clave de acceso --------------------------------------------------------

    def generar_clave_acceso(self, codigo_numerico: str | None = None) -> str:
        """Asigna y devuelve la clave de acceso (código numérico aleatorio si no se indica)."""
        self.clave_acceso = generar_clave_acceso(
            fecha_emision=self.fecha_clave_acceso,
            tipo_comprobante=self.tipo,
            ruc_emisor=self.emisor.ruc,
            ambiente=self.ambiente,
            establecimiento=self.establecimiento,
            punto_emision=self.punto_emision,
            secuencial=self.secuencial,
            codigo_numerico=codigo_numerico,
            tipo_emision=self.tipo_emision,
        )
        return self.clave_acceso

    @model_validator(mode="after")
    def _validar_clave(self, info: ValidationInfo) -> Comprobante:
        if self.clave_acceso is None or not es_estricto(info):
            return self
        ok, mensaje = validar_clave_acceso(self.clave_acceso)
        if not ok:
            raise ValueError(mensaje)
        datos = descomponer_clave_acceso(self.clave_acceso)
        diferencias = []
        if datos.tipo_comprobante is not self.tipo:
            diferencias.append("tipo de comprobante")
        if datos.ruc_emisor != self.emisor.ruc:
            diferencias.append("RUC del emisor")
        if datos.ambiente is not self.ambiente:
            diferencias.append("ambiente")
        if (datos.establecimiento, datos.punto_emision) != (
            self.establecimiento,
            self.punto_emision,
        ):
            diferencias.append("establecimiento/punto de emisión")
        if int(datos.secuencial) != self.secuencial:
            diferencias.append("secuencial")
        if datos.fecha_emision != self.fecha_clave_acceso:
            diferencias.append("fecha de emisión")
        if diferencias:
            raise ValueError(
                "La clave de acceso no coincide con el comprobante en: " + ", ".join(diferencias)
            )
        return self

    # -- info adicional ---------------------------------------------------------

    def info_adicional_completa(self) -> list[CampoAdicional]:
        """Leyendas del emisor + campos del comprobante + datos del receptor, recortado a 15.

        Las leyendas van primero para que el recorte nunca las deje fuera. Un
        nombre repetido (sin distinguir mayúsculas) se conserva una sola vez.
        """
        candidatos = self.emisor.campos_adicionales() + list(self.info_adicional)
        receptor = self.receptor
        if receptor is not None:
            candidatos += receptor.campos_adicionales()
        campos: list[CampoAdicional] = []
        vistos: set[str] = set()
        for campo in candidatos:
            llave = campo.nombre.strip().upper()
            if llave in vistos:
                continue
            vistos.add(llave)
            campos.append(campo)
        return campos[:MAX_CAMPOS_ADICIONALES]

    @property
    def receptor(self):
        """Persona que recibe el comprobante (comprador, proveedor, sujeto retenido). ``None`` en la guía."""
        return None

    @model_validator(mode="after")
    def _max_info_adicional(self, info: ValidationInfo) -> Comprobante:
        if es_estricto(info) and len(self.info_adicional) > MAX_CAMPOS_ADICIONALES:
            raise ValueError(f"infoAdicional admite como máximo {MAX_CAMPOS_ADICIONALES} campos")
        return self
