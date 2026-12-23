"""Consultas no oficiales a SRI en Línea (RUC). Opcional: ``pip install sri-docs-ec[consultas]``."""

from .ruc import (
    ConsultaRUC,
    Contribuyente,
    ErrorConsulta,
    Establecimiento,
    Representante,
    RucNoEncontrado,
    consultar_ruc,
)

__all__ = [
    "ConsultaRUC",
    "Contribuyente",
    "ErrorConsulta",
    "Establecimiento",
    "Representante",
    "RucNoEncontrado",
    "consultar_ruc",
]
