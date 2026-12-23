"""Validación de un comprobante contra el XSD oficial de su tipo y versión.

El XSD se elige por el nombre de la raíz y el atributo ``version`` del propio
XML, así que sirve tanto para lo que genera la librería como para XML ajenos
de cualquier versión soportada. Los esquemas compilados se cachean.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

from lxml import etree

from sri_docs_ec.catalogos.comprobantes import VERSIONES_SOPORTADAS, TipoComprobante, nombre_xsd
from sri_docs_ec.recursos import ruta_xsd

MAX_ERRORES = 10


class ErrorXSD(ValueError):
    """El XML no cumple el esquema oficial."""

    def __init__(self, resultado: ResultadoXSD):
        super().__init__("; ".join(resultado.errores))
        self.resultado = resultado


@dataclass
class ResultadoXSD:
    valido: bool
    tipo: TipoComprobante | None = None
    version: str | None = None
    errores: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.valido

    @property
    def mensaje(self) -> str:
        return "; ".join(self.errores)


@lru_cache(maxsize=32)
def _esquema(nombre: str) -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(ruta_xsd(nombre))))


def esquema_para(tipo: TipoComprobante, version: str | None = None) -> etree.XMLSchema:
    """Esquema compilado (cacheado) para un tipo y versión (vigente si se omite)."""
    return _esquema(nombre_xsd(tipo, version))


def _parsear(xml: bytes | str | etree._Element) -> etree._Element:
    if isinstance(xml, etree._Element):
        return xml
    datos = xml.encode("utf-8") if isinstance(xml, str) else bytes(xml)
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=True)
    return etree.fromstring(datos, parser)


def validar_xsd(xml: bytes | str | etree._Element, exigir: bool = False) -> ResultadoXSD:
    """Valida el XML contra el XSD de su raíz y ``version``.

    Con ``exigir=True`` lanza :class:`ErrorXSD` en lugar de devolver un
    resultado inválido. Los errores incluyen la línea del XML cuando se conoce.
    """
    try:
        raiz = _parsear(xml)
    except etree.XMLSyntaxError as e:
        resultado = ResultadoXSD(False, errores=[f"XML mal formado: {e}"])
        if exigir:
            raise ErrorXSD(resultado) from None
        return resultado

    try:
        tipo = TipoComprobante.desde_raiz(etree.QName(raiz).localname)
    except ValueError as e:
        resultado = ResultadoXSD(False, errores=[str(e)])
        if exigir:
            raise ErrorXSD(resultado) from None
        return resultado

    version = (raiz.get("version") or "").strip()
    if version not in VERSIONES_SOPORTADAS[tipo]:
        resultado = ResultadoXSD(
            False,
            tipo,
            version,
            [
                f"Versión {version!r} de {tipo.nombre} no soportada ({', '.join(VERSIONES_SOPORTADAS[tipo])})"
            ],
        )
        if exigir:
            raise ErrorXSD(resultado)
        return resultado

    esquema = esquema_para(tipo, version)
    if esquema.validate(raiz):
        return ResultadoXSD(True, tipo, version)
    errores = [f"Línea {e.line}: {e.message}" for e in esquema.error_log][:MAX_ERRORES]
    resultado = ResultadoXSD(False, tipo, version, errores)
    if exigir:
        raise ErrorXSD(resultado)
    return resultado
