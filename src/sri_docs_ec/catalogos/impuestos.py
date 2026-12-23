"""Impuestos y tarifas de IVA (tablas 16 y 17 de la ficha SRI)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class CodigoImpuesto(StrEnum):
    """Tabla 16: ``codigo`` dentro de ``impuesto`` y ``totalImpuesto``."""

    IVA = "2"
    ICE = "3"
    IRBPNR = "5"

    @property
    def nombre(self) -> str:
        return {"2": "IVA", "3": "ICE", "5": "IRBPNR"}[self.value]


@dataclass(frozen=True)
class TarifaIVA:
    """Una fila de la tabla 17: ``codigoPorcentaje`` con su porcentaje y nombre."""

    codigo: str
    # None: el porcentaje no es fijo (IVA diferenciado) y se declara en cada línea.
    porcentaje: Decimal | None
    nombre: str
    vigente: bool = True

    @property
    def grava(self) -> bool:
        """True cuando la tarifa genera IVA (porcentaje > 0 o variable)."""
        return self.porcentaje is None or self.porcentaje > 0


TARIFAS_IVA: dict[str, TarifaIVA] = {
    t.codigo: t
    for t in (
        TarifaIVA("0", Decimal("0"), "IVA 0%"),
        TarifaIVA("2", Decimal("12"), "IVA 12%"),
        TarifaIVA("3", Decimal("14"), "IVA 14%", vigente=False),
        TarifaIVA("4", Decimal("15"), "IVA 15%"),
        TarifaIVA("5", Decimal("5"), "IVA 5%"),
        TarifaIVA("6", Decimal("0"), "No objeto de impuesto"),
        TarifaIVA("7", Decimal("0"), "Exento de IVA"),
        TarifaIVA("8", None, "IVA diferenciado"),
        TarifaIVA("10", Decimal("13"), "IVA 13%"),
    )
}

# Códigos cuyo porcentaje es 0 pero NO son "tarifa 0%": no gravan por naturaleza.
CODIGOS_IVA_NO_GRAVADOS = ("6", "7")
CODIGO_IVA_CERO = "0"
# Tarifa general vigente desde abril 2024 (ficha 2.26).
CODIGO_IVA_GENERAL = "4"


def tarifa_iva(codigo_porcentaje: str) -> TarifaIVA:
    """Fila de la tabla 17 para un ``codigoPorcentaje``; ``KeyError`` si no existe."""
    try:
        return TARIFAS_IVA[str(codigo_porcentaje)]
    except KeyError:
        raise KeyError(f"codigoPorcentaje de IVA desconocido: {codigo_porcentaje!r}") from None


def codigo_porcentaje_iva(porcentaje: Decimal | int | str) -> str:
    """``codigoPorcentaje`` vigente para un porcentaje (``15`` -> ``'4'``).

    Para 0 devuelve la tarifa 0% (código ``'0'``), no "no objeto" ni "exento":
    esas se eligen explícitamente por su código.
    """
    valor = Decimal(str(porcentaje))
    for t in TARIFAS_IVA.values():
        if t.porcentaje == valor and t.codigo not in CODIGOS_IVA_NO_GRAVADOS and t.vigente:
            return t.codigo
    raise ValueError(f"No hay tarifa de IVA vigente con porcentaje {porcentaje}")
