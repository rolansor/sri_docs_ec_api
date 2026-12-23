"""Validación de cédula y RUC ecuatorianos.

Criterio (probado con comprobantes autorizados por el SRI):

- Cédula y RUC de persona natural: provincia 01-24 o 30 y dígito verificador
  módulo 10 sobre los 10 primeros dígitos.
- RUC de sociedad privada (tercer dígito 9) y de entidad pública (tercer dígito 6):
  solo estructura. El SRI emite series nuevas que NO cumplen el módulo 11
  clásico, y rechazarlas dejaba fuera comprobantes autorizados por el propio
  SRI. ``digito_verificador_ok`` queda como diagnóstico, no como bloqueo.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from sri_docs_ec.catalogos.identificacion import (
    IDENTIFICACION_CONSUMIDOR_FINAL,
    TipoIdentificacion,
)


class ClaseIdentificacion(StrEnum):
    CEDULA = "cedula"
    RUC_NATURAL = "ruc_natural"
    RUC_PUBLICO = "ruc_publico"
    RUC_PRIVADO = "ruc_privado"
    CONSUMIDOR_FINAL = "consumidor_final"
    INVALIDA = "invalida"

    @property
    def tipo_sri(self) -> TipoIdentificacion | None:
        """Código de la tabla 6 que corresponde a esta clase."""
        if self is ClaseIdentificacion.CEDULA:
            return TipoIdentificacion.CEDULA
        if self in (
            ClaseIdentificacion.RUC_NATURAL,
            ClaseIdentificacion.RUC_PUBLICO,
            ClaseIdentificacion.RUC_PRIVADO,
        ):
            return TipoIdentificacion.RUC
        if self is ClaseIdentificacion.CONSUMIDOR_FINAL:
            return TipoIdentificacion.CONSUMIDOR_FINAL
        return None


@dataclass(frozen=True)
class ResultadoIdentificacion:
    valida: bool
    clase: ClaseIdentificacion
    mensaje: str

    def __bool__(self) -> bool:
        return self.valida


_PROVINCIAS_VALIDAS = set(range(1, 25)) | {30}


def _provincia_valida(doc: str) -> bool:
    return int(doc[:2]) in _PROVINCIAS_VALIDAS


def verificador_modulo_10(numero: str) -> int:
    """Dígito módulo 10 (coeficientes 2-1 alternados) sobre los 9 primeros dígitos."""
    coeficientes = (2, 1, 2, 1, 2, 1, 2, 1, 2)
    total = 0
    for digito, coef in zip(numero[:9], coeficientes, strict=False):
        producto = int(digito) * coef
        total += producto - 9 if producto >= 10 else producto
    return (10 - (total % 10)) % 10


def _verificador_modulo_11(numero: str, coeficientes: tuple[int, ...]) -> int:
    total = sum(int(d) * c for d, c in zip(numero, coeficientes, strict=True))
    verificador = 11 - (total % 11)
    return 0 if verificador == 11 else verificador


def validar_cedula(cedula: str) -> ResultadoIdentificacion:
    """Cédula de 10 dígitos: provincia válida y módulo 10."""
    doc = (cedula or "").strip()
    if not doc.isdigit() or len(doc) != 10:
        return ResultadoIdentificacion(
            False, ClaseIdentificacion.INVALIDA, "La cédula debe tener 10 dígitos"
        )
    if not _provincia_valida(doc):
        return ResultadoIdentificacion(
            False, ClaseIdentificacion.INVALIDA, "Código de provincia inválido"
        )
    if verificador_modulo_10(doc) != int(doc[9]):
        return ResultadoIdentificacion(
            False, ClaseIdentificacion.INVALIDA, "Dígito verificador de la cédula incorrecto"
        )
    return ResultadoIdentificacion(True, ClaseIdentificacion.CEDULA, "Cédula válida")


def validar_ruc(ruc: str) -> ResultadoIdentificacion:
    """RUC de 13 dígitos. Ver criterio en la cabecera del módulo."""
    doc = (ruc or "").strip()
    if not doc.isdigit() or len(doc) != 13:
        return ResultadoIdentificacion(
            False, ClaseIdentificacion.INVALIDA, "El RUC debe tener 13 dígitos"
        )
    if doc[10:] == "000":
        return ResultadoIdentificacion(
            False, ClaseIdentificacion.INVALIDA, "El establecimiento del RUC no puede ser 000"
        )
    if not _provincia_valida(doc):
        return ResultadoIdentificacion(
            False, ClaseIdentificacion.INVALIDA, "Código de provincia inválido"
        )
    tercero = int(doc[2])
    if tercero == 9:
        return ResultadoIdentificacion(
            True, ClaseIdentificacion.RUC_PRIVADO, "RUC de sociedad privada"
        )
    if tercero == 6:
        return ResultadoIdentificacion(
            True, ClaseIdentificacion.RUC_PUBLICO, "RUC de entidad pública"
        )
    if tercero < 6:
        if verificador_modulo_10(doc) != int(doc[9]):
            return ResultadoIdentificacion(
                False,
                ClaseIdentificacion.INVALIDA,
                "Dígito verificador del RUC de persona natural incorrecto",
            )
        return ResultadoIdentificacion(
            True, ClaseIdentificacion.RUC_NATURAL, "RUC de persona natural"
        )
    return ResultadoIdentificacion(
        False, ClaseIdentificacion.INVALIDA, "Tercer dígito del RUC inválido"
    )


def validar_identificacion(identificacion: str) -> ResultadoIdentificacion:
    """Cédula, RUC o consumidor final según la longitud."""
    doc = (identificacion or "").strip()
    if doc == IDENTIFICACION_CONSUMIDOR_FINAL:
        return ResultadoIdentificacion(
            True, ClaseIdentificacion.CONSUMIDOR_FINAL, "Consumidor final"
        )
    if len(doc) == 10:
        return validar_cedula(doc)
    if len(doc) == 13:
        return validar_ruc(doc)
    return ResultadoIdentificacion(
        False, ClaseIdentificacion.INVALIDA, "Debe tener 10 (cédula) o 13 (RUC) dígitos"
    )


def digito_verificador_ok(identificacion: str) -> bool | None:
    """Diagnóstico del dígito verificador, incluido el módulo 11 de los RUC jurídicos.

    ``None`` cuando la identificación no es válida estructuralmente. Es un aviso,
    no un bloqueo: ver la cabecera del módulo.
    """
    resultado = validar_identificacion(identificacion)
    if not resultado.valida or resultado.clase is ClaseIdentificacion.CONSUMIDOR_FINAL:
        return None
    doc = identificacion.strip()
    if resultado.clase in (ClaseIdentificacion.CEDULA, ClaseIdentificacion.RUC_NATURAL):
        return verificador_modulo_10(doc) == int(doc[9])
    if resultado.clase is ClaseIdentificacion.RUC_PUBLICO:
        return _verificador_modulo_11(doc[:8], (3, 2, 7, 6, 5, 4, 3, 2)) == int(doc[8])
    if resultado.clase is ClaseIdentificacion.RUC_PRIVADO:
        return _verificador_modulo_11(doc[:9], (4, 3, 2, 7, 6, 5, 4, 3, 2)) == int(doc[9])
    return None


def tipo_identificacion_sugerido(identificacion: str) -> TipoIdentificacion | None:
    """Código de la tabla 6 que se deduce de la identificación, o ``None`` si es ambiguo.

    13 dígitos válidos -> RUC; 10 dígitos válidos -> cédula; 9999999999999 ->
    consumidor final. Pasaporte (06) e identificación del exterior (08) no se
    pueden distinguir por el texto: el integrador debe indicarlos.
    """
    return validar_identificacion(identificacion).clase.tipo_sri


def coherente_con_tipo(identificacion: str, tipo: TipoIdentificacion) -> tuple[bool, str]:
    """Comprueba que la identificación encaje con el ``tipoIdentificacion`` declarado."""
    doc = (identificacion or "").strip()
    if tipo is TipoIdentificacion.CONSUMIDOR_FINAL:
        if doc != IDENTIFICACION_CONSUMIDOR_FINAL:
            return False, f"El tipo 07 exige la identificación {IDENTIFICACION_CONSUMIDOR_FINAL}"
        return True, ""
    if doc == IDENTIFICACION_CONSUMIDOR_FINAL:
        return False, "La identificación 9999999999999 solo se usa con tipo 07 (consumidor final)"
    if tipo is TipoIdentificacion.RUC:
        resultado = validar_ruc(doc)
        return resultado.valida, resultado.mensaje if not resultado.valida else ""
    if tipo is TipoIdentificacion.CEDULA:
        resultado = validar_cedula(doc)
        return resultado.valida, resultado.mensaje if not resultado.valida else ""
    # Pasaporte e identificación del exterior: texto libre de 1 a 20 (XSD).
    if not doc or len(doc) > 20:
        return False, "La identificación debe tener entre 1 y 20 caracteres"
    return True, ""
