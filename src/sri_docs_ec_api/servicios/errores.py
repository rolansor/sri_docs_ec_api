from __future__ import annotations

from typing import Any


class ErrorServicio(Exception):
    """Error con código HTTP; ``main`` lo convierte en respuesta JSON ``{"detail": ...}``."""

    def __init__(self, codigo: int, detalle: Any):
        super().__init__(detalle if isinstance(detalle, str) else str(detalle))
        self.codigo = codigo
        self.detalle = detalle
