"""Tipos de identificación (tabla 6 de la ficha SRI) y consumidor final."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum


class TipoIdentificacion(StrEnum):
    """``tipoIdentificacionComprador`` / ``...Proveedor`` / ``...SujetoRetenido`` / ``...Transportista``.

    El XSD solo admite 04 a 08. La placa (tabla 6 del ATS, código 19) no aplica
    a los comprobantes electrónicos.
    """

    RUC = "04"
    CEDULA = "05"
    PASAPORTE = "06"
    CONSUMIDOR_FINAL = "07"
    IDENTIFICACION_EXTERIOR = "08"

    @property
    def nombre(self) -> str:
        return {
            "04": "RUC",
            "05": "Cédula",
            "06": "Pasaporte",
            "07": "Consumidor final",
            "08": "Identificación del exterior",
        }[self.value]


# Identificación obligatoria cuando el tipo es 07 (y solo con ese tipo).
IDENTIFICACION_CONSUMIDOR_FINAL = "9999999999999"
RAZON_SOCIAL_CONSUMIDOR_FINAL = "CONSUMIDOR FINAL"

# Tope para facturar a consumidor final sin identificar al comprador: Reglamento de Comprobantes
# de Venta, art. 19, número 1 (USD 50 desde el 2022-11-10).
MONTO_MAXIMO_CONSUMIDOR_FINAL = Decimal("50.00")


class TipoSujetoRetenido(StrEnum):
    """``tipoSujetoRetenido`` (retención 2.0.0): 01 persona natural, 02 sociedad."""

    PERSONA_NATURAL = "01"
    SOCIEDAD = "02"
