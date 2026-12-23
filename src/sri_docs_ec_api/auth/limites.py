"""Límite de peticiones por minuto en memoria (ventana deslizante por clave).

Suficiente para un proceso. Con varios procesos detrás de un balanceador, el
límite es por proceso; para uno global haría falta Redis.
"""

from __future__ import annotations

import threading
import time
from collections import deque


class Limitador:
    """``por_minuto`` peticiones por clave (IP o cliente); ``0`` o menos desactiva el límite."""

    def __init__(self, por_minuto: int):
        self.por_minuto = por_minuto
        self._ventanas: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._ultima_purga = 0.0

    def permitir(self, clave: str, ahora: float | None = None) -> bool:
        """True si la petición entra en el cupo del último minuto (y la cuenta)."""
        if self.por_minuto <= 0:
            return True
        ahora = time.monotonic() if ahora is None else ahora
        with self._lock:
            if ahora - self._ultima_purga >= 60:
                self._purgar(ahora)
            ventana = self._ventanas.setdefault(clave, deque())
            while ventana and ventana[0] <= ahora - 60:
                ventana.popleft()
            if len(ventana) >= self.por_minuto:
                return False
            ventana.append(ahora)
            return True

    def devolver(self, clave: str) -> None:
        """Descuenta la última petición contada: resultó no ser de las que se limitan."""
        with self._lock:
            if ventana := self._ventanas.get(clave):
                ventana.pop()

    def _purgar(self, ahora: float) -> None:
        """Olvida las claves sin peticiones en el último minuto (si no, el dict solo crece)."""
        self._ultima_purga = ahora
        for clave in [c for c, v in self._ventanas.items() if not v or v[-1] <= ahora - 60]:
            del self._ventanas[clave]

    def reiniciar(self) -> None:
        with self._lock:
            self._ventanas.clear()
