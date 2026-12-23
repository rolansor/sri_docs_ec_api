"""Clave de acceso de 49 dígitos (tabla 1 de la ficha SRI).

Estructura::

    pos 1-8   fecha de emisión ddmmaaaa
    pos 9-10  tipo de comprobante (01, 03, 04, 05, 06, 07)
    pos 11-23 RUC del emisor (13)
    pos 24    ambiente (1 pruebas, 2 producción)
    pos 25-27 establecimiento
    pos 28-30 punto de emisión
    pos 31-39 secuencial (9)
    pos 40-47 código numérico (8, libre)
    pos 48    tipo de emisión (1)
    pos 49    dígito verificador módulo 11 de los 48 anteriores
"""

from __future__ import annotations

import datetime as dt
import secrets
from dataclasses import dataclass

from sri_docs_ec.catalogos.comprobantes import Ambiente, TipoComprobante, TipoEmision

LONGITUD_CLAVE = 49


def modulo_11(numero: str) -> int:
    """Dígito verificador módulo 11 con pesos 2..7 cíclicos desde la derecha.

    Residuo 0 -> 0; resultado 11 -> 0; resultado 10 -> 1 (regla del SRI).
    """
    pesos = (2, 3, 4, 5, 6, 7)
    total = sum(int(d) * pesos[i % 6] for i, d in enumerate(reversed(numero)))
    resultado = 11 - (total % 11)
    if resultado == 11:
        return 0
    if resultado == 10:
        return 1
    return resultado


def codigo_numerico_aleatorio() -> str:
    """8 dígitos aleatorios (criptográficamente seguros)."""
    return f"{secrets.randbelow(10**8):08d}"


def codigo_numerico_desde_secuencial(secuencial: int | str) -> str:
    """8 dígitos derivados del secuencial (determinista; útil para reproducir claves)."""
    return str(int(str(secuencial).strip())).zfill(8)[-8:]


def generar_clave_acceso(
    fecha_emision: dt.date | dt.datetime,
    tipo_comprobante: TipoComprobante | str,
    ruc_emisor: str,
    ambiente: Ambiente | str,
    establecimiento: str | int,
    punto_emision: str | int,
    secuencial: int | str,
    codigo_numerico: str | None = None,
    tipo_emision: TipoEmision | str = TipoEmision.NORMAL,
) -> str:
    """Construye la clave de acceso. Si ``codigo_numerico`` es ``None`` usa uno aleatorio."""
    if isinstance(fecha_emision, dt.datetime):
        fecha_emision = fecha_emision.date()
    if not isinstance(fecha_emision, dt.date):
        raise ValueError(f"fecha_emision debe ser date, no {type(fecha_emision).__name__}")

    tipo = TipoComprobante(str(tipo_comprobante))
    amb = Ambiente.desde_texto(ambiente)
    emision = TipoEmision(str(tipo_emision))

    ruc = str(ruc_emisor).strip()
    if not (ruc.isdigit() and len(ruc) == 13):
        raise ValueError(f"ruc_emisor debe tener 13 dígitos: {ruc!r}")

    estab = str(establecimiento).strip().zfill(3)
    pto = str(punto_emision).strip().zfill(3)
    if not (estab.isdigit() and len(estab) == 3):
        raise ValueError(f"establecimiento inválido: {establecimiento!r}")
    if not (pto.isdigit() and len(pto) == 3):
        raise ValueError(f"punto_emision inválido: {punto_emision!r}")

    sec = str(int(str(secuencial).strip())).zfill(9)
    if len(sec) != 9 or int(sec) <= 0:
        raise ValueError(f"secuencial fuera de rango (1..999999999): {secuencial!r}")

    codigo = (
        codigo_numerico_aleatorio()
        if codigo_numerico is None
        else str(codigo_numerico).strip().zfill(8)
    )
    if not (codigo.isdigit() and len(codigo) == 8):
        raise ValueError(f"codigo_numerico debe tener 8 dígitos: {codigo_numerico!r}")

    base = f"{fecha_emision:%d%m%Y}{tipo.value}{ruc}{amb.value}{estab}{pto}{sec}{codigo}{emision.value}"
    assert len(base) == 48
    return base + str(modulo_11(base))


@dataclass(frozen=True)
class ClaveAcceso:
    """Campos codificados en una clave de acceso."""

    clave: str
    fecha_emision: dt.date
    tipo_comprobante: TipoComprobante
    ruc_emisor: str
    ambiente: Ambiente
    establecimiento: str
    punto_emision: str
    secuencial: str
    codigo_numerico: str
    tipo_emision: str
    digito_verificador: int

    @property
    def numero_comprobante(self) -> str:
        """``001-001-000000123``."""
        return f"{self.establecimiento}-{self.punto_emision}-{self.secuencial}"

    @property
    def verificador_correcto(self) -> bool:
        return modulo_11(self.clave[:48]) == self.digito_verificador


def descomponer_clave_acceso(clave: str) -> ClaveAcceso:
    """Descompone los 49 dígitos. ``ValueError`` si el formato o la fecha no son válidos."""
    clave = (clave or "").strip()
    if len(clave) != LONGITUD_CLAVE or not clave.isdigit():
        raise ValueError(f"La clave de acceso debe tener {LONGITUD_CLAVE} dígitos")
    try:
        fecha = dt.date(int(clave[4:8]), int(clave[2:4]), int(clave[0:2]))
    except ValueError as e:
        raise ValueError(f"La clave de acceso tiene una fecha inválida: {e}") from None
    try:
        tipo = TipoComprobante(clave[8:10])
    except ValueError:
        raise ValueError(f"Tipo de comprobante inválido en la clave: {clave[8:10]}") from None
    try:
        ambiente = Ambiente(clave[23])
    except ValueError:
        raise ValueError(f"Ambiente inválido en la clave: {clave[23]}") from None
    return ClaveAcceso(
        clave=clave,
        fecha_emision=fecha,
        tipo_comprobante=tipo,
        ruc_emisor=clave[10:23],
        ambiente=ambiente,
        establecimiento=clave[24:27],
        punto_emision=clave[27:30],
        secuencial=clave[30:39],
        codigo_numerico=clave[39:47],
        tipo_emision=clave[47],
        digito_verificador=int(clave[48]),
    )


def validar_clave_acceso(clave: str) -> tuple[bool, str]:
    """``(True, '')`` si la clave es estructuralmente válida y el módulo 11 cuadra."""
    try:
        datos = descomponer_clave_acceso(clave)
    except ValueError as e:
        return False, str(e)
    if not datos.verificador_correcto:
        return False, "El dígito verificador de la clave de acceso no cuadra (módulo 11)"
    return True, ""
