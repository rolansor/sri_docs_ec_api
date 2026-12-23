"""Leyendas tributarias del emisor (anexos 21, 22 y 24 de la ficha SRI).

- ``<agenteRetencion>``: numérico, máximo 8 caracteres, número de la resolución
  sin ceros a la izquierda (``NAC-DNCRASC20-000000001`` -> ``"1"``).
- ``<contribuyenteRimpe>``: texto literal según el régimen. Ojo: el XSD vigente
  solo admite el literal de emprendedor; el de negocio popular (anexo 22) no
  pasa el XSD.
- ``campoAdicional`` del emisor sin etiqueta propia: gran contribuyente (anexo 24),
  artesano calificado y régimen general.
"""

from __future__ import annotations

import re
from enum import StrEnum

MAX_AGENTE_RETENCION = 8


class RegimenRimpe(StrEnum):
    EMPRENDEDOR = "emprendedor"
    NEGOCIO_POPULAR = "negocio_popular"

    @property
    def leyenda(self) -> str:
        return LEYENDA_RIMPE[self]


LEYENDA_RIMPE: dict[RegimenRimpe, str] = {
    RegimenRimpe.EMPRENDEDOR: "CONTRIBUYENTE RÉGIMEN RIMPE",
    RegimenRimpe.NEGOCIO_POPULAR: "CONTRIBUYENTE NEGOCIO POPULAR - RÉGIMEN RIMPE",
}

CAMPO_GRAN_CONTRIBUYENTE = "Gran Contribuyente"
CAMPO_ARTESANO_CALIFICADO = "ARTESANO CALIFICADO Nº"
CAMPO_REGIMEN_GENERAL = "GENERAL"
TEXTO_REGIMEN_GENERAL = "Contribuyente Régimen General"


def numero_agente_retencion(numero_resolucion: str | int | None) -> str | None:
    """Valor de ``<agenteRetencion>`` a partir de la resolución capturada.

    Toma el último bloque de dígitos y quita los ceros a la izquierda. Devuelve
    ``None`` si no hay dígitos o si excede el máximo del XSD.
    """
    if numero_resolucion is None or numero_resolucion == "":
        return None
    coincidencia = re.search(r"(\d+)\s*$", str(numero_resolucion))
    if not coincidencia:
        return None
    numero = coincidencia.group(1).lstrip("0") or "0"
    if len(numero) > MAX_AGENTE_RETENCION:
        return None
    return numero


def regimen_rimpe_desde_leyenda(texto: str | None) -> RegimenRimpe | None:
    """Reconoce el régimen a partir del literal del XML (tolerante a tildes y mayúsculas)."""
    if not texto:
        return None
    normal = _sin_tildes(texto).upper()
    if "NEGOCIO POPULAR" in normal:
        return RegimenRimpe.NEGOCIO_POPULAR
    if "RIMPE" in normal:
        return RegimenRimpe.EMPRENDEDOR
    return None


def _sin_tildes(texto: str) -> str:
    import unicodedata

    return "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )
