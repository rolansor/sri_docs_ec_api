"""Formas de pago (tabla 24 de la ficha SRI, tabla 13 del ATS)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FormaPago:
    codigo: str
    nombre: str
    nombre_corto: str
    sistema_financiero: bool


FORMAS_PAGO: dict[str, FormaPago] = {
    f.codigo: f
    for f in (
        FormaPago("01", "Sin utilización del sistema financiero", "Efectivo", False),
        FormaPago("15", "Compensación de deudas", "Compensación", False),
        FormaPago("16", "Tarjeta de débito", "Tarjeta de débito", True),
        FormaPago("17", "Dinero electrónico", "Dinero electrónico", True),
        FormaPago("18", "Tarjeta prepago", "Tarjeta prepago", True),
        FormaPago("19", "Tarjeta de crédito", "Tarjeta de crédito", True),
        FormaPago("20", "Otros con utilización del sistema financiero", "Transferencia", True),
        FormaPago("21", "Endoso de títulos", "Endoso de títulos", True),
    )
}

FORMA_PAGO_EFECTIVO = "01"
