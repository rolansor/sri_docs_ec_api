"""``/v1/utilidades`` y ``/v1/catalogos``: validaciones y tablas del SRI (público)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from sri_docs_ec.catalogos import (
    DOCUMENTOS_SUSTENTO,
    FORMAS_PAGO,
    RETENCIONES_ISD,
    RETENCIONES_IVA,
    RETENCIONES_RENTA,
    SUSTENTOS_TRIBUTARIOS,
    TARIFAS_IVA,
    TipoComprobante,
    TipoIdentificacion,
)
from sri_docs_ec.consultas import ConsultaRUC, ErrorConsulta, RucNoEncontrado
from sri_docs_ec.sri.errores import CODIGOS_SRI
from sri_docs_ec.validaciones.clave_acceso import descomponer_clave_acceso, validar_clave_acceso
from sri_docs_ec.validaciones.identificacion import (
    tipo_identificacion_sugerido,
    validar_identificacion,
)

from ..auth import limite_publico
from ..esquemas import a_json
from ..servicios import ErrorServicio

router = APIRouter(tags=["utilidades (público)"], dependencies=[Depends(limite_publico)])


@router.get("/v1/utilidades/validar/{identificacion}", summary="Validar cédula, RUC o pasaporte")
def validar(identificacion: str) -> dict[str, Any]:
    resultado = a_json(validar_identificacion(identificacion))
    sugerido = tipo_identificacion_sugerido(identificacion)
    resultado["tipo_identificacion_sugerido"] = sugerido.value if sugerido else None
    return resultado


@router.get(
    "/v1/utilidades/ruc/{identificacion}",
    summary="Consultar un RUC (o cédula) en SRI en Línea",
    description=(
        "Consulta **no oficial** a los endpoints públicos de SRI en Línea: razón social, estado, "
        "régimen, obligaciones y establecimientos. Una cédula se consulta como RUC de persona "
        "natural (+001). Puede dejar de funcionar si el SRI cambia su web; nunca interviene en la "
        "emisión. Las respuestas se cachean en el servidor."
    ),
)
def ruc(
    request: Request,
    identificacion: str,
    establecimientos: bool = Query(True, description="Incluir los establecimientos"),
) -> dict[str, Any]:
    consulta: ConsultaRUC = request.app.state.consulta_ruc
    try:
        return consulta.consultar(identificacion, establecimientos=establecimientos).a_dict()
    except RucNoEncontrado as e:
        raise ErrorServicio(404, str(e)) from e
    except ErrorConsulta as e:
        codigo = 422 if "no válida" in str(e) or "consumidor" in str(e) else 502
        raise ErrorServicio(codigo, str(e)) from e


@router.get(
    "/v1/utilidades/clave-acceso/{clave}", summary="Descomponer y validar una clave de acceso"
)
def clave_acceso(clave: str) -> dict[str, Any]:
    ok, mensaje = validar_clave_acceso(clave)
    salida: dict[str, Any] = {"valida": ok, "mensaje": mensaje}
    if ok:
        partes = a_json(descomponer_clave_acceso(clave))
        partes["tipo_comprobante_nombre"] = TipoComprobante(partes["tipo_comprobante"]).nombre
        salida["partes"] = partes
    return salida


def _lista(valor: Any) -> list[dict[str, Any]]:
    """Catálogo (dict de dataclasses, dict de textos o enum) como lista de dicts."""
    if isinstance(valor, dict):
        items = list(valor.values())
        if items and isinstance(items[0], str):
            return [{"codigo": k, "nombre": v} for k, v in valor.items()]
        return [a_json(i) for i in items]
    return [a_json(i) for i in valor]


CATALOGOS: dict[str, Any] = {
    "tipos-comprobante": lambda: [
        {"codigo": t.value, "nombre": t.nombre, "version_vigente": t.version_vigente, "raiz_xml": t.raiz_xml}
        for t in TipoComprobante
    ],
    "iva": lambda: _lista(TARIFAS_IVA),
    "formas-pago": lambda: _lista(FORMAS_PAGO),
    "tipos-identificacion": lambda: [{"codigo": t.value, "nombre": t.nombre} for t in TipoIdentificacion],
    "retenciones-renta": lambda: _lista(RETENCIONES_RENTA),
    "retenciones-iva": lambda: _lista(RETENCIONES_IVA),
    "retenciones-isd": lambda: _lista(RETENCIONES_ISD),
    "sustentos": lambda: _lista(SUSTENTOS_TRIBUTARIOS),
    "documentos-sustento": lambda: _lista(DOCUMENTOS_SUSTENTO),
    "errores-sri": lambda: _lista(CODIGOS_SRI),
}  # fmt: skip


@router.get("/v1/catalogos", summary="Catálogos disponibles")
def catalogos() -> list[str]:
    return sorted(CATALOGOS)


@router.get("/v1/catalogos/{nombre}", summary="Una tabla de la ficha técnica del SRI")
def catalogo(nombre: str) -> list[dict[str, Any]]:
    try:
        return CATALOGOS[nombre]()
    except KeyError:
        raise ErrorServicio(
            404, f"Catálogo desconocido: {nombre}. Disponibles: {', '.join(sorted(CATALOGOS))}"
        ) from None
